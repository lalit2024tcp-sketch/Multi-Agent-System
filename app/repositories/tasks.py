"""Persistence for Supervisor task and step execution state."""

from app.database.connection import database_connection
from app.schemas.task_plan import TaskPlan


def save_task_plan(employee_id: str, session_id: str, plan: TaskPlan, original_request: str) -> None:
    with database_connection() as connection:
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
                PRIMARY KEY (employee_id, session_id, task_id, step_id),
                FOREIGN KEY (employee_id, session_id, task_id)
                    REFERENCES task_runs (employee_id, session_id, task_id)
            )"""
        )
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(task_runs)")}
        if "original_request" not in columns:
            connection.execute("ALTER TABLE task_runs ADD COLUMN original_request TEXT")
        connection.execute(
            """INSERT INTO task_runs
               (employee_id, session_id, task_id, description, plan_json, original_request, status, error)
               VALUES (?, ?, ?, ?, ?, ?, 'pending', NULL)""",
            (employee_id, session_id, plan.task_id, plan.description, plan.model_dump_json(), original_request),
        )
        connection.executemany(
            "INSERT INTO task_steps VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL)",
            [
                (employee_id, session_id, plan.task_id, step.step_id, step.description,
                 step.assigned_agent, step.expected_output)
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
        steps = connection.execute(
            "SELECT step_id, status, output, error FROM task_steps WHERE employee_id = ? AND session_id = ? AND task_id = ?",
            (employee_id, session_id, task_id),
        ).fetchall()
    return {
        "plan": TaskPlan.model_validate_json(task["plan_json"]),
        "original_request": task["original_request"],
        "status": task["status"],
        "error": task["error"],
        "steps": {row["step_id"]: dict(row) for row in steps},
    }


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
