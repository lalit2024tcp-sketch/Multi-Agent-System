"""Narrow employee lookup operations for identity resolution."""

from dataclasses import dataclass

from app.database.connection import database_connection
from app.core.authorization_policy import ResourceType
from app.repositories.authorization_resources import get_expense_record, get_trusted_resource


@dataclass(frozen=True)
class EmployeeIdentityRecord:
    employee_id: str
    role: str
    department: str
    manager_id: str | None
    employment_status: str


def get_employee_identity_record(employee_id: str) -> EmployeeIdentityRecord | None:
    """Retrieve only identity-relevant columns for one employee."""
    with database_connection() as connection:
        row = connection.execute(
            """SELECT employee_id, role, department, manager_id, employment_status
               FROM employees WHERE employee_id = ?""",
            (employee_id,),
        ).fetchone()
    if row is None:
        return None
    return EmployeeIdentityRecord(**dict(row))


def list_employee_identity_records() -> list[EmployeeIdentityRecord]:
    """Retrieve only identity-relevant columns for simulated identity selection."""
    with database_connection() as connection:
        rows = connection.execute(
            """SELECT employee_id, role, department, manager_id, employment_status
               FROM employees ORDER BY employee_id"""
        ).fetchall()
    return [EmployeeIdentityRecord(**dict(row)) for row in rows]


def get_employee_profile(employee_id: str) -> dict | None:
    """Return the allowlisted trusted profile columns used by authorization."""
    return get_trusted_resource(ResourceType.EMPLOYEE_PROFILE, employee_id)
