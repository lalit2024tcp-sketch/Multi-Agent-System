from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api import dependencies
from app.core.authorization_policy import Operation, ResourceType
from app.core.roles import ApplicationRole
from app.schemas.identity import EmployeeIdentity
from app.services.identity_resolution import (
    EmployeeNotFound, IdentityLookupFailure, InvalidEmployeeId, InvalidEmployeeRecord,
)
from app.services import authorization as authorization_service


def demo_identity(role=ApplicationRole.EMPLOYEE, status="Active", employee_id="EMP-0001"):
    return EmployeeIdentity(employee_id=employee_id, role=role, employment_status=status)


def test_identity_dependency_header_and_safe_error_mapping(monkeypatch):
    monkeypatch.setattr(dependencies, "resolve_simulated_identity", lambda value: demo_identity(employee_id=value))
    app = FastAPI()
    @app.get("/who")
    def who(identity=Depends(dependencies.get_current_identity)):
        return identity.model_dump(mode="json")

    with TestClient(app) as client:
        assert client.get("/who").status_code == 401
        valid = client.get("/who", headers={"X-Simulated-Employee-ID": "EMP-0042", "X-Role": "SYSTEM_ADMIN"})
        assert valid.status_code == 200 and valid.json()["employee_id"] == "EMP-0042"
        assert valid.json()["role"] == "EMPLOYEE"


def test_identity_dependency_maps_resolution_failures(monkeypatch):
    app = FastAPI()
    @app.get("/who")
    def who(identity=Depends(dependencies.get_current_identity)):
        return identity.model_dump(mode="json")

    failures = [
        (InvalidEmployeeId("private details"), 422),
        (EmployeeNotFound("private details"), 404),
        (InvalidEmployeeRecord("private details"), 422),
        (IdentityLookupFailure("private details"), 503),
    ]
    with TestClient(app) as client:
        for error, expected in failures:
            def fail(_):
                raise error
            monkeypatch.setattr(dependencies, "resolve_simulated_identity", fail)
            response = client.get("/who", headers={"X-Simulated-Employee-ID": "EMP-0001"})
            assert response.status_code == expected
            assert "private" not in response.text


def build_protected_app(resource, operation, endpoint_counter):
    app = FastAPI()
    dependency = dependencies.require_authorization(resource, operation)

    @app.get("/protected/{resource_id}")
    def protected(resource_id: str, decision=Depends(dependency)):
        endpoint_counter["called"] += 1
        return {"allowed": decision.allowed}

    return app


def test_authorized_request_reaches_protected_endpoint(monkeypatch):
    monkeypatch.setattr(dependencies, "resolve_simulated_identity", lambda _: demo_identity())
    monkeypatch.setattr(authorization_service, "get_trusted_resource", lambda *_: {"employee_id": "EMP-0001", "approval_status": "Pending"})
    count = {"called": 0}
    with TestClient(build_protected_app(ResourceType.EXPENSE, Operation.READ, count)) as client:
        response = client.get("/protected/EXP-1", headers={"X-Simulated-Employee-ID": "EMP-0001"})
    assert response.status_code == 200 and count["called"] == 1


def test_denial_prevents_endpoint_execution_and_client_cannot_override_context(monkeypatch):
    monkeypatch.setattr(dependencies, "resolve_simulated_identity", lambda _: demo_identity())
    monkeypatch.setattr(authorization_service, "get_trusted_resource", lambda *_: {"employee_id": "EMP-9999", "approval_status": "Pending"})
    count = {"called": 0}
    app = build_protected_app(ResourceType.EXPENSE, Operation.READ, count)
    with TestClient(app) as client:
        response = client.get("/protected/EXP-1?employee_id=EMP-9999&role=FINANCE_ADMIN&employment_status=Active", headers={"X-Simulated-Employee-ID": "EMP-0001", "X-Role": "FINANCE_ADMIN"})
    assert response.status_code == 403 and count["called"] == 0


def test_api_status_scope_boundaries_and_pending_approval(monkeypatch):
    monkeypatch.setattr(authorization_service, "get_trusted_resource", lambda resource, rid: {
        "employee_id": "EMP-0002", "approval_status": "Pending",
    })
    monkeypatch.setattr(authorization_service, "get_employee_manager_id", lambda employee_id: "EMP-0001")
    monkeypatch.setattr(authorization_service, "get_employee_manager_id", lambda employee_id: "EMP-0001")
    for identity, resource, operation, expected in [
        (demo_identity(status="Inactive"), ResourceType.TICKET, Operation.READ, 403),
        (demo_identity(status="On Leave"), ResourceType.TICKET, Operation.CREATE, 403),
        (demo_identity(ApplicationRole.MANAGER), ResourceType.EXPENSE, Operation.READ, 200),
        (demo_identity(ApplicationRole.FINANCE_ADMIN), ResourceType.TICKET, Operation.READ, 403),
        (demo_identity(), ResourceType.APPROVAL, Operation.READ, 403),
    ]:
        monkeypatch.setattr(dependencies, "resolve_simulated_identity", lambda _, value=identity: value)
        count = {"called": 0}
        app = build_protected_app(resource, operation, count)
        with TestClient(app) as client:
            response = client.get("/protected/ITEM-1", headers={"X-Simulated-Employee-ID": "EMP-0001"})
        assert response.status_code == expected
        assert count["called"] == (1 if expected == 200 else 0)


def test_resource_lookup_failure_maps_to_503(monkeypatch):
    monkeypatch.setattr(dependencies, "resolve_simulated_identity", lambda _: demo_identity(ApplicationRole.FINANCE_ADMIN))
    def failure(*_):
        raise RuntimeError("secret SQL/database path")
    monkeypatch.setattr(authorization_service, "get_trusted_resource", failure)
    count = {"called": 0}
    with TestClient(build_protected_app(ResourceType.EXPENSE, Operation.READ, count)) as client:
        response = client.get("/protected/EXP-1", headers={"X-Simulated-Employee-ID": "EMP-0001"})
    assert response.status_code == 503 and count["called"] == 0
    assert "secret" not in response.text


def test_missing_resource_context_denied_and_health_remains_public(monkeypatch):
    monkeypatch.setattr(dependencies, "resolve_simulated_identity", lambda _: demo_identity(ApplicationRole.FINANCE_ADMIN))
    count = {"called": 0}
    app = FastAPI()
    app.get("/health")(lambda: {"status": "ok"})
    dependency = dependencies.require_authorization(ResourceType.EXPENSE, Operation.READ)
    @app.get("/protected")
    def protected(decision=Depends(dependency)):
        count["called"] += 1
        return {"allowed": decision.allowed}
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        response = client.get("/protected", headers={"X-Simulated-Employee-ID": "EMP-0001"})
    assert response.status_code == 403 and count["called"] == 0
