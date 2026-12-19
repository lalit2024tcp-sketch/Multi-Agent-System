"""Authorization request and deterministic decision models."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.identity import EmployeeIdentity


class DecisionOutcome(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"


class AuthorizationReason(StrEnum):
    ALLOWED = "ALLOWED"
    INVALID_IDENTITY = "INVALID_IDENTITY"
    UNKNOWN_ROLE = "UNKNOWN_ROLE"
    UNKNOWN_RESOURCE = "UNKNOWN_RESOURCE"
    UNKNOWN_OPERATION = "UNKNOWN_OPERATION"
    POLICY_NOT_GRANTED = "POLICY_NOT_GRANTED"
    INACTIVE_EMPLOYEE = "INACTIVE_EMPLOYEE"
    ON_LEAVE_RESTRICTED = "ON_LEAVE_RESTRICTED"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    RESOURCE_CONTEXT_UNAVAILABLE = "RESOURCE_CONTEXT_UNAVAILABLE"
    OWNERSHIP_REQUIRED = "OWNERSHIP_REQUIRED"
    OUTSIDE_MANAGER_SCOPE = "OUTSIDE_MANAGER_SCOPE"
    RESOURCE_STATE_NOT_ELIGIBLE = "RESOURCE_STATE_NOT_ELIGIBLE"
    SELF_APPROVAL_PROHIBITED = "SELF_APPROVAL_PROHIBITED"
    FIELD_POLICY_PENDING = "FIELD_POLICY_PENDING"
    FIELD_NOT_PERMITTED = "FIELD_NOT_PERMITTED"
    PENDING_POLICY_DECISION = "PENDING_POLICY_DECISION"
    LOOKUP_FAILURE = "LOOKUP_FAILURE"


class AuthorizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identity: EmployeeIdentity
    resource: ResourceType
    operation: Operation
    resource_id: str | None = Field(default=None, min_length=1)
    fields: list[str] | None = None


class AuthorizationDecision(BaseModel):
    allowed: bool
    outcome: DecisionOutcome
    reason_code: AuthorizationReason
    explanation: str
