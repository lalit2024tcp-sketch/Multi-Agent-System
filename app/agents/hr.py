"""Google ADK HR agent definition."""

from google.adk.agents import Agent

from app.agents.instructions import agent_instruction
from app.core.config import get_settings
from app.tools.employee import employee_lookup
from app.tools.policy import policy_search


def create_hr_agent() -> Agent:
    """Construct the HR agent with only its approved tools."""
    return Agent(
        name="hr_agent",
        model="gemini-2.0-flash",
        description=f"HR assistance for {get_settings().app_name}",
        instruction=agent_instruction("hr"),
        tools=[employee_lookup, policy_search],
    )
