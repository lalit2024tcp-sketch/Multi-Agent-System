import sqlite3
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import quote

import pytest

from app.database import connection as db_connection
from app.repositories.approvals import create_expense_approval_request
from app.schemas.identity import EmployeeIdentity
from app.schemas.tool_response import ToolResponseStatus
from app.services import authorization
from app.services import tool_authorization as guard
from app.services.tool_authorization import ToolAuthorizationDenied, trusted_identity_scope
from app.tools.approval import approval_decision, approval_request


@contextmanager
def scope(role="EMPLOYEE", status="Active", employee_id="EMP-1001"):
    actor = EmployeeIdentity(employee_id=employee_id, role=role, department="IT", employment_status=status)
    with patch.object(guard, "resolve_simulated_identity", return_value=actor):
        with trusted_identity_scope(employee_id):
            yield


@pytest.fixture
def approval_db(tmp_path, monkeypatch):
    path = tmp_path / "approvals.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
            CREATE TABLE expenses (expense_id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, approval_status TEXT NOT NULL);
            INSERT INTO expenses VALUES ('EXP-0001-0001','EMP-1001','Pending');
            INSERT INTO expenses VALUES ('EXP-0001-0002','EMP-2001','Pending');
            INSERT INTO expenses VALUES ('EXP-0001-0003','EMP-3001','Approved');
            CREATE TABLE approval_records (
                approval_id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL,
                approver_id TEXT, approval_status TEXT NOT NULL, comments TEXT,
                created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                updated_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            CREATE TABLE audit_logs (
                log_id INTEGER PRIMARY KEY, actor_id TEXT, action TEXT NOT NULL,
                entity_type TEXT, entity_id TEXT, details TEXT,
                created_at TEXT DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            );
            INSERT INTO approval_records (entity_type,entity_id,approval_status) VALUES ('expense','EXP-0001-0002','Pending');
            INSERT INTO approval_records (entity_type,entity_id,approval_status) VALUES ('expense','EXP-0001-0003','Approved');
        """)
    url = "sqlite:///" + quote(path.as_posix(), safe="/:\\")
    monkeypatch.setattr(db_connection, "get_settings", lambda: type("Settings", (), {"database_url": url})())
    records = {
        "EXP-0001-0001": {"expense_id":"EXP-0001-0001","employee_id":"EMP-1001","approval_status":"Pending","approver_id":None},
        "EXP-0001-0002": {"expense_id":"EXP-0001-0002","employee_id":"EMP-2001","approval_status":"Pending","approver_id":None},
        "EXP-0001-0003": {"expense_id":"EXP-0001-0003","employee_id":"EMP-3001","approval_status":"Approved","approver_id":None},
    }
    monkeypatch.setattr(authorization, "get_trusted_resource", lambda _r, rid: records.get(rid))
    monkeypatch.setattr(authorization, "get_employee_manager_id", lambda emp: "EMP-1001" if emp == "EMP-2001" else "EMP-9999")
    return path


def test_employee_and_manager_can_request_own_pending_expense(approval_db):
    with scope():
        result = approval_request("EXP-0001-0001")
    assert result.status is ToolResponseStatus.SUCCESS and result.data["status"] == "Pending"
    with scope("MANAGER", employee_id="EMP-1001"):
        second = approval_request("EXP-0001-0001")
    assert second.status is ToolResponseStatus.VALIDATION_ERROR


def test_request_ownership_role_and_status_boundaries(approval_db):
    with scope():
        with pytest.raises(ToolAuthorizationDenied):
            approval_request("EXP-0001-0002")
    with scope("MANAGER", employee_id="EMP-1001"):
        assert approval_request("EXP-0001-0002").status is ToolResponseStatus.VALIDATION_ERROR
    with scope("FINANCE_ADMIN", employee_id="EMP-1001"):
        assert approval_request("EXP-0001-0001").status is ToolResponseStatus.SUCCESS
    with scope("EMPLOYEE", "On Leave"):
        assert approval_request("EXP-0001-0001").status is ToolResponseStatus.VALIDATION_ERROR
    with scope("EMPLOYEE", "Inactive"):
        with pytest.raises(ToolAuthorizationDenied):
            approval_request("EXP-0001-0001")
    for role in ("HR_ADMIN", "IT_ADMIN", "SYSTEM_ADMIN"):
        with scope(role):
            with pytest.raises(ToolAuthorizationDenied):
                approval_request("EXP-0001-0001")


def test_nonpending_missing_invalid_and_spoofed_request(approval_db):
    with scope():
        with pytest.raises(ToolAuthorizationDenied):
            approval_request("EXP-0001-0003")
        with pytest.raises(ToolAuthorizationDenied):
            approval_request("EXP-9999-9999")
        assert approval_request("bad").status is ToolResponseStatus.VALIDATION_ERROR
        with pytest.raises(TypeError):
            approval_request("EXP-0001-0001", employee_id="EMP-9999")


def test_request_database_failure_is_safe(approval_db, monkeypatch):
    from app.services import approval as service
    monkeypatch.setattr(service, "create_expense_approval_request", lambda *_: (_ for _ in ()).throw(RuntimeError("SQL secret")))
    with scope():
        response = approval_request("EXP-0001-0001")
    assert response.status is ToolResponseStatus.ERROR and "secret" not in response.model_dump_json()


@pytest.mark.parametrize("decision,expected", [("approve","Approved"),("reject","Rejected")])
def test_manager_decision_for_direct_report_is_persisted_with_audit(approval_db, decision, expected):
    with scope("MANAGER", employee_id="EMP-1001"):
        result = approval_decision(1, decision)
    assert result.status is ToolResponseStatus.SUCCESS and result.data["status"] == expected
    with sqlite3.connect(approval_db) as db:
        assert db.execute("SELECT approval_status FROM expenses WHERE expense_id='EXP-0001-0002'").fetchone()[0] == expected
        assert db.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 1


def test_finance_admin_can_decide_organization_expense_but_not_own(approval_db):
    with scope("FINANCE_ADMIN", employee_id="EMP-9000"):
        assert approval_decision(1, "approve").status is ToolResponseStatus.SUCCESS
    create_expense_approval_request("EXP-0001-0001", "EMP-1001")
    with scope("FINANCE_ADMIN", employee_id="EMP-1001"):
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(3, "reject")


def test_manager_scope_and_other_roles_denied(approval_db):
    with scope("MANAGER", employee_id="EMP-7000"):
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(1, "approve")
    for role in ("EMPLOYEE", "HR_ADMIN", "IT_ADMIN", "SYSTEM_ADMIN"):
        with scope(role, employee_id="EMP-1001"):
            with pytest.raises(ToolAuthorizationDenied):
                approval_decision(1, "approve")


def test_missing_nonpending_and_repeated_decisions(approval_db):
    with sqlite3.connect(approval_db) as db:
        db.execute("INSERT INTO approval_records (entity_type,entity_id,approval_status) VALUES ('expense','EXP-MISSING','Pending')")
    with scope("FINANCE_ADMIN", employee_id="EMP-9999"):
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(999, "approve")
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(2, "approve")
        assert approval_decision(0, "approve").status is ToolResponseStatus.VALIDATION_ERROR
        assert approval_decision(1, "bad").status is ToolResponseStatus.VALIDATION_ERROR
        assert approval_decision(1, "approve").status is ToolResponseStatus.SUCCESS
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(1, "reject")
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(3, "approve")
        with pytest.raises(TypeError):
            approval_decision(1, "approve", role="FINANCE_ADMIN")


def test_audit_failure_rolls_back_approval_and_expense(approval_db):
    with sqlite3.connect(approval_db) as db:
        db.execute("CREATE TRIGGER fail_audit BEFORE INSERT ON audit_logs BEGIN SELECT RAISE(ABORT,'audit fail'); END")
    with scope("FINANCE_ADMIN", employee_id="EMP-9999"):
        result = approval_decision(1, "approve")
    assert result.status is ToolResponseStatus.ERROR
    with sqlite3.connect(approval_db) as db:
        assert db.execute("SELECT approval_status FROM approval_records WHERE approval_id=1").fetchone()[0] == "Pending"
        assert db.execute("SELECT approval_status FROM expenses WHERE expense_id='EXP-0001-0002'").fetchone()[0] == "Pending"
        assert db.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 0
