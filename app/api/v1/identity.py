"""Simulated employee identity selection endpoint; this is not authentication."""

from fastapi import APIRouter, HTTPException

from app.schemas.identity_selection import SimulatedIdentityList, SimulatedIdentityResponse, SimulatedIdentitySelection
from app.services.identity_resolution import (
    EmployeeNotFound,
    IdentityLookupFailure,
    InvalidEmployeeId,
    InvalidEmployeeRecord,
    list_simulated_identities,
    resolve_simulated_identity,
)

router = APIRouter(prefix="/identity", tags=["identity"])


@router.get("/simulated", response_model=SimulatedIdentityList, summary="List simulated employee identities")
def list_identities() -> SimulatedIdentityList:
    try:
        return SimulatedIdentityList(identities=list_simulated_identities())
    except InvalidEmployeeRecord as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IdentityLookupFailure as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/simulated",
    response_model=SimulatedIdentityResponse,
    summary="Select a simulated employee identity",
    description="Portfolio-only identity selection. An employee ID is not proof of identity or authorization.",
)
def select_simulated_identity(request: SimulatedIdentitySelection) -> SimulatedIdentityResponse:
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
    return SimulatedIdentityResponse(identity=identity)
