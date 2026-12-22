"""Read-only task details and execution trace endpoints."""

from fastapi import APIRouter, Depends, HTTPException

from app.agents.supervisor import get_agent_session
from app.api.dependencies import get_current_identity
from app.core.config import get_settings
from app.repositories.tasks import get_task_state
from app.schemas.conversation import TaskDetails, TaskStepDetails
from app.schemas.identity import EmployeeIdentity

router = APIRouter(prefix="/sessions/{session_id}/tasks", tags=["tasks"])


@router.get("/{task_id}", response_model=TaskDetails, summary="Get task details and execution trace")
async def task_details(
    session_id: str,
    task_id: str,
    identity: EmployeeIdentity = Depends(get_current_identity),
) -> TaskDetails:
    session = await get_agent_session(get_settings().app_name, identity, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session was not found for the selected identity")
    try:
        state = get_task_state(identity.employee_id, session_id, task_id)
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=500, detail="Persisted task details are invalid") from exc
    if state is None:
        raise HTTPException(status_code=404, detail="Task was not found in this session")
    return TaskDetails(
        task_id=state["plan"].task_id,
        session_id=session_id,
        original_request=state["original_request"],
        status=state["status"],
        error=state["error"],
        steps=[
            TaskStepDetails(
                step_id=step.step_id,
                description=step.description,
                assigned_agent=step.assigned_agent,
                status=state["steps"][step.step_id]["status"],
                output=state["steps"][step.step_id]["output"],
                error=state["steps"][step.step_id]["error"],
                requires_approval=step.requires_approval,
                expense_id=step.expense_id,
            )
            for step in state["plan"].execution_steps()
        ],
    )
