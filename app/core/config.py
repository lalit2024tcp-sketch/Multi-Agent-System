"""Centralized application settings."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
NonEmptyString = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Settings(BaseSettings):
    """Application settings loaded from environment variables and the project .env."""

    model_config = SettingsConfigDict(
        env_prefix="ACME_",
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    app_name: NonEmptyString = "Acme Technologies Workflow API"
    app_version: NonEmptyString = "0.1.0"
    environment: Literal["development", "testing", "production"] = "development"
    database_url: NonEmptyString = "sqlite:///database/app.db"
    adk_session_database_path: Path = Path("database/adk_sessions.db")
    intent_model: NonEmptyString = "gemini-3.8-flash"
    max_step_retries: int = Field(default=2, ge=0, le=2)
    retry_backoff_seconds: float = Field(default=0.5, ge=0, le=5)
    execution_timeout_seconds: float = Field(default=60, gt=0, le=300)

    @property
    def adk_session_database_url(self) -> str:
        path = (PROJECT_ROOT / self.adk_session_database_path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{path.as_posix()}"

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: str) -> str:
        """Accept a SQLite URL with a database path or :memory:."""
        prefix = "sqlite:///"
        if not value.startswith(prefix) or not value[len(prefix):].strip("/") or "\x00" in value:
            raise ValueError("database_url must be a SQLite URL with a database path")
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the shared settings instance."""
    return Settings()
