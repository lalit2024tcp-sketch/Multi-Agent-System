"""Google ADK Finance agent definition."""

from google.adk.agents import Agent

from app.agents.instructions import agent_instruction
from app.core.config import get_settings
from app.tools.approval import approval_request
from app.tools.calculator import calculator
from app.tools.expense import expense_lookup
from app.tools.policy import policy_search


def create_finance_agent() -> Agent:
    """Construct the Finance agent with only its approved tools."""
    return Agent(
        name="finance_agent",
        model="gemini-2.0-flash",
        description=f"Finance assistance for {get_settings().app_name}",
        instruction=agent_instruction("finance"),
        tools=[expense_lookup, policy_search, calculator, approval_request],
    )
