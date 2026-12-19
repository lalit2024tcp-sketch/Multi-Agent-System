"""Cross-layer RBAC verification using test-only routes and a temporary SQLite DB."""

import sqlite3
from contextlib import closing
from urllib.parse import quote

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.dependencies import get_current_identity, require_authorization
from app.core.authorization_policy import Operation, ResourceType
from app.core.roles import ApplicationRole
from app.database import connection
from app.schemas.identity import EmployeeIdentity
from app.services.identity_resolution import resolve_simulated_identity
from app.services.tool_authorization import authorized_tool, trusted_identity_scope


@pytest.fixture
def rbac_database(tmp_path, monkeypatch):
    path = tmp_path / "rbac-integration.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE employees (
                employee_id TEXT PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL,
                full_name TEXT NOT NULL, email TEXT NOT NULL, department TEXT NOT NULL,
                job_title TEXT NOT NULL, manager_id TEXT, role TEXT NOT NULL,
                location TEXT NOT NULL, joining_date TEXT NOT NULL, employment_status TEXT NOT NULL
            );
            CREATE TABLE expenses (
                expense_id TEXT PRIMARY KEY, employee_id TEXT NOT NULL, approval_status TEXT NOT NULL,
                approver_id TEXT
            );
            CREATE TABLE tickets (ticket_id TEXT PRIMARY KEY, employee_id TEXT NOT NULL);
            CREATE TABLE approval_records (
                approval_id INTEGER PRIMARY KEY, entity_type TEXT, entity_id TEXT,
                approver_id TEXT, approval_status TEXT
            );
            CREATE TABLE audit_logs (log_id INTEGER PRIMARY KEY, action TEXT NOT NULL);
        """)
        employees = [
            ("EMP-0001", "A", "One", "A One", "a@x", "Engineering", "Engineer", "EMP-0003", "Employee", "Pune", "2020-01-01", "Active"),
            ("EMP-0002", "B", "Two", "B Two", "b@x", "Engineering", "Engineer", "EMP-0003", "Employee", "Pune", "2020-01-01", "Active"),
            ("EMP-0003", "C", "Three", "C Three", "c@x", "Engineering", "Manager", None, "MANAGER", "Pune", "2019-01-01", "Active"),
            ("EMP-0004", "D", "Four", "D Four", "d@x", "Engineering", "Engineer", "EMP-0002", "Employee", "Pune", "2021-01-01", "Active"),
            ("EMP-0005", "E", "Five", "E Five", "e@x", "Engineering", "Engineer", "EMP-0003", "Employee", "Pune", "2021-01-01", "On Leave"),
            ("EMP-0006", "F", "Six", "F Six", "f@x", "Engineering", "Engineer", "EMP-0003", "Employee", "Pune", "2021-01-01", "Inactive"),
            ("EMP-0007", "G", "Seven", "G Seven", "g@x", "HR", "HR Admin", "EMP-0003", "HR_ADMIN", "Pune", "2018-01-01", "Active"),
            ("EMP-0008", "H", "Eight", "H Eight", "h@x", "Finance", "Finance Admin", "EMP-0003", "FINANCE_ADMIN", "Pune", "2018-01-01", "Active"),
            ("EMP-0009", "I", "Nine", "I Nine", "i@x", "IT", "IT Admin", "EMP-0003", "IT_ADMIN", "Pune", "2018-01-01", "Active"),
            ("EMP-0010", "J", "Ten", "J Ten", "j@x", "Operations", "System Admin", None, "SYSTEM_ADMIN", "Pune", "2018-01-01", "Active"),
        ]
        db.executemany("INSERT INTO employees VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", employees)
        db.executemany("INSERT INTO expenses VALUES (?,?,?,?)", [
            ("EXP-OWN", "EMP-0001", "Pending", None),
            ("EXP-DIRECT", "EMP-0002", "Pending", None),
            ("EXP-INDIRECT", "EMP-0004", "Pending", None),
            ("EXP-APPROVED", "EMP-0002", "Approved", "EMP-0003"),
        ])
        db.execute("INSERT INTO tickets VALUES ('TKT-OWN', 'EMP-0001')")
        db.commit()
    url = "sqlite:///" + quote(path.as_posix(), safe="/:\\")
    monkeypatch.setattr(connection, "get_settings", lambda: type("Settings", (), {"database_url": url})())
    return path


@pytest.mark.parametrize("employee_id,role,status", [
    ("EMP-0001", ApplicationRole.EMPLOYEE, "Active"),
    ("EMP-0003", ApplicationRole.MANAGER, "Active"),
    ("EMP-0007", ApplicationRole.HR_ADMIN, "Active"),
    ("EMP-0008", ApplicationRole.FINANCE_ADMIN, "Active"),
    ("EMP-0009", ApplicationRole.IT_ADMIN, "Active"),
    ("EMP-0010", ApplicationRole.SYSTEM_ADMIN, "Active"),
    ("EMP-0005", ApplicationRole.EMPLOYEE, "On Leave"),
    ("EMP-0006", ApplicationRole.EMPLOYEE, "Inactive"),
])
def test_database_resolution_preserves_roles_and_each_status(rbac_database, employee_id, role, status):
    identity = resolve_simulated_identity(employee_id)
    assert identity.role is role
    assert identity.employment_status == status


def build_integrated_expense_app(executions):
    app = FastAPI()
    endpoint_executions = []

    @authorized_tool(ResourceType.EXPENSE, Operation.READ)
    def expense_tool(resource_id):
        executions.append(resource_id)
        return {"expense_id": resource_id}

    @authorized_tool(ResourceType.EXPENSE, Operation.APPROVE)
    def approve_expense_tool(resource_id):
        executions.append(f"approved:{resource_id}")
        return {"expense_id": resource_id, "decision": "approved"}

    @app.get("/protected/expenses/{resource_id}")
    def protected_expense(
        resource_id: str,
        identity: EmployeeIdentity = Depends(get_current_identity),
        decision=Depends(require_authorization(ResourceType.EXPENSE, Operation.READ)),
    ):
        with trusted_identity_scope(identity.employee_id):
            endpoint_executions.append(resource_id)
            return {"decision": decision.outcome.value, "result": expense_tool(resource_id)}

    @app.post("/protected/expenses/{resource_id}/approval")
    def protected_expense_approval(
        resource_id: str,
        identity: EmployeeIdentity = Depends(get_current_identity),
        decision=Depends(require_authorization(ResourceType.EXPENSE, Operation.APPROVE)),
    ):
        with trusted_identity_scope(identity.employee_id):
            endpoint_executions.append(f"approve:{resource_id}")
            return {"decision": decision.outcome.value, "result": approve_expense_tool(resource_id)}

    app.state.endpoint_executions = endpoint_executions
    return app


def test_end_to_end_api_tool_resource_authorization(rbac_database):
    executions = []
    app = build_integrated_expense_app(executions)
    with TestClient(app) as client:
        own = client.get("/protected/expenses/EXP-OWN", headers={"X-Simulated-Employee-ID": "EMP-0001", "X-Role": "FINANCE_ADMIN"})
        assert own.status_code == 200 and own.json()["decision"] == "ALLOW"
        assert own.json()["result"]["expense_id"] == "EXP-OWN"

        other = client.get("/protected/expenses/EXP-DIRECT", headers={"X-Simulated-Employee-ID": "EMP-0001"})
        assert other.status_code == 403
        inactive = client.get("/protected/expenses/EXP-OWN", headers={"X-Simulated-Employee-ID": "EMP-0006"})
        assert inactive.status_code == 403
        active_manager = client.post("/protected/expenses/EXP-DIRECT/approval", headers={"X-Simulated-Employee-ID": "EMP-0003", "X-Role": "EMPLOYEE"})
        assert active_manager.status_code == 200
        assert active_manager.json()["result"]["decision"] == "approved"
        on_leave_write = client.post("/protected/expenses/EXP-OWN/approval", headers={"X-Simulated-Employee-ID": "EMP-0005", "X-Role": "FINANCE_ADMIN"})
        assert on_leave_write.status_code == 403
        assert "On Leave" in on_leave_write.json()["detail"]
        spoofed_role = client.post("/protected/expenses/EXP-DIRECT/approval", headers={"X-Simulated-Employee-ID": "EMP-0001", "X-Role": "FINANCE_ADMIN"})
        assert spoofed_role.status_code == 403
    assert executions == ["EXP-OWN", "approved:EXP-DIRECT"]
    assert app.state.endpoint_executions == ["EXP-OWN", "approve:EXP-DIRECT"]


def test_manager_direct_indirect_and_expense_approval_policy(rbac_database):
    from app.schemas.authorization import AuthorizationRequest
    from app.services.authorization import authorize

    manager = resolve_simulated_identity("EMP-0003")
    direct = authorize(AuthorizationRequest(identity=manager, resource="expense", operation="approve", resource_id="EXP-DIRECT"))
    indirect = authorize(AuthorizationRequest(identity=manager, resource="expense", operation="approve", resource_id="EXP-INDIRECT"))
    approved = authorize(AuthorizationRequest(identity=manager, resource="expense", operation="approve", resource_id="EXP-APPROVED"))
    assert direct.allowed
    assert not indirect.allowed and indirect.reason_code.value == "OUTSIDE_MANAGER_SCOPE"
    assert not approved.allowed and approved.reason_code.value == "RESOURCE_STATE_NOT_ELIGIBLE"


def test_public_health_and_identity_selection_contract_unchanged(rbac_database):
    from app.main import app
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        identity_response = client.post("/identity/simulated", json={"employee_id": "EMP-0001", "role": "SYSTEM_ADMIN"})
        assert identity_response.status_code == 422
        resolved = client.post("/identity/simulated", json={"employee_id": "EMP-0001"})
        assert resolved.status_code == 200 and resolved.json()["identity"]["role"] == "EMPLOYEE"
