"""FastAPI endpoints for reviewing and deciding pending expense approvals."""

import logging

from fastapi import APIRouter, Depends, HTTPException

from app.api.dependencies import get_current_identity
from app.core.authorization_policy import Operation, ResourceType
from app.repositories.approvals import (
    get_pending_approval_expense_id,
    record_approval_authorization_denial,
)
from app.schemas.approval import (
    ApprovalDecisionInput,
    ApprovalDetail,
    ApprovalList,
    ApprovalResult,
)
from app.schemas.authorization import (
    AuthorizationReason,
    AuthorizationRequest,
)
from app.schemas.identity import EmployeeIdentity
from app.schemas.tool_response import ToolResponseStatus
from app.services.approval import (
    decide_expense_request,
    get_approval_details,
    list_pending_approval_details,
)
from app.services.authorization import authorize
from app.services.tool_authorization import ToolAuthorizationContext

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/approvals", tags=["approvals"])


def _authorize_expense(
    identity: EmployeeIdentity,
    expense_id: str,
    operation: Operation,
):
    """Evaluate approval permissions using trusted expense data and the canonical policy."""
    try:
        decision = authorize(
            AuthorizationRequest(
                identity=identity,
                resource=ResourceType.EXPENSE,
                operation=operation,
                resource_id=expense_id,
            )
        )
    except Exception as exc:
        logger.exception("Approval authorization evaluation failed")
        raise HTTPException(
            status_code=503,
            detail="Approval authorization is temporarily unavailable",
        ) from exc

    if decision.reason_code is AuthorizationReason.LOOKUP_FAILURE:
        raise HTTPException(
            status_code=503,
            detail="Approval authorization is temporarily unavailable",
        )
    return decision


def _record_denial(
    identity: EmployeeIdentity,
    approval_id: int,
    operation: Operation,
    reason_code: AuthorizationReason,
) -> None:
    """Record a denied approval access attempt without exposing internal errors."""
    try:
        record_approval_authorization_denial(
            actor_id=identity.employee_id,
            approval_id=approval_id,
            operation=operation.value,
            reason_code=reason_code.value,
        )
    except Exception:
        logger.exception("Failed to persist approval authorization denial")


@router.get(
    "",
    response_model=ApprovalList,
    summary="List pending approvals visible to the selected identity",
)
def pending_approvals(
    identity: EmployeeIdentity = Depends(get_current_identity),
) -> ApprovalList:
    try:
        pending = list_pending_approval_details()
    except Exception as exc:
        logger.exception("Pending approval listing failed")
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc

    visible: list[ApprovalDetail] = []
    for approval in pending.approvals:
        decision = _authorize_expense(
            identity,
            approval.expense_id,
            Operation.APPROVE,
        )
        if decision.allowed:
            visible.append(approval)

    return ApprovalList(approvals=visible)


@router.get(
    "/{approval_id}",
    response_model=ApprovalDetail,
    summary="Get an authorized pending approval",
)
def approval_detail(
    approval_id: int,
    identity: EmployeeIdentity = Depends(get_current_identity),
) -> ApprovalDetail:
    try:
        expense_id = get_pending_approval_expense_id(approval_id)
    except Exception as exc:
        logger.exception("Pending approval lookup failed")
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc

    # Use a uniform not-found response for missing, completed, and inaccessible records.
    if expense_id is None:
        raise HTTPException(status_code=404, detail="Approval was not found")

    decision = _authorize_expense(identity, expense_id, Operation.APPROVE)
    if not decision.allowed:
        _record_denial(
            identity,
            approval_id,
            Operation.APPROVE,
            decision.reason_code,
        )
        raise HTTPException(status_code=404, detail="Approval was not found")

    try:
        approval = get_approval_details(approval_id)
    except Exception as exc:
        logger.exception("Approval detail retrieval failed")
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc

    if (
        approval is None
        or approval.status != "Pending"
        or approval.expense_id != expense_id
    ):
        raise HTTPException(status_code=404, detail="Approval was not found")

    return approval


@router.post(
    "/decision",
    response_model=ApprovalResult,
    summary="Approve or reject a pending expense approval",
)
def decide_approval(
    request: ApprovalDecisionInput,
    identity: EmployeeIdentity = Depends(get_current_identity),
) -> ApprovalResult:
    try:
        expense_id = get_pending_approval_expense_id(request.approval_id)
    except Exception as exc:
        logger.exception("Pending approval lookup failed")
        raise HTTPException(
            status_code=503,
            detail="Approval service is temporarily unavailable",
        ) from exc

    if expense_id is None:
        raise HTTPException(status_code=404, detail="Approval was not found")

    operation = (
        Operation.APPROVE
        if request.decision == "approve"
        else Operation.REJECT
    )
    decision = _authorize_expense(identity, expense_id, operation)

    if not decision.allowed:
        _record_denial(
            identity,
            request.approval_id,
            operation,
            decision.reason_code,
        )
        raise HTTPException(status_code=404, detail="Approval was not found")

    # The identity, authorization decision, and linked expense ID all originate
    # from backend-resolved state. The request supplies only approval_id + decision.
    context = ToolAuthorizationContext(
        identity=identity.model_copy(deep=True),
        decision=decision.model_copy(deep=True),
        authorized_resource_id=expense_id,
    )
    result = decide_expense_request(
        request.approval_id,
        request.decision,
        context,
    )

    if result.status is ToolResponseStatus.SUCCESS:
        return ApprovalResult.model_validate(result.data)

    if result.status is ToolResponseStatus.VALIDATION_ERROR:
        raise HTTPException(
            status_code=409,
            detail=(result.error.message if result.error else "Approval is no longer pending"),
        )

    if result.status is ToolResponseStatus.NOT_FOUND:
        raise HTTPException(status_code=404, detail="Approval was not found")

    raise HTTPException(
        status_code=503,
        detail="Approval decision could not be completed",
    )
