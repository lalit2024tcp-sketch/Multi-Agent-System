"""Tests for SQLite connection management using isolated databases."""

import sqlite3
import subprocess
import sys
from contextlib import closing
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from app.core.config import PROJECT_ROOT
from app.database import connection as db


def sqlite_url(path):
    return "sqlite:///" + quote(path.as_posix(), safe="/:")


def test_relative_path_uses_project_root(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert db.resolve_database_path("sqlite:///database/app.db") == (
        PROJECT_ROOT / "database" / "app.db"
    ).resolve()


def test_absolute_path(tmp_path):
    path = tmp_path / "example database.db"
    assert db.resolve_database_path(sqlite_url(path)) == path.resolve()


@pytest.mark.parametrize("url", ["", "postgresql:///db", "sqlite:///", "sqlite:///db?mode=ro"])
def test_invalid_paths_are_rejected(url):
    with pytest.raises(ValueError):
        db.resolve_database_path(url)


def test_memory_connection_and_foreign_keys():
    with db.database_connection("sqlite:///:memory:") as connection:
        assert connection.row_factory is sqlite3.Row
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        row = connection.execute("SELECT 42 AS value").fetchone()
        assert row["value"] == 42


def test_connection_closes_after_success():
    with db.database_connection("sqlite:///:memory:") as connection:
        connection.execute("SELECT 1")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_connection_closes_and_error_propagates():
    with pytest.raises(sqlite3.OperationalError, match="no such table"):
        with db.database_connection("sqlite:///:memory:") as connection:
            connection.execute("SELECT * FROM missing_table")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_transactions_commit_and_rollback(tmp_path):
    path = tmp_path / "test.db"
    with closing(sqlite3.connect(path)):
        pass
    url = sqlite_url(path)
    with db.database_connection(url) as connection:
        connection.execute("CREATE TABLE items (value INTEGER)")
        connection.execute("INSERT INTO items VALUES (1)")
    with pytest.raises(RuntimeError):
        with db.database_connection(url) as connection:
            connection.execute("INSERT INTO items VALUES (2)")
            raise RuntimeError("test rollback")
    with db.database_connection(url) as connection:
        assert [row[0] for row in connection.execute("SELECT value FROM items")] == [1]


def test_missing_file_is_not_created(tmp_path):
    path = tmp_path / "missing.db"
    with pytest.raises(sqlite3.OperationalError):
        db.connect_database(sqlite_url(path))
    assert not path.exists()


def test_factory_uses_central_settings(monkeypatch):
    monkeypatch.setattr(db, "get_settings", lambda: SimpleNamespace(database_url="sqlite:///:memory:"))
    with db.database_connection() as connection:
        assert connection.execute("SELECT 1").fetchone()[0] == 1


def test_import_does_not_connect():
    script = (
        "import sqlite3; "
        "sqlite3.connect = lambda *a, **k: (_ for _ in ()).throw(AssertionError('connected')); "
        "import app.database.connection"
    )
    subprocess.run([sys.executable, "-B", "-c", script], check=True)
