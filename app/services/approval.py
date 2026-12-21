"""Business logic for expense approval requests and decisions."""

from app.core.roles import ApplicationRole
from app.repositories.approvals import (
    ApprovalStateConflict, DuplicatePendingApproval,
    create_expense_approval_request, decide_expense_approval, get_workflow_approval,
)
from app.schemas.approval import ApprovalResult
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.tool_authorization import ToolAuthorizationContext


def request_expense_approval(expense_id: str, context: ToolAuthorizationContext, workflow_identity=None) -> ToolResponse:
    identity = context.identity
    if identity.employment_status != "Active" or identity.role not in {
        ApplicationRole.EMPLOYEE, ApplicationRole.MANAGER, ApplicationRole.FINANCE_ADMIN
    }:
        return _failure(ToolResponseStatus.VALIDATION_ERROR, ToolErrorCode.VALIDATION_ERROR, "Approval request is not permitted")
    if context.decision.allowed is not True:
        return _failure(ToolResponseStatus.ERROR, ToolErrorCode.EXECUTION_ERROR, "Approval request could not be completed")
    try:
        approval_id = create_expense_approval_request(expense_id, identity.employee_id, workflow_identity=workflow_identity)
    except DuplicatePendingApproval:
        return _failure(ToolResponseStatus.VALIDATION_ERROR, ToolErrorCode.VALIDATION_ERROR, "A pending request already exists")
    except ApprovalStateConflict:
        return _failure(ToolResponseStatus.VALIDATION_ERROR, ToolErrorCode.VALIDATION_ERROR, "Expense is not eligible for a pending request")
    except Exception:
        return _failure(ToolResponseStatus.ERROR, ToolErrorCode.EXECUTION_ERROR, "Approval request could not be completed")
    return ToolResponse(status=ToolResponseStatus.SUCCESS,
                        data=ApprovalResult(approval_id=approval_id, expense_id=expense_id, status="Pending").model_dump())


def request_workflow_expense_approval(expense_id: str, workflow_identity, context: ToolAuthorizationContext) -> ToolResponse:
    existing = get_workflow_approval(workflow_identity, expense_id)
    if existing:
        return ToolResponse(status=ToolResponseStatus.SUCCESS,
                            data={"approval_id": existing["approval_id"], "expense_id": expense_id,
                                  "status": existing["status"], "expense_status": existing["expense_status"]})
    return request_expense_approval(expense_id, context, workflow_identity)


def decide_expense_request(approval_id: int, decision: str,
                           context: ToolAuthorizationContext) -> ToolResponse:
    if context.decision.allowed is not True:
        return _failure(ToolResponseStatus.ERROR, ToolErrorCode.EXECUTION_ERROR, "Approval decision could not be completed")
    expense_id = context.authorized_resource_id
    if not expense_id:
        return _failure(ToolResponseStatus.ERROR, ToolErrorCode.EXECUTION_ERROR, "Approval decision could not be completed")
    try:
        decide_expense_approval(
            approval_id=approval_id, expense_id=expense_id,
            approver_id=context.identity.employee_id, decision=decision,
        )
    except ApprovalStateConflict:
        return _failure(ToolResponseStatus.VALIDATION_ERROR, ToolErrorCode.VALIDATION_ERROR, "Approval is no longer pending")
    except Exception:
        return _failure(ToolResponseStatus.ERROR, ToolErrorCode.EXECUTION_ERROR, "Approval decision could not be completed")
    status = "Approved" if decision == "approve" else "Rejected"
    return ToolResponse(status=ToolResponseStatus.SUCCESS,
                        data=ApprovalResult(approval_id=approval_id, expense_id=expense_id, status=status).model_dump())


def _failure(status, code, message) -> ToolResponse:
    return ToolResponse(status=status, error=ToolError(code=code, message=message))
