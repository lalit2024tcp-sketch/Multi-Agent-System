"""Shared response contracts for backend tools."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ToolResponseStatus(StrEnum):
    SUCCESS = "success"
    NOT_FOUND = "not_found"
    VALIDATION_ERROR = "validation_error"
    ERROR = "error"


class ToolErrorCode(StrEnum):
    NOT_FOUND = "not_found"
    VALIDATION_ERROR = "validation_error"
    EXECUTION_ERROR = "execution_error"


class ToolError(BaseModel):
    """Safe, machine-readable failure information."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    code: ToolErrorCode
    message: str = Field(min_length=1)


class ToolResponse(BaseModel):
    """Generic envelope shared by current and future backend tools."""

    model_config = ConfigDict(extra="forbid")

    status: ToolResponseStatus
    data: Any = None
    error: ToolError | None = None
    message: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_status_error(self) -> "ToolResponse":
        expected = {
            ToolResponseStatus.SUCCESS: None,
            ToolResponseStatus.NOT_FOUND: ToolErrorCode.NOT_FOUND,
            ToolResponseStatus.VALIDATION_ERROR: ToolErrorCode.VALIDATION_ERROR,
            ToolResponseStatus.ERROR: ToolErrorCode.EXECUTION_ERROR,
        }[self.status]
        if expected is None and self.error is not None:
            raise ValueError("Successful responses cannot contain an error")
        if expected is not None and (self.error is None or self.error.code != expected):
            raise ValueError("Response status and error code must match")
        if self.status != ToolResponseStatus.SUCCESS and self.data is not None:
            raise ValueError("Failed responses cannot contain data")
        return self
