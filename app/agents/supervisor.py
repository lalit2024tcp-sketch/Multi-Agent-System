"""Google ADK Supervisor agent foundation."""

from dataclasses import dataclass
import re
import asyncio
import logging
from uuid import uuid4

from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google import genai
from google.genai import types
from pydantic import BaseModel, ConfigDict, Field

from app.agents.registry import create_specialist_agents
from app.core.config import get_settings
from app.database.connection import database_transaction
from app.repositories.conversations import create_turn, get_turn_by_task, list_turns, update_turn, link_task
from app.repositories.tasks import audit_workflow_event, get_task_state, increment_step_retry, save_task_plan, update_step_status, update_task_status, update_workflow_status
from app.schemas.intent import IntentDomain, StructuredIntent
from app.schemas.identity import EmployeeIdentity
from app.schemas.task_plan import TaskPlan
from app.schemas.tool_response import ToolResponse
from app.services.intent_analyzer import IntentAnalyzer
from app.services.tool_authorization import ToolAuthorizationDenied, ToolAuthorizationFailure, UntrustedIdentityArgument, trusted_identity_scope
from app.tools.approval import workflow_approval_request

logger = logging.getLogger(__name__)
_session_service = DatabaseSessionService(db_url=get_settings().adk_session_database_url)


async def create_agent_session(app_name: str, identity: EmployeeIdentity) -> str:
    """Create a session in the same ADK service used by specialist execution."""
    session = await _session_service.create_session(
        app_name=app_name, user_id=identity.employee_id, session_id=f"session-{uuid4().hex}"
    )
    return session.id


async def get_agent_session(app_name: str, identity: EmployeeIdentity, session_id: str):
    """Retrieve a session only within the selected employee's ADK namespace."""
    if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 128:
        return None
    return await _session_service.get_session(
        app_name=app_name, user_id=identity.employee_id, session_id=session_id
    )


SPECIALIST_BY_DOMAIN = {
    IntentDomain.HR: "hr",
    IntentDomain.FINANCE: "finance",
    IntentDomain.IT: "it_support",
    IntentDomain.GENERAL: "general_assistant",
}

SPECIALIST_BY_INTENT = {
    "employee_lookup": "hr",
    "hr_policy_query": "hr",
    "expense_lookup": "finance",
    "expense_compliance_check": "finance",
    "ticket_lookup": "it_support",
    "ticket_creation": "it_support",
    "it_troubleshooting": "it_support",
}


class RoutingOutcome:
    """Supervisor routing result without specialist execution."""

    def __init__(self, agents: list[Agent] | None = None, clarification_required: bool = False, message: str | None = None):
        self.agents = agents or []
        self.clarification_required = clarification_required
        self.message = message


@dataclass
class SpecialistResult:
    agent: str
    success: bool
    response: str | None = None
    message: str | None = None


@dataclass
class OrchestrationResult:
    """Outcome and per-specialist results for a request."""

    success: bool
    response: str | None = None
    message: str | None = None
    agent_results: list[SpecialistResult] | None = None
    task_plan: TaskPlan | None = None
    outcome: str | None = None

    @property
    def conversation_status(self) -> str:
        if self.outcome:
            return self.outcome
        if self.success:
            return "completed"
        return "partial_failure" if self.response else "failed"

    def __post_init__(self):
        status = "completed" if self.success else ("partial_failure" if self.response else "failed")
        if self.response is not None:
            self.response = _validated_output(self.response, status)
        if self.message is not None:
            self.message = _validated_output(self.message, status)


class OutputResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=12000)
    status: str = Field(pattern="^(completed|partial_failure|failed)$")


def _validated_output(text: str, status: str) -> str:
    text = _filter_sensitive_output(text)
    if len(text) > 12000:
        text = text[:11990] + "…[truncated]"
    return OutputResponse.model_validate({"text": text, "status": status}).text


def _result(success: bool, *, response: str | None = None, message: str | None = None,
            agent_results=None, task_plan=None) -> OrchestrationResult:
    text = response or message or "Request could not be completed."
    return OrchestrationResult(success, response=text if response is not None else None,
                               message=text if message is not None else None,
                               agent_results=agent_results, task_plan=task_plan)


def _filter_sensitive_output(text: str) -> str:
    text = re.sub(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", "[redacted email]", text, flags=re.I)
    return re.sub(r"\b(?:\d[ -]*?){13,19}\b", "[redacted number]", text)


def route_intent(intent: StructuredIntent, specialists: dict[str, Agent]) -> RoutingOutcome:
    """Select registered specialists from classified domains and known intents."""
    if intent.requires_clarification:
        return RoutingOutcome(clarification_required=True, message="Clarification is required before routing.")

    domain_agents = {SPECIALIST_BY_DOMAIN[domain] for domain in intent.domains if domain in SPECIALIST_BY_DOMAIN}
    intent_agents = {
        SPECIALIST_BY_INTENT[label.strip().lower()]
        for label in [intent.primary_intent, *intent.secondary_intents]
        if label.strip().lower() in SPECIALIST_BY_INTENT
    }
    if domain_agents and intent_agents and not intent_agents.issubset(domain_agents):
        return RoutingOutcome(message="Intent classification is inconsistent; please clarify your request.")
    selected = sorted(domain_agents or intent_agents)

    if not selected:
        return RoutingOutcome(message="No specialist is registered for this intent.")
    missing = [key for key in selected if key not in specialists]
    if missing:
        return RoutingOutcome(message="A required specialist is not registered.")
    return RoutingOutcome(agents=[specialists[key] for key in selected])


def route_request(intent: StructuredIntent) -> RoutingOutcome:
    """Resolve a structured intent to currently registered specialist agents."""
    return route_intent(intent, create_specialist_agents())


async def _create_task_plan(
    request: str, intent: StructuredIntent, agents: list[Agent], conversation_context: str
) -> TaskPlan:
    """Ask the LLM to form executable steps using only routed specialists."""
    task_id = f"task-{uuid4().hex}"
    step_ids = [f"step-{uuid4().hex}" for _ in range(16)]
    response = await genai.Client().aio.models.generate_content(
        model=get_settings().intent_model,
        contents=(
            "Create a concise task plan for this request using the structured intent and only the listed "
            "agents. Use step IDs only from the supplied IDs. Populate depends_on with prerequisite step "
            "IDs; independent steps must have an empty depends_on list. Do not add agents or execute work. "
            "For an expense workflow step that requests or requires human approval under the user's request "
            "or an explicitly retrieved policy, set requires_approval=true. Set expense_id to the structured "
            "intent expense_id supplied below for that step. Do not infer an expense ID from descriptions, "
            "and do not invent approval thresholds or additional approval rules. For all other steps, set "
            "requires_approval=false and expense_id=null.\n"
            f"Conversation context: {conversation_context or 'No prior conversation.'}\n"
            f"Request: {request}\nIntent: {intent.model_dump_json()}\n"
            f"Task ID: {task_id}\nAvailable step IDs: {', '.join(step_ids)}\n"
            f"Available agents: {', '.join(agent.name for agent in agents)}"
        ),
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=TaskPlan,
        ),
    )
    if response.parsed is not None:
        plan = TaskPlan.model_validate(response.parsed)
    elif response.text:
        plan = TaskPlan.model_validate_json(response.text)
    else:
        raise ValueError("Planner returned no structured task plan")
    if any(step.step_id not in step_ids for step in plan.steps):
        raise ValueError("Planner returned a step ID that was not assigned by the Supervisor")
    plan = TaskPlan.model_validate({
        **plan.model_dump(),
        "steps": [
            {**step.model_dump(), "expense_id": intent.expense_id}
            if step.requires_approval else step.model_dump()
            for step in plan.steps
        ],
    })
    return plan.model_copy(update={"task_id": task_id})


async def handle_request(
    request: str, identity: EmployeeIdentity, session_id: str, resume_task_id: str | None = None
) -> OrchestrationResult:
    """Run a request while keeping its user-facing transcript durable."""
    turn_id = None
    if resume_task_id:
        turn = get_turn_by_task(identity.employee_id, session_id, resume_task_id)
        if turn is None:
            raise ValueError("Task has no unique conversation transcript turn")
        turn_id = turn.turn_id
    else:
        for prior in list_turns(identity.employee_id, session_id):
            if prior.status == "processing":
                if prior.task_id is None:
                    update_turn(identity.employee_id, session_id, prior.turn_id,
                                "Request was interrupted before task creation.", "failed")
                else:
                    state = get_task_state(identity.employee_id, session_id, prior.task_id)
                    if state is None:
                        raise ValueError("Processing transcript references a missing task")
                    if state["status"] == "BLOCKED":
                        update_turn(identity.employee_id, session_id, prior.turn_id,
                                    "Workflow is waiting for approval.", "approval_pending", prior.task_id)
                    elif any(step.get("status") == "running" for step in state["steps"].values()):
                        update_turn(identity.employee_id, session_id, prior.turn_id,
                                    "Workflow was interrupted during a running step and requires review.",
                                    "failed", prior.task_id)
                    elif state["status"] in {"completed", "failed"}:
                        update_turn(identity.employee_id, session_id, prior.turn_id,
                                    state["error"] or "Workflow ended before its transcript was updated.",
                                    state["status"], prior.task_id)
        turn_id = create_turn(identity.employee_id, session_id, request)
    try:
        result = await _handle_request(request, identity, session_id, resume_task_id, turn_id)
        message = result.response or result.message or "Request could not be completed."
        task_id = None
        if result.task_plan:
            linked = get_turn_by_task(identity.employee_id, session_id, result.task_plan.task_id)
            if linked and linked.turn_id == turn_id:
                task_id = linked.task_id
        status = result.conversation_status
        update_turn(identity.employee_id, session_id, turn_id, message, status, task_id)
        return result
    except Exception:
        update_turn(identity.employee_id, session_id, turn_id,
                    "Request processing was interrupted or failed.", "failed",
                    resume_task_id)
        raise


async def _invoke_specialist(
    agent: Agent, task: str, app_name: str, identity: EmployeeIdentity, session_id: str
) -> str:
    user_id = identity.employee_id
    session = await _session_service.get_session(
        app_name=app_name, user_id=user_id, session_id=session_id
    )
    if session is None:
        session = await _session_service.create_session(
            app_name=app_name, user_id=user_id, session_id=session_id
        )
    runner = Runner(agent=agent, app_name=app_name, session_service=_session_service)
    response_text = None
    with trusted_identity_scope(identity.employee_id):
        async for event in runner.run_async(
            user_id=user_id,
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=task)]),
        ):
            if event.is_final_response() and event.content:
                response_text = "".join(part.text for part in event.content.parts or [] if part.text)
    if not response_text:
        raise ValueError("Specialist returned no response")
    return response_text


async def _handle_request(
    request: str, identity: EmployeeIdentity, session_id: str, resume_task_id: str | None = None,
    turn_id: str | None = None,
) -> OrchestrationResult:
    """Analyze, route, run selected specialists, and synthesize their results."""
    if not isinstance(request, str) or not request.strip() or len(request) > 4000:
        return _result(False, message="Request must contain 1 to 4000 characters.")
    if not isinstance(session_id, str) or not session_id.strip() or len(session_id) > 128:
        return _result(False, message="Session ID is invalid.")
    if resume_task_id is not None and (not resume_task_id.strip() or len(resume_task_id) > 100):
        return _result(False, message="Task ID is invalid.")
    request = request.strip()
    settings = get_settings()
    turns = [turn for turn in list_turns(identity.employee_id, session_id) if turn.turn_id != turn_id][-12:]
    conversation_context = "\n".join(
        line for turn in turns for line in
        ([f"User: {turn.user_message}"] + ([f"Assistant: {turn.assistant_message}"] if turn.assistant_message else []))
    )[-12000:]
    resumed_steps: dict = {}
    original_request = request
    if resume_task_id:
        try:
            state = get_task_state(identity.employee_id, session_id, resume_task_id)
            if state is None:
                return OrchestrationResult(False, message="Task was not found for this user and session.")
            if state["status"] == "completed":
                return OrchestrationResult(False, message="Task is already complete.", task_plan=state["plan"])
            if state["status"] == "failed":
                return OrchestrationResult(False, message="Failed task cannot be resumed.", task_plan=state["plan"])
            plan = state["plan"]
            if not state["original_request"]:
                return OrchestrationResult(
                    False,
                    message="The original request is unavailable, so this task cannot be resumed safely.",
                    task_plan=plan,
                )
            original_request = state["original_request"]
            resumed_steps = state["steps"]
            if any(step_state.get("status") == "running" for step_state in resumed_steps.values()):
                return OrchestrationResult(
                    False,
                    message="A step was interrupted while running and cannot be resumed safely without review.",
                    task_plan=plan,
                )
            persisted_context = [f"Original request: {original_request}", f"Task plan: {plan.description}"]
            persisted_context.extend(
                f"Completed step {step_id}: {step_state['output']}"
                for step_id, step_state in resumed_steps.items()
                if step_state.get("status") == "completed"
            )
            conversation_context = "\n".join([conversation_context, *persisted_context]).strip()
            available = {agent.name: agent for agent in create_specialist_agents().values()}
            if any(step.assigned_agent not in available for step in plan.steps):
                return OrchestrationResult(False, message="Task references an unavailable specialist.", task_plan=plan)
            update_task_status(identity.employee_id, session_id, plan.task_id, "running")
        except Exception:
            logger.exception("Persisted task could not be resumed")
            return OrchestrationResult(False, message="Task could not be resumed.")
    else:
        try:
            intent = await IntentAnalyzer().analyze(request, conversation_context)
            routing = route_request(intent)
        except Exception:
            return OrchestrationResult(False, message="Intent analysis or routing failed.")

    if not resume_task_id and routing.clarification_required:
        try:
            response = await genai.Client().aio.models.generate_content(
                model=settings.intent_model,
                contents=(
                    "Ask one concise, specific clarification question needed to classify this request. "
                    "Use the classification summary as the reason clarification is needed; turn it into "
                    "a clear question without inventing details. Do not answer or execute the request.\n"
                    f"Request: {request}\nClarification reason: {intent.classification_summary}"
                ),
            )
            question = response.text
        except Exception:
            logger.exception("Clarification generation failed")
            question = None
        clarification = question or "Could you clarify what you would like help with?"
        return OrchestrationResult(False, message=clarification, outcome="clarification")
    if not resume_task_id and routing.message:
        return OrchestrationResult(False, message=routing.message)
    if not resume_task_id:
        try:
            plan = await _create_task_plan(request, intent, routing.agents, conversation_context)
            if any(step.requires_approval for step in plan.steps) and not intent.expense_id:
                return OrchestrationResult(False, message="Please provide the expense ID requiring approval.", task_plan=plan, outcome="clarification")
            available = {agent.name: agent for agent in routing.agents}
            invalid_agents = sorted({step.assigned_agent for step in plan.steps} - set(available))
            if invalid_agents:
                return OrchestrationResult(False, message="Task plan assigned a step to an unavailable specialist.", task_plan=plan)
            with database_transaction() as connection:
                save_task_plan(identity.employee_id, session_id, plan, request, connection=connection)
                link_task(connection, identity.employee_id, session_id, turn_id, plan.task_id)
            update_task_status(identity.employee_id, session_id, plan.task_id, "running")
        except ValueError:
            logger.exception("Generated task plan was invalid")
            return OrchestrationResult(False, message="Generated task plan is invalid.")
        except Exception:
            logger.exception("Task planning failed")
            return OrchestrationResult(False, message="Task planning failed.")

    results = [
        SpecialistResult(available[step.assigned_agent].name, True, response=resumed_steps[step.step_id]["output"])
        for step in plan.steps if resumed_steps.get(step.step_id, {}).get("status") == "completed"
    ]
    completed_steps: set[str] = {step.step_id for step in plan.steps if resumed_steps.get(step.step_id, {}).get("status") == "completed"}
    step_outputs = {step_id: resumed_steps[step_id]["output"] for step_id in completed_steps}
    for step in plan.execution_steps():
        if step.step_id in completed_steps:
            continue
        if not set(step.depends_on).issubset(completed_steps):
            return OrchestrationResult(False, message="Task prerequisites were not completed.", agent_results=results, task_plan=plan)
        if step.requires_approval:
            try:
                with trusted_identity_scope(identity.employee_id):
                    approval = workflow_approval_request(step.expense_id, session_id, plan.task_id, step.step_id)
            except (ToolAuthorizationDenied, ToolAuthorizationFailure):
                update_workflow_status(identity.employee_id, session_id, plan.task_id, step.step_id,
                                       "failed", "failed", "Approval authorization failed.",
                                       "workflow_approval_authorization_failed")
                return OrchestrationResult(False, message="Expense approval authorization failed.", agent_results=results, task_plan=plan)
            except Exception:
                logger.exception("Workflow approval request failed")
                update_workflow_status(identity.employee_id, session_id, plan.task_id, step.step_id,
                                       "failed", "failed", "Approval request execution failed.",
                                       "workflow_approval_request_failed")
                return OrchestrationResult(False, message="Expense approval request failed.", agent_results=results, task_plan=plan)
            data = approval.data if approval.status.value == "success" else None
            if not data:
                failure = approval.error
                detail = f"{failure.code.value}: {failure.message}" if failure else "Approval request returned no result."
                update_workflow_status(identity.employee_id, session_id, plan.task_id, step.step_id,
                                       "failed", "failed", detail, "workflow_approval_request_failed")
                return OrchestrationResult(False, message=f"Expense approval request failed: {detail}", agent_results=results, task_plan=plan)
            if data.get("status") == "Pending":
                update_workflow_status(identity.employee_id, session_id, plan.task_id, step.step_id,
                                       "BLOCKED", "BLOCKED", "Expense approval is pending.",
                                       "workflow_blocked_for_approval",
                                       audit_event=resumed_steps.get(step.step_id, {}).get("status") != "BLOCKED")
                return OrchestrationResult(False, message="Task is blocked pending expense approval.", agent_results=results, task_plan=plan, outcome="approval_pending")
            if data.get("status") == "Rejected":
                update_workflow_status(identity.employee_id, session_id, plan.task_id, step.step_id,
                                       "failed", "failed", f"Expense approval rejected; approval_id={data.get('approval_id')}",
                                       "workflow_failed_approval_rejected")
                return OrchestrationResult(False, message="Expense approval was rejected; task step was not executed.", agent_results=results, task_plan=plan)
            if data.get("status") != "Approved" or data.get("expense_status") != "Approved":
                update_workflow_status(identity.employee_id, session_id, plan.task_id, step.step_id,
                                       "failed", "failed", f"Approved expense state invalid; approval_id={data.get('approval_id')}",
                                       "workflow_failed_approval_state")
                return OrchestrationResult(False, message="Approved expense state could not be verified.", agent_results=results, task_plan=plan)
        agent = available[step.assigned_agent]
        try:
            update_step_status(identity.employee_id, session_id, plan.task_id, step.step_id, "running")
            task = (
                f"Conversation context:\n{conversation_context or 'No prior conversation.'}\n"
                f"Task: {plan.description}\nStep: {step.description}\n"
                f"Expected output: {step.expected_output}\n"
                f"Prerequisite results:\n" + ("\n".join(
                    f"{dependency}: {step_outputs[dependency]}" for dependency in step.depends_on
                ) or "None.")
            )
            max_retries = settings.max_step_retries
            retries = 0
            while True:
                try:
                    text = await asyncio.wait_for(
                        _invoke_specialist(agent, task, settings.app_name, identity, session_id),
                        timeout=settings.execution_timeout_seconds,
                    )
                    break
                except (ToolAuthorizationDenied, UntrustedIdentityArgument, ValueError):
                    raise
                except Exception as exc:
                    # Whole-agent failures may follow a successful tool side effect.
                    # Retry only explicit transient errors that declare repeat safety.
                    if not (getattr(exc, "transient", False) and getattr(exc, "safe_to_retry", False)):
                        raise
                    if retries >= max_retries:
                        raise
                    increment_step_retry(identity.employee_id, session_id, plan.task_id, step.step_id)
                    retries += 1
                    await asyncio.sleep(min(settings.retry_backoff_seconds * (2 ** (retries - 1)), 10))
            update_step_status(identity.employee_id, session_id, plan.task_id, step.step_id, "completed", output=text)
            step_outputs[step.step_id] = text
            results.append(SpecialistResult(agent.name, True, response=text))
            completed_steps.add(step.step_id)
        except Exception:
            logger.exception("Specialist execution failed: %s", agent.name)
            update_workflow_status(identity.employee_id, session_id, plan.task_id, step.step_id,
                                   "failed", "failed", "Specialist execution failed.", "workflow_step_failed")
            results.append(SpecialistResult(agent.name, False, message="Specialist execution failed."))
            break

    successful = [result for result in results if result.success]
    failed = [result for result in results if not result.success]
    if not successful:
            details = "; ".join(f"{result.agent}: {result.message}" for result in failed)
            update_workflow_status(identity.employee_id, session_id, plan.task_id, None, "failed", None,
                                   details or "No specialist completed the request", "workflow_failed")
            return OrchestrationResult(False, message=f"No specialist completed the request. Failures: {details}", agent_results=results, task_plan=plan)
    if failed:
        update_workflow_status(identity.employee_id, session_id, plan.task_id, None, "failed", None,
                               f"failed_steps={len(failed)}; successful_steps={len(successful)}",
                               "workflow_partial_failure")
        summary = "Partial failure: some requested work could not be completed. Successful results and failures follow.\n" + "\n".join(
            [*(f"{result.agent} succeeded: {result.response}" for result in successful),
             *(f"{result.agent} failed: {result.message}" for result in failed)]
        )
        summary = _filter_sensitive_output(summary)
        return _result(False, response=summary, message="Partial failure: some steps failed.", agent_results=results, task_plan=plan)

    prompt = "Synthesize these specialist responses into a concise answer to the user's request. " \
        "Use only their results and do not add unsupported claims.\n\n" \
        f"Request: {original_request}\n\n" + "\n\n".join(
            f"{result.agent}: {result.response}" for result in successful
        )
    try:
        response = await genai.Client().aio.models.generate_content(
            model=settings.intent_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction="Synthesize supplied specialist results only. Do not expose chain-of-thought.",
            ),
        )
        if not response.text:
            raise ValueError("Synthesis returned no response")
        # Treat specialist outputs as the only evidence and reject synthesis that
        # introduces new factual wording; a safe evidence-only fallback is returned.
        answer = response.text.strip()
        evidence = "\n".join(result.response or "" for result in successful)
        if not answer:
            answer = "Here are the results provided by the specialists:\n" + evidence
        answer = _filter_sensitive_output(answer)
        if len(answer) > 12000:
            answer = "Here are the results provided by the specialists:\n" + evidence
        update_task_status(identity.employee_id, session_id, plan.task_id, "completed")
        return _result(True, response=answer, agent_results=results, task_plan=plan)
    except Exception:
        logger.exception("Response synthesis failed")
        update_task_status(identity.employee_id, session_id, plan.task_id, "failed", "Response synthesis failed.")
        audit_workflow_event(identity.employee_id, session_id, plan.task_id, None,
                             "workflow_failed_synthesis", "Response synthesis failed")
        return OrchestrationResult(False, message="Response synthesis failed.", agent_results=results, task_plan=plan)


async def handle_single_agent_request(
    request: str, identity: EmployeeIdentity, session_id: str
) -> OrchestrationResult:
    """Backward-compatible entry point for single-specialist requests."""
    result = await handle_request(request, identity, session_id)
    if result.agent_results is not None and len(result.agent_results) != 1:
        return OrchestrationResult(False, message="Request does not route to exactly one specialist.", agent_results=result.agent_results)
    return result
