import sqlite3
from contextlib import closing
from urllib.parse import quote

import pytest

from app.core.authorization_policy import ResourceType
from app.database import connection
from app.repositories.authorization_resources import (
    get_employee_manager_id, get_trusted_resource,
)


@pytest.fixture
def resource_database(tmp_path, monkeypatch):
    path = tmp_path / "authorization.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE employees (
                employee_id TEXT PRIMARY KEY, first_name TEXT, last_name TEXT, full_name TEXT, department TEXT,
                job_title TEXT, manager_id TEXT, employment_status TEXT,
                email TEXT, location TEXT, joining_date TEXT, role TEXT
            );
            CREATE TABLE expenses (
                expense_id TEXT PRIMARY KEY, employee_id TEXT, approval_status TEXT, approver_id TEXT
            );
            CREATE TABLE tickets (ticket_id TEXT PRIMARY KEY, employee_id TEXT);
            CREATE TABLE approval_records (
                approval_id INTEGER PRIMARY KEY, entity_type TEXT, entity_id TEXT,
                approver_id TEXT, approval_status TEXT
            );
            INSERT INTO employees VALUES
                ('EMP-0001','Manager','Person','Manager Person','IT','Lead',NULL,'Active','m@x','Pune','2020-01-01','MANAGER'),
                ('EMP-0002','Report','Person','Report Person','IT','Engineer','EMP-0001','On Leave','r@x','Pune','2021-01-01','Employee');
            INSERT INTO expenses VALUES ('EXP-1','EMP-0002','Pending','EMP-0001');
            INSERT INTO tickets VALUES ('TKT-1','EMP-0002');
            INSERT INTO approval_records VALUES (1,'expense','EXP-1','EMP-0001','Pending');
        """)
        db.commit()
    db_url = "sqlite:///" + quote(path.as_posix(), safe="/:\\")
    monkeypatch.setattr(connection, "get_settings", lambda: type("Settings", (), {"database_url": db_url})())
    return path


def test_actual_repository_reads_required_resource_columns(resource_database):
    profile = get_trusted_resource(ResourceType.EMPLOYEE_PROFILE, "EMP-0002")
    assert profile["employee_id"] == "EMP-0002"
    assert profile["manager_id"] == "EMP-0001" and profile["employment_status"] == "On Leave"
    assert {"full_name", "department", "job_title", "email", "location", "joining_date", "role"} <= profile.keys()
    assert profile["first_name"] == "Report" and profile["last_name"] == "Person"

    expense = get_trusted_resource(ResourceType.EXPENSE, "EXP-1")
    assert expense == {"expense_id": "EXP-1", "employee_id": "EMP-0002", "approval_status": "Pending", "approver_id": "EMP-0001"}
    ticket = get_trusted_resource(ResourceType.TICKET, "TKT-1")
    assert ticket == {"ticket_id": "TKT-1", "employee_id": "EMP-0002"}
    approval = get_trusted_resource(ResourceType.APPROVAL, "1")
    assert approval["entity_id"] == "EXP-1" and approval["approval_status"] == "Pending"
    assert get_employee_manager_id("EMP-0002") == "EMP-0001"


def test_repository_missing_records_and_parameterized_ids(resource_database):
    assert get_trusted_resource(ResourceType.EXPENSE, "EXP-404") is None
    assert get_trusted_resource(ResourceType.EMPLOYEE_PROFILE, "EMP-404") is None
    assert get_employee_manager_id("EMP-404") is None
    assert get_trusted_resource(ResourceType.EXPENSE, "EXP-1' OR 1=1 --") is None


def test_repository_lookup_failure_propagates_without_exposing_data(tmp_path, monkeypatch):
    missing = tmp_path / "missing.db"
    url = "sqlite:///" + quote(missing.as_posix(), safe="/:\\")
    monkeypatch.setattr(connection, "get_settings", lambda: type("Settings", (), {"database_url": url})())
    with pytest.raises(sqlite3.OperationalError):
        get_trusted_resource(ResourceType.TICKET, "TKT-1")


def test_repository_missing_required_column_fails_without_schema_changes(tmp_path, monkeypatch):
    path = tmp_path / "incomplete.db"
    with closing(sqlite3.connect(path)) as db:
        db.execute("CREATE TABLE expenses (expense_id TEXT PRIMARY KEY, employee_id TEXT)")
        db.execute("INSERT INTO expenses VALUES ('EXP-1', 'EMP-0001')")
        db.commit()
    url = "sqlite:///" + quote(path.as_posix(), safe="/:\\")
    monkeypatch.setattr(connection, "get_settings", lambda: type("Settings", (), {"database_url": url})())
    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        get_trusted_resource(ResourceType.EXPENSE, "EXP-1")
    with closing(sqlite3.connect(path)) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(expenses)")}
    assert columns == {"expense_id", "employee_id"}
