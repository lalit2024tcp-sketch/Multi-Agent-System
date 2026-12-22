"""In-memory ADK session lifecycle endpoints for simulated identities."""

from fastapi import APIRouter, Depends, HTTPException

from app.agents.supervisor import create_agent_session, get_agent_session
from app.api.dependencies import get_current_identity
from app.core.config import get_settings
from app.schemas.identity import EmployeeIdentity
from app.schemas.identity_selection import SessionResponse, SessionSelection
from app.services.identity_resolution import (
    EmployeeNotFound,
    IdentityLookupFailure,
    InvalidEmployeeId,
    InvalidEmployeeRecord,
    resolve_simulated_identity,
)

router = APIRouter(prefix="/sessions", tags=["sessions"])


@router.post("", response_model=SessionResponse, summary="Create a simulated employee session")
async def create_session(request: SessionSelection) -> SessionResponse:
    try:
        identity = resolve_simulated_identity(request.employee_id)
    except InvalidEmployeeId as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except EmployeeNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except InvalidEmployeeRecord as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IdentityLookupFailure as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    session_id = await create_agent_session(get_settings().app_name, identity)
    return SessionResponse(session_id=session_id, employee_id=identity.employee_id)


@router.get("/{session_id}", response_model=SessionResponse, summary="Validate and retrieve a session")
async def retrieve_session(
    session_id: str,
    identity: EmployeeIdentity = Depends(get_current_identity),
) -> SessionResponse:
    session = await get_agent_session(get_settings().app_name, identity, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session was not found for the selected identity")
    return SessionResponse(session_id=session.id, employee_id=identity.employee_id)
