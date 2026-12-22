"""User-facing conversation transcript models."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


ConversationStatus = Literal[
    "processing", "completed", "clarification", "partial_failure", "failed", "approval_pending"
]


class ConversationTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turn_id: str
    session_id: str
    employee_id: str
    user_message: str
    assistant_message: str | None = None
    status: ConversationStatus
    task_id: str | None = None
    created_at: datetime
    updated_at: datetime


class MessageSubmission(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=4000)
    resume_task_id: str | None = Field(default=None, max_length=100)


class MessageResponse(BaseModel):
    response: str
    status: ConversationStatus
    task_id: str | None = None
    task_status: str | None = None
    approval_required: bool = False
    approval_expense_id: str | None = None


class ConversationHistory(BaseModel):
    session_id: str
    turns: list[ConversationTurn]


class TaskStepDetails(BaseModel):
    step_id: str
    description: str
    assigned_agent: str
    status: str
    output: str | None = None
    error: str | None = None
    requires_approval: bool = False
    expense_id: str | None = None


class TaskDetails(BaseModel):
    task_id: str
    session_id: str
    original_request: str | None = None
    status: str
    error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    steps: list[TaskStepDetails]
