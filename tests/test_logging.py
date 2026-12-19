"""Tests for application logging."""

import logging
import os
import re
import sqlite3
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import setup_logging


@pytest.fixture(autouse=True)
def isolated_logging(monkeypatch):
    for key in tuple(os.environ):
        if key.upper().startswith("ACME_"):
            monkeypatch.delenv(key)
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    logger = logging.getLogger("app")
    handlers = list(logger.handlers)
    level, propagate = logger.level, logger.propagate
    for handler in handlers:
        logger.removeHandler(handler)
    yield logger
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    for handler in handlers:
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = propagate


@pytest.mark.parametrize(
    ("environment", "level"),
    [("development", logging.DEBUG), ("testing", logging.WARNING), ("production", logging.INFO)],
)
def test_environment_levels(isolated_logging, environment, level):
    setup_logging(Settings(environment=environment))
    assert isolated_logging.level == level
    assert isolated_logging.handlers[0].level == level


def test_setup_is_idempotent(isolated_logging):
    setup_logging(Settings(environment="development"))
    handlers = list(isolated_logging.handlers)
    setup_logging(Settings(environment="production"))
    assert len(handlers) == 1
    assert isolated_logging.handlers == handlers
    assert isolated_logging.level == logging.INFO


def test_format_and_exception(capsys):
    setup_logging(Settings(environment="development"))
    logger = logging.getLogger("app.example")
    logger.info("Example message")
    try:
        raise ValueError("Example error")
    except ValueError:
        logger.exception("Example exception")
    output = capsys.readouterr().err
    assert re.search(r"\d{4}-\d{2}-\d{2} .* \| INFO \| app\.example \| Example message", output)
    assert "Traceback" in output
    assert "ValueError: Example error" in output


def test_setup_does_not_connect_to_database(monkeypatch):
    connect = Mock(side_effect=AssertionError("Unexpected SQLite connection"))
    monkeypatch.setattr(sqlite3, "connect", connect)
    setup_logging(Settings(environment="testing"))
    connect.assert_not_called()


def test_application_startup_configures_logging(monkeypatch, isolated_logging):
    import app.core.logging as app_logging
    from app.main import app

    monkeypatch.setattr(app_logging, "get_settings", lambda: Settings(environment="testing"))
    with TestClient(app):
        assert isolated_logging.level == logging.WARNING
        assert len(isolated_logging.handlers) == 1
