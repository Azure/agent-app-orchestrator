"""Classic Search tool must survive the real Foundry Responses request serialization."""

import json
from contextlib import AsyncExitStack
from types import SimpleNamespace

import httpx2

from native.config import ConfigView
from native.tools import ToolIdentity, compose_tools
from test_native_runtime import SERVICE

CONNECTION = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/a/projects/p/connections/search"


async def test_search_retrieval_tool_reaches_responses_api_as_plain_json():
    from agent_framework import Message
    from agent_framework.foundry import FoundryChatClient
    from openai import AsyncOpenAI

    packets = []

    def model_boundary(request):
        packets.append(json.loads(request.content))
        return httpx2.Response(200, json={
            "id": "synthetic-response", "object": "response", "created_at": 0,
            "model": "synthetic-model", "status": "completed", "output": [{
                "id": "synthetic-message", "type": "message", "status": "completed",
                "role": "assistant", "content": [{"type": "output_text", "text": "ok", "annotations": []}],
            }],
        })

    openai_client = AsyncOpenAI(
        api_key="synthetic-test-placeholder", base_url="https://model.example.invalid/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(model_boundary)),
    )
    model = FoundryChatClient(
        project_client=SimpleNamespace(get_openai_client=lambda **_: openai_client), model="synthetic-model",
    )
    async with AsyncExitStack() as resources:
        tools = await compose_tools(ConfigView({
            **SERVICE, "SEARCH_RETRIEVAL_ENABLED": True, "SEARCH_CONNECTION_ID": CONNECTION,
            "SEARCH_RAG_INDEX_NAME": "ragindex", "SEARCH_RAGINDEX_TOP_K": 3,
        }), ToolIdentity(), resources)

    await model.get_response([Message("user", ["question"])], options={"tools": tools})

    assert packets[0]["tools"] == [{
        "type": "azure_ai_search",
        "azure_ai_search": {"indexes": [{
            "project_connection_id": CONNECTION, "index_name": "ragindex", "top_k": 3,
            "query_type": "vector_semantic_hybrid",
        }]},
    }]
