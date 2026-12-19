"""Minimal Google ADK integration foundation."""

from google.adk.agents import Agent

from app.core.config import get_settings


def greet(name: str) -> str:
    """Return a simple greeting."""
    return f"Hello, {name}!"


def create_foundation_agent() -> Agent:
    """Construct the starter agent using shared application settings."""
    settings = get_settings()
    return Agent(
        name="foundation_agent",
        model=get_settings().intent_model,
        description=f"ADK foundation for {settings.app_name}",
        instruction="Use the greeting tool when asked to greet someone.",
        tools=[greet],
    )
