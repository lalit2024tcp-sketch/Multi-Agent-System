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


def test_employee_can_request_own_pending_expense(approval_db):
    with scope():
        result = approval_request("EXP-0001-0001")
    assert result.status is ToolResponseStatus.SUCCESS and result.data["status"] == "Pending"


def test_manager_can_request_independent_own_pending_expense(approval_db, monkeypatch):
    path = approval_db
    expense_id = "EXP-0001-0004"
    from app.services import authorization as authorization_service
    real_get = authorization_service.get_trusted_resource
    def get_resource(resource, resource_id):
        if resource_id == expense_id:
            return {"expense_id": expense_id, "employee_id": "EMP-1001", "approval_status": "Pending", "approver_id": None}
        return real_get(resource, resource_id)
    monkeypatch.setattr(authorization_service, "get_trusted_resource", get_resource)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO expenses VALUES (?, ?, 'Pending')", (expense_id, "EMP-1001"))
    with scope("MANAGER", employee_id="EMP-1001"):
        result = approval_request(expense_id)
    assert result.status is ToolResponseStatus.SUCCESS
    assert result.data["expense_id"] == expense_id
    with sqlite3.connect(path) as db:
        approval = db.execute("SELECT entity_id, approval_status, approver_id FROM approval_records WHERE approval_id=?", (result.data["approval_id"],)).fetchone()
        expense = db.execute("SELECT approval_status FROM expenses WHERE expense_id=?", (expense_id,)).fetchone()
        assert approval == (expense_id, "Pending", None)
        assert expense == ("Pending",)
        assert db.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 0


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
            approval_decision(3, "approve")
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


def test_missing_linked_expense_does_not_execute_decision(approval_db, monkeypatch):
    from app.services import approval as service

    path = approval_db
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO approval_records (entity_type,entity_id,approval_status) VALUES ('expense','EXP-NOT-THERE','Pending')")
    executed = []
    monkeypatch.setattr(service, "decide_expense_approval", lambda **kwargs: executed.append(kwargs))
    with scope("FINANCE_ADMIN", employee_id="EMP-9999"):
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(3, "approve")
    assert executed == []
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT approval_status FROM approval_records WHERE approval_id=3").fetchone()[0] == "Pending"
        assert db.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 0


def test_resolver_database_failure_is_sanitized_and_has_no_side_effects(approval_db, monkeypatch):
    from app.tools import approval as tool
    from app.services import approval as service

    path = approval_db
    executed = []
    monkeypatch.setattr(tool, "get_pending_approval_expense_id", lambda _id: (_ for _ in ()).throw(sqlite3.OperationalError("private SQL details")))
    monkeypatch.setattr(service, "decide_expense_approval", lambda **kwargs: executed.append(kwargs))
    with scope("FINANCE_ADMIN", employee_id="EMP-9999"):
        response = approval_decision(1, "approve")
    assert response.status is ToolResponseStatus.ERROR
    assert "private SQL details" not in response.model_dump_json()
    assert executed == []
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT approval_status FROM approval_records WHERE approval_id=1").fetchone()[0] == "Pending"
        assert db.execute("SELECT approval_status FROM expenses WHERE expense_id='EXP-0001-0002'").fetchone()[0] == "Pending"
        assert db.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 0


def test_authorized_expense_id_is_resolved_once_and_revalidated_in_transaction(approval_db, monkeypatch):
    from app.repositories import approvals as repository
    from app.services import tool_authorization as tool_guard
    from app.tools import approval as tool
    from app.services import approval as approval_service

    resolved = []
    authorized = []
    persisted = []
    real_resolver = tool.get_pending_approval_expense_id
    real_authorize = tool_guard.authorize
    real_persist = repository.decide_expense_approval

    def resolve(approval_id):
        result = real_resolver(approval_id)
        resolved.append((approval_id, result))
        return result

    def authorize(request):
        authorized.append(request.resource_id)
        return real_authorize(request)

    def persist(**kwargs):
        persisted.append(kwargs["expense_id"])
        return real_persist(**kwargs)

    monkeypatch.setattr(tool, "get_pending_approval_expense_id", resolve)
    monkeypatch.setattr(tool_guard, "authorize", authorize)
    monkeypatch.setattr(approval_service, "decide_expense_approval", persist)
    with scope("FINANCE_ADMIN", employee_id="EMP-9999"):
        result = approval_decision(1, "approve")
    assert result.status is ToolResponseStatus.SUCCESS
    assert resolved == [(1, "EXP-0001-0002")]
    assert authorized == ["EXP-0001-0002"]
    assert persisted == ["EXP-0001-0002"]
    with sqlite3.connect(approval_db) as db:
        approval_link = db.execute("SELECT entity_id FROM approval_records WHERE approval_id=1").fetchone()[0]
        expense_status = db.execute("SELECT approval_status FROM expenses WHERE expense_id='EXP-0001-0002'").fetchone()[0]
    assert approval_link == "EXP-0001-0002" and expense_status == "Approved"


def test_transaction_rejects_approval_link_changed_after_authorization(approval_db, monkeypatch):
    from app.services import tool_authorization as tool_guard

    real_authorize = tool_guard.authorize

    def authorize_then_change_link(request):
        decision = real_authorize(request)
        with sqlite3.connect(approval_db) as db:
            db.execute("UPDATE approval_records SET entity_id='EXP-0001-0001' WHERE approval_id=1")
        return decision

    monkeypatch.setattr(tool_guard, "authorize", authorize_then_change_link)
    with scope("FINANCE_ADMIN", employee_id="EMP-9999"):
        result = approval_decision(1, "approve")
    assert result.status is ToolResponseStatus.VALIDATION_ERROR
    with sqlite3.connect(approval_db) as db:
        assert db.execute("SELECT entity_id,approval_status FROM approval_records WHERE approval_id=1").fetchone() == ("EXP-0001-0001", "Pending")
        assert db.execute("SELECT approval_status FROM expenses WHERE expense_id='EXP-0001-0002'").fetchone()[0] == "Pending"
        assert db.execute("SELECT approval_status FROM expenses WHERE expense_id='EXP-0001-0001'").fetchone()[0] == "Pending"
        assert db.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 0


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
