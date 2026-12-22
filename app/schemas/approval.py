"""Approval request and persisted decision contracts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.expense import ExpenseProfile


class ApprovalRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    expense_id: str = Field(pattern=r"^EXP-\d{4}-\d{4}$")


class ApprovalDecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    approval_id: int = Field(gt=0)
    decision: Literal["approve", "reject"]


class ApprovalResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approval_id: int
    expense_id: str
    status: Literal["Pending", "Approved", "Rejected"]


class ApprovalDetail(ApprovalResult):
    expense: ExpenseProfile | None = None
    requester_id: str | None = None
    requester_name: str | None = None
    session_id: str | None = None
    task_id: str | None = None
    step_id: str | None = None


class ApprovalList(BaseModel):
    approvals: list[ApprovalDetail]
