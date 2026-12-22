"""Chat and transcript endpoints backed by the existing Supervisor."""

from fastapi import APIRouter, Depends, HTTPException

from app.agents.supervisor import handle_request
from app.api.dependencies import get_current_identity
from app.core.config import get_settings
from app.repositories.conversations import list_turns
from app.schemas.conversation import ConversationHistory, MessageResponse, MessageSubmission
from app.schemas.identity import EmployeeIdentity
from app.agents.supervisor import get_agent_session

router = APIRouter(prefix="/sessions/{session_id}", tags=["conversations"])


async def _validate_session(session_id: str, identity: EmployeeIdentity) -> None:
    if await get_agent_session(get_settings().app_name, identity, session_id) is None:
        raise HTTPException(status_code=404, detail="Session was not found for the selected identity")


@router.post("/messages", response_model=MessageResponse, summary="Submit a message")
async def submit_message(
    session_id: str,
    request: MessageSubmission,
    identity: EmployeeIdentity = Depends(get_current_identity),
) -> MessageResponse:
    await _validate_session(session_id, identity)
    try:
        result = await handle_request(request.message, identity, session_id, request.resume_task_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    task = result.task_plan
    status = "completed" if result.success else (
        "partial_failure" if result.response else (
            "approval_pending" if "pending" in (result.message or "").lower() else
            "clarification" if "clarif" in (result.message or "").lower() else "failed"
        )
    )
    approval_step = next((step for step in task.steps if step.requires_approval), None) if task else None
    return MessageResponse(
        response=result.response or result.message or "Request could not be completed.",
        status=status,
        task_id=task.task_id if task else request.resume_task_id,
        task_status="completed" if result.success else ("blocked" if status == "approval_pending" else status),
        approval_required=approval_step is not None,
        approval_expense_id=approval_step.expense_id if approval_step else None,
    )


@router.get("/history", response_model=ConversationHistory, summary="Get session conversation history")
async def conversation_history(
    session_id: str,
    identity: EmployeeIdentity = Depends(get_current_identity),
) -> ConversationHistory:
    await _validate_session(session_id, identity)
    return ConversationHistory(session_id=session_id, turns=list_turns(identity.employee_id, session_id))
