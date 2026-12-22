"""Persistence for Supervisor task and step execution state."""

from app.database.connection import database_connection
from app.schemas.task_plan import TaskPlan


def save_task_plan(employee_id: str, session_id: str, plan: TaskPlan, original_request: str,
                   connection=None) -> None:
    if connection is None:
        with database_connection() as owned:
            _save_task_plan(owned, employee_id, session_id, plan, original_request)
    else:
        _save_task_plan(connection, employee_id, session_id, plan, original_request)


def _save_task_plan(connection, employee_id: str, session_id: str, plan: TaskPlan,
                    original_request: str) -> None:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS task_runs (
                employee_id TEXT NOT NULL, session_id TEXT NOT NULL, task_id TEXT NOT NULL,
                description TEXT NOT NULL, plan_json TEXT NOT NULL, original_request TEXT,
                status TEXT NOT NULL,
                error TEXT, PRIMARY KEY (employee_id, session_id, task_id)
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS task_steps (
                employee_id TEXT NOT NULL, session_id TEXT NOT NULL, task_id TEXT NOT NULL,
                step_id TEXT NOT NULL, description TEXT NOT NULL, assigned_agent TEXT NOT NULL,
                expected_output TEXT NOT NULL, status TEXT NOT NULL, output TEXT, error TEXT,
                requires_approval INTEGER NOT NULL DEFAULT 0, expense_id TEXT,
                retry_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (employee_id, session_id, task_id, step_id),
                FOREIGN KEY (employee_id, session_id, task_id)
                    REFERENCES task_runs (employee_id, session_id, task_id)
            )"""
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(task_runs)")}
        if "original_request" not in columns:
            connection.execute("ALTER TABLE task_runs ADD COLUMN original_request TEXT")
        step_columns = {row["name"] for row in connection.execute("PRAGMA table_info(task_steps)")}
        if "requires_approval" not in step_columns:
            connection.execute("ALTER TABLE task_steps ADD COLUMN requires_approval INTEGER NOT NULL DEFAULT 0")
        if "expense_id" not in step_columns:
            connection.execute("ALTER TABLE task_steps ADD COLUMN expense_id TEXT")
        if "retry_count" not in step_columns:
            connection.execute("ALTER TABLE task_steps ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
        connection.execute(
            """INSERT INTO task_runs
               (employee_id, session_id, task_id, description, plan_json, original_request, status, error)
               VALUES (?, ?, ?, ?, ?, ?, 'pending', NULL)""",
            (employee_id, session_id, plan.task_id, plan.description, plan.model_dump_json(), original_request),
        )
        connection.executemany(
            "INSERT INTO task_steps (employee_id, session_id, task_id, step_id, description, assigned_agent, expected_output, status, output, error, requires_approval, expense_id) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, ?, ?)",
            [
                (employee_id, session_id, plan.task_id, step.step_id, step.description,
                 step.assigned_agent, step.expected_output, int(step.requires_approval), step.expense_id)
                for step in plan.steps
            ],
        )


def get_task_state(employee_id: str, session_id: str, task_id: str) -> dict | None:
    with database_connection() as connection:
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'task_runs'"
        ).fetchone()
        if exists is None:
            return None
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(task_runs)")}
        if "original_request" not in columns:
            connection.execute("ALTER TABLE task_runs ADD COLUMN original_request TEXT")
        task = connection.execute(
            "SELECT plan_json, original_request, status, error FROM task_runs WHERE employee_id = ? AND session_id = ? AND task_id = ?",
            (employee_id, session_id, task_id),
        ).fetchone()
        if task is None:
            return None
        step_columns = {row["name"] for row in connection.execute("PRAGMA table_info(task_steps)")}
        if "requires_approval" not in step_columns:
            connection.execute("ALTER TABLE task_steps ADD COLUMN requires_approval INTEGER NOT NULL DEFAULT 0")
        if "expense_id" not in step_columns:
            connection.execute("ALTER TABLE task_steps ADD COLUMN expense_id TEXT")
        if "retry_count" not in step_columns:
            connection.execute("ALTER TABLE task_steps ADD COLUMN retry_count INTEGER NOT NULL DEFAULT 0")
        steps = connection.execute(
            "SELECT step_id, status, output, error, requires_approval, expense_id, retry_count FROM task_steps WHERE employee_id = ? AND session_id = ? AND task_id = ?",
            (employee_id, session_id, task_id),
        ).fetchall()
    return {
        "plan": TaskPlan.model_validate_json(task["plan_json"]),
        "original_request": task["original_request"],
        "status": task["status"],
        "error": task["error"],
        "steps": _validated_step_state(task["plan_json"], steps),
    }


def _validated_step_state(plan_json: str, rows) -> dict:
    plan = TaskPlan.model_validate_json(plan_json)
    persisted = {row["step_id"]: dict(row) for row in rows}
    planned = {step.step_id: step for step in plan.steps}
    if set(persisted) != set(planned):
        raise ValueError("Persisted task steps do not match the canonical task plan")
    for step_id, step in planned.items():
        row = persisted[step_id]
        if bool(row["requires_approval"]) != step.requires_approval or row["expense_id"] != step.expense_id:
            raise ValueError(f"Approval metadata for task step {step_id} does not match plan_json")
        row["requires_approval"] = bool(row["requires_approval"])
    return persisted


def update_task_status(employee_id: str, session_id: str, task_id: str, status: str, error: str | None = None) -> None:
    with database_connection() as connection:
        connection.execute(
            "UPDATE task_runs SET status = ?, error = ? WHERE employee_id = ? AND session_id = ? AND task_id = ?",
            (status, error, employee_id, session_id, task_id),
        )


def update_step_status(
    employee_id: str, session_id: str, task_id: str, step_id: str,
    status: str, output: str | None = None, error: str | None = None,
) -> None:
    with database_connection() as connection:
        connection.execute(
            """UPDATE task_steps SET status = ?, output = ?, error = ?
               WHERE employee_id = ? AND session_id = ? AND task_id = ? AND step_id = ?""",
            (status, output, error, employee_id, session_id, task_id, step_id),
        )


def increment_step_retry(employee_id: str, session_id: str, task_id: str, step_id: str) -> int:
    with database_connection() as connection:
        connection.execute(
            "UPDATE task_steps SET retry_count = retry_count + 1 WHERE employee_id=? AND session_id=? AND task_id=? AND step_id=?",
            (employee_id, session_id, task_id, step_id),
        )
        row = connection.execute(
            "SELECT retry_count FROM task_steps WHERE employee_id=? AND session_id=? AND task_id=? AND step_id=?",
            (employee_id, session_id, task_id, step_id),
        ).fetchone()
        connection.execute(
            "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, 'workflow_step_retry', 'task_step', ?, ?)",
            (employee_id, step_id, f"session_id={session_id}; task_id={task_id}; retry_count={row['retry_count'] if row else 0}"),
        )
    return int(row["retry_count"]) if row else 0


def audit_workflow_event(employee_id: str, session_id: str, task_id: str, step_id: str | None,
                         action: str, details: str) -> None:
    with database_connection() as connection:
        connection.execute(
            "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, ?, ?, ?, ?)",
            (employee_id, action, "task_step" if step_id else "task", step_id or task_id,
             f"session_id={session_id}; task_id={task_id}; step_id={step_id or ''}; {details}"),
        )


def update_workflow_status(employee_id: str, session_id: str, task_id: str, step_id: str | None,
                           task_status: str, step_status: str | None, error: str,
                           action: str, audit_event: bool = True) -> None:
    with database_connection() as connection:
        if step_id is not None and step_status is not None:
            connection.execute(
                "UPDATE task_steps SET status=?, error=? WHERE employee_id=? AND session_id=? AND task_id=? AND step_id=?",
                (step_status, error, employee_id, session_id, task_id, step_id),
            )
        connection.execute(
            "UPDATE task_runs SET status=?, error=? WHERE employee_id=? AND session_id=? AND task_id=?",
            (task_status, error, employee_id, session_id, task_id),
        )
        if audit_event:
            connection.execute(
                "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, ?, ?, ?, ?)",
                (employee_id, action, "task_step" if step_id else "task", step_id or task_id,
                 f"session_id={session_id}; task_id={task_id}; step_id={step_id or ''}; {error}"),
            )
