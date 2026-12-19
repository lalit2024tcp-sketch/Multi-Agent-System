"""Controlled ticket lookup and creation tools; no ADK registration."""

import re

from pydantic import ValidationError

from app.core.authorization_policy import Operation, ResourceType
from app.schemas.ticket import TicketCreateInput
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.ticket import ticket_create_service, ticket_lookup_service
from app.services.tool_authorization import ToolAuthorizationContext, authorized_tool

_TICKET_ID = re.compile(r"TKT-(?:\d+|[0-9A-F]{12})", re.ASCII | re.IGNORECASE)


@authorized_tool(ResourceType.TICKET, Operation.READ, resource_id_arg="ticket_id", fields_arg=None)
def _guarded_lookup(ticket_id: str, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    return ticket_lookup_service(ticket_id)


@authorized_tool(ResourceType.TICKET, Operation.CREATE, resource_id_arg=None, fields_arg=None)
def _guarded_create(payload: TicketCreateInput, *, _tool_authorization_context: ToolAuthorizationContext | None = None):
    assert _tool_authorization_context is not None
    return ticket_create_service(payload, _tool_authorization_context)


def ticket_lookup(ticket_id: str) -> ToolResponse:
    if not isinstance(ticket_id, str) or _TICKET_ID.fullmatch(ticket_id) is None:
        return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Invalid ticket identifier"))
    return _guarded_lookup(ticket_id)


def ticket_create(payload: dict) -> ToolResponse:
    try:
        validated = TicketCreateInput.model_validate(payload)
    except (ValidationError, TypeError):
        return ToolResponse(status=ToolResponseStatus.VALIDATION_ERROR,
                            error=ToolError(code=ToolErrorCode.VALIDATION_ERROR, message="Invalid ticket details"))
    return _guarded_create(validated)
