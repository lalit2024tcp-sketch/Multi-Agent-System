"""Canonical application roles and deterministic source-role normalization."""

from enum import StrEnum


class ApplicationRole(StrEnum):
    EMPLOYEE = "EMPLOYEE"
    MANAGER = "MANAGER"
    HR_ADMIN = "HR_ADMIN"
    FINANCE_ADMIN = "FINANCE_ADMIN"
    IT_ADMIN = "IT_ADMIN"
    SYSTEM_ADMIN = "SYSTEM_ADMIN"


_ROLE_MAP = {role.value: role for role in ApplicationRole}


def normalize_role(value: str) -> ApplicationRole:
    """Map supported role labels case-insensitively; reject unknown labels."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Role must be a non-empty string")
    key = value.strip().upper()
    try:
        return _ROLE_MAP[key]
    except KeyError as exc:
        raise ValueError(f"Unsupported role: {value.strip()}") from exc
