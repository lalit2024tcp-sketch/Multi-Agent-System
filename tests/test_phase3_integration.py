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
            """SELECT e.expense_id, e.employee_id FROM expenses e
               JOIN employees u ON u.employee_id=e.employee_id
               WHERE e.approval_status='Pending' AND u.employment_status='Active'
                 AND upper(u.role)='EMPLOYEE' ORDER BY e.expense_id LIMIT 1"""
        ).fetchone()
        assert owner_expense is not None
        ticket = db.execute("SELECT ticket_id FROM tickets ORDER BY ticket_id LIMIT 1").fetchone()[0]
    return {
        "path": target_path,
        "expense_id": owner_expense[0],
        "owner_id": owner_expense[1],
        "ticket_id": ticket,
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
    with actor("EMP-1002"):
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
    with actor("EMP-1007"):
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
    with actor("EMP-1002"):
        policy = policy_search("annual leave entitlement")
    with actor("EMP-1007"):
        knowledge = knowledge_base_search("laptop slow performance")
    assert policy.status == "success" and all(item["source"].endswith(".pdf") for item in policy.data)
    assert knowledge.status == "success" and all(item["source"].endswith(".md") for item in knowledge.data)

    # Approval request and decision traverse the tool, guard, service and actual transaction.
    with actor(db["owner_id"]):
        requested = approval_request(db["expense_id"])
    assert requested.status == "success" and requested.data["status"] == "Pending"
    with actor("EMP-1003"):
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
    assert tuple(approval_state) == ("Approved", "EMP-1003")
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


def test_public_approval_history_access_remains_denied():
    from app.core.authorization_policy import Operation, ResourceType
    from app.services.tool_authorization import authorized_tool

    @authorized_tool(ResourceType.APPROVAL, Operation.READ, resource_id_arg="approval_id", fields_arg=None)
    def read_approval(approval_id: int):
        return approval_id

    with actor("EMP-1003"):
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
