from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app.core.authorization_policy import ResourceType
from app.repositories import authorization_resources
from app.repositories import employees
from app.schemas.identity import EmployeeIdentity
from app.schemas.tool_response import ToolResponseStatus
from app.services import authorization
from app.services import tool_authorization as guard
from app.services.tool_authorization import ToolAuthorizationDenied, trusted_identity_scope
from app.tools.employee import employee_lookup

PROFILE = {
    "employee_id": "EMP-0002", "first_name": "Sam", "last_name": "Report", "full_name": "Sam Report",
    "email": "sam@example.test", "department": "IT", "job_title": "Engineer", "manager_id": "EMP-0001",
    "employment_status": "Active", "role": "EMPLOYEE", "location": "Pune", "joining_date": "2020-01-01",
}


@contextmanager
def scope(role="HR_ADMIN", status="Active", employee_id="EMP-0009"):
    identity = EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)
    with patch.object(guard, "resolve_simulated_identity", return_value=identity):
        with trusted_identity_scope(employee_id):
            yield


@pytest.fixture
def records(monkeypatch):
    profiles = {
        "EMP-0001": {**PROFILE, "employee_id": "EMP-0001", "manager_id": None},
        "EMP-0002": PROFILE,
        "EMP-0003": {**PROFILE, "employee_id": "EMP-0003", "manager_id": "EMP-0002"},
    }
    monkeypatch.setattr(authorization, "get_trusted_resource", lambda r, rid: profiles.get(rid))
    monkeypatch.setattr(authorization, "get_employee_manager_id", lambda emp: profiles.get(emp, {}).get("manager_id"))
    monkeypatch.setattr(employees, "get_trusted_resource", lambda r, rid: profiles.get(rid))


def test_hr_admin_gets_all_real_fields_including_given_and_family_name(records, monkeypatch):
    monkeypatch.setattr(employees, "get_trusted_resource", lambda r, rid: PROFILE)
    with scope():
        result = employee_lookup("EMP-0002")
    assert result.status is ToolResponseStatus.SUCCESS
    assert result.data == PROFILE
    assert "password" not in result.model_dump_json().lower()


def test_manager_direct_report_gets_exact_six_fields(records):
    with scope("MANAGER", employee_id="EMP-0001"):
        result = employee_lookup("EMP-0002")
    assert result.status is ToolResponseStatus.SUCCESS
    assert set(result.data) == {"employee_id", "full_name", "department", "job_title", "manager_id", "employment_status"}


@pytest.mark.parametrize("role", ["EMPLOYEE", "FINANCE_ADMIN", "IT_ADMIN", "SYSTEM_ADMIN"])
def test_roles_without_profile_grant_are_denied(records, role):
    with scope(role, employee_id="EMP-0001"):
        with pytest.raises(ToolAuthorizationDenied):
            employee_lookup("EMP-0002")


@pytest.mark.parametrize("role,target", [("MANAGER", "EMP-0001"), ("MANAGER", "EMP-0003")])
def test_manager_self_and_out_of_scope_are_denied(records, role, target):
    with scope(role, employee_id="EMP-0001"):
        with pytest.raises(ToolAuthorizationDenied):
            employee_lookup(target)


def test_on_leave_and_inactive_admin_lookup_denied(records):
    with scope("HR_ADMIN", "On Leave"):
        with pytest.raises(ToolAuthorizationDenied):
            employee_lookup("EMP-0002")
    with scope("HR_ADMIN", "Inactive"):
        with pytest.raises(ToolAuthorizationDenied):
            employee_lookup("EMP-0002")


def test_invalid_and_missing_employee_responses_are_safe(records):
    with scope():
        invalid = employee_lookup("bad")
        with pytest.raises(ToolAuthorizationDenied):
            employee_lookup("EMP-9999")
    assert invalid.status is ToolResponseStatus.VALIDATION_ERROR


def test_repository_failure_is_sanitized(records, monkeypatch):
    monkeypatch.setattr(employees, "get_trusted_resource", lambda *a: (_ for _ in ()).throw(RuntimeError("SELECT secret")))
    with scope():
        response = employee_lookup("EMP-0002")
    assert response.status is ToolResponseStatus.ERROR
    assert "secret" not in response.model_dump_json()


def test_tool_rejects_spoofed_identity_arguments(records):
    with scope("MANAGER", employee_id="EMP-0001"):
        with pytest.raises(TypeError):
            employee_lookup("EMP-0002", role="HR_ADMIN")
