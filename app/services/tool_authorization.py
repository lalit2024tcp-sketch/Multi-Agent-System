"""Authorization guard for future tools, separate from their untrusted arguments.

Backend orchestration code binds a Phase 2.2 resolved identity for the duration of
tool execution. Tool arguments never carry the trusted identity context.
"""

from contextlib import contextmanager
from contextvars import ContextVar, Token
from functools import wraps
from inspect import iscoroutinefunction, signature
from typing import Any, Callable, Iterator, TypeVar

from pydantic import ValidationError

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.authorization import (
    AuthorizationDecision, AuthorizationReason, AuthorizationRequest,
)
from app.schemas.identity import EmployeeIdentity
from app.services.authorization import authorize

F = TypeVar("F", bound=Callable[..., Any])
_current_identity: ContextVar[EmployeeIdentity | None] = ContextVar(
    "backend_trusted_employee_identity", default=None
)
_IDENTITY_ARGUMENTS = frozenset({"identity", "role", "manager_id", "employment_status"})


class ToolAuthorizationDenied(Exception):
    """Controlled tool denial retaining the engine's stable reason code."""

    def __init__(self, decision: AuthorizationDecision):
        self.reason_code = decision.reason_code
        self.decision = decision
        super().__init__(decision.explanation)


class TrustedIdentityMissing(Exception):
    """No backend-resolved identity is bound to this execution context."""


class UntrustedIdentityArgument(Exception):
    """A tool attempted to pass identity metadata as ordinary tool arguments."""


class ToolAuthorizationFailure(Exception):
    """Unexpected authorization evaluation failure with no internal details."""


def _validate_resolved_identity(identity: EmployeeIdentity) -> EmployeeIdentity:
    if not isinstance(identity, EmployeeIdentity):
        raise TypeError("Backend identity context requires EmployeeIdentity")
    return EmployeeIdentity.model_validate(identity)


@contextmanager
def trusted_identity_scope(identity: EmployeeIdentity) -> Iterator[None]:
    """Bind an already backend-resolved identity for trusted orchestration code.

    This is an in-process trust boundary, not authentication. Only backend code that
    has completed identity resolution should establish this scope.
    """
    validated = _validate_resolved_identity(identity)
    token: Token[EmployeeIdentity | None] = _current_identity.set(validated)
    try:
        yield
    finally:
        _current_identity.reset(token)


def _reject_identity_arguments(values: dict[str, Any]) -> None:
    def walk(value: Any) -> bool:
        if isinstance(value, dict):
            return any(key in _IDENTITY_ARGUMENTS or walk(item) for key, item in value.items())
        if isinstance(value, (list, tuple)):
            return any(walk(item) for item in value)
        return False

    if walk(values):
        raise UntrustedIdentityArgument("Identity attributes must come from backend context")


def _authorize_tool(
    resource: ResourceType,
    operation: Operation,
    bound_arguments: dict[str, Any],
    resource_id_arg: str | None,
    fields_arg: str | None,
) -> AuthorizationDecision:
    identity = _current_identity.get()
    if identity is None:
        raise TrustedIdentityMissing("No trusted identity is bound for tool execution")
    _reject_identity_arguments(bound_arguments)
    resource_id = bound_arguments.get(resource_id_arg) if resource_id_arg else None
    fields = bound_arguments.get(fields_arg) if fields_arg else None
    try:
        request = AuthorizationRequest(
            identity=identity,
            resource=resource,
            operation=operation,
            resource_id=resource_id,
            fields=fields,
        )
    except ValidationError as exc:
        decision = AuthorizationDecision(
            allowed=False,
            outcome="DENY",
            reason_code=AuthorizationReason.RESOURCE_CONTEXT_UNAVAILABLE,
            explanation="Tool authorization context is invalid",
        )
        raise ToolAuthorizationDenied(decision) from exc
    try:
        decision = authorize(request)
    except Exception as exc:
        raise ToolAuthorizationFailure("Tool authorization could not be completed") from exc
    if not decision.allowed:
        raise ToolAuthorizationDenied(decision)
    return decision


def authorized_tool(
    resource: ResourceType,
    operation: Operation,
    *,
    resource_id_arg: str | None = "resource_id",
    fields_arg: str | None = "fields",
) -> Callable[[F], F]:
    """Guard a future tool; authorization always completes before its body runs."""
    def decorate(function: F) -> F:
        function_signature = signature(function)

        def get_bound(args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
            try:
                return dict(function_signature.bind_partial(*args, **kwargs).arguments)
            except TypeError as exc:
                raise UntrustedIdentityArgument("Tool arguments are invalid") from exc

        if iscoroutinefunction(function):
            @wraps(function)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                bound = get_bound(args, kwargs)
                _authorize_tool(resource, operation, bound, resource_id_arg, fields_arg)
                return await function(*args, **kwargs)
            return async_wrapper  # type: ignore[return-value]

        @wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            bound = get_bound(args, kwargs)
            _authorize_tool(resource, operation, bound, resource_id_arg, fields_arg)
            return function(*args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorate
