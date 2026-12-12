"""Unit tests verifying Gemini 4 Hydrogen, Interactions API, and store caching behaviour."""

from unittest.mock import MagicMock, patch

from google.adk.models import Gemini
from google.genai import types

from rickbot_agent import agent as agent_module
from rickbot_agent.personality import Personality


def _make_personality(model: str | None = None) -> Personality:
    with patch("os.path.exists", return_value=True), patch("builtins.open", MagicMock()):
        p = Personality(
            name="Rick",
            menu_name="Rick Sanchez",
            title="Rickbot",
            overview="Genius",
            welcome="Wubba lubba",
            prompt_question="What?",
            temperature=0.9,
            model=model,
        )
        p.system_instruction = "Be Rick."
        return p


def test_create_agent_uses_interactions_api_and_thinking_without_temperature():
    persona = _make_personality()
    created = agent_module.create_agent(persona)

    assert isinstance(created.model, Gemini)
    assert created.model.model == agent_module.config.model
    assert created.model.use_interactions_api is True
    assert created.model.retry_options is not None
    assert created.model.retry_options.attempts == 4
    assert created.generate_content_config is not None
    assert created.generate_content_config.temperature is None
    assert created.generate_content_config.thinking_config is not None
    assert created.generate_content_config.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM


def test_create_agent_honours_per_persona_model_override():
    persona = _make_personality(model="gemini-4-neon")
    created = agent_module.create_agent(persona)

    assert isinstance(created.model, Gemini)
    assert created.model.model == "gemini-4-neon"
    assert created.model.use_interactions_api is True


def test_get_store_does_not_cache_transient_failures():
    agent_module._store_cache.clear()
    fake_store = MagicMock()
    fake_store.display_name = "dazbo-kb"
    fake_store.name = "fileSearchStores/dazbo-123"

    mock_client = MagicMock()
    mock_client.file_search_stores.list.side_effect = [
        RuntimeError("transient error"),
        [fake_store],
    ]

    with patch("rickbot_agent.agent.genai.Client", return_value=mock_client):
        assert agent_module.get_store("dazbo-kb") is None
        assert agent_module.get_store("dazbo-kb") == "fileSearchStores/dazbo-123"
        # Third call hits cache
        assert agent_module.get_store("dazbo-kb") == "fileSearchStores/dazbo-123"
        assert mock_client.file_search_stores.list.call_count == 2
