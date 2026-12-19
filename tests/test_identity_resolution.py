import sqlite3
from contextlib import closing
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.api.v1 import identity as identity_api
from app.main import app
from app.repositories import employees
from app.repositories.employees import EmployeeIdentityRecord
from app.services import identity_resolution as resolver
from app.services.identity_resolution import (
    EmployeeNotFound, IdentityLookupFailure, InvalidEmployeeId,
    InvalidEmployeeRecord, resolve_simulated_identity,
)


@pytest.fixture
def employee_db(tmp_path, monkeypatch):
    path = tmp_path / "employees.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE employees (employee_id TEXT PRIMARY KEY, role TEXT, department TEXT, manager_id TEXT, employment_status TEXT)")
        connection.execute("INSERT INTO employees VALUES ('EMP-0001', 'Employee', 'IT', NULL, 'Active')")
        connection.execute("INSERT INTO employees VALUES ('EMP-0002', 'MANAGER', 'HR', 'EMP-0001', 'On Leave')")
        connection.execute("INSERT INTO employees VALUES ('EMP-0003', 'HR_ADMIN', 'HR', 'EMP-0001', 'Inactive')")
        connection.commit()
    url = "sqlite:///" + quote(path.as_posix(), safe="/:\\")
    monkeypatch.setattr("app.database.connection.get_settings", lambda: type("S", (), {"database_url": url})())
    return path


def test_lookup_existing_and_missing_employee(employee_db):
    record = employees.get_employee_identity_record("EMP-0001")
    assert record.employee_id == "EMP-0001" and record.role == "Employee"
    assert employees.get_employee_identity_record("EMP-9999") is None


def test_resolves_only_database_values_and_preserves_all_statuses(employee_db):
    from app.core.roles import ApplicationRole
    for empid, expected_status in [("EMP-0001", "Active"), ("EMP-0002", "On Leave"), ("EMP-0003", "Inactive")]:
        identity = resolve_simulated_identity(empid)
        assert identity.employee_id == empid and identity.employment_status == expected_status
    value = resolve_simulated_identity("EMP-0002")
    assert value.role is ApplicationRole.MANAGER and value.department == "HR" and value.manager_id == "EMP-0001"


def test_invalid_input_missing_employee_bad_role_and_bad_status(employee_db, monkeypatch):
    with pytest.raises(InvalidEmployeeId):
        resolve_simulated_identity("EMP-1")
    with pytest.raises(EmployeeNotFound):
        resolve_simulated_identity("EMP-9999")
    monkeypatch.setattr(resolver, "get_employee_identity_record", lambda _: EmployeeIdentityRecord("EMP-0001", "ROOT", "IT", None, "Active"))
    with pytest.raises(InvalidEmployeeRecord):
        resolve_simulated_identity("EMP-0001")
    monkeypatch.setattr(resolver, "get_employee_identity_record", lambda _: EmployeeIdentityRecord("EMP-0001", "Employee", "IT", None, "Unknown"))
    with pytest.raises(InvalidEmployeeRecord):
        resolve_simulated_identity("EMP-0001")


def test_database_failure_is_controlled(monkeypatch):
    monkeypatch.setattr(resolver, "get_employee_identity_record", lambda _: (_ for _ in ()).throw(sqlite3.OperationalError("secret path")))
    with pytest.raises(IdentityLookupFailure, match="lookup failed"):
        resolve_simulated_identity("EMP-0001")


def test_api_selection_and_errors(employee_db):
    with TestClient(app) as client:
        response = client.post("/identity/simulated", json={"employee_id": "EMP-0001"})
        assert response.status_code == 200
        assert response.json()["identity"]["employment_status"] == "Active"
        assert set(response.json()["identity"]) == {"employee_id", "role", "department", "manager_id", "employment_status"}
        assert client.post("/identity/simulated", json={"employee_id": "EMP-9999"}).status_code == 404
        assert client.post("/identity/simulated", json={"employee_id": "EMP-0001", "role": "SYSTEM_ADMIN"}).status_code == 422
