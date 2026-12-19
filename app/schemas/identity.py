"""Identity representation for future backend-resolved trusted context."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.core.roles import ApplicationRole


class EmployeeIdentity(BaseModel):
    """Validated identity data; constructing this model does not authenticate."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    employee_id: str = Field(pattern=r"^EMP-\d{4}$")
    role: ApplicationRole
    department: str | None = Field(default=None, min_length=1)
    manager_id: str | None = Field(default=None, min_length=1)
    employment_status: Literal["Active", "Inactive", "On Leave"]
