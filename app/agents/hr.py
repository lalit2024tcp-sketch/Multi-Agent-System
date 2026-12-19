"""Google ADK HR agent definition."""

from google.adk.agents import Agent

from app.agents.instructions import agent_instruction
from app.core.config import get_settings
from app.agents.tool_adapters import adk_response
from app.tools.employee import employee_lookup as _employee_lookup
from app.tools.policy import policy_search as _policy_search


def employee_lookup(target_employee_id: str) -> dict:
    """Look up an employee profile through the authorized application tool."""
    return adk_response(_employee_lookup(target_employee_id))


def policy_search(query: str) -> dict:
    """Search approved HR policy and handbook sources."""
    return adk_response(_policy_search(query))


def create_hr_agent() -> Agent:
    """Construct the HR agent with only its approved tools."""
    return Agent(
        name="hr_agent",
        model=get_settings().intent_model,
        description=f"HR assistance for {get_settings().app_name}",
        instruction=agent_instruction("hr"),
        tools=[employee_lookup, policy_search],
    )
