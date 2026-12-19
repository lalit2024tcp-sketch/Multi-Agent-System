"""Central registration for the specialist ADK agents."""

from google.adk.agents import Agent

from app.agents.finance import create_finance_agent
from app.agents.general_assistant import create_general_assistant_agent
from app.agents.hr import create_hr_agent
from app.agents.it_support import create_it_support_agent


def create_specialist_agents() -> dict[str, Agent]:
    """Create each specialist agent for future integration."""
    return {
        "hr": create_hr_agent(),
        "finance": create_finance_agent(),
        "it_support": create_it_support_agent(),
        "general_assistant": create_general_assistant_agent(),
    }
