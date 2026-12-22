"""SQLite persistence for the user-facing conversation transcript."""

import sqlite3
from uuid import uuid4

from app.database.connection import database_connection
from app.schemas.conversation import ConversationTurn


def ensure_conversation_schema(connection: sqlite3.Connection) -> None:
    """Create transcript storage after task tables have been initialized."""
    connection.execute("""CREATE TABLE IF NOT EXISTS task_runs (
        employee_id TEXT NOT NULL, session_id TEXT NOT NULL, task_id TEXT NOT NULL,
        description TEXT NOT NULL, plan_json TEXT NOT NULL, original_request TEXT,
        status TEXT NOT NULL, error TEXT,
        PRIMARY KEY (employee_id, session_id, task_id)
    )""")
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(task_runs)")}
    if "original_request" not in columns:
        connection.execute("ALTER TABLE task_runs ADD COLUMN original_request TEXT")
    connection.execute("""CREATE TABLE IF NOT EXISTS conversation_turns (
        turn_id TEXT NOT NULL, session_id TEXT NOT NULL, employee_id TEXT NOT NULL,
        user_message TEXT NOT NULL, assistant_message TEXT, status TEXT NOT NULL,
        task_id TEXT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
        PRIMARY KEY (employee_id, session_id, turn_id),
        UNIQUE (employee_id, session_id, task_id),
        FOREIGN KEY (employee_id, session_id, task_id)
            REFERENCES task_runs (employee_id, session_id, task_id) ON DELETE RESTRICT
    )""")
    connection.execute("""CREATE INDEX IF NOT EXISTS ix_conversation_turns_session_time
        ON conversation_turns (employee_id, session_id, created_at, turn_id)""")


def _turn(row) -> ConversationTurn:
    return ConversationTurn.model_validate(dict(row))


def create_turn(employee_id: str, session_id: str, user_message: str,
                connection: sqlite3.Connection | None = None) -> str:
    turn_id = f"turn-{uuid4().hex}"
    if connection is None:
        with database_connection() as owned:
            ensure_conversation_schema(owned)
            owned.execute(
                "INSERT INTO conversation_turns (turn_id, session_id, employee_id, user_message, status) VALUES (?, ?, ?, ?, 'processing')",
                (turn_id, session_id, employee_id, user_message),
            )
    else:
        ensure_conversation_schema(connection)
        connection.execute(
            "INSERT INTO conversation_turns (turn_id, session_id, employee_id, user_message, status) VALUES (?, ?, ?, ?, 'processing')",
            (turn_id, session_id, employee_id, user_message),
        )
    return turn_id


def link_task(connection: sqlite3.Connection, employee_id: str, session_id: str,
              turn_id: str, task_id: str) -> None:
    updated = connection.execute(
        "UPDATE conversation_turns SET task_id=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE employee_id=? AND session_id=? AND turn_id=? AND task_id IS NULL",
        (task_id, employee_id, session_id, turn_id),
    ).rowcount
    if updated != 1:
        raise ValueError("Conversation turn could not be linked to exactly one task")


def update_turn(employee_id: str, session_id: str, turn_id: str, assistant_message: str,
                status: str, task_id: str | None = None) -> None:
    with database_connection() as connection:
        ensure_conversation_schema(connection)
        sql = "UPDATE conversation_turns SET assistant_message=?, status=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE employee_id=? AND session_id=? AND turn_id=?"
        values = [assistant_message, status, employee_id, session_id, turn_id]
        if task_id is not None:
            sql += " AND task_id=?"
            values.append(task_id)
        if connection.execute(sql, values).rowcount != 1:
            raise ValueError("Conversation turn was not found for the expected identity and task")


def get_turn_by_task(employee_id: str, session_id: str, task_id: str) -> ConversationTurn | None:
    with database_connection() as connection:
        ensure_conversation_schema(connection)
        row = connection.execute(
            "SELECT * FROM conversation_turns WHERE employee_id=? AND session_id=? AND task_id=?",
            (employee_id, session_id, task_id),
        ).fetchone()
    return _turn(row) if row else None


def list_turns(employee_id: str, session_id: str) -> list[ConversationTurn]:
    with database_connection() as connection:
        ensure_conversation_schema(connection)
        rows = connection.execute(
            "SELECT * FROM conversation_turns WHERE employee_id=? AND session_id=? ORDER BY created_at, turn_id",
            (employee_id, session_id),
        ).fetchall()
    return [_turn(row) for row in rows]
