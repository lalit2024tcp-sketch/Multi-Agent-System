"""Controlled expense approval request and decision tools."""

from pydantic import ValidationError

from app.core.authorization_policy import Operation, ResourceType
from app.repositories.approvals import get_pending_approval_expense_id
from app.schemas.approval import ApprovalDecisionInput, ApprovalRequestInput
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.approval import decide_expense_request, request_expense_approval, request_workflow_expense_approval
from app.services.tool_authorization import (
    ToolAuthorizationContext, ToolAuthorizationFailure, authorized_tool,
)


def _linked_pending_expense(_identity, arguments):
    return get_pending_approval_expense_id(arguments["approval_id"])


@authorized_tool(ResourceType.EXPENSE, Operation.READ, resource_id_arg="expense_id", fields_arg=None)
def _guarded_request(expense_id: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    return request_expense_approval(expense_id, _tool_authorization_context)


@authorized_tool(ResourceType.EXPENSE, Operation.READ, resource_id_arg="expense_id", fields_arg=None)
def _guarded_workflow_request(expense_id: str, workflow_session_id: str, task_id: str, step_id: str,
                              *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    identity = _tool_authorization_context.identity
    return request_workflow_expense_approval(
        expense_id, (identity.employee_id, workflow_session_id, task_id, step_id), _tool_authorization_context
    )


def workflow_approval_request(expense_id: str, session_id: str, task_id: str, step_id: str) -> ToolResponse:
    try:
        request = ApprovalRequestInput.model_validate({"expense_id": expense_id})
        if not all(isinstance(value, str) and value.strip() for value in (session_id, task_id, step_id)):
            raise ValueError
    except (ValidationError, TypeError, ValueError):
        return _validation_error("Invalid workflow approval request")
    return _guarded_workflow_request(request.expense_id, session_id, task_id, step_id)


@authorized_tool(ResourceType.EXPENSE, Operation.APPROVE, resource_id_arg=_linked_pending_expense, fields_arg=None)
def _guarded_approve(approval_id: int, decision: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    if not _tool_authorization_context.authorized_resource_id:
        return _validation_error("Approval is not pending")
    return decide_expense_request(approval_id, decision, _tool_authorization_context)


@authorized_tool(ResourceType.EXPENSE, Operation.REJECT, resource_id_arg=_linked_pending_expense, fields_arg=None)
def _guarded_reject(approval_id: int, decision: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    if not _tool_authorization_context.authorized_resource_id:
        return _validation_error("Approval is not pending")
    return decide_expense_request(approval_id, decision, _tool_authorization_context)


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
    try:
        if request.decision == "approve":
            return _guarded_approve(request.approval_id, request.decision)
        return _guarded_reject(request.approval_id, request.decision)
    except ToolAuthorizationFailure:
        return _execution_error("Approval decision could not be completed")


def _validation_error(message: str) -> ToolResponse:
    return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                        error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message=message))


def _execution_error(message: str) -> ToolResponse:
    return ToolResponse(status=ToolResponseStatus.ERROR,
                        error=ToolError(code=ToolErrorCode.EXECUTION_ERROR, message=message))
