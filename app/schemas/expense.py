"""Typed payload for an authorized expense lookup."""

from pydantic import BaseModel, ConfigDict


class ExpenseProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expense_id: str
    employee_id: str
    employee_name: str
    department: str
    expense_date: str
    submission_date: str
    expense_category: str
    description: str
    amount: int
    currency: str
    receipt_submitted: str
    approval_status: str
    reimbursement_status: str
    reimbursement_date: str | None = None
