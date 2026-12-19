"""Deterministic, framework-independent authorization decision engine."""

from pydantic import ValidationError

from app.core.roles import ApplicationRole
from app.core.authorization_policy import (
    DIRECT_REPORT_PROFILE_FIELDS, ROLE_GRANTS, Operation, ResourceType,
)
from app.repositories.authorization_resources import (
    get_employee_manager_id, get_trusted_resource,
)
from app.schemas.authorization import (
    AuthorizationDecision, AuthorizationReason, AuthorizationRequest, DecisionOutcome,
)
from app.schemas.identity import EmployeeIdentity


def _decision(allowed: bool, reason: AuthorizationReason, explanation: str) -> AuthorizationDecision:
    return AuthorizationDecision(
        allowed=allowed,
        outcome=DecisionOutcome.ALLOW if allowed else DecisionOutcome.DENY,
        reason_code=reason,
        explanation=explanation,
    )


def authorize(request: AuthorizationRequest) -> AuthorizationDecision:
    """Evaluate a trusted identity and retrieve protected resource facts from SQLite.

    Resource owner, state, profile fields, and reporting relationship are never accepted
    from the request. The identity must have been resolved by the backend (Phase 2.2).
    """
    try:
        identity = EmployeeIdentity.model_validate(request.identity)
    except (ValidationError, TypeError):
        return _decision(False, AuthorizationReason.INVALID_IDENTITY, "Trusted identity is invalid")
    if identity.employment_status == "Inactive":
        return _decision(False, AuthorizationReason.INACTIVE_EMPLOYEE, "Inactive employees have no business-resource access")
    role = identity.role
    if role not in ROLE_GRANTS:
        return _decision(False, AuthorizationReason.UNKNOWN_ROLE, "Role has no authorization policy")
    if request.resource is ResourceType.APPROVAL:
        return _decision(False, AuthorizationReason.PENDING_POLICY_DECISION, "Approval history visibility and decision context are unresolved")
    if identity.employment_status == "On Leave":
        if request.resource not in {ResourceType.POLICY, ResourceType.KNOWLEDGE_BASE} or request.operation not in {Operation.READ, Operation.SEARCH}:
            # Continue only for a potentially own-record read below.
            if request.operation is not Operation.READ:
                return _decision(False, AuthorizationReason.ON_LEAVE_RESTRICTED, "On Leave identities are read-only")

    grants = ROLE_GRANTS[role]
    if request.operation not in grants.get(request.resource, set()):
        return _decision(False, AuthorizationReason.POLICY_NOT_GRANTED, "Role is not granted this resource operation")

    # Creation authorizes the future operation; no resource exists to look up yet.
    if request.resource is ResourceType.TICKET and request.operation is Operation.CREATE:
        if request.resource_id is not None:
            return _decision(False, AuthorizationReason.RESOURCE_CONTEXT_UNAVAILABLE, "A new ticket must not include an existing ticket identifier")
        return _decision(True, AuthorizationReason.ALLOWED, "Role may create a ticket for the active requester")

    # General policy and knowledge resources have no per-record ownership dimension.
    if request.resource in {ResourceType.POLICY, ResourceType.KNOWLEDGE_BASE}:
        if identity.employment_status == "On Leave":
            return _decision(True, AuthorizationReason.ALLOWED, "Permitted general read-only resource")
        return _decision(True, AuthorizationReason.ALLOWED, "Role is permitted to access this general resource")

    # Profile field-level policy is decided from requested field names, never caller data.
    if request.resource is ResourceType.EMPLOYEE_PROFILE:
        if not request.resource_id:
            return _decision(False, AuthorizationReason.RESOURCE_CONTEXT_UNAVAILABLE, "Employee profile identifier is required")
        if not request.fields:
            return _decision(False, AuthorizationReason.FIELD_POLICY_PENDING, "Requested profile fields are required; employee self-field policy is pending")
        try:
            profile = get_trusted_resource(ResourceType.EMPLOYEE_PROFILE, request.resource_id)
        except Exception:
            return _decision(False, AuthorizationReason.LOOKUP_FAILURE, "Trusted profile lookup failed")
        if profile is None:
            return _decision(False, AuthorizationReason.RESOURCE_NOT_FOUND, "Employee profile was not found")
        if role is not ApplicationRole.HR_ADMIN:
            if identity.employee_id == profile["employee_id"]:
                return _decision(False, AuthorizationReason.FIELD_POLICY_PENDING, "Employee self-profile field allowlist is unresolved")
            if role is not ApplicationRole.MANAGER:
                return _decision(False, AuthorizationReason.POLICY_NOT_GRANTED, "Role has no general employee-profile access")
            if set(request.fields) - DIRECT_REPORT_PROFILE_FIELDS:
                return _decision(False, AuthorizationReason.FIELD_NOT_PERMITTED, "Requested fields exceed the manager profile allowlist")
            try:
                manager_id = get_employee_manager_id(profile["employee_id"])
            except Exception:
                return _decision(False, AuthorizationReason.LOOKUP_FAILURE, "Trusted reporting relationship lookup failed")
            if manager_id != identity.employee_id:
                return _decision(False, AuthorizationReason.OUTSIDE_MANAGER_SCOPE, "Employee is not a direct report")
        if set(request.fields) - profile.keys():
            return _decision(False, AuthorizationReason.FIELD_NOT_PERMITTED, "Requested profile field is unavailable")
        if identity.employment_status == "On Leave" and identity.role is not ApplicationRole.EMPLOYEE:
            return _decision(False, AuthorizationReason.ON_LEAVE_RESTRICTED, "On Leave identities cannot perform administrative or manager operations")
        return _decision(True, AuthorizationReason.ALLOWED, "Requested profile fields are permitted")

    if not request.resource_id:
        return _decision(False, AuthorizationReason.RESOURCE_CONTEXT_UNAVAILABLE, "Resource identifier is required")
    try:
        resource = get_trusted_resource(request.resource, request.resource_id)
    except Exception:
        return _decision(False, AuthorizationReason.LOOKUP_FAILURE, "Trusted resource lookup failed")
    if resource is None:
        return _decision(False, AuthorizationReason.RESOURCE_NOT_FOUND, "Resource was not found")

    owner_id = resource.get("employee_id")
    if identity.employment_status == "On Leave":
        if request.operation is not Operation.READ or owner_id != identity.employee_id:
            return _decision(False, AuthorizationReason.ON_LEAVE_RESTRICTED, "On Leave access is limited to own permitted records")

    if request.resource is ResourceType.EXPENSE:
        if request.operation in {Operation.APPROVE, Operation.REJECT}:
            if owner_id == identity.employee_id:
                return _decision(False, AuthorizationReason.SELF_APPROVAL_PROHIBITED, "Expense owners cannot approve or reject their own expense")
            if resource.get("approval_status") != "Pending":
                return _decision(False, AuthorizationReason.RESOURCE_STATE_NOT_ELIGIBLE, "Only pending expenses may be decided")
            if role.name == "MANAGER":
                try:
                    manager_id = get_employee_manager_id(owner_id)
                except Exception:
                    return _decision(False, AuthorizationReason.LOOKUP_FAILURE, "Trusted reporting relationship lookup failed")
                if manager_id != identity.employee_id:
                    return _decision(False, AuthorizationReason.OUTSIDE_MANAGER_SCOPE, "Expense owner is not a direct report")
            return _decision(True, AuthorizationReason.ALLOWED, "Pending expense is within approval scope")
        if role.name == "MANAGER" and owner_id != identity.employee_id:
            try:
                manager_id = get_employee_manager_id(owner_id)
            except Exception:
                return _decision(False, AuthorizationReason.LOOKUP_FAILURE, "Trusted reporting relationship lookup failed")
            if manager_id != identity.employee_id:
                return _decision(False, AuthorizationReason.OUTSIDE_MANAGER_SCOPE, "Expense owner is not a direct report")
        elif role.name == "EMPLOYEE" and owner_id != identity.employee_id:
            return _decision(False, AuthorizationReason.OWNERSHIP_REQUIRED, "Expense belongs to another employee")
    elif request.resource is ResourceType.TICKET:
        if role.name == "EMPLOYEE" and request.operation is Operation.READ and owner_id != identity.employee_id:
            return _decision(False, AuthorizationReason.OWNERSHIP_REQUIRED, "Ticket belongs to another employee")
        if role.name == "MANAGER" and owner_id != identity.employee_id:
            try:
                manager_id = get_employee_manager_id(owner_id)
            except Exception:
                return _decision(False, AuthorizationReason.LOOKUP_FAILURE, "Trusted reporting relationship lookup failed")
            if manager_id != identity.employee_id:
                return _decision(False, AuthorizationReason.OUTSIDE_MANAGER_SCOPE, "Ticket owner is not a direct report")
    return _decision(True, AuthorizationReason.ALLOWED, "Role, status, and trusted resource conditions are satisfied")
