"""Classic Search tool must carry a query_type that Foundry accepts.

Foundry answers ``tool_user_error`` when an ``azure_ai_search`` tool omits
``query_type``. The test inspects the composed tool payload directly, so it
does not depend on the Responses request serialization.
"""

import warnings
from contextlib import AsyncExitStack

import pytest

from native.config import ConfigView
from native.tools import ToolIdentity, compose_tools
from test_native_runtime import SERVICE

CONNECTION = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/a/projects/p/connections/search"


async def search_index(**overrides):
    async with AsyncExitStack() as resources:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tools = await compose_tools(ConfigView({
                **SERVICE, "SEARCH_RETRIEVAL_ENABLED": True, "SEARCH_CONNECTION_ID": CONNECTION,
                "SEARCH_RAG_INDEX_NAME": "ragindex", "SEARCH_RAGINDEX_TOP_K": 3, **overrides,
            }), ToolIdentity(), resources)
    (tool,) = [t.as_dict() for t in tools if getattr(t, "as_dict", None)]
    (index,) = tool["azure_ai_search"]["indexes"]
    return index


async def test_search_tool_defaults_to_vector_semantic_hybrid():
    assert (await search_index())["query_type"] == "vector_semantic_hybrid"


async def test_search_query_type_setting_overrides_default():
    assert (await search_index(SEARCH_QUERY_TYPE="semantic"))["query_type"] == "semantic"


async def test_unknown_search_query_type_is_rejected_before_any_request():
    with pytest.raises(ValueError, match="SEARCH_QUERY_TYPE"):
        await search_index(SEARCH_QUERY_TYPE="keyword")
