"""Input and result contracts for policy retrieval."""

from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.core.text import search_tokens


class PolicySearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=500)

    @field_validator("query")
    @classmethod
    def reject_whitespace_only(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query must contain non-whitespace text")
        value = value.strip()
        if not search_tokens(value):
            raise ValueError("Query must contain searchable terms")
        return value


class PolicyExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    page: int
    excerpt: str = Field(min_length=1, max_length=1200)
    score: float = Field(ge=0, le=1)
