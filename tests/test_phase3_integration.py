"""Integration coverage across Phase 3 tools, services, repositories and SQLite."""

import sqlite3
from contextlib import contextmanager
from urllib.parse import quote

import pytest

from app.database import connection as db_connection
from app.schemas.identity import EmployeeIdentity
from app.schemas.tool_response import ToolResponse
from app.services import tool_authorization as guard
from app.services.tool_authorization import ToolAuthorizationDenied, trusted_identity_scope
from app.tools.approval import approval_decision, approval_request
from app.tools.calculator import calculator
from app.tools.employee import employee_lookup
from app.tools.expense import expense_lookup
from app.tools.knowledge_base import knowledge_base_search
from app.tools.policy import policy_search
from app.tools.ticket import ticket_create, ticket_lookup


@pytest.fixture
def phase3_database(tmp_path, monkeypatch):
    """Use a byte-for-byte SQLite backup as an isolated, realistic test database."""
    source = sqlite3.connect("file:database/app.db?mode=ro", uri=True)
    target_path = tmp_path / "phase3-integration.db"
    target = sqlite3.connect(target_path)
    source.backup(target)
    target.close()
    source.close()

    database_url = "sqlite:///" + quote(target_path.as_posix(), safe="/:\\")
    monkeypatch.setattr(
        db_connection,
        "get_settings",
        lambda: type("Settings", (), {"database_url": database_url})(),
    )
    with sqlite3.connect(target_path) as db:
        owner_expense = db.execute(
            """SELECT e.expense_id, e.employee_id, u.manager_id, m.employee_id FROM expenses e
               JOIN employees u ON u.employee_id=e.employee_id
               JOIN employees m ON m.employee_id=u.manager_id
               WHERE e.approval_status='Pending' AND u.employment_status='Active'
                 AND upper(u.role)='EMPLOYEE' AND m.employment_status='Active'
                 AND upper(m.role)='MANAGER' ORDER BY e.expense_id LIMIT 1"""
        ).fetchone()
        assert owner_expense is not None, (
            "Integration fixture requires an Active Employee with a Pending expense "
            "and an Active direct Manager"
        )
        assert owner_expense[2] == owner_expense[3], "Selected manager must be the expense owner's direct manager"
        ticket = db.execute("SELECT ticket_id FROM tickets ORDER BY ticket_id LIMIT 1").fetchone()[0]
        hr_admin = db.execute(
            "SELECT employee_id FROM employees WHERE upper(role)='HR_ADMIN' AND employment_status='Active' ORDER BY employee_id LIMIT 1"
        ).fetchone()
        it_admin = db.execute(
            "SELECT employee_id FROM employees WHERE upper(role)='IT_ADMIN' AND employment_status='Active' ORDER BY employee_id LIMIT 1"
        ).fetchone()
        finance_admin = db.execute(
            "SELECT employee_id FROM employees WHERE upper(role)='FINANCE_ADMIN' AND employment_status='Active' ORDER BY employee_id LIMIT 1"
        ).fetchone()
        assert hr_admin is not None, "Integration fixture requires an Active HR Admin"
        assert it_admin is not None, "Integration fixture requires an Active IT Admin"
        assert finance_admin is not None, "Integration fixture requires an Active Finance Admin"
    return {
        "path": target_path,
        "expense_id": owner_expense[0],
        "owner_id": owner_expense[1],
        "manager_id": owner_expense[2],
        "ticket_id": ticket,
        "hr_admin_id": hr_admin[0],
        "it_admin_id": it_admin[0],
        "finance_admin_id": finance_admin[0],
    }


@contextmanager
def actor(employee_id: str):
    with trusted_identity_scope(employee_id):
        yield


def _assert_valid_response(response: ToolResponse) -> None:
    assert ToolResponse.model_validate(response.model_dump()) == response
    if response.status == "success":
        assert response.error is None
    else:
        assert response.data is None and response.error is not None


def test_database_backed_tools_integrate_through_authorization_services_and_repositories(phase3_database):
    db = phase3_database

    # Profile access uses the trusted HR identity and the real profile repository.
    with actor(db["hr_admin_id"]):
        profile = employee_lookup(db["owner_id"])
    assert profile.status == "success"
    assert profile.data["employee_id"] == db["owner_id"]

    # The owner's expense is authorized and retrieved from the copied SQLite DB.
    with actor(db["owner_id"]):
        expense = expense_lookup(db["expense_id"])
    assert expense.status == "success"
    assert expense.data["expense_id"] == db["expense_id"]
    assert expense.data["approval_status"] == "Pending"

    # IT Admin lookup and Employee creation both use real ticket repository queries.
    with actor(db["it_admin_id"]):
        existing_ticket = ticket_lookup(db["ticket_id"])
    assert existing_ticket.status == "success"
    with actor(db["owner_id"]):
        created_ticket = ticket_create({
            "category": "Hardware", "subcategory": "Laptop", "priority": "Low",
            "subject": "Integration test", "description": "Temporary database integration test",
        })
    assert created_ticket.status == "success"
    assert created_ticket.data["employee_id"] == db["owner_id"]
    assert created_ticket.data["status"] == "Open"

    # Retrieval tools read their fixed sources and return attributed typed excerpts.
    with actor(db["hr_admin_id"]):
        policy = policy_search("annual leave entitlement")
    with actor(db["it_admin_id"]):
        knowledge = knowledge_base_search("laptop slow performance")
    assert policy.status == "success" and all(item["source"].endswith(".pdf") for item in policy.data)
    assert knowledge.status == "success" and all(item["source"].endswith(".md") for item in knowledge.data)

    # Approval request and decision traverse the tool, guard, service and actual transaction.
    with actor(db["owner_id"]):
        requested = approval_request(db["expense_id"])
    assert requested.status == "success" and requested.data["status"] == "Pending"
    with actor(db["manager_id"]):
        decided = approval_decision(requested.data["approval_id"], "approve")
    assert decided.status == "success" and decided.data["status"] == "Approved"

    with sqlite3.connect(db["path"]) as connection:
        ticket_audit = connection.execute(
            "SELECT count(*) FROM audit_logs WHERE action='ticket_created' AND entity_id=?",
            (created_ticket.data["ticket_id"],),
        ).fetchone()[0]
        approval_state = connection.execute(
            "SELECT approval_status, approver_id FROM approval_records WHERE approval_id=?",
            (requested.data["approval_id"],),
        ).fetchone()
        expense_state = connection.execute(
            "SELECT approval_status FROM expenses WHERE expense_id=?", (db["expense_id"],)
        ).fetchone()[0]
        approval_audit = connection.execute(
            "SELECT count(*) FROM audit_logs WHERE action='expense_approve' AND entity_id=?",
            (str(requested.data["approval_id"]),),
        ).fetchone()[0]
    assert ticket_audit == 1
    assert tuple(approval_state) == ("Approved", db["manager_id"])
    assert expense_state == "Approved" and approval_audit == 1

    for result in (profile, expense, existing_ticket, created_ticket, policy, knowledge, requested, decided):
        _assert_valid_response(result)


def test_integrated_expense_access_denial_precedes_business_lookup(phase3_database, monkeypatch):
    from app.services import expense as expense_service

    invoked = []
    original = expense_service.get_expense_record

    def record_call(expense_id):
        invoked.append(expense_id)
        return original(expense_id)

    monkeypatch.setattr(expense_service, "get_expense_record", record_call)
    other_id = phase3_database["expense_id"]
    with actor("EMP-1004"):
        with pytest.raises(ToolAuthorizationDenied):
            expense_lookup(other_id)
    assert invoked == []


def test_selected_manager_is_verified_as_active_direct_report_manager(phase3_database):
    db = phase3_database
    with sqlite3.connect(db["path"]) as connection:
        owner = connection.execute(
            "SELECT employee_id, manager_id FROM employees WHERE employee_id=?", (db["owner_id"],)
        ).fetchone()
        manager = connection.execute(
            "SELECT employee_id, role, employment_status FROM employees WHERE employee_id=?", (db["manager_id"],)
        ).fetchone()
    assert owner[1] == db["manager_id"]
    assert tuple(manager[1:]) == ("MANAGER", "Active")


def test_manager_direct_report_can_decide_then_conflicting_decision_is_denied(phase3_database):
    db = phase3_database
    with actor(db["owner_id"]):
        requested = approval_request(db["expense_id"])
    assert requested.status == "success"
    with actor(db["manager_id"]):
        approved = approval_decision(requested.data["approval_id"], "approve")
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(requested.data["approval_id"], "reject")
    assert approved.status == "success"
    with sqlite3.connect(db["path"]) as connection:
        assert connection.execute(
            "SELECT approval_status FROM approval_records WHERE approval_id=?", (requested.data["approval_id"],)
        ).fetchone()[0] == "Approved"
        assert connection.execute("SELECT count(*) FROM audit_logs WHERE entity_type='approval'").fetchone()[0] == 1


def test_missing_protected_records_are_denied_without_service_calls(phase3_database, monkeypatch):
    from app.services import approval as approval_service
    from app.services import employee as employee_service
    from app.services import expense as expense_service
    from app.services import ticket as ticket_service

    calls = []
    monkeypatch.setattr(employee_service, "get_employee_profile", lambda *_: calls.append("employee"))
    monkeypatch.setattr(expense_service, "get_expense_record", lambda *_: calls.append("expense"))
    monkeypatch.setattr(ticket_service, "get_ticket_record", lambda *_: calls.append("ticket"))
    monkeypatch.setattr(approval_service, "create_expense_approval_request", lambda *_: calls.append("request"))

    with actor(phase3_database["hr_admin_id"]):
        with pytest.raises(ToolAuthorizationDenied):
            employee_lookup("EMP-9999")
    with actor(phase3_database["owner_id"]):
        with pytest.raises(ToolAuthorizationDenied):
            expense_lookup("EXP-9999-9999")
        with pytest.raises(ToolAuthorizationDenied):
            approval_request("EXP-9999-9999")
        with pytest.raises(ToolAuthorizationDenied):
            approval_decision(99999, "approve")
    with actor(phase3_database["it_admin_id"]):
        with pytest.raises(ToolAuthorizationDenied):
            ticket_lookup("TKT-999999999999")

    assert calls == []
    with sqlite3.connect(phase3_database["path"]) as connection:
        assert connection.execute("SELECT count(*) FROM approval_records").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == 0


def test_policy_and_knowledge_valid_queries_with_no_match_return_not_found(phase3_database):
    with actor(phase3_database["hr_admin_id"]):
        policy = policy_search("zzqv_unmatched_policy_token_9471")
        knowledge = knowledge_base_search("zzqv_unmatched_knowledge_token_9471")
    for result in (policy, knowledge):
        assert result.status == "not_found"
        assert result.data is None
        assert result.error.code == "not_found"
        _assert_valid_response(result)


@pytest.mark.parametrize("failure", ["insert", "ticket_audit"])
def test_ticket_write_failures_return_safe_errors_and_roll_back(phase3_database, failure):
    with sqlite3.connect(phase3_database["path"]) as connection:
        before_tickets = connection.execute("SELECT count(*) FROM tickets").fetchone()[0]
        before_audits = connection.execute("SELECT count(*) FROM audit_logs").fetchone()[0]
        if failure == "insert":
            connection.execute(
                """CREATE TRIGGER reject_ticket_insert BEFORE INSERT ON tickets
                   BEGIN SELECT RAISE(ABORT, 'private insert failure'); END"""
            )
        else:
            connection.execute(
                """CREATE TRIGGER reject_ticket_audit BEFORE INSERT ON audit_logs
                   WHEN NEW.action='ticket_created'
                   BEGIN SELECT RAISE(ABORT, 'private audit failure'); END"""
            )

    with actor(phase3_database["owner_id"]):
        result = ticket_create({
            "category": "Hardware", "subcategory": "Laptop", "priority": "Low",
            "subject": "Failure test", "description": "Must roll back",
        })
    assert result.status == "error" and result.error.code == "execution_error"
    assert "private" not in result.model_dump_json()
    _assert_valid_response(result)
    with sqlite3.connect(phase3_database["path"]) as connection:
        assert connection.execute("SELECT count(*) FROM tickets").fetchone()[0] == before_tickets
        assert connection.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == before_audits


def test_approval_request_insert_failure_leaves_no_partial_request(phase3_database):
    db = phase3_database
    with sqlite3.connect(db["path"]) as connection:
        connection.execute(
            """CREATE TRIGGER reject_approval_insert BEFORE INSERT ON approval_records
               BEGIN SELECT RAISE(ABORT, 'private request insert failure'); END"""
        )
        before_audits = connection.execute("SELECT count(*) FROM audit_logs").fetchone()[0]
    with actor(db["owner_id"]):
        result = approval_request(db["expense_id"])
    assert result.status == "error" and result.error.code == "execution_error"
    assert "private" not in result.model_dump_json()
    _assert_valid_response(result)
    with sqlite3.connect(db["path"]) as connection:
        assert connection.execute("SELECT count(*) FROM approval_records").fetchone()[0] == 0
        assert connection.execute(
            "SELECT approval_status FROM expenses WHERE expense_id=?", (db["expense_id"],)
        ).fetchone()[0] == "Pending"
        assert connection.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == before_audits


@pytest.mark.parametrize("failure", ["update", "approval_audit"])
def test_approval_decision_transaction_failures_roll_back_all_writes(phase3_database, failure):
    db = phase3_database
    with actor(db["owner_id"]):
        requested = approval_request(db["expense_id"])
    assert requested.status == "success"
    with sqlite3.connect(db["path"]) as connection:
        if failure == "update":
            connection.execute(
                """CREATE TRIGGER reject_approval_update BEFORE UPDATE ON approval_records
                   BEGIN SELECT RAISE(ABORT, 'private decision update failure'); END"""
            )
        else:
            connection.execute(
                """CREATE TRIGGER reject_approval_audit BEFORE INSERT ON audit_logs
                   WHEN NEW.action LIKE 'expense_%'
                   BEGIN SELECT RAISE(ABORT, 'private decision audit failure'); END"""
            )
        before_audits = connection.execute("SELECT count(*) FROM audit_logs").fetchone()[0]

    with actor(db["manager_id"]):
        result = approval_decision(requested.data["approval_id"], "approve")
    assert result.status == "error" and result.error.code == "execution_error"
    assert "private" not in result.model_dump_json()
    _assert_valid_response(result)
    with sqlite3.connect(db["path"]) as connection:
        approval = connection.execute(
            "SELECT approval_status, approver_id FROM approval_records WHERE approval_id=?",
            (requested.data["approval_id"],),
        ).fetchone()
        expense = connection.execute(
            "SELECT approval_status FROM expenses WHERE expense_id=?", (db["expense_id"],)
        ).fetchone()[0]
        assert tuple(approval) == ("Pending", None)
        assert expense == "Pending"
        assert connection.execute("SELECT count(*) FROM audit_logs").fetchone()[0] == before_audits


def test_database_connection_failure_stays_an_authorization_failure(phase3_database, monkeypatch):
    from app.services import employee as employee_service

    called = []
    monkeypatch.setattr(employee_service, "get_employee_profile", lambda *_: called.append(True))
    missing_database_url = "sqlite:///" + quote(
        str(phase3_database["path"].with_name("does-not-exist.db")).replace("\\", "/"), safe="/:\\"
    )
    with actor(phase3_database["hr_admin_id"]):
        monkeypatch.setattr(
            db_connection,
            "get_settings",
            lambda: type("Settings", (), {"database_url": missing_database_url})(),
        )
        with pytest.raises(ToolAuthorizationDenied):
            employee_lookup(phase3_database["owner_id"])
    assert called == []


def test_ticket_repository_query_failure_is_sanitized(phase3_database, monkeypatch):
    from app.services import ticket as ticket_service

    monkeypatch.setattr(
        ticket_service,
        "get_ticket_record",
        lambda *_: (_ for _ in ()).throw(sqlite3.OperationalError("private ticket query detail")),
    )
    with actor(phase3_database["it_admin_id"]):
        result = ticket_lookup(phase3_database["ticket_id"])
    assert result.status == "error" and result.error.code == "execution_error"
    assert "private" not in result.model_dump_json()
    _assert_valid_response(result)


@pytest.mark.parametrize(
    "role",
    ["EMPLOYEE", "MANAGER", "HR_ADMIN", "FINANCE_ADMIN", "IT_ADMIN", "SYSTEM_ADMIN"],
)
def test_calculator_remains_a_general_utility_for_all_canonical_roles(role, monkeypatch):
    identity = EmployeeIdentity(employee_id="EMP-1001", role=role, employment_status="Active")
    monkeypatch.setattr(guard, "resolve_simulated_identity", lambda _employee_id: identity)
    with actor("EMP-1001"):
        result = calculator("2 ** 3 + 1")
    assert result.status == "success" and result.data["result"] == "9"
    _assert_valid_response(result)


def test_public_approval_history_access_remains_denied(phase3_database):
    from app.core.authorization_policy import Operation, ResourceType
    from app.services.tool_authorization import authorized_tool

    @authorized_tool(ResourceType.APPROVAL, Operation.READ, resource_id_arg="approval_id", fields_arg=None)
    def read_approval(approval_id: int):
        return approval_id

    with actor(phase3_database["finance_admin_id"]):
        with pytest.raises(ToolAuthorizationDenied):
            read_approval(1)


@pytest.mark.parametrize(
    "response",
    [
        lambda: employee_lookup("bad"),
        lambda: expense_lookup(" "),
        lambda: ticket_lookup("bad"),
        lambda: ticket_create({"category": "Hardware", "unknown": "field"}),
        lambda: policy_search("!!!"),
        lambda: knowledge_base_search("   "),
        lambda: calculator("__import__('os')"),
        lambda: approval_request("EXP-bad"),
        lambda: approval_decision(0, "maybe"),
    ],
)
def test_invalid_inputs_from_each_tool_return_common_validation_response(response):
    result = response()
    assert result.status == "validation_error"
    assert result.data is None and result.error.code == "validation_error"
    _assert_valid_response(result)


def test_invalid_inputs_do_not_reach_protected_services(phase3_database, monkeypatch):
    from app.services import approval as approval_service
    from app.services import employee as employee_service
    from app.services import expense as expense_service
    from app.services import ticket as ticket_service

    calls = []
    for service, name in (
        (employee_service, "get_employee_profile"),
        (expense_service, "get_expense_record"),
        (ticket_service, "get_ticket_record"),
        (ticket_service, "create_ticket_record"),
        (approval_service, "create_expense_approval_request"),
    ):
        monkeypatch.setattr(service, name, lambda *a, _name=name, **kw: calls.append(_name))
    employee_lookup("bad")
    expense_lookup("bad")
    ticket_lookup("bad")
    ticket_create({"priority": "Urgent"})
    policy_search("___")
    knowledge_base_search("!!!")
    calculator("1 / 0")
    approval_request("bad")
    approval_decision(-1, "approve")
    assert calls == []
