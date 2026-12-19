"""Typed ticket tool inputs and business payloads."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TicketCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    category: str = Field(min_length=1, max_length=100)
    subcategory: str = Field(min_length=1, max_length=100)
    priority: Literal["Low", "Medium", "High", "Critical"]
    subject: str = Field(min_length=1, max_length=200)
    description: str = Field(min_length=1, max_length=4000)


class TicketProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket_id: str
    employee_id: str
    employee_name: str
    department: str
    created_at: str
    updated_at: str
    category: str
    subcategory: str
    priority: str
    subject: str
    description: str
    status: str
