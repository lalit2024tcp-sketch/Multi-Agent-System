"""Approved role/resource/operation policy vocabulary for authorization."""

from enum import StrEnum

from app.core.roles import ApplicationRole


class ResourceType(StrEnum):
    EMPLOYEE_PROFILE = "employee_profile"
    EXPENSE = "expense"
    TICKET = "ticket"
    POLICY = "policy"
    KNOWLEDGE_BASE = "knowledge_base"
    APPROVAL = "approval"


class Operation(StrEnum):
    READ = "read"
    CREATE = "create"
    REVIEW = "review"
    VERIFY = "verify"
    APPROVE = "approve"
    REJECT = "reject"
    SEARCH = "search"


DIRECT_REPORT_PROFILE_FIELDS = frozenset({
    "employee_id", "full_name", "department", "job_title", "manager_id", "employment_status"
})

# Only unconditional role grants are listed here. Ownership, status, resource state,
# field access, and scope are evaluated separately by the engine.
ROLE_GRANTS = {
    ApplicationRole.EMPLOYEE: {
        ResourceType.EMPLOYEE_PROFILE: {Operation.READ},
        ResourceType.EXPENSE: {Operation.READ},
        ResourceType.TICKET: {Operation.READ, Operation.CREATE},
        ResourceType.POLICY: {Operation.SEARCH, Operation.READ},
        ResourceType.KNOWLEDGE_BASE: {Operation.SEARCH, Operation.READ},
        ResourceType.APPROVAL: {Operation.READ},
    },
    ApplicationRole.MANAGER: {
        ResourceType.EMPLOYEE_PROFILE: {Operation.READ},
        ResourceType.EXPENSE: {Operation.READ, Operation.REVIEW, Operation.VERIFY, Operation.APPROVE, Operation.REJECT},
        ResourceType.TICKET: {Operation.READ, Operation.CREATE},
        ResourceType.POLICY: {Operation.SEARCH, Operation.READ},
        ResourceType.KNOWLEDGE_BASE: {Operation.SEARCH, Operation.READ},
        ResourceType.APPROVAL: {Operation.READ, Operation.APPROVE, Operation.REJECT},
    },
    ApplicationRole.HR_ADMIN: {
        ResourceType.EMPLOYEE_PROFILE: {Operation.READ},
        ResourceType.POLICY: {Operation.SEARCH, Operation.READ},
        ResourceType.KNOWLEDGE_BASE: {Operation.SEARCH, Operation.READ},
    },
    ApplicationRole.FINANCE_ADMIN: {
        ResourceType.EXPENSE: {Operation.READ, Operation.REVIEW, Operation.VERIFY, Operation.APPROVE, Operation.REJECT},
        ResourceType.APPROVAL: {Operation.READ, Operation.APPROVE, Operation.REJECT},
        ResourceType.POLICY: {Operation.SEARCH, Operation.READ},
        ResourceType.KNOWLEDGE_BASE: {Operation.SEARCH, Operation.READ},
    },
    ApplicationRole.IT_ADMIN: {
        ResourceType.TICKET: {Operation.READ},
        ResourceType.POLICY: {Operation.SEARCH, Operation.READ},
        ResourceType.KNOWLEDGE_BASE: {Operation.SEARCH, Operation.READ},
    },
    ApplicationRole.SYSTEM_ADMIN: {},
}
