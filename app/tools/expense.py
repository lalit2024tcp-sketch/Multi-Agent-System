"""Controlled expense lookup tool; no ADK registration in this phase."""

import re

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.expense import expense_lookup_service
from app.services.tool_authorization import ToolAuthorizationContext, authorized_tool

_EXPENSE_ID = re.compile(r"EXP-\d{4}-\d{4}", re.ASCII)


@authorized_tool(
    ResourceType.EXPENSE,
    Operation.READ,
    resource_id_arg="expense_id",
    fields_arg=None,
)
def _guarded_expense_lookup(
    expense_id: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None
) -> ToolResponse:
    assert _tool_authorization_context is not None
    return expense_lookup_service(expense_id, _tool_authorization_context)


def expense_lookup(expense_id: str) -> ToolResponse:
    """Look up one expense using the trusted requester identity context."""
    if not isinstance(expense_id, str) or _EXPENSE_ID.fullmatch(expense_id) is None:
        return ToolResponse(
            status=ToolResponseStatus.VALIDATION_ERROR,
            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Invalid expense identifier"),
        )
    return _guarded_expense_lookup(expense_id)
