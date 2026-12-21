"""Validated structured output for intent classification."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class IntentDomain(StrEnum):
    HR = "hr"
    FINANCE = "finance"
    IT = "it"
    GENERAL = "general"


class IntentComplexity(StrEnum):
    SIMPLE = "simple"
    MODERATE = "moderate"
    COMPLEX = "complex"


class IntentEntity(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    value: str = Field(min_length=1)


class StructuredIntent(BaseModel):
    """Classification data for downstream orchestration; it performs no actions."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    primary_intent: str = Field(min_length=1)
    secondary_intents: list[str] = Field(default_factory=list)
    domains: list[IntentDomain] = Field(min_length=1)
    complexity: IntentComplexity
    requires_decomposition: bool
    requires_clarification: bool
    confidence: float = Field(ge=0, le=1)
    entities: list[IntentEntity] = Field(default_factory=list)
    expense_id: str | None = None
    potential_sensitive_actions: list[str] = Field(default_factory=list)
    classification_summary: str = Field(min_length=1)
