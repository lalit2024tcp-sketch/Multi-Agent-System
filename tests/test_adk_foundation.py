from google.adk.agents import Agent

from app.agents.foundation import create_foundation_agent, greet


def test_agent_construction_uses_shared_configuration(monkeypatch):
    from app.core.config import Settings, get_settings

    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    monkeypatch.setenv("ACME_APP_NAME", "Test Workflow API")
    try:
        agent = create_foundation_agent()
        assert isinstance(agent, Agent)
        assert agent.name == "foundation_agent"
        assert "Test Workflow API" in agent.description
    finally:
        get_settings.cache_clear()


def test_greeting_tool_is_registered():
    agent = create_foundation_agent()
    assert greet in agent.tools
    assert greet("Ada") == "Hello, Ada!"
