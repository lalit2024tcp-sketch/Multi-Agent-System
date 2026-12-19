from contextlib import contextmanager
import sqlite3
from unittest.mock import patch
from urllib.parse import quote

import pytest
from pydantic import ValidationError

from app.schemas.identity import EmployeeIdentity
from app.schemas.tool_response import ToolResponseStatus
from app.services import authorization, ticket as ticket_service, tool_authorization as guard
from app.database import connection as db_connection
from app.repositories.authorization_resources import create_ticket_record, get_ticket_requester_fields
from app.services.tool_authorization import ToolAuthorizationDenied, trusted_identity_scope
from app.tools.ticket import ticket_create, ticket_lookup

TICKET = {"ticket_id":"TKT-1001","employee_id":"EMP-1001","employee_name":"Alex Employee","department":"IT",
"created_at":"2026-01-01T00:00:00Z","updated_at":"2026-01-01T00:00:00Z","category":"Hardware",
"subcategory":"Laptop","priority":"Low","subject":"Slow laptop","description":"Runs slowly","status":"Open"}
INPUT = {"category":"Hardware","subcategory":"Laptop","priority":"Low","subject":"Slow laptop","description":"Runs slowly"}


@contextmanager
def scope(role="EMPLOYEE", status="Active", employee_id="EMP-1001"):
    actor = EmployeeIdentity(employee_id=employee_id, role=role, department="IT", employment_status=status)
    with patch.object(guard, "resolve_simulated_identity", return_value=actor):
        with trusted_identity_scope(employee_id):
            yield


@pytest.fixture
def auth_records(monkeypatch):
    tickets = {"TKT-1001":{"employee_id":"EMP-1001"},"TKT-2001":{"employee_id":"EMP-2001"}}
    monkeypatch.setattr(authorization, "get_trusted_resource", lambda _r, rid: tickets.get(rid))
    monkeypatch.setattr(authorization, "get_employee_manager_id", lambda owner: "EMP-1001" if owner == "EMP-2001" else None)


def test_employee_own_ticket_lookup_and_other_denied(auth_records, monkeypatch):
    monkeypatch.setattr(ticket_service, "get_ticket_record", lambda rid: TICKET if rid == "TKT-1001" else None)
    with scope():
        assert ticket_lookup("TKT-1001").status is ToolResponseStatus.SUCCESS
        with pytest.raises(ToolAuthorizationDenied):
            ticket_lookup("TKT-2001")


def test_it_admin_can_read_any_and_admin_roles_are_restricted(auth_records, monkeypatch):
    monkeypatch.setattr(ticket_service, "get_ticket_record", lambda _rid: TICKET)
    with scope("IT_ADMIN", employee_id="EMP-3000"):
        assert ticket_lookup("TKT-1001").status is ToolResponseStatus.SUCCESS
    for role in ("HR_ADMIN", "FINANCE_ADMIN", "SYSTEM_ADMIN"):
        with scope(role, employee_id="EMP-3000"):
            with pytest.raises(ToolAuthorizationDenied):
                ticket_lookup("TKT-1001")


def test_manager_direct_report_lookup_and_invalid_id(auth_records, monkeypatch):
    monkeypatch.setattr(ticket_service, "get_ticket_record", lambda _rid: TICKET)
    with scope("MANAGER", employee_id="EMP-1001"):
        assert ticket_lookup("TKT-2001").status is ToolResponseStatus.SUCCESS
        assert ticket_lookup("bad").status is ToolResponseStatus.VALIDATION_ERROR


def test_creation_uses_trusted_identity_and_returns_ticket(auth_records, monkeypatch):
    inserted = []
    monkeypatch.setattr(ticket_service, "get_ticket_requester_fields", lambda _eid: {"employee_id":"EMP-1001","full_name":"Trusted Name","department":"IT"})
    monkeypatch.setattr(ticket_service, "create_ticket_record", lambda **values: (inserted.append(values), {**TICKET,"employee_id":values["employee_id"],"employee_name":values["employee_name"],"department":values["department"], **{k:values[k] for k in INPUT}})[1])
    with scope():
        result = ticket_create(INPUT)
    assert result.status is ToolResponseStatus.SUCCESS
    assert inserted[0]["employee_id"] == "EMP-1001" and inserted[0]["employee_name"] == "Trusted Name"


@pytest.mark.parametrize("role,status", [("IT_ADMIN","Active"),("EMPLOYEE","Inactive"),("EMPLOYEE","On Leave")])
def test_creation_denied_for_unapproved_role_or_status(auth_records, role, status):
    with scope(role, status):
        with pytest.raises(ToolAuthorizationDenied):
            ticket_create(INPUT)


def test_invalid_or_spoofed_creation_input_rejected(auth_records):
    assert ticket_create({**INPUT,"priority":"Urgent"}).status is ToolResponseStatus.VALIDATION_ERROR
    with scope():
        assert ticket_create({**INPUT,"employee_id":"EMP-9999"}).status is ToolResponseStatus.VALIDATION_ERROR


def test_creation_repository_failure_is_safe(auth_records, monkeypatch):
    monkeypatch.setattr(ticket_service, "get_ticket_requester_fields", lambda _eid: {"employee_id":"EMP-1001","full_name":"Trusted","department":"IT"})
    monkeypatch.setattr(ticket_service, "create_ticket_record", lambda **_kw: (_ for _ in ()).throw(RuntimeError("SQL secret")))
    with scope():
        result = ticket_create(INPUT)
    assert result.status is ToolResponseStatus.ERROR and "secret" not in result.model_dump_json()


@pytest.fixture
def ticket_repository_db(tmp_path, monkeypatch):
    path = tmp_path / "ticket-repo.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE employees (employee_id TEXT PRIMARY KEY, full_name TEXT, department TEXT, email TEXT, role TEXT);
        INSERT INTO employees VALUES ('EMP-1001','Trusted Name','IT','secret@example.test','EMPLOYEE');
        CREATE TABLE tickets (
            ticket_id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, employee_name TEXT NOT NULL,
            department TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            category TEXT NOT NULL, subcategory TEXT NOT NULL, priority TEXT NOT NULL,
            subject TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL,
            assigned_to TEXT, resolution_summary TEXT, resolved_at TEXT, employee_satisfaction INTEGER
        );
        CREATE TABLE audit_logs (
            log_id INTEGER PRIMARY KEY, actor_id TEXT, action TEXT NOT NULL,
            entity_type TEXT, entity_id TEXT, details TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP
        );
    """)
    db.commit()
    db.close()
    url = "sqlite:///" + quote(path.as_posix(), safe="/:\\")
    monkeypatch.setattr(db_connection, "get_settings", lambda: type("Settings", (), {"database_url": url})())
    return path


def test_requester_repository_returns_only_required_fields(ticket_repository_db):
    fields = get_ticket_requester_fields("EMP-1001")
    assert fields == {"employee_id": "EMP-1001", "full_name": "Trusted Name", "department": "IT"}


def test_real_sqlite_rolls_back_ticket_when_audit_insert_fails(ticket_repository_db):
    with sqlite3.connect(ticket_repository_db) as db:
        db.execute("""CREATE TRIGGER reject_ticket_audit BEFORE INSERT ON audit_logs
                     BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        create_ticket_record(
            employee_id="EMP-1001", employee_name="Trusted Name", department="IT",
            category="Hardware", subcategory="Laptop", priority="Low",
            subject="Help", description="Laptop issue",
        )
    with sqlite3.connect(ticket_repository_db) as db:
        assert db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] == 0
