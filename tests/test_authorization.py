import pytest

from app.core.authorization_policy import Operation, ResourceType
from app.core.roles import ApplicationRole
from app.repositories import authorization_resources as resources
from app.schemas.authorization import AuthorizationReason, AuthorizationRequest
from app.schemas.identity import EmployeeIdentity
from app.services import authorization as auth_service
from app.services.authorization import authorize


def ident(role="EMPLOYEE", status="Active", employee_id="EMP-0001"):
    return EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)


def request(identity=None, resource=ResourceType.EXPENSE, operation=Operation.READ, rid="EXP-1", fields=None):
    return AuthorizationRequest(identity=identity or ident(), resource=resource, operation=operation, resource_id=rid, fields=fields)


@pytest.fixture
def records(monkeypatch):
    data = {
        (ResourceType.EXPENSE, "EXP-1"): {"employee_id": "EMP-0001", "approval_status": "Pending"},
        (ResourceType.EXPENSE, "EXP-2"): {"employee_id": "EMP-0002", "approval_status": "Approved"},
        (ResourceType.EXPENSE, "EXP-3"): {"employee_id": "EMP-0003", "approval_status": "Pending"},
        (ResourceType.EXPENSE, "EXP-4"): {"employee_id": "EMP-0002", "approval_status": "Pending"},
        (ResourceType.TICKET, "TKT-1"): {"employee_id": "EMP-0001"},
        (ResourceType.EMPLOYEE_PROFILE, "EMP-0002"): {
            "employee_id": "EMP-0002", "full_name": "Report Person", "department": "IT",
            "job_title": "Engineer", "manager_id": "EMP-0001", "employment_status": "Active",
            "email": "hidden@example.test", "location": "Pune", "joining_date": "2020-01-01", "role": "Employee",
            "first_name": "Report", "last_name": "Person",
        },
        (ResourceType.EMPLOYEE_PROFILE, "EMP-0001"): {
            "employee_id": "EMP-0001", "full_name": "Actor Person", "department": "IT",
            "job_title": "Engineer", "manager_id": None, "employment_status": "Active",
            "email": "actor@example.test", "location": "Pune", "joining_date": "2020-01-01", "role": "Employee",
            "first_name": "Actor", "last_name": "Person",
        },
        (ResourceType.EMPLOYEE_PROFILE, "EMP-0003"): {
            "employee_id": "EMP-0003", "full_name": "Other Person", "department": "IT",
            "job_title": "Engineer", "manager_id": "EMP-0002", "employment_status": "Active",
            "email": "hidden@example.test", "location": "Pune", "joining_date": "2020-01-01", "role": "Employee",
            "first_name": "Other", "last_name": "Person",
        },
    }
    monkeypatch.setattr(auth_service, "get_trusted_resource", lambda res, rid: data.get((res, rid)))
    monkeypatch.setattr(auth_service, "get_employee_manager_id", lambda eid: {"EMP-0002": "EMP-0001", "EMP-0003": "EMP-0002"}.get(eid))


def test_employee_own_and_other_expense(records):
    assert authorize(request()).allowed
    d = authorize(request(rid="EXP-2"))
    assert not d.allowed and d.reason_code is AuthorizationReason.OWNERSHIP_REQUIRED


def test_manager_direct_indirect_and_nonreport(records):
    manager = ident("MANAGER")
    allowed = authorize(request(manager, rid="EXP-2"))
    assert allowed.allowed
    indirect = authorize(request(manager, rid="EXP-3"))
    assert not indirect.allowed and indirect.reason_code is AuthorizationReason.OUTSIDE_MANAGER_SCOPE


def test_expense_approval_scope_state_and_self_approval(records):
    manager = ident("MANAGER")
    assert authorize(request(manager, operation=Operation.APPROVE, rid="EXP-4")).allowed
    own = authorize(request(manager, operation=Operation.APPROVE, rid="EXP-1"))
    assert not own.allowed and own.reason_code is AuthorizationReason.SELF_APPROVAL_PROHIBITED
    old = authorize(request(manager, operation=Operation.REJECT, rid="EXP-2"))
    assert not old.allowed and old.reason_code is AuthorizationReason.RESOURCE_STATE_NOT_ELIGIBLE
    outside = authorize(request(manager, operation=Operation.APPROVE, rid="EXP-3"))
    assert not outside.allowed and outside.reason_code is AuthorizationReason.OUTSIDE_MANAGER_SCOPE


@pytest.mark.parametrize("operation", [Operation.REVIEW, Operation.VERIFY])
def test_manager_cannot_review_or_verify_expenses(records, operation):
    decision = authorize(request(ident("MANAGER"), operation=operation, rid="EXP-2"))
    assert not decision.allowed and decision.reason_code is AuthorizationReason.POLICY_NOT_GRANTED


@pytest.mark.parametrize("role", list(ApplicationRole))
def test_approval_resource_is_pending_policy_for_every_role(records, role):
    decision = authorize(request(ident(role), ResourceType.APPROVAL, Operation.READ, "1"))
    assert not decision.allowed and decision.reason_code is AuthorizationReason.PENDING_POLICY_DECISION


@pytest.mark.parametrize("role", ["EMPLOYEE", "MANAGER"])
def test_active_employee_and_manager_can_authorize_ticket_creation(records, role):
    decision = authorize(request(ident(role), ResourceType.TICKET, Operation.CREATE, None))
    assert decision.allowed and decision.reason_code is AuthorizationReason.ALLOWED


@pytest.mark.parametrize("status", ["On Leave", "Inactive"])
def test_non_active_employee_cannot_authorize_ticket_creation(records, status):
    decision = authorize(request(ident("EMPLOYEE", status), ResourceType.TICKET, Operation.CREATE, None))
    assert not decision.allowed


def test_ticket_creation_does_not_allow_existing_id_or_management_grants(records):
    existing = authorize(request(ident(), ResourceType.TICKET, Operation.CREATE, "TKT-1"))
    assert not existing.allowed and existing.reason_code is AuthorizationReason.RESOURCE_CONTEXT_UNAVAILABLE
    update = authorize(request(ident("IT_ADMIN"), ResourceType.TICKET, Operation.CREATE, None))
    assert not update.allowed


def test_finance_hr_it_and_system_admin_boundaries(records):
    assert authorize(request(ident("FINANCE_ADMIN"))).allowed
    d = authorize(request(ident("FINANCE_ADMIN"), ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0002", ["email"]))
    assert not d.allowed
    assert authorize(request(ident("HR_ADMIN"), ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0002", ["email", "role"])).allowed
    update = authorize(request(ident("HR_ADMIN"), ResourceType.EMPLOYEE_PROFILE, Operation.CREATE, "EMP-0002"))
    assert not update.allowed
    assert authorize(request(ident("IT_ADMIN"), ResourceType.TICKET, Operation.READ, "TKT-1")).allowed
    assert not authorize(request(ident("IT_ADMIN"), ResourceType.EXPENSE, Operation.READ, "EXP-1")).allowed
    assert not authorize(request(ident("SYSTEM_ADMIN"), ResourceType.TICKET, Operation.READ, "TKT-1")).allowed


def test_employee_profile_field_allowlists_and_pending_self_policy(records):
    manager = ident("MANAGER")
    ok = authorize(request(manager, ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0002", ["employee_id", "department", "employment_status"]))
    assert ok.allowed
    forbidden = authorize(request(manager, ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0002", ["email"]))
    assert not forbidden.allowed and forbidden.reason_code is AuthorizationReason.FIELD_NOT_PERMITTED
    self_profile = authorize(request(ident(), ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0001", ["department"]))
    assert not self_profile.allowed and self_profile.reason_code is AuthorizationReason.FIELD_POLICY_PENDING


@pytest.mark.parametrize("field", ["first_name", "last_name"])
def test_hr_admin_can_read_name_fields_but_manager_cannot(records, field):
    assert authorize(request(ident("HR_ADMIN"), ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0002", [field])).allowed
    denied = authorize(request(ident("MANAGER"), ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0002", [field]))
    assert not denied.allowed and denied.reason_code is AuthorizationReason.FIELD_NOT_PERMITTED


def test_hr_admin_can_read_all_employee_profile_fields(records):
    fields = ["employee_id", "first_name", "last_name", "full_name", "department", "job_title", "manager_id", "employment_status", "email", "location", "joining_date", "role"]
    assert authorize(request(ident("HR_ADMIN"), ResourceType.EMPLOYEE_PROFILE, Operation.READ, "EMP-0002", fields)).allowed


def test_status_policy_and_general_reads(records):
    on_leave = ident(status="On Leave")
    assert authorize(request(on_leave, ResourceType.POLICY, Operation.SEARCH, None)).allowed
    assert authorize(request(on_leave, ResourceType.EXPENSE, Operation.READ, "EXP-1")).allowed
    write = authorize(request(on_leave, ResourceType.TICKET, Operation.CREATE, None))
    assert not write.allowed and write.reason_code is AuthorizationReason.ON_LEAVE_RESTRICTED
    inactive = authorize(request(ident(status="Inactive"), ResourceType.POLICY, Operation.SEARCH, None))
    assert not inactive.allowed and inactive.reason_code is AuthorizationReason.INACTIVE_EMPLOYEE


def test_pending_cases_unknowns_and_missing_context(records):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        AuthorizationRequest(identity={"employee_id": "EMP-0001", "role": "BOGUS", "employment_status": "Active"}, resource="expense", operation="read")
    pending = authorize(request(ident("EMPLOYEE"), ResourceType.APPROVAL, Operation.READ, "1"))
    assert not pending.allowed and pending.reason_code is AuthorizationReason.PENDING_POLICY_DECISION
    missing = authorize(request(ident("FINANCE_ADMIN"), ResourceType.EXPENSE, Operation.READ, None))
    assert not missing.allowed and missing.reason_code is AuthorizationReason.RESOURCE_CONTEXT_UNAVAILABLE
    unsupported = authorize(request(ident(), ResourceType.EXPENSE, Operation.CREATE, None))
    assert not unsupported.allowed and unsupported.reason_code is AuthorizationReason.POLICY_NOT_GRANTED


def test_caller_cannot_supply_owner_or_relationship(records):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        AuthorizationRequest.model_validate({
            "identity": ident().model_dump(), "resource": "expense", "operation": "read",
            "resource_id": "EXP-2", "employee_id": "EMP-0001", "manager_id": "EMP-0001",
        })
    result = authorize(request(rid="EXP-2"))
    assert not result.allowed and result.reason_code is AuthorizationReason.OWNERSHIP_REQUIRED


@pytest.mark.parametrize("resource, resource_id", [
    (ResourceType.EXPENSE, "EXP-1"), (ResourceType.TICKET, "TKT-1"),
])
def test_expense_and_ticket_lookup_failures_fail_closed(records, monkeypatch, resource, resource_id):
    from app.services import authorization as service

    def fail_lookup(*_args, **_kwargs):
        raise RuntimeError("sensitive database path and SQL")

    monkeypatch.setattr(service, "get_trusted_resource", fail_lookup)
    decision = authorize(request(ident("FINANCE_ADMIN") if resource is ResourceType.EXPENSE else ident(), resource, Operation.READ, resource_id))
    assert not decision.allowed
    assert decision.outcome.value == "DENY"
    assert decision.reason_code is AuthorizationReason.LOOKUP_FAILURE
    assert "sensitive" not in decision.explanation and "SQL" not in decision.explanation


@pytest.mark.parametrize("resource, resource_id", [
    (ResourceType.EXPENSE, "EXP-missing"), (ResourceType.TICKET, "TKT-missing"),
])
def test_missing_expense_and_ticket_behavior_unchanged(records, resource, resource_id):
    decision = authorize(request(ident("FINANCE_ADMIN") if resource is ResourceType.EXPENSE else ident(), resource, Operation.READ, resource_id))
    assert not decision.allowed
    assert decision.reason_code is AuthorizationReason.RESOURCE_NOT_FOUND
