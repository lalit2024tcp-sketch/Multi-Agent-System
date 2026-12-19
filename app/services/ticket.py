"""Ticket lookup and creation business services."""

from app.repositories.authorization_resources import create_ticket_record, get_ticket_record
from app.repositories.employees import get_employee_profile
from app.schemas.ticket import TicketCreateInput, TicketProfile
from app.schemas.tool_response import ToolError, ToolErrorCode, ToolResponse, ToolResponseStatus
from app.services.tool_authorization import ToolAuthorizationContext


def ticket_lookup_service(ticket_id: str) -> ToolResponse:
    try:
        record = get_ticket_record(ticket_id)
        if record is None:
            return ToolResponse(status="not_found", error=ToolError(code="not_found", message="Ticket was not found"))
        return ToolResponse(status="success", data=TicketProfile.model_validate(record).model_dump())
    except Exception:
        return ToolResponse(status="error", error=ToolError(code="execution_error", message="Ticket lookup could not be completed"))


def ticket_create_service(data: TicketCreateInput, context: ToolAuthorizationContext) -> ToolResponse:
    try:
        requester = context.identity
        identity_record = get_employee_profile(requester.employee_id)
        if identity_record is None:
            return ToolResponse(status="error", error=ToolError(code="execution_error", message="Ticket request could not be completed"))
        record = create_ticket_record(
            employee_id=requester.employee_id, employee_name=identity_record["full_name"],
            department=requester.department or identity_record["department"], **data.model_dump(),
        )
        return ToolResponse(status="success", data=TicketProfile.model_validate(record).model_dump())
    except Exception:
        return ToolResponse(status="error", error=ToolError(code="execution_error", message="Ticket request could not be completed"))
