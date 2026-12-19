from contextlib import contextmanager
from unittest.mock import patch

import pytest

from app.core.authorization_policy import ResourceType
from app.repositories import authorization_resources
from app.schemas.identity import EmployeeIdentity
from app.schemas.tool_response import ToolResponseStatus
from app.services import authorization
from app.services import expense as expense_service
from app.services import tool_authorization as guard
from app.services.tool_authorization import ToolAuthorizationDenied, trusted_identity_scope
from app.tools.expense import expense_lookup

RECORD = {
    "expense_id": "EXP-2026-0001", "employee_id": "EMP-1001", "employee_name": "Alex Employee",
    "department": "Finance", "expense_date": "2026-01-01", "submission_date": "2026-01-02",
    "expense_category": "Travel", "description": "Business trip", "amount": 1200, "currency": "INR",
    "receipt_submitted": "Yes", "approval_status": "Pending", "reimbursement_status": "Pending",
    "reimbursement_date": None,
}


@contextmanager
def scope(role="EMPLOYEE", status="Active", employee_id="EMP-1001"):
    actor = EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)
    with patch.object(guard, "resolve_simulated_identity", return_value=actor):
        with trusted_identity_scope(employee_id):
            yield


@pytest.fixture
def resource(monkeypatch):
    monkeypatch.setattr(authorization, "get_trusted_resource", lambda _resource, rid: {"expense_id": rid, "employee_id": RECORD["employee_id"], "approval_status": "Pending", "approver_id": "EMP-1002"} if rid == RECORD["expense_id"] else None)
    monkeypatch.setattr(authorization, "get_employee_manager_id", lambda owner: "EMP-2000" if owner == "EMP-1001" else None)
    monkeypatch.setattr(expense_service, "get_expense_record", lambda rid: RECORD if rid == RECORD["expense_id"] else None)


def test_employee_own_expense_lookup(resource):
    with scope():
        response = expense_lookup(RECORD["expense_id"])
    assert response.status is ToolResponseStatus.SUCCESS
    assert response.data["expense_id"] == RECORD["expense_id"]
    assert "approver_id" not in response.data and "audit" not in response.model_dump_json().lower()


def test_manager_direct_report_and_finance_orgwide_allowed(resource):
    with scope("MANAGER", employee_id="EMP-2000"):
        assert expense_lookup(RECORD["expense_id"]).status is ToolResponseStatus.SUCCESS
    with scope("FINANCE_ADMIN", employee_id="EMP-3000"):
        assert expense_lookup(RECORD["expense_id"]).status is ToolResponseStatus.SUCCESS


@pytest.mark.parametrize("role", ["EMPLOYEE", "MANAGER"])
def test_ownership_and_manager_scope_denials(resource, role):
    with scope(role, employee_id="EMP-9999"):
        with pytest.raises(ToolAuthorizationDenied):
            expense_lookup(RECORD["expense_id"])


@pytest.mark.parametrize("role", ["HR_ADMIN", "IT_ADMIN", "SYSTEM_ADMIN"])
def test_other_roles_denied(resource, role):
    with scope(role, employee_id="EMP-3000"):
        with pytest.raises(ToolAuthorizationDenied):
            expense_lookup(RECORD["expense_id"])


def test_status_and_validation(resource):
    assert expense_lookup("bad").status is ToolResponseStatus.VALIDATION_ERROR
    with scope("EMPLOYEE", "Inactive"):
        with pytest.raises(ToolAuthorizationDenied):
            expense_lookup(RECORD["expense_id"])
    with scope("EMPLOYEE", "On Leave"):
        assert expense_lookup(RECORD["expense_id"]).status is ToolResponseStatus.SUCCESS


def test_repository_error_is_sanitized_after_authorization(resource, monkeypatch):
    monkeypatch.setattr(expense_service, "get_expense_record", lambda _rid: (_ for _ in ()).throw(RuntimeError("SQL secret")))
    with scope():
        response = expense_lookup(RECORD["expense_id"])
    assert response.status is ToolResponseStatus.ERROR
    assert "secret" not in response.model_dump_json()


def test_authorization_denial_precedes_business_repository_access(resource, monkeypatch):
    called = []
    monkeypatch.setattr(expense_service, "get_expense_record", lambda _rid: called.append(True))
    with scope("EMPLOYEE", employee_id="EMP-9999"):
        with pytest.raises(ToolAuthorizationDenied):
            expense_lookup(RECORD["expense_id"])
    assert not called


def test_missing_expense_is_denied_by_authorization_before_service(resource):
    with scope():
        with pytest.raises(ToolAuthorizationDenied):
            expense_lookup("EXP-9999-9999")
