"""Business logic for authorized expense lookup."""

from app.repositories.authorization_resources import get_expense_record
from app.schemas.expense import ExpenseProfile
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.tool_authorization import ToolAuthorizationContext


def expense_lookup_service(expense_id: str, context: ToolAuthorizationContext) -> ToolResponse:
    """Retrieve an expense after authorization has succeeded."""
    try:
        record = get_expense_record(expense_id)
    except Exception:
        return ToolResponse(
            status=ToolResponseStatus.ERROR,
            error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message="Expense lookup could not be completed"),
        )
    if record is None:
        return ToolResponse(
            status=ToolResponseStatus.NOT_FOUND,
            error=ToolError(code=ToolErrorCode.NOT_FOUND, message="Expense was not found"),
        )
    try:
        payload = ExpenseProfile.model_validate(record)
    except Exception:
        return ToolResponse(
            status=ToolResponseStatus.ERROR,
            error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message="Expense record could not be returned"),
        )
    return ToolResponse(status=ToolResponseStatus.SUCCESS, data=payload.model_dump(exclude_none=True))
