"""Google ADK General Assistant agent definition."""

from google.adk.agents import Agent

from app.agents.instructions import agent_instruction
from app.core.config import get_settings
from app.agents.tool_adapters import adk_response
from app.tools.calculator import calculator as _calculator


def calculator(expression: str) -> dict:
    """Calculate a basic arithmetic expression."""
    return adk_response(_calculator(expression))


def create_general_assistant_agent() -> Agent:
    """Construct the General Assistant with only its approved tool."""
    return Agent(
        name="general_assistant_agent",
        model=get_settings().intent_model,
        description=f"General assistance for {get_settings().app_name}",
        instruction=agent_instruction("general_assistant"),
        tools=[calculator],
    )
