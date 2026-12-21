"""Google ADK Supervisor agent foundation."""

from dataclasses import dataclass
import logging

from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google import genai
from google.genai import types

from app.agents.registry import create_specialist_agents
from app.core.config import get_settings
from app.schemas.intent import IntentDomain, StructuredIntent
from app.schemas.identity import EmployeeIdentity
from app.services.intent_analyzer import IntentAnalyzer
from app.services.tool_authorization import trusted_identity_scope

logger = logging.getLogger(__name__)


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


async def _invoke_specialist(agent: Agent, task: str, app_name: str, identity: EmployeeIdentity) -> str:
    sessions = InMemorySessionService()
    session = await sessions.create_session(app_name=app_name, user_id="requester")
    runner = Runner(agent=agent, app_name=app_name, session_service=sessions)
    response_text = None
    with trusted_identity_scope(identity.employee_id):
        async for event in runner.run_async(
            user_id=session.user_id,
            session_id=session.id,
            new_message=types.Content(role="user", parts=[types.Part(text=task)]),
        ):
            if event.is_final_response() and event.content:
                response_text = "".join(part.text for part in event.content.parts or [] if part.text)
    if not response_text:
        raise ValueError("Specialist returned no response")
    return response_text


async def handle_request(request: str, identity: EmployeeIdentity) -> OrchestrationResult:
    """Analyze, route, run selected specialists, and synthesize their results."""
    settings = get_settings()
    try:
        intent = await IntentAnalyzer().analyze(request)
        routing = route_request(intent)
    except Exception:
        return OrchestrationResult(False, message="Intent analysis or routing failed.")

    if routing.clarification_required:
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
        return OrchestrationResult(False, message=question or "Could you clarify what you would like help with?")
    if routing.message:
        return OrchestrationResult(False, message=routing.message)
    if len(routing.agents) == 1:
        agent = routing.agents[0]
        try:
            response = await _invoke_specialist(agent, request, settings.app_name, identity)
            result = SpecialistResult(agent.name, True, response=response)
            return OrchestrationResult(True, response=response, agent_results=[result])
        except Exception:
            logger.exception("Single specialist execution failed: %s", agent.name)
            result = SpecialistResult(agent.name, False, message="Specialist execution failed.")
            return OrchestrationResult(False, message="Specialist execution failed.", agent_results=[result])
    results = []
    for agent in routing.agents:
        try:
            task = (f"Handle only the {agent.name.removesuffix('_agent').replace('_', ' ')} portion "
                    f"of this request: {request}\nRelevant classification: {intent.classification_summary}\n"
                    f"Primary intent: {intent.primary_intent}; related intents: "
                    f"{', '.join(intent.secondary_intents) or 'none'}. "
                    "Ignore portions outside your assigned domain and report only your findings or actions.")
            text = await _invoke_specialist(agent, task, settings.app_name, identity)
            results.append(SpecialistResult(agent.name, True, response=text))
        except Exception:
            logger.exception("Specialist execution failed: %s", agent.name)
            results.append(SpecialistResult(agent.name, False, message="Specialist execution failed."))

    successful = [result for result in results if result.success]
    failed = [result for result in results if not result.success]
    if not successful:
        return OrchestrationResult(False, message="No specialist completed the request.", agent_results=results)
    if failed:
        summary = "Some requested work could not be completed. Completed specialist results follow.\n" + "\n".join(
            f"{result.agent}: {result.response}" for result in successful
        )
        return OrchestrationResult(False, response=summary, message="Partial failure.", agent_results=results)

    prompt = "Synthesize these specialist responses into a concise answer to the user's request. " \
        "Use only their results and do not add unsupported claims.\n\n" \
        f"Request: {request}\n\n" + "\n\n".join(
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
        return OrchestrationResult(True, response=response.text, agent_results=results)
    except Exception:
        logger.exception("Response synthesis failed")
        return OrchestrationResult(False, message="Response synthesis failed.", agent_results=results)


async def handle_single_agent_request(request: str, identity: EmployeeIdentity) -> OrchestrationResult:
    """Backward-compatible entry point for single-specialist requests."""
    result = await handle_request(request, identity)
    if result.agent_results is not None and len(result.agent_results) != 1:
        return OrchestrationResult(False, message="Request does not route to exactly one specialist.", agent_results=result.agent_results)
    return result
