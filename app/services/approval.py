"""Business logic for expense approval requests and decisions."""

from app.core.roles import ApplicationRole
from app.repositories.approvals import (
    ApprovalStateConflict, DuplicatePendingApproval,
    create_expense_approval_request, decide_expense_approval, get_workflow_approval,
    get_approval_detail, list_pending_approvals,
)
from app.schemas.approval import ApprovalDetail, ApprovalList, ApprovalResult
from app.schemas.expense import ExpenseProfile
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.tool_authorization import ToolAuthorizationContext


def _approval_detail(row: dict) -> ApprovalDetail:
    expense = None
    if row["requester_id"] is not None:
        expense = ExpenseProfile(
            expense_id=row["expense_id"], employee_id=row["requester_id"],
            employee_name=row["requester_name"] or "", department=row["department"],
            expense_date=row["expense_date"], submission_date=row["submission_date"],
            expense_category=row["expense_category"], description=row["description"],
            amount=row["amount"], currency=row["currency"], receipt_submitted=row["receipt_submitted"],
            approval_status=row["approval_status"], reimbursement_status=row["reimbursement_status"],
            reimbursement_date=row["reimbursement_date"],
        )
    return ApprovalDetail(**{key: row[key] for key in (
        "approval_id", "expense_id", "status", "requester_id", "requester_name",
        "session_id", "task_id", "step_id"
    )}, expense=expense)


def list_pending_approval_details() -> ApprovalList:
    return ApprovalList(approvals=[_approval_detail(row) for row in list_pending_approvals()])


def get_approval_details(approval_id: int) -> ApprovalDetail | None:
    if approval_id <= 0:
        return None
    row = get_approval_detail(approval_id)
    return _approval_detail(row) if row else None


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
