"""Authorization guard for future tools, separate from their untrusted arguments.

Backend orchestration code binds a Phase 2.2 resolved identity for the duration of
tool execution. Tool arguments never carry the trusted identity context.
"""

from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import Enum
from functools import wraps
import logging
from inspect import Parameter, iscoroutinefunction, signature
from typing import Any, Callable, Iterator, TypeVar

from pydantic import AliasChoices, AliasPath, ValidationError, BaseModel, RootModel, TypeAdapter

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.authorization import (
    AuthorizationDecision, AuthorizationReason, AuthorizationRequest,
)
from app.schemas.identity import EmployeeIdentity
from app.services.authorization import authorize
from app.database.connection import database_connection
from app.services.identity_resolution import resolve_simulated_identity

F = TypeVar("F", bound=Callable[..., Any])
_current_identity: ContextVar[EmployeeIdentity | None] = ContextVar(
    "backend_trusted_employee_identity", default=None
)
_IDENTITY_ARGUMENTS = frozenset({"employee_id", "identity", "role", "manager_id", "employment_status"})
_AUTHORIZATION_CONTEXT_ARGUMENT = "_tool_authorization_context"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolAuthorizationContext:
    """Per-invocation trusted context, copied so mutations cannot affect the guard."""

    identity: EmployeeIdentity
    decision: AuthorizationDecision
    authorized_resource_id: str | None = None


def _immutable_context(
    identity: EmployeeIdentity,
    decision: AuthorizationDecision,
    resource_id: str | None,
) -> ToolAuthorizationContext:
    # These are detached copies. Their Pydantic models may be mutated by tool code,
    # but no shared identity or decision used by subsequent authorization is exposed.
    return ToolAuthorizationContext(
        identity=identity.model_copy(deep=True),
        decision=decision.model_copy(deep=True),
        authorized_resource_id=resource_id,
    )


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


class TrustedIdentityResolutionFailure(Exception):
    """Backend identity could not be resolved or validated for tool execution."""


@contextmanager
def trusted_identity_scope(simulated_employee_id: str) -> Iterator[None]:
    """Resolve and bind identity from the simulated selector at the backend boundary.

    Callers provide only an employee ID selector. All identity attributes come from
    `resolve_simulated_identity`; a caller-provided EmployeeIdentity is not accepted.
    This is an in-process simulated boundary, not authentication.
    """
    try:
        if not isinstance(simulated_employee_id, str):
            raise TypeError("Only an employee ID selector is accepted")
        identity = resolve_simulated_identity(simulated_employee_id)
        if not isinstance(identity, EmployeeIdentity):
            raise TypeError("Unexpected identity result")
        validated = EmployeeIdentity.model_validate(identity)
    except Exception as exc:
        raise TrustedIdentityResolutionFailure("Backend identity could not be resolved") from exc
    token: Token[EmployeeIdentity | None] = _current_identity.set(validated)
    try:
        yield
    finally:
        _current_identity.reset(token)


def _reject_identity_arguments(values: dict[str, Any]) -> None:
    def walk(value: Any) -> bool:
        if isinstance(value, BaseModel):
            # Bypass model_dump/model serializers and model-defined attribute access.
            try:
                stored_fields = object.__getattribute__(value, "__dict__")
                stored_extras = object.__getattribute__(value, "__pydantic_extra__")
                stored_private = object.__getattribute__(value, "__pydantic_private__")
            except (AttributeError, TypeError) as exc:
                raise UntrustedIdentityArgument("Pydantic argument cannot be inspected safely") from exc
            if (
                not isinstance(stored_fields, dict)
                or (stored_extras is not None and not isinstance(stored_extras, dict))
                or (stored_private is not None and not isinstance(stored_private, dict))
            ):
                raise UntrustedIdentityArgument("Pydantic argument cannot be inspected safely")
            if stored_private:
                raise UntrustedIdentityArgument("Pydantic arguments with private data are unsupported")
            return walk(stored_fields) or (stored_extras is not None and walk(stored_extras))
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise UntrustedIdentityArgument("Dictionary keys must be strings")
                if key.casefold() in _IDENTITY_ARGUMENTS or walk(item):
                    return True
            return False
        if isinstance(value, (list, tuple)):
            return any(walk(item) for item in value)
        if value is None or isinstance(value, (str, int, float, bool, bytes, Enum, date, datetime, time)):
            return False
        raise UntrustedIdentityArgument("Unsupported structured tool argument")

    if walk(values):
        raise UntrustedIdentityArgument("Identity attributes must come from backend context")


def _validation_data(value: Any, annotation: Any = Any) -> Any:
    """Copy supported containers and raw stored model fields without serializers."""
    args = getattr(annotation, "__args__", ())
    if annotation is Any:
        return value
    if isinstance(value, BaseModel):
        try:
            fields = object.__getattribute__(value, "__dict__")
            extras = object.__getattribute__(value, "__pydantic_extra__")
        except (AttributeError, TypeError) as exc:
            raise ValueError("Pydantic argument cannot be inspected safely") from exc
        if not isinstance(fields, dict) or (extras is not None and not isinstance(extras, dict)):
            raise ValueError("Pydantic argument cannot be inspected safely")
        if isinstance(value, RootModel):
            root = object.__getattribute__(value, "root")
            root_type = type(value).model_fields["root"].annotation
            return _validation_data(root, root_type)
        model_type = annotation if isinstance(annotation, type) and issubclass(annotation, BaseModel) else type(value)
        declared_fields = getattr(model_type, "model_fields", {})
        data = {}
        for key, item in fields.items():
            field = declared_fields.get(key)
            if not field:
                data[key] = _validation_data(item)
                continue
            alias = field.validation_alias or field.alias or key
            if isinstance(alias, AliasChoices):
                alias = alias.choices[0]
            path = alias.path if isinstance(alias, AliasPath) else (alias,)
            target = data
            for path_part in path[:-1]:
                target = target.setdefault(path_part, {})
            target[path[-1]] = _validation_data(item, field.annotation)
        if extras:
            data.update({key: _validation_data(item, Any) for key, item in extras.items()})
        return data
    if isinstance(value, dict):
        value_type = args[1] if len(args) > 1 else Any
        return {key: _validation_data(item, value_type) for key, item in value.items()}
    if isinstance(value, list):
        item_type = args[0] if args else Any
        return [_validation_data(item, item_type) for item in value]
    if isinstance(value, tuple):
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_validation_data(item, args[0]) for item in value)
        return tuple(_validation_data(item, args[index] if index < len(args) else Any) for index, item in enumerate(value))
    return value


def _authorize_tool(
    resource: ResourceType,
    operation: Operation,
    bound_arguments: dict[str, Any],
    resource_id_arg: str | None | Callable[[EmployeeIdentity, dict[str, Any]], str | None],
    fields_arg: str | None | Callable[[EmployeeIdentity, dict[str, Any]], list[str]],
) -> tuple[EmployeeIdentity, AuthorizationDecision, str | None]:
    identity = _current_identity.get()
    if identity is None:
        raise TrustedIdentityMissing("No trusted identity is bound for tool execution")
    _reject_identity_arguments(bound_arguments)
    try:
        resource_id = resource_id_arg(identity, bound_arguments) if callable(resource_id_arg) else (
            bound_arguments.get(resource_id_arg) if resource_id_arg else None
        )
    except Exception as exc:
        raise ToolAuthorizationFailure("Tool authorization could not be completed") from exc
    fields = fields_arg(identity, bound_arguments) if callable(fields_arg) else (
        bound_arguments.get(fields_arg) if fields_arg else None
    )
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
        try:
            with database_connection() as connection:
                connection.execute(
                    "INSERT INTO audit_logs (actor_id, action, entity_type, entity_id, details) VALUES (?, 'authorization_denied', ?, ?, ?)",
                    (identity.employee_id, resource.value, resource_id or "", f"operation={operation.value}; reason={decision.reason_code.value}"),
                )
        except Exception:
            logger.exception("Authorization denial audit write failed")
        raise ToolAuthorizationDenied(decision)
    return identity, decision, resource_id


def authorized_tool(
    resource: ResourceType,
    operation: Operation,
    *,
    resource_id_arg: str | None | Callable[[EmployeeIdentity, dict[str, Any]], str | None] = "resource_id",
    fields_arg: str | None | Callable[[EmployeeIdentity, dict[str, Any]], list[str]] = "fields",
) -> Callable[[F], F]:
    """Guard a future tool before execution.

    Supported arguments are scalar values, dictionaries, lists, tuples, and Pydantic
    models (inspected through their stored Pydantic field and extra data, without
    invoking custom serializers). Other structured Python objects are rejected.
    Dict/list/tuple/model contents are recursively checked for identity data.
    """
    def decorate(function: F) -> F:
        function_signature = signature(function)
        context_parameter = function_signature.parameters.get(_AUTHORIZATION_CONTEXT_ARGUMENT)
        if context_parameter is not None and context_parameter.kind is not Parameter.KEYWORD_ONLY:
            raise TypeError(f"{_AUTHORIZATION_CONTEXT_ARGUMENT} must be keyword-only")

        def get_bound(args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any]:
            try:
                bound = function_signature.bind(*args, **kwargs)
                bound.apply_defaults()
                values = dict(bound.arguments)
                # Inspect original objects before any serialization or reconstruction.
                _reject_identity_arguments({
                    name: value for name, value in values.items()
                    if name != _AUTHORIZATION_CONTEXT_ARGUMENT
                })
                for name, parameter in function_signature.parameters.items():
                    if name == _AUTHORIZATION_CONTEXT_ARGUMENT or name not in values:
                        continue
                    annotation = parameter.annotation
                    if annotation is Parameter.empty:
                        continue
                    values[name] = TypeAdapter(annotation).validate_python(
                        _validation_data(values[name], annotation), strict=True
                    )
                return values
            except Exception as exc:
                raise UntrustedIdentityArgument("Tool arguments are invalid") from exc

        if iscoroutinefunction(function):
            @wraps(function)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                bound = get_bound(args, kwargs)
                identity, decision, resource_id = _authorize_tool(resource, operation, bound, resource_id_arg, fields_arg)
                if context_parameter is not None:
                    bound[_AUTHORIZATION_CONTEXT_ARGUMENT] = _immutable_context(identity, decision, resource_id)
                call_bound = function_signature.bind(*args, **kwargs)
                call_bound.apply_defaults()
                call_bound.arguments.update({k: v for k, v in bound.items() if k != _AUTHORIZATION_CONTEXT_ARGUMENT})
                if context_parameter is not None:
                    call_bound.arguments[_AUTHORIZATION_CONTEXT_ARGUMENT] = bound[_AUTHORIZATION_CONTEXT_ARGUMENT]
                return await function(*call_bound.args, **call_bound.kwargs)
            return async_wrapper  # type: ignore[return-value]

        @wraps(function)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            bound = get_bound(args, kwargs)
            identity, decision, resource_id = _authorize_tool(resource, operation, bound, resource_id_arg, fields_arg)
            if context_parameter is not None:
                bound[_AUTHORIZATION_CONTEXT_ARGUMENT] = _immutable_context(identity, decision, resource_id)
            call_bound = function_signature.bind(*args, **kwargs)
            call_bound.apply_defaults()
            call_bound.arguments.update({k: v for k, v in bound.items() if k != _AUTHORIZATION_CONTEXT_ARGUMENT})
            if context_parameter is not None:
                call_bound.arguments[_AUTHORIZATION_CONTEXT_ARGUMENT] = bound[_AUTHORIZATION_CONTEXT_ARGUMENT]
            return function(*call_bound.args, **call_bound.kwargs)

        return wrapper  # type: ignore[return-value]

    return decorate
