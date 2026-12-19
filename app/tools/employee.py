"""Controlled employee lookup tool; no ADK registration in this phase."""

import re

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.employee import HR_FIELDS, MANAGER_FIELDS, employee_lookup_service
from app.services.tool_authorization import ToolAuthorizationContext, authorized_tool

_EMPLOYEE_ID = re.compile(r"EMP-\d{4}", re.ASCII)


def _authorized_fields(identity, _arguments):
    return sorted(HR_FIELDS if identity.role.name == "HR_ADMIN" else MANAGER_FIELDS)


@authorized_tool(
    ResourceType.EMPLOYEE_PROFILE,
    Operation.READ,
    resource_id_arg="target_employee_id",
    fields_arg=_authorized_fields,
)
def _guarded_employee_lookup(
    target_employee_id: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None
) -> ToolResponse:
    # The decorator injects this only after successful deterministic authorization.
    assert _tool_authorization_context is not None
    return employee_lookup_service(target_employee_id, _tool_authorization_context)


def employee_lookup(target_employee_id: str) -> ToolResponse:
    """Look up a profile; requester identity is available only through backend context."""
    if not isinstance(target_employee_id, str) or _EMPLOYEE_ID.fullmatch(target_employee_id) is None:
        return ToolResponse(
            status=ToolResponseStatus.VALIDATION_ERROR,
            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Invalid employee identifier"),
        )
    return _guarded_employee_lookup(target_employee_id)
