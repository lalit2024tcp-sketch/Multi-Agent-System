"""Validated contracts for deterministic calculator operations."""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CalculatorInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    expression: str = Field(min_length=1, max_length=256)

    @field_validator("expression")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Expression must not be blank")
        return value.strip()


class CalculatorResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expression: str
    result: str
