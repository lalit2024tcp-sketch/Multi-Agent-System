"""Controlled expense approval request and decision tools."""

from pydantic import ValidationError

from app.core.authorization_policy import Operation, ResourceType
from app.repositories.approvals import get_pending_approval_expense_id
from app.schemas.approval import ApprovalDecisionInput, ApprovalRequestInput
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.approval import decide_expense_request, request_expense_approval
from app.services.tool_authorization import ToolAuthorizationContext, authorized_tool


def _linked_pending_expense(_identity, arguments):
    return get_pending_approval_expense_id(arguments["approval_id"])


@authorized_tool(ResourceType.EXPENSE, Operation.READ, resource_id_arg="expense_id", fields_arg=None)
def _guarded_request(expense_id: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    return request_expense_approval(expense_id, _tool_authorization_context)


@authorized_tool(ResourceType.EXPENSE, Operation.APPROVE, resource_id_arg=_linked_pending_expense, fields_arg=None)
def _guarded_approve(approval_id: int, decision: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    try:
        expense_id = _linked_pending_expense(_tool_authorization_context.identity, {"approval_id": approval_id})
    except Exception:
        return _execution_error("Approval decision could not be completed")
    if expense_id is None:
        return _validation_error("Approval is not pending")
    return decide_expense_request(approval_id, expense_id, decision, _tool_authorization_context)


@authorized_tool(ResourceType.EXPENSE, Operation.REJECT, resource_id_arg=_linked_pending_expense, fields_arg=None)
def _guarded_reject(approval_id: int, decision: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    try:
        expense_id = _linked_pending_expense(_tool_authorization_context.identity, {"approval_id": approval_id})
    except Exception:
        return _execution_error("Approval decision could not be completed")
    if expense_id is None:
        return _validation_error("Approval is not pending")
    return decide_expense_request(approval_id, expense_id, decision, _tool_authorization_context)


def approval_request(expense_id: str) -> ToolResponse:
    try:
        request = ApprovalRequestInput.model_validate({"expense_id": expense_id})
    except (ValidationError, TypeError):
        return _validation_error("Invalid approval request")
    return _guarded_request(request.expense_id)


def approval_decision(approval_id: int, decision: str) -> ToolResponse:
    try:
        request = ApprovalDecisionInput.model_validate({"approval_id": approval_id, "decision": decision})
    except (ValidationError, TypeError):
        return _validation_error("Invalid approval decision")
    if request.decision == "approve":
        return _guarded_approve(request.approval_id, request.decision)
    return _guarded_reject(request.approval_id, request.decision)


def _validation_error(message: str) -> ToolResponse:
    return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                        error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message=message))


def _execution_error(message: str) -> ToolResponse:
    return ToolResponse(status=ToolResponseStatus.ERROR,
                        error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message=message))
