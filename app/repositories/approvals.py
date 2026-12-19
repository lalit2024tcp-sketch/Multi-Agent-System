"""Narrow parameterized persistence operations for expense approvals."""

from app.database.connection import database_connection


class DuplicatePendingApproval(Exception):
    """A pending approval request already exists for this expense."""


class ApprovalStateConflict(Exception):
    """An approval or its linked expense is no longer pending."""


def get_pending_approval_expense_id(approval_id: int) -> str | None:
    with database_connection() as connection:
        row = connection.execute(
            "SELECT entity_id FROM approval_records WHERE approval_id = ? AND entity_type = 'expense' AND approval_status = 'Pending'",
            (approval_id,),
        ).fetchone()
    return row["entity_id"] if row else None


def create_expense_approval_request(expense_id: str, requester_id: str) -> int:
    with database_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        expense = connection.execute(
            "SELECT expense_id, employee_id, approval_status FROM expenses WHERE expense_id = ?", (expense_id,)
        ).fetchone()
        if (expense is None or expense["approval_status"] != "Pending"
                or expense["employee_id"] != requester_id):
            raise ApprovalStateConflict
        duplicate = connection.execute(
            "SELECT 1 FROM approval_records WHERE entity_type = 'expense' AND entity_id = ? AND approval_status = 'Pending' LIMIT 1",
            (expense_id,),
        ).fetchone()
        if duplicate:
            raise DuplicatePendingApproval
        cursor = connection.execute(
            "INSERT INTO approval_records (entity_type, entity_id, approval_status) VALUES ('expense', ?, 'Pending')",
            (expense_id,),
        )
        return int(cursor.lastrowid)


def decide_expense_approval(*, approval_id: int, expense_id: str, approver_id: str,
                            decision: str) -> None:
    status = "Approved" if decision == "approve" else "Rejected"
    with database_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        approval = connection.execute(
            "SELECT 1 FROM approval_records WHERE approval_id = ? AND entity_type = 'expense' AND entity_id = ? AND approval_status = 'Pending'",
            (approval_id, expense_id),
        ).fetchone()
        expense = connection.execute(
            "SELECT 1 FROM expenses WHERE expense_id = ? AND approval_status = 'Pending'", (expense_id,)
        ).fetchone()
        if approval is None or expense is None:
            raise ApprovalStateConflict
        updated = connection.execute(
            "UPDATE approval_records SET approval_status = ?, approver_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE approval_id = ? AND approval_status = 'Pending'",
            (status, approver_id, approval_id),
        ).rowcount
        expense_updated = connection.execute(
            "UPDATE expenses SET approval_status = ? WHERE expense_id = ? AND approval_status = 'Pending'",
            (status, expense_id),
        ).rowcount
        if updated != 1 or expense_updated != 1:
            raise ApprovalStateConflict
        connection.execute(
            "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, ?, 'approval', ?, ?)",
            (approver_id, f"expense_{decision}", str(approval_id), f"Expense decision recorded: {status}"),
        )
