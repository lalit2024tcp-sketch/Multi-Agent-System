"""Business logic for authorized employee profile lookup."""

from app.repositories.employees import get_employee_profile
from app.schemas.employee import EmployeeProfile
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.tool_authorization import ToolAuthorizationContext

HR_FIELDS = frozenset({
    "employee_id", "first_name", "last_name", "full_name", "email", "department",
    "job_title", "manager_id", "employment_status", "role", "location", "joining_date",
})
MANAGER_FIELDS = frozenset({
    "employee_id", "full_name", "department", "job_title", "manager_id", "employment_status",
})


def employee_lookup_service(
    employee_id: str, context: ToolAuthorizationContext
) -> ToolResponse:
    """Fetch and filter a profile after the guard has authorized its fields."""
    try:
        record = get_employee_profile(employee_id)
    except Exception:
        return ToolResponse(
            status=ToolResponseStatus.ERROR,
            error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message="Employee lookup could not be completed"),
        )
    if record is None:
        return ToolResponse(
            status=ToolResponseStatus.NOT_FOUND,
            error=ToolError(code=ToolErrorCode.NOT_FOUND, message="Employee was not found"),
        )
    role_name = context.identity.role.name
    fields = HR_FIELDS if role_name == "HR_ADMIN" else MANAGER_FIELDS
    permitted = {name: value for name, value in record.items() if name in fields}
    try:
        payload = EmployeeProfile.model_validate(permitted)
    except Exception:
        return ToolResponse(
            status=ToolResponseStatus.ERROR,
            error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message="Employee profile could not be returned"),
        )
    return ToolResponse(status=ToolResponseStatus.SUCCESS, data=payload.model_dump(exclude_none=True))
