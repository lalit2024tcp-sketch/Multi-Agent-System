"""SQLite connection management for the application."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote

from app.core.config import PROJECT_ROOT, get_settings

_SQLITE_PREFIX = "sqlite:///"
_CONNECTION_TIMEOUT = 5.0


def resolve_database_path(database_url: str) -> Path | str:
    """Resolve a SQLite URL to a project-root path or the ':memory:' marker."""
    if not database_url.startswith(_SQLITE_PREFIX):
        raise ValueError("Expected a SQLite URL with a database path")
    location = database_url[len(_SQLITE_PREFIX):]
    if not location or "?" in location or "#" in location:
        raise ValueError("Expected a SQLite path without query or fragment")
    location = unquote(location)
    if "\x00" in location or not location.strip("/"):
        raise ValueError("Expected a valid SQLite database path")
    if location == ":memory:":
        return location
    path = Path(location)
    if path.drive and not path.is_absolute():
        raise ValueError("Drive-relative SQLite paths are not supported")
    return (PROJECT_ROOT / path).resolve()


def connect_database(database_url: str | None = None) -> sqlite3.Connection:
    """Open a configured connection. The caller must close it."""
    if database_url is None:
        database_url = get_settings().database_url
    target = resolve_database_path(database_url)
    if target == ":memory:":
        connection = sqlite3.connect(":memory:", timeout=_CONNECTION_TIMEOUT)
    else:
        # Require an existing file so an incorrect path cannot create a database.
        connection = sqlite3.connect(
            target.as_uri() + "?mode=rw", uri=True, timeout=_CONNECTION_TIMEOUT
        )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        if connection.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise sqlite3.DatabaseError("Could not enable SQLite foreign keys")
    except BaseException:
        connection.close()
        raise
    return connection


@contextmanager
def database_connection(database_url: str | None = None) -> Iterator[sqlite3.Connection]:
    """Commit on success, roll back on error, and always close the connection."""
    connection = connect_database(database_url)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


@contextmanager
def database_transaction(database_url: str | None = None) -> Iterator[sqlite3.Connection]:
    """Provide one caller-owned connection and atomic commit/rollback boundary."""
    connection = connect_database(database_url)
    try:
        with connection:
            yield connection
    finally:
        connection.close()
