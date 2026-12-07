"""A lone classic Search tool is required so every RAG turn retrieves.

With ``tool_choice`` left to the model, small models (gpt-5-nano) answered
from general knowledge or announced a search without calling the
``azure_ai_search`` tool, even when the system prompt told them to search.
The tests record the per-turn options, independent of Responses serialization.
"""

import warnings
from types import SimpleNamespace

import pytest

from native.agent import create_agent
from native.config import ConfigView
from test_native_runtime import RecordingClient, fake_config

CONNECTION = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/a/projects/p/connections/search"


async def turn_options(values):
    config = fake_config({
        "SEARCH_RETRIEVAL_ENABLED": True, "SEARCH_CONNECTION_ID": CONNECTION,
        "SEARCH_RAG_INDEX_NAME": "ragindex", **values,
    }, mode="conversational", host="container_apps")
    client = RecordingClient()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        await create_agent(config, client=client).run("question")
    ((_, options),) = client.calls
    return options


def mode(tool_choice):
    return tool_choice.get("mode") if isinstance(tool_choice, dict) else tool_choice


async def test_lone_search_tool_is_required_so_every_turn_retrieves():
    options = await turn_options({})
    assert mode(options.get("tool_choice")) == "required"


async def test_auto_retrieval_mode_leaves_tool_choice_to_the_model():
    options = await turn_options({"SEARCH_RETRIEVAL_MODE": "auto"})
    assert mode(options.get("tool_choice")) in (None, "auto")


def test_search_is_not_forced_when_other_tools_are_available():
    from native.tools import retrieval_tool_choice

    search =  {"type": "azure_ai_search", "azure_ai_search": {"indexes": []}}
    assert retrieval_tool_choice(ConfigView({}), [search]) == "required"
    assert retrieval_tool_choice(ConfigView({}), [search, SimpleNamespace(name="mcp_tool")]) is None
    assert retrieval_tool_choice(ConfigView({}), []) is None
    with pytest.raises(ValueError, match="SEARCH_RETRIEVAL_MODE"):
        retrieval_tool_choice(ConfigView({"SEARCH_RETRIEVAL_MODE": "sometimes"}), [search])
