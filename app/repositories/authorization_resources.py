"""Narrow, parameterized lookups of trusted authorization resource attributes."""

from app.core.authorization_policy import ResourceType
from app.database.connection import database_connection
from uuid import uuid4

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


def get_ticket_requester_fields(employee_id: str) -> dict | None:
    """Return only trusted requester fields needed for ticket creation."""
    with database_connection() as connection:
        row = connection.execute(
            "SELECT employee_id, full_name, department FROM employees WHERE employee_id = ?",
            (employee_id,),
        ).fetchone()
    return dict(row) if row is not None else None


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


def get_ticket_record(ticket_id: str) -> dict | None:
    """Retrieve business-facing ticket fields using a fixed parameterized query."""
    with database_connection() as connection:
        row = connection.execute(
            """SELECT ticket_id, employee_id, employee_name, department, created_at, updated_at,
                      category, subcategory, priority, subject, description, status
               FROM tickets WHERE ticket_id = ?""", (ticket_id,)
        ).fetchone()
    return dict(row) if row is not None else None


def create_ticket_record(*, employee_id: str, employee_name: str, department: str,
                         category: str, subcategory: str, priority: str,
                         subject: str, description: str) -> dict:
    """Insert one new ticket and its required audit event atomically."""
    from datetime import datetime, timezone

    ticket_id = f"TKT-{uuid4().hex[:12].upper()}"
    created_at = datetime.now(timezone.utc).isoformat()
    with database_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """INSERT INTO tickets (ticket_id, employee_id, employee_name, department,
               created_at, updated_at, category, subcategory, priority, subject, description, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open')""",
            (ticket_id, employee_id, employee_name, department, created_at, created_at,
             category, subcategory, priority, subject, description),
        )
        connection.execute(
            "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, ?, ?, ?, ?)",
            (employee_id, "ticket_created", "ticket", ticket_id, "Ticket created"),
        )
        row = connection.execute(
            """SELECT ticket_id, employee_id, employee_name, department, created_at, updated_at,
                      category, subcategory, priority, subject, description, status
               FROM tickets WHERE ticket_id = ?""", (ticket_id,)
        ).fetchone()
    return dict(row)
