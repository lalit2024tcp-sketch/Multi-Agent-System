"""Google ADK IT Support agent definition."""

from google.adk.agents import Agent

from app.agents.instructions import agent_instruction
from app.core.config import get_settings
from app.agents.tool_adapters import adk_response
from app.schemas.ticket import TicketCreateInput
from app.tools.knowledge_base import knowledge_base_search as _knowledge_base_search
from app.tools.ticket import ticket_create as _ticket_create
from app.tools.ticket import ticket_lookup as _ticket_lookup


def knowledge_base_search(query: str) -> dict:
    """Search IT troubleshooting knowledge articles."""
    return adk_response(_knowledge_base_search(query))


def ticket_lookup(ticket_id: str) -> dict:
    """Look up an IT support ticket by its identifier."""
    return adk_response(_ticket_lookup(ticket_id))


def ticket_create(payload: TicketCreateInput) -> dict:
    """Create an IT support ticket from validated ticket details."""
    return adk_response(_ticket_create(payload.model_dump()))


def create_it_support_agent() -> Agent:
    """Construct the IT Support agent with only its approved tools."""
    return Agent(
        name="it_support_agent",
        model=get_settings().intent_model,
        description=f"IT support for {get_settings().app_name}",
        instruction=agent_instruction("it_support"),
        tools=[knowledge_base_search, ticket_lookup, ticket_create],
    )
