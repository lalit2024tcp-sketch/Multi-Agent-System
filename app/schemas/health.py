"""Response schema for application liveness."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    """Public application metadata returned by the liveness endpoint."""

    model_config = ConfigDict(str_strip_whitespace=True)

    status: Literal["ok"]
    app_name: str = Field(min_length=1)
    app_version: str = Field(min_length=1)
    environment: Literal["development", "testing", "production"]
