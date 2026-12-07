"""Foundry Search citations carry the cited document path for authorized client links."""

import json
from types import SimpleNamespace

import httpx2
import pytest

from agent_framework import AgentResponse, Content, Message
from native.agent import create_agent
from native.citations import safe_filepath, with_document_filepaths
from test_native_runtime import fake_config

SEARCH_ROOT = "https://search.example.invalid/"
DOCUMENTS = [
    {"id": "c0", "title": "2017   Attention Is All You Need", "filepath": "2017 - Attention Is All You Need.pdf"},
    {"id": "c1", "title": "project handbook", "filepath": "handbook/project-handbook.md"},
]


def search_output(documents):
    return {"type": "azure_ai_search_call_output", "call_id": "call-1", "output": json.dumps({"documents": documents})}


async def test_cited_foundry_answer_carries_document_filepath():
    from agent_framework.foundry import FoundryChatClient
    from openai import AsyncOpenAI

    def model_boundary(request):
        return httpx2.Response(200, json={
            "id": "synthetic-response", "object": "response", "created_at": 0,
            "model": "synthetic-model", "status": "completed", "output": [
                {"id": "call-item", "type": "azure_ai_search_call", "call_id": "call-1",
                 "arguments": "{}", "status": "completed"},
                {"id": "output-item", **search_output(DOCUMENTS)},
                {"id": "synthetic-message", "type": "message", "status": "completed", "role": "assistant",
                 "content": [{"type": "output_text", "text": "Transformer【4:0†source】", "annotations": [{
                     "type": "url_citation", "url": SEARCH_ROOT, "title": DOCUMENTS[0]["title"],
                     "start_index": 11, "end_index": 23,
                 }]}]},
            ],
        })

    openai_client = AsyncOpenAI(
        api_key="synthetic-test-placeholder", base_url="https://model.example.invalid/v1",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(model_boundary)),
    )
    model = FoundryChatClient(
        project_client=SimpleNamespace(get_openai_client=lambda **_: openai_client), model="synthetic-model",
    )
    response = await create_agent(fake_config(mode="conversational", host="container_apps"), client=model).run("q")
    annotations = [a for m in response.messages for c in m.contents for a in (c.annotations or [])]
    # Foundry always returns the Search root as url; the document path comes from the tool output.
    assert [a["additional_properties"]["filepath"] for a in annotations] == ["2017 - Attention Is All You Need.pdf"]
    assert all("raw_representation" not in a for a in annotations)
    json.dumps(response.to_dict())


def response_with(documents, titles):
    raw_event = SimpleNamespace(raw_representation=SimpleNamespace(item=search_output(documents)))
    content = Content.from_text("x", annotations=[
        {"type": "citation", "title": title, "url": SEARCH_ROOT} for title in titles
    ])
    return AgentResponse(messages=[Message("assistant", [content])], raw_representation=[raw_event])


def filepaths(response):
    return [(a.get("additional_properties") or {}).get("filepath") for a in response.messages[0].contents[0].annotations]


def test_streamed_raw_events_map_titles_and_doc_n_to_filepaths():
    response = with_document_filepaths(response_with(DOCUMENTS, [DOCUMENTS[1]["title"], "doc_0", "unknown"]))
    assert filepaths(response) == ["handbook/project-handbook.md", "2017 - Attention Is All You Need.pdf", None]


def test_ambiguous_titles_are_not_linked_to_a_guessed_document():
    duplicate = [DOCUMENTS[0], {**DOCUMENTS[0], "filepath": "copy/2017 - Attention Is All You Need.pdf"}]
    assert filepaths(with_document_filepaths(response_with(duplicate, [DOCUMENTS[0]["title"]]))) == [None]


@pytest.mark.parametrize("path", [
    "../x", "a/../b", "a/%2e%2e/b", "a\\b", "/abs", "a?b", "a#b", "https://evil/x", "a//b", "a\nb", "", "x" * 1025,
])
def test_untrusted_tool_filepaths_are_rejected(path):
    assert safe_filepath(path) is None
    assert filepaths(with_document_filepaths(response_with([{"title": "t", "filepath": path}], ["t"]))) == [None]


def test_valid_nested_filepath_is_kept():
    assert safe_filepath("folder/2017 - Attention Is All You Need.pdf") == "folder/2017 - Attention Is All You Need.pdf"
