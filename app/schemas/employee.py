"""Typed employee profile payloads for authorized lookup results."""

from pydantic import BaseModel, ConfigDict


class EmployeeProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    employee_id: str
    first_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    email: str | None = None
    department: str | None = None
    job_title: str | None = None
    manager_id: str | None = None
    employment_status: str | None = None
    role: str | None = None
    location: str | None = None
    joining_date: str | None = None
