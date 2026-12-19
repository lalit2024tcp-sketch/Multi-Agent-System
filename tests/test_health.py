"""Tests for application liveness and its response schema."""

import logging
import os
import sqlite3
import subprocess
import sys
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.main import app
from app.schemas.health import HealthResponse


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch):
    for key in tuple(os.environ):
        if key.upper().startswith("ACME_"):
            monkeypatch.delenv(key)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    monkeypatch.setenv("ACME_APP_NAME", "Test Workflow API")
    monkeypatch.setenv("ACME_APP_VERSION", "1.2.3")
    monkeypatch.setenv("ACME_ENVIRONMENT", "testing")
    get_settings.cache_clear()
    logger = logging.getLogger("app")
    handlers = list(logger.handlers)
    level, propagate = logger.level, logger.propagate
    for handler in handlers:
        logger.removeHandler(handler)
    openapi_schema = app.openapi_schema
    yield
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    for handler in handlers:
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = propagate
    app.openapi_schema = openapi_schema
    get_settings.cache_clear()


def test_health_response():
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "app_name": "Test Workflow API",
        "app_version": "1.2.3",
        "environment": "testing",
    }
    assert HealthResponse.model_validate(response.json()).status == "ok"


@pytest.mark.parametrize(
    "override",
    [{"status": "down"}, {"app_name": ""}, {"app_version": " "}, {"environment": "staging"}],
)
def test_invalid_health_response(override):
    data = {"status": "ok", "app_name": "API", "app_version": "1", "environment": "development"}
    with pytest.raises(ValidationError):
        HealthResponse.model_validate(data | override)


def test_openapi_documents_health():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/health"]["get"]
    assert operation["description"]
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/HealthResponse"
    }
    model = schema["components"]["schemas"]["HealthResponse"]
    assert set(model["required"]) == {"status", "app_name", "app_version", "environment"}


def test_health_and_startup_do_not_connect_to_sqlite(monkeypatch):
    connect = Mock(side_effect=AssertionError("Unexpected SQLite connection"))
    monkeypatch.setattr(sqlite3, "connect", connect)
    import app.main as main

    setup = Mock(wraps=main.setup_logging)
    monkeypatch.setattr(main, "setup_logging", setup)
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
    setup.assert_called_once()
    connect.assert_not_called()


def test_application_import_does_not_connect():
    script = (
        "import sqlite3; "
        "sqlite3.connect = lambda *a, **k: (_ for _ in ()).throw(AssertionError('connected')); "
        "import app.main"
    )
    subprocess.run([sys.executable, "-B", "-c", script], check=True)
