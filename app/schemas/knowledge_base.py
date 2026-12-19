"""Strict search input and grounded knowledge-base result contracts."""

from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.core.text import search_tokens


class KnowledgeBaseSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=500)

    @field_validator("query")
    @classmethod
    def non_whitespace(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query must contain non-whitespace text")
        value = value.strip()
        if not search_tokens(value):
            raise ValueError("Query must contain searchable terms")
        return value


class KnowledgeBaseExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str
    heading: str
    excerpt: str = Field(min_length=1, max_length=1200)
    score: float = Field(gt=0, le=1)
