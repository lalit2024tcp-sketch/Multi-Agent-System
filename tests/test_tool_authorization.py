import asyncio

import pytest

from app.core.authorization_policy import Operation, ResourceType
from app.core.roles import ApplicationRole
from app.schemas.authorization import AuthorizationReason
from app.schemas.identity import EmployeeIdentity
from app.services import authorization as engine
from app.services import tool_authorization as guard
from app.services.tool_authorization import (
    ToolAuthorizationDenied, TrustedIdentityMissing, UntrustedIdentityArgument,
    ToolAuthorizationFailure, authorized_tool, trusted_identity_scope,
)


def identity(role="EMPLOYEE", status="Active", employee_id="EMP-0001"):
    return EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)


@pytest.fixture
def trusted_records(monkeypatch):
    records = {
        (ResourceType.EXPENSE, "EXP-OWN"): {"employee_id": "EMP-0001", "approval_status": "Pending"},
        (ResourceType.EXPENSE, "EXP-REPORT"): {"employee_id": "EMP-0002", "approval_status": "Pending"},
        (ResourceType.EXPENSE, "EXP-OTHER"): {"employee_id": "EMP-0003", "approval_status": "Pending"},
        (ResourceType.TICKET, "TKT-OWN"): {"employee_id": "EMP-0001"},
        (ResourceType.TICKET, "TKT-OTHER"): {"employee_id": "EMP-0003"},
    }
    monkeypatch.setattr(engine, "get_trusted_resource", lambda resource, rid: records.get((resource, rid)))
    monkeypatch.setattr(engine, "get_employee_manager_id", lambda emp: {"EMP-0002": "EMP-0001", "EMP-0003": "EMP-9999"}.get(emp))


def test_authorized_tool_checks_before_execution_exactly_once(trusted_records):
    calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def expense_tool(resource_id):
        calls.append(resource_id)
        return "result"

    with trusted_identity_scope(identity()):
        assert expense_tool(resource_id="EXP-OWN") == "result"
    assert calls == ["EXP-OWN"]


def test_denials_never_execute_tool(trusted_records):
    calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def tool(resource_id):
        calls.append(resource_id)
        return "result"

    with trusted_identity_scope(identity()):
        with pytest.raises(ToolAuthorizationDenied) as exc:
            tool(resource_id="EXP-OTHER")
    assert exc.value.reason_code is AuthorizationReason.OWNERSHIP_REQUIRED
    assert calls == []


@pytest.mark.parametrize("role,status,resource,operation,rid,reason", [
    ("EMPLOYEE", "Inactive", ResourceType.TICKET, Operation.READ, "TKT-OWN", AuthorizationReason.INACTIVE_EMPLOYEE),
    ("EMPLOYEE", "On Leave", ResourceType.TICKET, Operation.CREATE, None, AuthorizationReason.ON_LEAVE_RESTRICTED),
    ("EMPLOYEE", "Active", ResourceType.TICKET, Operation.READ, "TKT-OTHER", AuthorizationReason.OWNERSHIP_REQUIRED),
    ("MANAGER", "Active", ResourceType.EXPENSE, Operation.READ, "EXP-OTHER", AuthorizationReason.OUTSIDE_MANAGER_SCOPE),
    ("IT_ADMIN", "Active", ResourceType.EXPENSE, Operation.READ, "EXP-OWN", AuthorizationReason.POLICY_NOT_GRANTED),
    ("EMPLOYEE", "Active", ResourceType.APPROVAL, Operation.READ, "1", AuthorizationReason.PENDING_POLICY_DECISION),
])
def test_policy_regressions_through_tool_guard(trusted_records, role, status, resource, operation, rid, reason):
    calls = []

    @authorized_tool(resource, operation)
    def tool(resource_id=None):
        calls.append(True)

    with trusted_identity_scope(identity(role, status)):
        with pytest.raises(ToolAuthorizationDenied) as exc:
            tool(resource_id=rid)
    assert exc.value.reason_code is reason and not calls


def test_on_leave_own_read_and_manager_direct_report_allowed(trusted_records):
    read_calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def read_expense(resource_id):
        read_calls.append(resource_id)
        return resource_id

    with trusted_identity_scope(identity(status="On Leave")):
        assert read_expense("EXP-OWN") == "EXP-OWN"
    with trusted_identity_scope(identity("MANAGER")):
        assert read_expense("EXP-REPORT") == "EXP-REPORT"
    assert len(read_calls) == 2


def test_lookup_failure_and_unexpected_engine_failure_block_execution(trusted_records, monkeypatch):
    calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def tool(resource_id):
        calls.append(resource_id)
        return "success"

    monkeypatch.setattr(engine, "get_trusted_resource", lambda *_: (_ for _ in ()).throw(RuntimeError("private DB details")))
    with trusted_identity_scope(identity()):
        with pytest.raises(ToolAuthorizationDenied) as exc:
            tool("EXP-OWN")
    assert exc.value.reason_code is AuthorizationReason.LOOKUP_FAILURE and not calls

    monkeypatch.setattr(guard, "authorize", lambda *_: (_ for _ in ()).throw(RuntimeError("engine failure")))
    with trusted_identity_scope(identity()):
        with pytest.raises(ToolAuthorizationFailure, match="could not be completed") as failure:
            tool("EXP-OWN")
        assert "engine failure" not in str(failure.value)
    assert calls == []


def test_missing_context_and_identity_spoofing_are_denied(trusted_records):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def ticket_create(title, employee_id=None):
        calls.append(title)

    with pytest.raises(TrustedIdentityMissing):
        ticket_create("Help")
    with trusted_identity_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument):
            ticket_create("Help", role="SYSTEM_ADMIN")
        with pytest.raises(UntrustedIdentityArgument):
            ticket_create("Help", identity=identity("SYSTEM_ADMIN"))
    assert calls == []


def test_untrusted_employee_id_argument_does_not_override_owner(trusted_records):
    calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ, resource_id_arg="expense_id")
    def lookup(expense_id, employee_id):
        calls.append(True)
        return expense_id

    with trusted_identity_scope(identity()):
        with pytest.raises(ToolAuthorizationDenied) as exc:
            lookup("EXP-OTHER", employee_id="EMP-0001")
    assert exc.value.reason_code is AuthorizationReason.OWNERSHIP_REQUIRED and not calls


def test_tool_guard_supports_async_operations(trusted_records):
    calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    async def tool(resource_id):
        calls.append(resource_id)
        return "done"

    with trusted_identity_scope(identity()):
        assert asyncio.run(tool("EXP-OWN")) == "done"
    assert calls == ["EXP-OWN"]
