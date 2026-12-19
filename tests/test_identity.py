import pytest
from pydantic import ValidationError

from app.core.roles import ApplicationRole, normalize_role
from app.schemas.identity import EmployeeIdentity


@pytest.mark.parametrize("role", list(ApplicationRole))
def test_all_canonical_roles_are_normalized(role):
    assert normalize_role(role.value) is role


@pytest.mark.parametrize("source, expected", [
    ("Employee", ApplicationRole.EMPLOYEE), ("employee", ApplicationRole.EMPLOYEE),
    (" MANAGER ", ApplicationRole.MANAGER), ("hr_admin", ApplicationRole.HR_ADMIN),
    ("Finance_Admin", ApplicationRole.FINANCE_ADMIN), ("IT_ADMIN", ApplicationRole.IT_ADMIN),
])
def test_role_normalization(source, expected):
    assert normalize_role(source) is expected


@pytest.mark.parametrize("source", ["", "  ", "UNKNOWN", None])
def test_unknown_or_empty_roles_rejected(source):
    with pytest.raises(ValueError):
        normalize_role(source)


def test_valid_identity_and_optional_fields():
    value = EmployeeIdentity(employee_id=" EMP-1001 ", role="MANAGER", employment_status="Active")
    assert value.employee_id == "EMP-1001"
    assert value.role is ApplicationRole.MANAGER
    assert value.department is None and value.manager_id is None
    assert value.employment_status == "Active"


@pytest.mark.parametrize("employee_id", ["EMP-0001", "EMP-0123", "EMP-3000"])
def test_valid_employee_id_format(employee_id):
    assert EmployeeIdentity(employee_id=employee_id, role="EMPLOYEE", employment_status="Active").employee_id == employee_id


@pytest.mark.parametrize("employee_id", [
    "EMP-1", "EMP-12345", "EMP1234", "emp-0001", "EMP-ABCD", "1234", "", "   ",
])
def test_invalid_employee_id_format(employee_id):
    with pytest.raises(ValidationError):
        EmployeeIdentity(employee_id=employee_id, role="EMPLOYEE", employment_status="Active")


@pytest.mark.parametrize("data", [
    {"role": "EMPLOYEE"}, {"employee_id": " ", "role": "EMPLOYEE"},
    {"employee_id": "EMP-1", "role": "UNKNOWN"},
    {"employee_id": "EMP-1", "role": "EMPLOYEE", "active": "yes"},
    {"employee_id": "EMP-1", "role": "SYSTEM_ADMIN", "password": "secret"},
])
def test_invalid_identity_rejected(data):
    with pytest.raises(ValidationError):
        EmployeeIdentity.model_validate({**data, "employment_status": "Active"})
