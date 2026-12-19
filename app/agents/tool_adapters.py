"""ADK-facing adapters for the application's structured tool responses."""

from app.schemas.tool_response import ToolResponse


def adk_response(response: ToolResponse) -> dict:
    """Serialize a validated tool response into a JSON-compatible dictionary."""
    return response.model_dump(mode="json")
