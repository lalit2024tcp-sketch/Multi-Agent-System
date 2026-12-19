"""Google ADK IT Support agent definition."""

from google.adk.agents import Agent

from app.agents.instructions import agent_instruction
from app.core.config import get_settings
from app.tools.knowledge_base import knowledge_base_search
from app.tools.ticket import ticket_create, ticket_lookup


def create_it_support_agent() -> Agent:
    """Construct the IT Support agent with only its approved tools."""
    return Agent(
        name="it_support_agent",
        model="gemini-2.0-flash",
        description=f"IT support for {get_settings().app_name}",
        instruction=agent_instruction("it_support"),
        tools=[knowledge_base_search, ticket_lookup, ticket_create],
    )
