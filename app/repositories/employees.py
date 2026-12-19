"""Narrow employee lookup operations for identity resolution."""

from dataclasses import dataclass

from app.database.connection import database_connection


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
