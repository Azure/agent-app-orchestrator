"""Cited answers must be recordable by the Durable Task agent entity (Container Apps host)."""

import json
from types import SimpleNamespace

import httpx2
import pytest

pytest.importorskip("agent_framework_durabletask")

from agent_framework import Annotation, BaseChatClient, ChatResponse, ChatResponseUpdate, Content, Message, ResponseStream
from agent_framework_durabletask._response_utils import serialize_agent_response
from agent_framework_durabletask._shared_response import _audit_response
from openai.types.responses.response_output_text import AnnotationURLCitation

from native.agent import create_agent
from test_native_runtime import fake_config

CITATION = {"type": "url_citation", "url": "https://search.example.invalid/doc", "title": "doc",
            "start_index": 0, "end_index": 15}


def assert_durable_recordable(response):
    _audit_response(response)  # raised "Shared state requires JSON values, not runtime objects."
    json.dumps(serialize_agent_response(response))
    annotations = [a for m in response.messages for c in m.contents for a in (c.annotations or [])]
    assert annotations and all("raw_representation" not in a for a in annotations)


async def test_cited_foundry_answer_is_durable_recordable():
    from agent_framework.foundry import FoundryChatClient
    from openai import AsyncOpenAI

    def model_boundary(request):
        return httpx2.Response(200, json={
            "id": "synthetic-response", "object": "response", "created_at": 0,
            "model": "synthetic-model", "status": "completed", "output": [{
                "id": "synthetic-message", "type": "message", "status": "completed", "role": "assistant",
                "content": [{"type": "output_text", "text": "The Transformer.", "annotations": [CITATION]}],
            }],
        })

    openai_client = AsyncOpenAI(
        api_key="synthetic-test-placeholder", base_url="https://model.example.invalid/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(model_boundary)),
    )
    model = FoundryChatClient(
        project_client=SimpleNamespace(get_openai_client=lambda **_: openai_client), model="synthetic-model",
    )
    agent = create_agent(fake_config(mode="conversational", host="container_apps"), client=model)
    assert_durable_recordable(await agent.run("question"))


class CitingStreamClient(BaseChatClient):
    STORES_BY_DEFAULT = False

    def _inner_get_response(self, *, messages, stream, options, **kwargs):
        def cited():
            return Content.from_text("The Transformer.", annotations=[Annotation(
                type="citation", url=CITATION["url"], title="doc",
                raw_representation=AnnotationURLCitation(**CITATION),
            )])
        if stream:
            async def updates():
                yield ChatResponseUpdate(role="assistant", contents=[cited()], message_id="m", finish_reason="stop")
            return ResponseStream(updates(), finalizer=ChatResponse.from_updates)

        async def result():
            return ChatResponse(messages=[Message("assistant", [cited()])])
        return result()


async def test_streamed_cited_answer_is_durable_recordable():
    agent = create_agent(fake_config(mode="conversational", host="container_apps"), client=CitingStreamClient())
    stream = agent.run("question", stream=True)
    async for update in stream:
        for content in update.contents:
            assert all("raw_representation" not in a for a in (content.annotations or []))
    assert_durable_recordable(await stream.get_final_response())
