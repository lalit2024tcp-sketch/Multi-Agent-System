"""Approval request and persisted decision contracts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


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
