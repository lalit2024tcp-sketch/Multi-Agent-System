"""Narrow, parameterized lookups of trusted authorization resource attributes."""

from app.core.authorization_policy import ResourceType
from app.database.connection import database_connection

_LOOKUPS = {
    ResourceType.EMPLOYEE_PROFILE: ("employees", "employee_id", "employee_id, first_name, last_name, full_name, department, job_title, manager_id, employment_status, email, location, joining_date, role"),
    ResourceType.EXPENSE: ("expenses", "expense_id", "expense_id, employee_id, approval_status, approver_id"),
    ResourceType.TICKET: ("tickets", "ticket_id", "ticket_id, employee_id"),
    ResourceType.APPROVAL: ("approval_records", "approval_id", "approval_id, entity_type, entity_id, approver_id, approval_status"),
}


def get_trusted_resource(resource: ResourceType, resource_id: str) -> dict | None:
    """Return one resource context; table/column names are internal allowlisted constants."""
    lookup = _LOOKUPS.get(resource)
    if lookup is None:
        return None
    table, key, columns = lookup
    with database_connection() as connection:
        row = connection.execute(
            f"SELECT {columns} FROM {table} WHERE {key} = ?", (resource_id,)
        ).fetchone()
    return dict(row) if row is not None else None


def get_employee_manager_id(employee_id: str) -> str | None:
    """Read the authoritative manager relationship for one employee."""
    with database_connection() as connection:
        row = connection.execute(
            "SELECT manager_id FROM employees WHERE employee_id = ?", (employee_id,)
        ).fetchone()
    return row["manager_id"] if row is not None else None


def get_expense_record(expense_id: str) -> dict | None:
    """Retrieve business expense fields after the authorization guard has allowed access."""
    with database_connection() as connection:
        row = connection.execute(
            """SELECT expense_id, employee_id, employee_name, department, expense_date,
                      submission_date, expense_category, description, amount, currency,
                      receipt_submitted, approval_status, reimbursement_status, reimbursement_date
               FROM expenses WHERE expense_id = ?""",
            (expense_id,),
        ).fetchone()
    return dict(row) if row is not None else None
