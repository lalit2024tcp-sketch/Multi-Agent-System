import asyncio
from contextlib import contextmanager
from inspect import Parameter, Signature
from unittest.mock import patch

import pytest
from pydantic import BaseModel, ConfigDict, PrivateAttr, model_serializer

from app.core.authorization_policy import Operation, ResourceType
from app.core.roles import ApplicationRole
from app.schemas.authorization import AuthorizationReason
from app.schemas.identity import EmployeeIdentity
from app.services import authorization as engine
from app.services import tool_authorization as guard
from app.services.tool_authorization import (
    ToolAuthorizationDenied, TrustedIdentityMissing, TrustedIdentityResolutionFailure,
    UntrustedIdentityArgument, ToolAuthorizationFailure, authorized_tool,
    trusted_identity_scope,
)


def identity(role="EMPLOYEE", status="Active", employee_id="EMP-0001"):
    return EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)


@contextmanager
def resolved_scope(value):
    """Test seam: emulate the backend resolver, while exercising scope resolution."""
    with patch.object(guard, "resolve_simulated_identity", return_value=value):
        with trusted_identity_scope(value.employee_id):
            yield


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


def test_authorized_tool_checks_before_execution_exactly_once(trusted_records, monkeypatch):
    calls = []
    order = []
    engine_calls = []
    real_authorize = guard.authorize

    def spy(request):
        engine_calls.append(request)
        order.append("authorize")
        return real_authorize(request)
    monkeypatch.setattr(guard, "authorize", spy)

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def expense_tool(resource_id):
        calls.append(resource_id)
        order.append("tool")
        return "result"

    with resolved_scope(identity()):
        assert expense_tool(resource_id="EXP-OWN") == "result"
    assert calls == ["EXP-OWN"]
    assert len(engine_calls) == 1 and order == ["authorize", "tool"]


def test_denials_never_execute_tool_and_authorize_once(trusted_records, monkeypatch):
    calls = []
    engine_calls = []
    real_authorize = guard.authorize
    monkeypatch.setattr(guard, "authorize", lambda request: (engine_calls.append(request), real_authorize(request))[1])

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def tool(resource_id):
        calls.append(resource_id)
        return "result"

    with resolved_scope(identity()):
        with pytest.raises(ToolAuthorizationDenied) as exc:
            tool(resource_id="EXP-OTHER")
    assert exc.value.reason_code is AuthorizationReason.OWNERSHIP_REQUIRED
    assert calls == [] and len(engine_calls) == 1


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

    with resolved_scope(identity(role, status)):
        with pytest.raises(ToolAuthorizationDenied) as exc:
            tool(resource_id=rid)
    assert exc.value.reason_code is reason and not calls


def test_on_leave_own_read_and_manager_direct_report_allowed(trusted_records):
    read_calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def read_expense(resource_id):
        read_calls.append(resource_id)
        return resource_id

    with resolved_scope(identity(status="On Leave")):
        assert read_expense("EXP-OWN") == "EXP-OWN"
    with resolved_scope(identity("MANAGER")):
        assert read_expense("EXP-REPORT") == "EXP-REPORT"
    assert len(read_calls) == 2


def test_lookup_failure_and_unexpected_engine_failure_block_execution(trusted_records, monkeypatch):
    calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def tool(resource_id):
        calls.append(resource_id)
        return "success"

    monkeypatch.setattr(engine, "get_trusted_resource", lambda *_: (_ for _ in ()).throw(RuntimeError("private DB details")))
    with resolved_scope(identity()):
        with pytest.raises(ToolAuthorizationDenied) as exc:
            tool("EXP-OWN")
    assert exc.value.reason_code is AuthorizationReason.LOOKUP_FAILURE and not calls

    monkeypatch.setattr(guard, "authorize", lambda *_: (_ for _ in ()).throw(RuntimeError("engine failure")))
    with resolved_scope(identity()):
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
    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument):
            ticket_create("Help", role="SYSTEM_ADMIN")
        with pytest.raises(UntrustedIdentityArgument):
            ticket_create("Help", identity=identity("SYSTEM_ADMIN"))
    assert calls == []


@pytest.mark.parametrize("key,value", [
    ("identity", identity("SYSTEM_ADMIN")), ("role", "SYSTEM_ADMIN"),
    ("manager_id", "EMP-9999"), ("employment_status", "Active"),
    ("employee_id", "EMP-9999"),
])
def test_all_requester_identity_arguments_are_rejected(trusted_records, key, value):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, metadata=None):
        calls.append(title)

    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument):
            create_ticket("Support", **{key: value})
    assert not calls


def test_nested_identity_arguments_rejected_and_target_employee_is_authorized(trusted_records, monkeypatch):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, metadata=None):
        calls.append(title)

    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument):
            create_ticket("Support", metadata={"employee_id": "EMP-9999"})
    assert not calls

    profile = {
        "employee_id": "EMP-0003", "full_name": "Target", "department": "IT",
        "job_title": "Engineer", "manager_id": None, "employment_status": "Active",
        "email": "target@example.test", "location": "Pune", "joining_date": "2022-01-01", "role": "Employee",
    }
    monkeypatch.setattr(engine, "get_trusted_resource", lambda *_: profile)

    @authorized_tool(ResourceType.EMPLOYEE_PROFILE, Operation.READ, resource_id_arg="target_employee_id", fields_arg="fields")
    def employee_lookup(target_employee_id, fields):
        calls.append(target_employee_id)
        return target_employee_id

    with resolved_scope(identity("HR_ADMIN", employee_id="EMP-0001")):
        assert employee_lookup(target_employee_id="EMP-0003", fields=["full_name"]) == "EMP-0003"
    assert calls == ["EMP-0003"]


def test_scope_resolves_identity_and_rejects_arbitrary_identity_object(monkeypatch):
    with pytest.raises(TrustedIdentityResolutionFailure):
        with trusted_identity_scope(identity()):
            pass
    monkeypatch.setattr(guard, "resolve_simulated_identity", lambda _: {"role": "SYSTEM_ADMIN"})
    with pytest.raises(TrustedIdentityResolutionFailure):
        with trusted_identity_scope("EMP-0001"):
            pass


def test_identity_scope_resets_after_exit_and_is_nested(monkeypatch):
    monkeypatch.setattr(guard, "resolve_simulated_identity", lambda employee_id: {
        "EMP-0001": identity("EMPLOYEE", employee_id="EMP-0001"),
        "EMP-0002": identity("MANAGER", employee_id="EMP-0002"),
    }[employee_id])
    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket():
        return "called"

    with trusted_identity_scope("EMP-0001"):
        with trusted_identity_scope("EMP-0002"):
            assert create_ticket() == "called"
        assert create_ticket() == "called"
    with pytest.raises(TrustedIdentityMissing):
        create_ticket()


def test_strict_argument_binding_rejects_missing_and_unexpected_arguments(trusted_records):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, description):
        calls.append(True)

    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument, match="invalid"):
            create_ticket("Support")
        with pytest.raises(UntrustedIdentityArgument, match="invalid"):
            create_ticket("Support", "Details", unexpected=True)
        assert create_ticket("Support", "Details") is None
    assert calls == [True]


@pytest.mark.parametrize("field,value", [
    ("employee_id", "EMP-9999"), ("identity", identity("SYSTEM_ADMIN")),
    ("role", "SYSTEM_ADMIN"), ("manager_id", "EMP-9999"),
    ("employment_status", "Active"),
])
def test_protected_identity_defaults_are_checked_before_execution(trusted_records, field, value):
    calls = []

    def operation(*args, **kwargs):
        calls.append(True)
        return "executed"

    operation.__signature__ = Signature([
        Parameter("title", Parameter.POSITIONAL_OR_KEYWORD),
        Parameter(field, Parameter.POSITIONAL_OR_KEYWORD, default=value),
    ])
    guarded = authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)(operation)
    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument):
            guarded("Support")
    assert not calls


class EmployeeIdModel(BaseModel):
    employee_id: str


class RoleModel(BaseModel):
    role: str


class ManagerModel(BaseModel):
    manager_id: str


class StatusModel(BaseModel):
    employment_status: str


class HidesRoleModel(BaseModel):
    role: str

    @model_serializer
    def hide_role(self):
        return {"safe": True}


class HidesEmployeeIdModel(BaseModel):
    employee_id: str

    @model_serializer
    def hide_employee_id(self):
        return {"safe": True}


class ExtraIdentityModel(BaseModel):
    model_config = ConfigDict(extra="allow")
    label: str


class NestedIdentityModel(BaseModel):
    metadata: RoleModel


class SafeToolModel(BaseModel):
    category: str
    priority: int


class PrivateRoleModel(BaseModel):
    label: str
    _role = PrivateAttr(default="SYSTEM_ADMIN")


class PrivateNestedModel(BaseModel):
    label: str
    _metadata = PrivateAttr(default_factory=lambda: {"identity": {"employee_id": "EMP-9999"}})


class OrdinaryPrivateModel(BaseModel):
    label: str
    _cache = PrivateAttr(default="internal cache")


@pytest.mark.parametrize("payload", [
    EmployeeIdModel(employee_id="EMP-9999"), RoleModel(role="SYSTEM_ADMIN"),
    ManagerModel(manager_id="EMP-9999"), StatusModel(employment_status="Active"),
    {"items": [{"identity": {"role": "SYSTEM_ADMIN"}}]},
    ({"safe": True}, [({"employment_status": "Active"},)]),
    HidesRoleModel(role="SYSTEM_ADMIN"),
    HidesEmployeeIdModel(employee_id="EMP-9999"),
    NestedIdentityModel(metadata=RoleModel(role="SYSTEM_ADMIN")),
    ExtraIdentityModel(label="safe", role="SYSTEM_ADMIN"),
    PrivateRoleModel(label="safe"),
    PrivateNestedModel(label="safe"),
    OrdinaryPrivateModel(label="safe"),
])
def test_pydantic_and_nested_identity_payloads_are_rejected(trusted_records, payload):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, metadata):
        calls.append(True)

    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument):
            create_ticket("Support", payload)
    assert not calls


def test_normal_pydantic_model_arguments_remain_supported(trusted_records):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(payload):
        calls.append(payload.category)
        return payload.priority

    with resolved_scope(identity()):
        assert create_ticket(SafeToolModel(category="support", priority=2)) == 2
    assert calls == ["support"]


def test_unsupported_structured_objects_are_rejected(trusted_records):
    class ArbitraryObject:
        pass

    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, metadata):
        calls.append(True)

    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument, match="Unsupported"):
            create_ticket("Support", ArbitraryObject())
    assert not calls


@pytest.mark.parametrize("payload", [
    {("role",): "SYSTEM_ADMIN"},
    {7: "EMP-9999"},
    {"metadata": [{("employment_status",): "Active"}]},
])
def test_non_string_dictionary_keys_are_rejected_before_tool_body(trusted_records, payload):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, metadata):
        calls.append(True)

    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument, match="Dictionary keys must be strings"):
            create_ticket("Support", payload)
    assert not calls


def test_safe_string_dictionary_key_remains_supported(trusted_records):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, metadata):
        calls.append(metadata["category"])
        return "created"

    with resolved_scope(identity()):
        assert create_ticket("Support", {"category": "general"}) == "created"
    assert calls == ["general"]


def test_non_identity_defaults_continue_to_work(trusted_records):
    calls = []

    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    def create_ticket(title, priority="normal"):
        calls.append(priority)
        return priority

    with resolved_scope(identity()):
        assert create_ticket("Support") == "normal"
    assert calls == ["normal"]


def test_untrusted_employee_id_argument_does_not_override_owner(trusted_records):
    calls = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ, resource_id_arg="expense_id")
    def lookup(expense_id, employee_id):
        calls.append(True)
        return expense_id

    with resolved_scope(identity()):
        with pytest.raises(UntrustedIdentityArgument):
            lookup("EXP-OTHER", employee_id="EMP-0001")
    assert not calls


def test_tool_guard_supports_async_operations(trusted_records, monkeypatch):
    calls = []
    engine_calls = []
    real_authorize = guard.authorize
    monkeypatch.setattr(guard, "authorize", lambda request: (engine_calls.append(request), real_authorize(request))[1])

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    async def tool(resource_id):
        calls.append(resource_id)
        return "done"

    with resolved_scope(identity()):
        assert asyncio.run(tool("EXP-OWN")) == "done"
    assert calls == ["EXP-OWN"]
    assert len(engine_calls) == 1


def test_opt_in_context_receives_trusted_identity_and_actual_decision(trusted_records, monkeypatch):
    observed = []
    expected = guard.authorize
    decisions = []
    def spy(request):
        result = expected(request)
        decisions.append(result)
        return result
    monkeypatch.setattr(guard, "authorize", spy)

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def lookup(resource_id, *, _tool_authorization_context=None):
        observed.append(_tool_authorization_context)
        return "ok"

    trusted = identity("MANAGER")
    with resolved_scope(trusted):
        assert lookup("EXP-REPORT") == "ok"
    assert observed[0].identity.employee_id == trusted.employee_id
    assert observed[0].identity.role == trusted.role
    assert observed[0].decision is not decisions[0]
    assert observed[0].decision.model_dump() == decisions[0].model_dump()


def test_context_is_not_caller_controlled_and_mutations_do_not_leak(trusted_records):
    received = []
    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def lookup(resource_id, *, _tool_authorization_context=None):
        received.append(_tool_authorization_context)
        if len(received) == 1:
            _tool_authorization_context.identity.role = ApplicationRole.SYSTEM_ADMIN
            _tool_authorization_context.decision.allowed = False
        return "ok"

    with resolved_scope(identity()):
        lookup("EXP-OWN")
        lookup("EXP-OWN")
        with pytest.raises(UntrustedIdentityArgument):
            lookup("EXP-OWN", _tool_authorization_context={"role": "SYSTEM_ADMIN"})
    assert received[0].identity.role == ApplicationRole.SYSTEM_ADMIN
    assert received[1].identity.role == ApplicationRole.EMPLOYEE


def test_context_absent_on_denial_and_resets_after_exception(trusted_records):
    called = []
    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def lookup(resource_id, *, _tool_authorization_context=None):
        called.append(_tool_authorization_context)
        raise RuntimeError("failed")

    with resolved_scope(identity()):
        with pytest.raises(RuntimeError):
            lookup("EXP-OWN")
        with pytest.raises(ToolAuthorizationDenied):
            lookup("EXP-OTHER")
    assert len(called) == 1 and called[0].decision.allowed


def test_opt_in_context_is_available_to_async_tool_and_resets(trusted_records):
    observed = []
    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    async def lookup(resource_id, *, _tool_authorization_context=None):
        observed.append(_tool_authorization_context.identity.employee_id)
        await asyncio.sleep(0)
        return "ok"
    with resolved_scope(identity()):
        assert asyncio.run(lookup("EXP-OWN")) == "ok"
    assert observed == ["EMP-0001"]


def test_nested_and_concurrent_contexts_do_not_leak(trusted_records):
    seen = []
    @authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None)
    async def create(title, *, _tool_authorization_context=None):
        await asyncio.sleep(0)
        seen.append(_tool_authorization_context.identity.employee_id)
        return "ok"

    async def invoke(employee_id):
        actor = identity(employee_id=employee_id)
        with resolved_scope(actor):
            assert await create("support") == "ok"

    async def run():
        with resolved_scope(identity()):
            assert await create("parent") == "ok"
            with resolved_scope(identity(employee_id="EMP-0003")):
                assert await create("nested") == "ok"
            assert await create("parent-again") == "ok"
            await asyncio.gather(invoke("EMP-0001"), invoke("EMP-0002"))

    asyncio.run(run())
    assert seen == ["EMP-0001", "EMP-0003", "EMP-0001", "EMP-0001", "EMP-0002"]
