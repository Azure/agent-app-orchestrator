"""Shared native Agent definition, not a strategy selector or state abstraction."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

from agent_framework import Agent, AgentContext, ResponseStream, agent_middleware
from agent_framework_foundry import FoundryChatClient
from agent_framework_openai import OpenAIChatClient

from util.foundry_platform import FOUNDRY_CALL_ID_HEADER

from .citations import with_document_filepaths
from .config import GATEWAY_SCOPE, FunctionalSnapshot, NativeConfig, RuntimeSettings
from .contracts import AGENT_NAME
from .knowledge import KNOWLEDGE_TOOL, enforce_tool_outcomes, knowledge_toolbox
from .tools import ToolIdentity, compose_tools, retrieval_tool_choice
from .presentation import settings as presentation_settings
from .presentation_middleware import capture_result, compose as compose_presentation

_instructions = (Path(__file__).parent / "prompts" / "main.txt").read_text(encoding="utf-8")


def _without_annotation_raw(result: Any) -> Any:
    """Drop provider SDK objects from citation annotations before Durable records the turn.

    agent-framework-openai keeps the OpenAI citation object in each annotation's
    raw_representation; Core serialization keeps it and Durable Task rejects
    non-JSON shared state, which failed every cited Container Apps answer.
    """
    messages = getattr(result, "messages", None)
    contents = getattr(result, "contents", None)
    for content in (
        [c for message in messages for c in message.contents] if messages is not None else contents or []
    ):
        annotations = getattr(content, "annotations", None)
        if annotations:
            content.annotations = [
                {k: v for k, v in item.items() if k != "raw_representation"} if isinstance(item, dict) else item
                for item in annotations
            ]
    return result


def hosted_identity(auth_mode: str = "user_delegated") -> ToolIdentity:
    from azure.ai.agentserver.core import get_request_context
    from util.foundry_platform import require_foundry_call_id

    if auth_mode not in {"user_delegated", "service_identity"}:
        raise ValueError("Unsupported HOSTED_AGENT_AUTH_MODE.")
    context = get_request_context()
    if context is None or not context.user_id:
        if auth_mode == "service_identity":
            raise ValueError(
                "The pinned native host requires a trusted platform caller partition and call ID "
                "for service callers too. No end-user identity can be fabricated; "
                "the gateway must supply the service principal's native storage context."
            )
        raise ValueError("Hosted tools require trusted platform user context.")
    # user_id is an opaque SDK storage partition, not a document authorization
    # assertion. App-only callers must receive it from the platform, never the UI.
    call_id = require_foundry_call_id(context.platform_headers())
    return ToolIdentity(call_id=call_id)


def model_client(settings: RuntimeSettings, credential: Any) -> Any:
    """Return the selected model route; a Gateway route never falls back to Foundry."""
    if settings.gateway_base_url is None:
        return FoundryChatClient(
            project_endpoint=settings.project_endpoint, model=settings.model,
            credential=credential, timeout=60,
        )
    from azure.identity import get_bearer_token_provider
    from openai import AsyncOpenAI

    token = get_bearer_token_provider(credential, GATEWAY_SCOPE)

    async def gateway_token() -> str:
        # The sync credential is safe across Durable activity event loops.
        return await asyncio.to_thread(token)

    # The Gateway publishes the deployment as a model alias of the same name.
    return OpenAIChatClient(
        model=settings.model,
        async_client=AsyncOpenAI(
            base_url=settings.gateway_base_url, api_key=gateway_token, timeout=60,
        ),
    )


def create_agent(
    config: NativeConfig, *, snapshot: FunctionalSnapshot | None = None,
    client: Any = None, identity_provider: Callable[[], ToolIdentity] = ToolIdentity,
    definition_id: str = AGENT_NAME, workflow_ordinal: int = 0,
) -> Agent:
    if not definition_id or type(workflow_ordinal) is not int or workflow_ordinal < 0:
        raise ValueError("Presentation requires a stable definition ID and nonnegative occurrence ordinal.")
    settings = config.settings
    if settings is None:
        raise ValueError("Native configuration must be opened before building an agent.")
    chat_client = client or model_client(settings, config.sync_credential)
    toolbox = (
        knowledge_toolbox(settings.toolbox_endpoint, config.sync_credential)
        if settings.toolbox_endpoint else None
    )

    @agent_middleware
    async def configure(context: AgentContext, call_next: Callable[[], Awaitable[None]]) -> None:
        view = await config.view(snapshot)
        selected = presentation_settings(view.get("AGENT_PRESENTATION_SETTINGS", None, type=None), definition_id)
        identity = identity_provider()
        if identity.call_id:
            context.client_kwargs = {
                **dict(context.client_kwargs or {}),
                "extra_headers": {FOUNDRY_CALL_ID_HEADER: identity.call_id},
            }
        resources = AsyncExitStack()
        defer_cleanup = False
        try:
            managed = list(toolbox.functions) if toolbox is not None else []
            if toolbox is not None and not any(tool.name == KNOWLEDGE_TOOL for tool in managed):
                raise ValueError("The configured Toolbox does not expose knowledge_base_retrieve.")
            context.tools = [*managed, *await compose_tools(view, identity, resources)]
            tool_choice = retrieval_tool_choice(view, context.tools)
            # Reasoning models (the default gpt-5-nano) reject temperature, so it is sent only
            # when an operator configures CHAT_TEMPERATURE for a model that accepts it.
            raw_temperature = view.get("CHAT_TEMPERATURE", None, type=None)
            temperature = None if raw_temperature in (None, "") else float(raw_temperature)
            context.options = {
                **dict(context.options or {}),
                **({"temperature": temperature} if temperature is not None else {}),
                "max_tokens": view.get("CHAT_OUTPUT_TOKENS", 2048, type=int),
                **({"tool_choice": tool_choice} if tool_choice else {}),
            }
            if context.stream:
                # Native middleware owns lazy-stream cleanup, not a browser socket.
                context.stream_cleanup_hooks.append(resources.aclose)
            await compose_presentation(context, call_next, chat_client, selected, definition_id,
                                       workflow_ordinal=workflow_ordinal)
            # Document paths come from raw Search output, so map them before stripping raw objects.
            if isinstance(context.result, ResponseStream):
                context.result = (
                    context.result.with_transform_hook(_without_annotation_raw)
                    .with_result_hook(with_document_filepaths)
                    .with_result_hook(_without_annotation_raw)
                )
            elif context.result is not None:
                context.result = _without_annotation_raw(with_document_filepaths(context.result))
            defer_cleanup = context.stream
        finally:
            if not defer_cleanup:
                await resources.aclose()

    return Agent(
        client=chat_client,
        name=definition_id, id=definition_id, instructions=_instructions,
        tools=toolbox,
        middleware=[configure, enforce_tool_outcomes(settings.auth_mode), capture_result],
    )


def agent_factory(
    config: NativeConfig, identity_provider: Callable[[], ToolIdentity] = ToolIdentity,
) -> Callable[[FunctionalSnapshot | None], AbstractAsyncContextManager[Agent]]:
    @asynccontextmanager
    async def factory(snapshot: FunctionalSnapshot | None = None) -> AsyncIterator[Agent]:
        async with create_agent(config, snapshot=snapshot, identity_provider=identity_provider) as agent:
            yield agent
    return factory
