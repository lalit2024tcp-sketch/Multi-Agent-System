"""Narrow parameterized persistence operations for expense approvals."""

from app.database.connection import database_connection


def ensure_workflow_columns(connection) -> None:
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(approval_records)")}
    for name in ("employee_id", "session_id", "task_id", "step_id"):
        if name not in columns:
            connection.execute(f"ALTER TABLE approval_records ADD COLUMN {name} TEXT")
    partial_ids = [row[0] for row in connection.execute(
        """SELECT approval_id FROM approval_records
           WHERE NOT ((employee_id IS NULL AND session_id IS NULL AND task_id IS NULL AND step_id IS NULL)
             OR (employee_id IS NOT NULL AND session_id IS NOT NULL AND task_id IS NOT NULL AND step_id IS NOT NULL))
           ORDER BY approval_id"""
    )]
    if partial_ids:
        raise ValueError(
            "Approval records have partially populated workflow identities; "
            f"manual review required for approval IDs: {partial_ids}"
        )
    connection.execute("""CREATE TRIGGER IF NOT EXISTS approval_workflow_identity_insert
        BEFORE INSERT ON approval_records
        WHEN ((NEW.employee_id IS NULL OR NEW.session_id IS NULL OR NEW.task_id IS NULL OR NEW.step_id IS NULL)
          AND NOT (NEW.employee_id IS NULL AND NEW.session_id IS NULL AND NEW.task_id IS NULL AND NEW.step_id IS NULL))
        BEGIN SELECT RAISE(ABORT, 'approval workflow identity must be all null or all populated'); END""")
    connection.execute("""CREATE TRIGGER IF NOT EXISTS approval_workflow_identity_update
        BEFORE UPDATE OF employee_id, session_id, task_id, step_id ON approval_records
        WHEN ((NEW.employee_id IS NULL OR NEW.session_id IS NULL OR NEW.task_id IS NULL OR NEW.step_id IS NULL)
          AND NOT (NEW.employee_id IS NULL AND NEW.session_id IS NULL AND NEW.task_id IS NULL AND NEW.step_id IS NULL))
        BEGIN SELECT RAISE(ABORT, 'approval workflow identity must be all null or all populated'); END""")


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


def get_workflow_approval(identity: tuple[str, str, str, str], expense_id: str):
    with database_connection() as connection:
        ensure_workflow_columns(connection)
        approval = connection.execute(
            "SELECT approval_id, approval_status FROM approval_records WHERE employee_id=? AND session_id=? AND task_id=? AND step_id=? AND entity_type='expense' AND entity_id=? ORDER BY approval_id DESC LIMIT 1",
            (*identity, expense_id),
        ).fetchone()
        if approval is None:
            return None
        expense = connection.execute(
            "SELECT approval_status FROM expenses WHERE expense_id=?", (expense_id,)
        ).fetchone()
        return {"approval_id": approval["approval_id"], "status": approval["approval_status"],
                "expense_status": expense["approval_status"] if expense else None}


def create_expense_approval_request(expense_id: str, requester_id: str, *, workflow_identity: tuple[str, str, str, str] | None = None) -> int:
    with database_connection() as connection:
        ensure_workflow_columns(connection)
        connection.execute("BEGIN IMMEDIATE")
        expense = connection.execute(
            "SELECT expense_id, employee_id, approval_status FROM expenses WHERE expense_id = ?", (expense_id,)
        ).fetchone()
        if (expense is None or expense["approval_status"] != "Pending"
                or expense["employee_id"] != requester_id):
            raise ApprovalStateConflict
        identity = workflow_identity or (None, None, None, None)
        if workflow_identity:
            employee_id, session_id, task_id, step_id = workflow_identity
            valid_step = connection.execute(
                """SELECT 1 FROM task_runs r JOIN task_steps s
                   ON (s.employee_id, s.session_id, s.task_id) = (r.employee_id, r.session_id, r.task_id)
                   WHERE r.employee_id = ? AND r.session_id = ? AND r.task_id = ? AND s.step_id = ?
                     AND s.requires_approval = 1 AND s.expense_id = ?""",
                (*workflow_identity, expense_id),
            ).fetchone()
            if not valid_step or employee_id != requester_id:
                raise ApprovalStateConflict
            existing = connection.execute(
                "SELECT approval_id FROM approval_records WHERE employee_id=? AND session_id=? AND task_id=? AND step_id=? AND entity_type='expense' AND entity_id=? AND approval_status='Pending'",
                (*workflow_identity, expense_id),
            ).fetchone()
            if existing:
                return int(existing["approval_id"])
        duplicate = connection.execute(
            "SELECT 1 FROM approval_records WHERE entity_type = 'expense' AND entity_id = ? AND approval_status = 'Pending' LIMIT 1",
            (expense_id,),
        ).fetchone()
        if duplicate:
            raise DuplicatePendingApproval
        cursor = connection.execute(
            "INSERT INTO approval_records (entity_type, entity_id, approval_status, employee_id, session_id, task_id, step_id) VALUES ('expense', ?, 'Pending', ?, ?, ?, ?)",
            (expense_id, *identity),
        )
        connection.execute(
            "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, 'expense_approval_requested', 'approval', ?, ?)",
            (requester_id, str(cursor.lastrowid), f"expense_id={expense_id}; workflow_identity={identity}"),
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
