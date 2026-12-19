"""Google ADK Finance agent definition."""

from google.adk.agents import Agent

from app.agents.instructions import agent_instruction
from app.core.config import get_settings
from app.agents.tool_adapters import adk_response
from app.tools.approval import approval_request as _approval_request
from app.tools.calculator import calculator as _calculator
from app.tools.expense import expense_lookup as _expense_lookup
from app.tools.policy import policy_search as _policy_search


def expense_lookup(expense_id: str) -> dict:
    """Look up an expense through the authorized application tool."""
    return adk_response(_expense_lookup(expense_id))


def policy_search(query: str) -> dict:
    """Search approved finance policy sources."""
    return adk_response(_policy_search(query))


def calculator(expression: str) -> dict:
    """Calculate a basic arithmetic expression."""
    return adk_response(_calculator(expression))


def approval_request(expense_id: str) -> dict:
    """Request approval for an expense through the authorized workflow."""
    return adk_response(_approval_request(expense_id))


def create_finance_agent() -> Agent:
    """Construct the Finance agent with only its approved tools."""
    return Agent(
        name="finance_agent",
        model=get_settings().intent_model,
        description=f"Finance assistance for {get_settings().app_name}",
        instruction=agent_instruction("finance"),
        tools=[expense_lookup, policy_search, calculator, approval_request],
    )
