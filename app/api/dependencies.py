"""Reusable FastAPI dependencies for simulated identity and API authorization.

The simulated employee ID header selects a demo identity; it does not authenticate
the caller or prove that the caller is that employee.
"""

from collections.abc import Callable

from fastapi import Depends, Header, HTTPException
from pydantic import ValidationError

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.authorization import AuthorizationDecision, AuthorizationRequest
from app.schemas.identity import EmployeeIdentity
from app.services.authorization import authorize
from app.services.identity_resolution import (
    EmployeeNotFound,
    IdentityLookupFailure,
    InvalidEmployeeId,
    InvalidEmployeeRecord,
    resolve_simulated_identity,
)


def get_current_identity(
    employee_id: str | None = Header(default=None, alias="X-Simulated-Employee-ID"),
) -> EmployeeIdentity:
    """Resolve the selected demo identity from the database on every request."""
    if employee_id is None:
        raise HTTPException(status_code=401, detail="Simulated identity selection is required")
    try:
        return resolve_simulated_identity(employee_id)
    except InvalidEmployeeId as exc:
        raise HTTPException(status_code=422, detail="Invalid simulated employee identifier") from exc
    except EmployeeNotFound as exc:
        raise HTTPException(status_code=404, detail="Simulated employee was not found") from exc
    except InvalidEmployeeRecord as exc:
        raise HTTPException(status_code=422, detail="Employee record cannot be resolved") from exc
    except IdentityLookupFailure as exc:
        raise HTTPException(status_code=503, detail="Identity lookup is unavailable") from exc


def require_authorization(
    resource: ResourceType,
    operation: Operation,
) -> Callable[..., AuthorizationDecision]:
    """Create a dependency that delegates all policy decisions to the engine."""
    def dependency(
        identity: EmployeeIdentity = Depends(get_current_identity),
        resource_id: str | None = None,
        fields: list[str] | None = None,
    ) -> AuthorizationDecision:
        try:
            request = AuthorizationRequest(
                identity=identity,
                resource=resource,
                operation=operation,
                resource_id=resource_id,
                fields=fields,
            )
        except ValidationError as exc:
            raise HTTPException(status_code=403, detail="Authorization context is invalid") from exc
        decision = authorize(request)
        if decision.allowed:
            return decision
        status_code = 503 if decision.reason_code.value == "LOOKUP_FAILURE" else 403
        raise HTTPException(status_code=status_code, detail=decision.explanation)

    dependency.__name__ = f"require_{resource.value}_{operation.value}"
    return dependency
