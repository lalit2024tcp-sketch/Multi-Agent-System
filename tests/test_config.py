"""Tests for centralized settings."""

import os

import pytest
from pydantic import ValidationError

from app.core.config import Settings, get_settings


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    for key in tuple(os.environ):
        if key.upper().startswith("ACME_"):
            monkeypatch.delenv(key)
    # Never read the developer's project .env during tests.
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_defaults():
    settings = Settings()
    assert settings.app_name == "Acme Technologies Workflow API"
    assert settings.app_version == "0.1.0"
    assert settings.environment == "development"
    assert settings.database_url == "sqlite:///database/app.db"


def test_environment_overrides_defaults(monkeypatch):
    monkeypatch.setenv("acme_app_name", "Test API")
    assert Settings().app_name == "Test API"


def test_environment_overrides_dotenv(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("ACME_APP_NAME=File API\nACME_ENVIRONMENT=testing\n", encoding="utf-8")
    assert Settings(_env_file=env_file).app_name == "File API"
    monkeypatch.setenv("ACME_APP_NAME", "Environment API")
    settings = Settings(_env_file=env_file)
    assert settings.app_name == "Environment API"
    assert settings.environment == "testing"


@pytest.mark.parametrize("environment", ["development", "testing", "production"])
def test_supported_environments(environment):
    assert Settings(environment=environment).environment == environment


def test_invalid_environment_is_rejected():
    with pytest.raises(ValidationError):
        Settings(environment="staging")


@pytest.mark.parametrize("field", ["app_name", "app_version", "database_url"])
@pytest.mark.parametrize("value", ["", "   "])
def test_required_settings_cannot_be_empty(field, value):
    with pytest.raises(ValidationError):
        Settings(**{field: value})


@pytest.mark.parametrize("value", ["postgresql://example/db", "sqlite:///", "not-a-url"])
def test_invalid_database_url_is_rejected(value):
    with pytest.raises(ValidationError):
        Settings(database_url=value)


def test_cached_accessor():
    assert get_settings() is get_settings()


def test_validation_message_omits_input():
    with pytest.raises(ValidationError) as exc:
        Settings(database_url="invalid-sensitive-value", environment="sensitive-value")
    assert "sensitive-value" not in str(exc.value)
