"""Resolve simulated employee selections into database-backed identity context."""

import re

from pydantic import ValidationError

from app.core.roles import normalize_role
from app.repositories.employees import get_employee_identity_record
from app.schemas.identity import EmployeeIdentity

_EMPLOYEE_ID_PATTERN = re.compile(r"EMP-\d{4}", re.ASCII)


class IdentityResolutionError(Exception):
    """Expected, safe identity-resolution failure."""


class InvalidEmployeeId(IdentityResolutionError):
    pass


class EmployeeNotFound(IdentityResolutionError):
    pass


class InvalidEmployeeRecord(IdentityResolutionError):
    pass


class IdentityLookupFailure(IdentityResolutionError):
    pass


def resolve_simulated_identity(employee_id: str) -> EmployeeIdentity:
    """Resolve an ID selection; the ID alone does not authenticate its holder."""
    if not isinstance(employee_id, str) or _EMPLOYEE_ID_PATTERN.fullmatch(employee_id) is None:
        raise InvalidEmployeeId("Invalid employee identifier")
    try:
        record = get_employee_identity_record(employee_id)
    except Exception as exc:
        raise IdentityLookupFailure("Employee identity lookup failed") from exc
    if record is None:
        raise EmployeeNotFound("Employee was not found")
    try:
        role = normalize_role(record.role)
        return EmployeeIdentity(
            employee_id=record.employee_id,
            role=role,
            department=record.department,
            manager_id=record.manager_id,
            employment_status=record.employment_status,
        )
    except (ValueError, ValidationError, TypeError) as exc:
        raise InvalidEmployeeRecord("Employee record is not valid for identity resolution") from exc
