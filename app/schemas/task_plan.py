"""Structured task plan for Supervisor execution."""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TaskPlanStep(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    step_id: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=1000)
    assigned_agent: str = Field(min_length=1, max_length=80)
    expected_output: str = Field(min_length=1, max_length=500)
    depends_on: list[str] = Field(default_factory=list, max_length=8)
    requires_approval: bool = False
    expense_id: str | None = None

    @model_validator(mode="after")
    def validate_approval_expense(self) -> "TaskPlanStep":
        if self.requires_approval and (not self.expense_id or not self.expense_id.strip()):
            raise ValueError("Approval-dependent steps require an expense ID")
        if not self.requires_approval and self.expense_id is not None:
            raise ValueError("Expense ID is only valid for approval-dependent steps")
        return self


class TaskPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    task_id: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=1000)
    steps: list[TaskPlanStep] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_steps(self) -> "TaskPlan":
        step_ids = [step.step_id for step in self.steps]
        if len(step_ids) != len(set(step_ids)):
            raise ValueError("Task plan step IDs must be unique")
        known = set(step_ids)
        for step in self.steps:
            if step.step_id in step.depends_on:
                raise ValueError("A task step cannot depend on itself")
            if len(step.depends_on) != len(set(step.depends_on)):
                raise ValueError("Task step dependencies must be unique")
            if not set(step.depends_on).issubset(known):
                raise ValueError("Task step references an unknown dependency")

        ordered: list[str] = []
        remaining = {step.step_id: set(step.depends_on) for step in self.steps}
        while remaining:
            ready = [step_id for step_id, deps in remaining.items() if deps.issubset(ordered)]
            if not ready:
                raise ValueError("Task plan dependencies contain a cycle")
            for step_id in ready:
                ordered.append(step_id)
                del remaining[step_id]
        return self

    def execution_steps(self) -> list[TaskPlanStep]:
        """Return steps in stable prerequisite-first order."""
        ordered: list[TaskPlanStep] = []
        completed: set[str] = set()
        pending = list(self.steps)
        while pending:
            ready = next((step for step in pending if set(step.depends_on).issubset(completed)), None)
            if ready is None:
                raise ValueError("Task plan dependencies contain a cycle")
            ordered.append(ready)
            completed.add(ready.step_id)
            pending.remove(ready)
        return ordered
