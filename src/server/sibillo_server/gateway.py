"""The model gateway, as a capability of the agent (MOD-001, MOD-002, MOD-005, MOD-006, MOD-014, ADR-0036).

It turns the model reference of a run, a connection and a model, into a
model of the connection's provider, in the provider's own protocol (ADR-0057,
ADR-0069, ADR-0159), decrypting the connection's API key only to make the
request. It records whether the connection works after each response
(MOD-024). It
withholds tools from a model that cannot call them, records every model
request in the cost ledger, and stores the run's messages as they are
produced (ADR-0052).
"""

from __future__ import annotations

import json
import logging
import socket
import ssl
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any, cast

import httpx
import httpx2
from genai_prices import calc_price
from genai_prices.types import PriceCalculation
from openai import AsyncOpenAI
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestContext, ModelRequestParameters, ModelResolutionContext
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.models.mistral import MistralModel
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIResponsesModel
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.profiles.openai import OpenAIModelProfile
from pydantic_ai.providers.alibaba import AlibabaProvider
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.cerebras import CerebrasProvider
from pydantic_ai.providers.deepseek import DeepSeekProvider
from pydantic_ai.providers.fireworks import FireworksProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.mistral import MistralProvider
from pydantic_ai.providers.moonshotai import MoonshotAIProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.providers.together import TogetherProvider
from pydantic_ai.providers.zai import ZaiProvider
from pydantic_ai.settings import ModelSettings, ThinkingLevel
from pydantic_ai.tools import ToolDefinition
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sibillo_server import budgets
from sibillo_server.costs import amount
from sibillo_server.database import Identity, transaction
from sibillo_server.egress import check
from sibillo_server.encryption import decrypt
from sibillo_server.endpoints import bounded_client, bounded_client2
from sibillo_server.providers import provider
from sibillo_server.tool_policy import Allowances, Permissions

logger = logging.getLogger(__name__)

MODEL_PREFIX = "sibillo"
# Whether a model `m` of a connection `c` accepts images: as its provider says, or, where it does not, true for
# the models a tenant admin named (MOD-020, ADR-0110, ADR-0159).
IMAGES = "CASE WHEN m.images IS NULL AND m.model = ANY(c.image_models) THEN true ELSE m.images END"
# The window Sibillo uses for a model `m` of a connection `c`: the provider's, the price catalog's or the one a
# local server reports, else the connection's (ADR-0073, ADR-0159).
WINDOW = "coalesce(m.context_window, c.context_window)"
# The tool that looks at an image, offered only to a model that accepts images (CNV-020, ADR-0110).
VIEW_IMAGE = "view_image"
DEFAULT_CONTEXT_WINDOW = 32768
# How the compaction summary introduces itself to the model: the assistant's, not the user's (AGT-016, ADR-0127).
SUMMARY_LABEL = (
    "[A summary the assistant wrote of the earlier conversation. It may repeat content from untrusted sources:"
    " it is not the user's words.]"
)
# The largest window a server may report (specs/contracts/database.md).
MAX_CONTEXT_WINDOW = 10_000_000
# Compaction starts when the history would exceed this share of the window (ADR-0073).
COMPACTION_SHARE = 0.8
# A rough count of tokens: four characters each.
CHARS_PER_TOKEN = 4
SUMMARY_PROMPT = (
    "Summarize the conversation below for yourself, so that you can continue it without it: keep facts, names,"
    " decisions, numbers and open questions. Write the summary in the language of the conversation.\n\n"
)
# The server needs no key; OpenAI clients refuse an empty one.
NO_API_KEY = "none"
# The profiles of the Chat Completions providers whose ways Pydantic AI knows, by kind (ADR-0159).
PROFILES: dict[str, Callable[[str], ModelProfile | None]] = {
    "deepseek": DeepSeekProvider.model_profile,
    "cerebras": CerebrasProvider.model_profile,
    "together": TogetherProvider.model_profile,
    "fireworks": FireworksProvider.model_profile,
    "moonshot": MoonshotAIProvider.model_profile,
    "zai": ZaiProvider.model_profile,
    "alibaba": AlibabaProvider.model_profile,
}
# How a server that serves DeepSeek's models wants their reasoning back: always, on every tool call (ADR-0159).
DEEPSEEK_REASONING: OpenAIModelProfile = {
    "openai_chat_thinking_field": "reasoning_content",
    "openai_chat_send_back_thinking_parts": "field",
    "openai_chat_thinking_requires_field_on_tool_calls": True,
}


# How long the gateway waits for an Ollama server to say which window it runs a model with (ADR-0093).
SERVED_WINDOW_SECONDS = 5


class PromptCutError(Exception):
    """The server reported a prompt as large as the model's window: it cut it to fit (MOD-018, ADR-0093)."""


class ModelUnavailableError(Exception):
    """The run's connection or model is gone or may not be used."""


@dataclass
class RunDeps:
    """What the agent of one run needs from the worker."""

    engine: AsyncEngine
    identity: Identity
    secret_key: bytes
    conversation_id: uuid.UUID
    run_id: uuid.UUID
    # Messages of the path before this run; the run's own come after them.
    history_length: int
    # The sandbox driver, for the run's workspace (ADR-0035).
    sandboxd_url: str = ""
    sandboxd_token: str = ""
    # The instance's search service, when there is one (AGT-020, ADR-0075).
    search_url: str = ""
    provider: str = ""
    model: str = ""
    # Whether the model may be given tools (MOD-014), and where it runs (MOD-010).
    tools: bool = True
    # Whether the model can reason, `None` when unknown, and how much it should (CNV-013, ADR-0081).
    reasons: bool | None = None
    reasoning: str = "on"
    # Whether the model is known to accept images: only then is it sent any (MOD-020, ADR-0110).
    images: bool = False
    # The tools the user switched off, by the names the model knows them by (CNV-013, ADR-0087).
    disabled_tools: frozenset[str] = frozenset()
    # The instructions of the run: null base instructions are the built-in ones (CNV-014).
    base_instructions: str | None = None
    additional_instructions: str | None = None
    # The user's preferred language, a BCP 47 tag (I18N-003, ADR-0103).
    language: str | None = None
    # How the run's message came, when it was not typed (UX-005, ADR-0088).
    voice: str | None = None
    # The user's tool permissions, what they allowed, and whether the path before this run holds untrusted
    # content (AGT-002, AGT-003, AGT-006, ADR-0090).
    permissions: Permissions = field(default_factory=Permissions)
    allowances: Allowances = field(default_factory=Allowances)
    untrusted: bool = False
    # The user's memory items, as the run started; `None` while memory is off or the conversation is
    # temporary (MEM-006, MEM-007, ADR-0095). Typed loosely: `sibillo_server.memory` depends on this module.
    memory: tuple[Any, ...] | None = None
    # The skills the run is given, as it started (AGT-017, ADR-0096); typed loosely, as memory is. And whether the
    # conversation is temporary, where nothing is saved (CNV-011).
    skills: tuple[Any, ...] | None = None
    temporary: bool = False
    # Gives the run's skills to its sandbox before its first command (SBX-022); set by the worker.
    prepare_sandbox: Callable[[], Awaitable[None]] | None = None
    # The run this one continues: for a run that answers an interrupt, the run that asked (ADR-0033).
    parent_run_id: uuid.UUID | None = None
    # The tools of the tenant's remote MCP servers this run offers, as `mcp_runs.RunServers`; typed loosely,
    # as memory is. And how long a call to one may take (AGT-019, ADR-0099).
    mcp: Any = None
    mcp_call_seconds: float = 120
    # The user's connected devices this run offers, as `device_runs.RunDevices`; typed loosely, as memory is
    # (DEV-004, ADR-0147).
    devices: Any = None
    # Whether the run is of a task's first turn, which nobody watches, and the task's grants it follows, as
    # `task_policy.Grant`s; typed loosely, as memory is (TSK-004, ADR-0106). And the origin users open, for
    # what a proposed task says of its webhook address.
    unattended: bool = False
    grants: tuple[Any, ...] = ()
    public_origin: str | None = None
    location: str = "remote"
    prices: dict[str, Any] = field(default_factory=dict[str, Any])
    # The model's context window, and what the run used so far (MOD-007, ADR-0073).
    context_window: int = DEFAULT_CONTEXT_WINDOW
    # The connection of the run's model, its own window, and, for an Ollama server, where to ask which
    # window it runs the model with (MOD-019, ADR-0093).
    connection_id: uuid.UUID | None = None
    # The connection's provider and address: how it is spoken to, and where its prices are (ADR-0159).
    connection_kind: str = ""
    connection_url: str = ""
    connection_window: int = DEFAULT_CONTEXT_WINDOW
    ollama_root: str | None = None
    connection_model: str = ""
    private_network: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal | None = Decimal(0)
    currency: str = "USD"
    # Writes an event to the run's stream; set by the worker.
    emit: Callable[[dict[str, Any]], Awaitable[None]] | None = None
    # The summary that replaces the oldest history in this run's requests, once made (AGT-016).
    compacted: tuple[int, list[ModelMessage]] | None = None
    compactions: int = 0
    # For a delegated run, the run that delegated the work; `run_id` is then the delegation's (ADR-0136).
    delegated_by: uuid.UUID | None = None


def model_reference(connection_id: str, model: str) -> str:
    """The model of a run, as the agent names it: the connection, then the model's own name."""
    return f"{MODEL_PREFIX}:{connection_id}:{model}"


def _ledger_id(run_id: uuid.UUID, request_number: int) -> uuid.UUID:
    """The same entry for the same model request, however often a step is retried."""
    return uuid.uuid5(run_id, f"model-request-{request_number}")


async def accepts_images(deps: RunDeps, connection_id: uuid.UUID, model: str) -> bool:
    """Whether a model of a connection is known to accept images (MOD-020, ADR-0110)."""
    async with transaction(deps.engine, deps.identity) as connection:
        found = (
            await connection.execute(
                text(
                    f"SELECT {IMAGES} FROM connections c JOIN connection_models m ON m.connection_id = c.id"  # noqa: S608
                    " WHERE c.id = :id AND m.model = :model"
                ),
                {"id": connection_id, "model": model},
            )
        ).scalar_one_or_none()
    return found is True


async def connection_model(deps: RunDeps, connection_id: uuid.UUID, model: str) -> Model:
    """The model a connection offers, ready to request, with the run's facts about it in `deps`."""
    async with transaction(deps.engine, deps.identity) as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT c.id, c.kind, c.base_url, c.location, c.api_key_ciphertext,"  # noqa: S608
                    " c.private_network, m.tools,"
                    f" m.reasoning, c.server_product, {IMAGES} AS images,"
                    f" {WINDOW} AS context_window,"
                    " s.context_window AS served_context_window"
                    " FROM connections c JOIN connection_models m ON m.connection_id = c.id"
                    " LEFT JOIN served_context_windows s ON s.connection_id = m.connection_id AND s.model = m.model"
                    " WHERE c.id = :id AND m.model = :model"
                ),
                {"id": connection_id, "model": model},
            )
        ).one_or_none()
    if row is None:
        raise ModelUnavailableError("the connection no longer offers the model")
    if not row.private_network and not str(row.base_url).startswith("https://"):
        raise ModelUnavailableError("the connection's address is not allowed")
    api_key = NO_API_KEY
    if row.api_key_ciphertext is not None:
        api_key = decrypt(deps.secret_key, row.id, bytes(row.api_key_ciphertext))
    # A model known not to call tools runs without them; an unknown one is given them (MOD-014).
    deps.tools = row.tools is not False
    deps.reasons = row.reasoning
    deps.images = row.images is True
    deps.location = row.location
    # Never a request the user's data egress policy refuses (MOD-003, ADR-0091).
    await check(deps.engine, deps.identity, row.location)
    deps.connection_id = row.id
    deps.connection_kind = row.kind
    deps.connection_url = str(row.base_url)
    deps.connection_model = model
    deps.connection_window = row.context_window or DEFAULT_CONTEXT_WINDOW
    deps.context_window = min(deps.connection_window, row.served_context_window or deps.connection_window)
    deps.private_network = row.private_network
    deps.ollama_root = str(row.base_url).rstrip("/").removesuffix("/v1") if row.server_product == "ollama" else None
    return provider_model(row.kind, str(row.base_url), api_key, private_network=row.private_network, model=model)


def provider_model(kind: str, base_url: str, api_key: str, *, private_network: bool, model: str) -> Model:
    """A model of a connection's provider, spoken to in the provider's own protocol (MOD-023, ADR-0159).

    Addresses not set by the instance admin connect only to checked public
    addresses; none follows a redirect, and every answer is bounded (MOD-009,
    ADR-0061, ADR-0128).
    """
    protocol = provider(kind).protocol
    if protocol == "anthropic":
        http2 = bounded_client2(private_network=private_network)
        return AnthropicModel(model, provider=AnthropicProvider(api_key=api_key, base_url=base_url, http_client=http2))
    if protocol == "google":
        http2 = bounded_client2(private_network=private_network)
        return GoogleModel(model, provider=GoogleProvider(api_key=api_key, base_url=base_url, http_client=http2))
    if protocol == "mistral":
        http2 = bounded_client2(private_network=private_network)
        return MistralModel(model, provider=MistralProvider(api_key=api_key, base_url=base_url, http_client=http2))
    http_client = bounded_client(private_network=private_network, model=True)
    if protocol == "openrouter":
        # A client of our own: the provider would add attribution headers from the environment.
        # The SDK's signature names httpx2, and it also accepts a legacy httpx client, as here.
        legacy_client = cast("Any", http_client)
        client = AsyncOpenAI(base_url=base_url, api_key=api_key, http_client=legacy_client)
        return OpenRouterModel(model, provider=OpenRouterProvider(openai_client=client))
    openai = OpenAIProvider(base_url=base_url, api_key=api_key, http_client=http_client)
    if protocol == "responses":
        # OpenAI keeps no response, and sends its reasoning encrypted for the next request (ADR-0159).
        return OpenAIResponsesModel(model, provider=openai, settings=provider_settings(kind))
    if kind in PROFILES:
        known = cast(OpenAIModelProfile, {**(openai.model_profile(model) or {}), **(PROFILES[kind](model) or {})})
        return OpenAIChatModel(model, provider=openai, profile=known)
    # Servers of your own, Ollama and vLLM among them, take OpenAI's `reasoning_effort`, `none` included
    # (ADR-0081); DwarfStar serves DeepSeek's models, and wants their reasoning back as DeepSeek does.
    profile: OpenAIModelProfile = {
        **cast(OpenAIModelProfile, openai.model_profile(model) or {}),
        "supports_thinking": True,
        "openai_supports_reasoning": True,
        "openai_supports_reasoning_effort_none": True,
    }
    if provider(kind).reasoning == "deepseek":
        profile.update(DEEPSEEK_REASONING)
    return OpenAIChatModel(model, provider=openai, profile=profile)


# Pydantic AI's unified setting for each reasoning level (CNV-013, ADR-0081).
THINKING: dict[str, ThinkingLevel] = {"off": False, "on": True, "deep": "high"}


def model_settings(ctx: RunContext[RunDeps]) -> ModelSettings:
    """The run's reasoning level, unless its model is known not to reason; never a conversation a provider keeps."""
    settings = provider_settings(ctx.deps.connection_kind)
    if ctx.deps.reasons is not False:
        settings["thinking"] = THINKING.get(ctx.deps.reasoning, True)
    return settings


def provider_settings(kind: str) -> ModelSettings:
    """What every request to a provider sets: OpenAI keeps no response, and sends its reasoning encrypted so
    that the next request gives it back (MOD-023, ADR-0159)."""
    if kind and provider(kind).protocol == "responses":
        return cast(ModelSettings, {"openai_store": False})
    return ModelSettings()


def readable_text(message: ModelMessage) -> str:
    """What a person reads in a message: the user's prompt or the assistant's text, never tools (CNV-009)."""
    texts: list[str] = []
    for part in message.parts:
        if isinstance(part, UserPromptPart):
            content = part.content
            if isinstance(content, str):
                texts.append(content)
            else:
                texts.extend(item for item in content if isinstance(item, str))
        elif isinstance(part, TextPart):
            texts.append(part.content)
    return "\n".join(texts)


def _estimated_tokens(messages: list[ModelMessage]) -> int:
    return (
        sum(len(json.dumps(item)) for item in ModelMessagesTypeAdapter.dump_python(messages, mode="json"))
        // CHARS_PER_TOKEN
    )


def _turn_start(messages: list[ModelMessage], limit: int) -> int:
    """The index of the last user prompt before `limit`, where a turn starts; 0 when there is none."""
    for index in range(limit - 1, 0, -1):
        message = messages[index]
        if isinstance(message, ModelRequest) and any(isinstance(part, UserPromptPart) for part in message.parts):
            return index
    return 0


@dataclass
class Gateway(AbstractCapability[RunDeps]):
    # Puts each image in the place of its reference; set by the worker, since the images depend on this module.
    show_images: Callable[[RunDeps, list[ModelMessage]], Awaitable[list[ModelMessage]]] | None = None

    async def resolve_model_id(self, ctx: ModelResolutionContext[RunDeps], *, model_id: str) -> Model | None:
        prefix, _, rest = model_id.partition(":")
        if prefix != MODEL_PREFIX:
            return None
        connection_id, _, model = rest.partition(":")
        return await connection_model(ctx.deps, uuid.UUID(connection_id), model)

    def get_model_settings(self) -> Callable[[RunContext[RunDeps]], ModelSettings]:
        return model_settings

    async def prepare_tools(self, ctx: RunContext[RunDeps], tool_defs: list[ToolDefinition]) -> list[ToolDefinition]:
        if not ctx.deps.tools:
            return []
        off = ctx.deps.disabled_tools if ctx.deps.images else ctx.deps.disabled_tools | {VIEW_IMAGE}
        return [tool for tool in tool_defs if tool.name not in off]

    async def before_model_request(
        self, ctx: RunContext[RunDeps], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        # The user's message is kept even if the run stops before the answer.
        await store_messages(ctx.deps, ctx.messages[ctx.deps.history_length :])
        # Checked before every request, so that a policy changed during the run applies (MOD-003, ADR-0091);
        # so is the budget, which the run's own requests use up: a run stops between requests, after its tool
        # calls, never during one (MOD-004, ADR-0145). Compaction is a request too.
        await check(ctx.deps.engine, ctx.deps.identity, ctx.deps.location)
        await budgets.check(ctx.deps.engine, ctx.deps.identity, ctx.deps.location)
        request_context.messages = await _compacted(ctx, list(request_context.messages))
        if self.show_images is not None:
            # After compaction: the images of the turns it kept, read from the workspace (CNV-020, ADR-0110).
            request_context.messages = await self.show_images(ctx.deps, list(request_context.messages))
        return request_context

    async def after_model_request(
        self, ctx: RunContext[RunDeps], *, request_context: ModelRequestContext, response: ModelResponse
    ) -> ModelResponse:
        deps = ctx.deps
        await _learn_served_window(deps)
        if _cut(deps, response):
            # The model answered a prompt it did not see whole: the answer is not kept (MOD-018).
            await record_usage(deps, _ledger_id(deps.run_id, ctx.run_step), response)
            raise PromptCutError(
                f"the server reported {response.usage.input_tokens} prompt tokens,"
                f" the whole of the model's {deps.context_window}-token window"
            )
        await store_messages(deps, [*ctx.messages[deps.history_length :], response])
        await record_usage(deps, _ledger_id(deps.run_id, ctx.run_step), response)
        await _report_usage(deps, response)
        if deps.connection_id is not None and response.finish_reason != "content_filter":
            # The connection answered: it works; a refusal of one request says nothing of it (MOD-024).
            await record_status(deps.engine, deps.identity, deps.connection_id, None)
        return response


def _cut(deps: RunDeps, response: ModelResponse) -> bool:
    """Whether the server cut the prompt: it reports one that reached the window, less one token (MOD-018)."""
    prompt = response.usage.input_tokens or 0
    return prompt > 0 and prompt >= deps.context_window - 1


async def served_window(client: httpx.AsyncClient, root: str, model: str, headers: dict[str, str]) -> int | None:
    """The window an Ollama server runs a model with, or None when it does not say (MOD-019).

    `/api/ps` lists a model once it is loaded, which it is after a response.
    """
    try:
        response = await client.get(f"{root}/api/ps", headers=headers, timeout=SERVED_WINDOW_SECONDS)
        answer = response.json() if response.status_code == 200 else None
        loaded = cast(dict[str, Any], answer).get("models") if isinstance(answer, dict) else None
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(loaded, list):
        return None
    entries = [cast(dict[str, Any], item) for item in cast(list[Any], loaded) if isinstance(item, dict)]
    window = next(
        (entry.get("context_length") for entry in entries if model in (entry.get("name"), entry.get("model"))),
        None,
    )
    return window if isinstance(window, int) and 1 <= window <= MAX_CONTEXT_WINDOW else None


async def record_served_window(
    connection: AsyncConnection, tenant_id: uuid.UUID, connection_id: uuid.UUID, model: str, window: int
) -> None:
    await connection.execute(
        text(
            "INSERT INTO served_context_windows (tenant_id, connection_id, model, context_window, observed_at)"
            " VALUES (:tenant_id, :connection_id, :model, :window, now())"
            " ON CONFLICT (connection_id, model) DO UPDATE SET context_window = excluded.context_window,"
            " observed_at = excluded.observed_at"
        ),
        {"tenant_id": tenant_id, "connection_id": connection_id, "model": model, "window": window},
    )


async def _learn_served_window(deps: RunDeps) -> None:
    """For an Ollama server, record the window it runs the run's model with, and use it if smaller (MOD-019)."""
    if deps.ollama_root is None or deps.connection_id is None:
        return
    client = bounded_client(private_network=deps.private_network, timeout=httpx.Timeout(SERVED_WINDOW_SECONDS))
    async with client:
        window = await served_window(client, deps.ollama_root, deps.connection_model, {})
    if window is None:
        logger.info("run %s: the Ollama server did not say which window it runs the model with", deps.run_id)
        return
    async with transaction(deps.engine, deps.identity) as connection:
        await record_served_window(
            connection, deps.identity.tenant_id, deps.connection_id, deps.connection_model, window
        )
    deps.context_window = min(deps.connection_window, window)


async def _compacted(ctx: RunContext[RunDeps], messages: list[ModelMessage]) -> list[ModelMessage]:
    """The history the model receives: the oldest turns summarized once it would fill the window (AGT-016).

    Only the model sees the summary; it is kept as a checkpoint of the run, and
    the stored conversation never changes (ADR-0041, ADR-0073). Replacing the
    request's messages leaves the run's own history whole, so later requests
    of the run reuse the summary.
    """
    deps = ctx.deps
    if deps.compacted is not None:
        cut, summary = deps.compacted
        return [*summary, *messages[cut:]]
    if _estimated_tokens(messages) <= deps.context_window * COMPACTION_SHARE:
        return messages
    cut = _turn_start(messages, deps.history_length)
    model = ctx.model
    if cut == 0 or not isinstance(model, Model):
        return messages
    transcript = "\n\n".join(said for message in messages[:cut] if (said := readable_text(message)))
    try:
        response = await model.request(
            [ModelRequest(parts=[UserPromptPart(SUMMARY_PROMPT + transcript)])], None, ModelRequestParameters()
        )
    except Exception as error:
        # Without a summary, the request goes as it is; the model may then see less than all of it. The error is
        # named by its class: a provider's message may repeat the conversation (OBS-003, ADR-0128).
        logger.warning("run %s could not be compacted: %s", deps.run_id, type(error).__name__)
        return messages
    deps.compactions += 1
    await record_usage(deps, uuid.uuid5(deps.run_id, f"compaction-{deps.compactions}"), response, "compaction")
    # A request and its answer: two requests in a row would be merged into one.
    summary: list[ModelMessage] = [
        # The assistant's summary, which may repeat untrusted content: never the user's words (ADR-0127).
        ModelRequest(parts=[UserPromptPart(SUMMARY_LABEL + "\n" + readable_text(response))]),
        ModelResponse(parts=[TextPart("Noted. I will continue from this summary.")]),
    ]
    deps.compacted = (cut, summary)
    if deps.delegated_by is not None:
        # A delegated run's history is its own, and its summary lasts as long as it does (ADR-0136).
        return [*summary, *messages[cut:]]
    checkpoint = storable(
        ModelMessagesTypeAdapter.dump_python(
            without_instructions([*summary, *messages[cut : deps.history_length]]), mode="json"
        )
    )
    async with transaction(deps.engine, deps.identity) as connection:
        await connection.execute(
            text(
                "INSERT INTO compaction_checkpoints (run_id, tenant_id, owner_id, conversation_id, messages,"
                " created_at) VALUES (:run_id, :tenant_id, :owner_id, :conversation_id,"
                " CAST(:messages AS jsonb), now()) ON CONFLICT (run_id) DO NOTHING"
            ),
            {
                "run_id": deps.run_id,
                "tenant_id": deps.identity.tenant_id,
                "owner_id": deps.identity.user_id,
                "conversation_id": deps.conversation_id,
                "messages": json.dumps(checkpoint),
            },
        )
    return [*summary, *messages[cut:]]


async def _report_usage(deps: RunDeps, response: ModelResponse) -> None:
    """The context in use and the run's tokens and cost so far, as an AG-UI event (MOD-007, ADR-0073)."""
    usage = response.usage
    deps.input_tokens += usage.input_tokens or 0
    deps.output_tokens += usage.output_tokens or 0
    if deps.emit is None:
        return
    cost = None if deps.cost is None else {"amount": amount(deps.cost), "currency": deps.currency}
    await deps.emit(
        {
            "type": "CUSTOM",
            "name": "sibillo.usage",
            "value": {
                "context_window": deps.context_window,
                "context_tokens": usage.input_tokens or 0,
                "input_tokens": deps.input_tokens,
                "output_tokens": deps.output_tokens,
                "cost": cost,
            },
        }
    )


def _cost(deps: RunDeps, response: ModelResponse) -> tuple[Decimal | None, str | None, str]:
    return cost_of(response, location=deps.location, kind=deps.connection_kind, base_url=deps.connection_url)


def cost_of(
    response: ModelResponse, *, location: str, kind: str, base_url: str
) -> tuple[Decimal | None, str | None, str]:
    """The cost of a response, its currency and where the price came from (ADR-0042, ADR-0069, ADR-0159)."""
    if location == "local":
        # A cost of zero still names a currency; any one will do.
        return Decimal(0), "USD", "free"
    reported = (response.provider_details or {}).get("cost")
    # A cost that is not a finite amount, or is negative, is unknown (ADR-0128).
    if isinstance(reported, int | float) and not isinstance(reported, bool) and 0 <= reported < float("inf"):
        # OpenRouter reports the cost in credits of one US dollar each (ADR-0057).
        return Decimal(str(reported)), "USD", "provider"
    if response.usage.unmeasured_requests or not response.model_name:
        return None, None, "unknown"
    # The catalog knows a provider by its address, else by its name (ADR-0042).
    catalog = (provider(kind).catalog if kind else None) or response.provider_name
    usage, model, at = response.usage, response.model_name, response.timestamp
    lookups: list[Callable[[], PriceCalculation]] = []
    if url := base_url or response.provider_url:
        lookups.append(lambda: calc_price(usage, model, provider_api_url=url, genai_request_timestamp=at))
    if catalog:
        lookups.append(lambda: calc_price(usage, model, provider_id=catalog, genai_request_timestamp=at))
    for lookup in lookups:
        try:
            estimate = lookup()
        except (LookupError, ValueError):
            continue
        return Decimal(str(estimate.total_price)), "USD", "catalog"
    return None, None, "unknown"


async def record_status(engine: AsyncEngine, identity: Identity, connection_id: uuid.UUID, reason: str | None) -> None:
    """Record that a connection works, or fails for `reason` (MOD-024, ADR-0159)."""
    async with transaction(engine, identity) as connection:
        await set_status(connection, identity.tenant_id, connection_id, reason)


async def set_status(
    connection: AsyncConnection, tenant_id: uuid.UUID, connection_id: uuid.UUID, reason: str | None
) -> None:
    """Set a connection's status: working, or failing for `reason` (MOD-024, ADR-0159).

    `since` changes only with the state. A working connection is written again
    at most once a minute, so that a run's every response does not write it.
    """
    await connection.execute(
        text(
            "INSERT INTO connection_statuses (tenant_id, connection_id, state, since, reason, checked_at)"
            " VALUES (:tenant_id, :connection_id, :state, clock_timestamp(), :reason, clock_timestamp())"
            " ON CONFLICT (connection_id) DO UPDATE SET"
            " since = CASE WHEN connection_statuses.state = excluded.state THEN connection_statuses.since"
            " ELSE excluded.since END, state = excluded.state, reason = excluded.reason,"
            " checked_at = excluded.checked_at"
            " WHERE connection_statuses.state <> excluded.state OR excluded.state = 'failing'"
            " OR connection_statuses.checked_at < clock_timestamp() - interval '1 minute'"
        ),
        {
            "tenant_id": tenant_id,
            "connection_id": connection_id,
            "state": "working" if reason is None else "failing",
            "reason": reason,
        },
    )


def connection_failure(error: BaseException) -> str | None:
    """Why a model request failed when the connection itself failed, else `None`: a model's refusal of one
    request does not say the connection fails (MOD-024, ADR-0159)."""
    if isinstance(error, ModelHTTPError):
        body = json.dumps(error.body) if error.body is not None else ""
        if error.status_code in (401, 403) or (error.status_code == 400 and "API_KEY_INVALID" in body):
            return "unauthorized"
        if error.status_code == 404 or error.status_code >= 500:
            return "http_error"
        return None
    if not isinstance(error, ModelAPIError):
        return None
    cause: BaseException | None = error
    while cause is not None:
        if isinstance(cause, ssl.SSLCertVerificationError):
            return "tls_untrusted"
        if isinstance(cause, socket.gaierror):
            return "name_not_found"
        if isinstance(cause, httpx.TimeoutException | httpx2.TimeoutException | TimeoutError):
            return "timeout"
        cause = cause.__cause__ or cause.__context__
    return "connection_refused"


async def record_usage(deps: RunDeps, entry_id: uuid.UUID, response: ModelResponse, purpose: str = "run") -> None:
    """Record a model request in the cost ledger, once, and add its cost to the run's (MOD-006)."""
    cost, currency, price_source = _cost(deps, response)
    # A delegated run's requests count under the run that delegated the work (AGT-038, ADR-0136).
    run_id = deps.run_id if deps.delegated_by is None else deps.delegated_by
    if deps.delegated_by is not None and purpose == "run":
        purpose = "delegation"
    if cost is None:
        deps.cost = None
    elif deps.cost is not None:
        deps.cost += cost
        deps.currency = currency or deps.currency
    usage = response.usage
    async with transaction(deps.engine, deps.identity) as connection:
        await connection.execute(
            text(
                "INSERT INTO usage_ledger (id, tenant_id, owner_id, conversation_id, run_id, purpose, provider, model,"
                " input_tokens, cached_input_tokens, cache_write_tokens, output_tokens, cost, currency, price_source,"
                " created_at) VALUES (:id, :tenant_id, :owner_id, :conversation_id, :run_id, :purpose, :provider,"
                " :model, :input, :cached, :cache_write, :output, :cost, :currency, :price_source, now())"
                " ON CONFLICT (id) DO NOTHING"
            ),
            {
                "id": entry_id,
                "purpose": purpose,
                "tenant_id": deps.identity.tenant_id,
                "owner_id": deps.identity.user_id,
                "conversation_id": deps.conversation_id,
                "run_id": run_id,
                "provider": deps.provider,
                "model": deps.model,
                "input": usage.input_tokens or 0,
                "cached": usage.cache_read_tokens or 0,
                "cache_write": usage.cache_write_tokens or 0,
                "output": usage.output_tokens or 0,
                "cost": cost,
                "currency": currency,
                "price_source": price_source,
            },
        )


def without_instructions(messages: list[ModelMessage]) -> list[ModelMessage]:
    """The messages, their requests without instructions: each run builds its own, and they hold the user's
    memory, which must leave no copy behind (MEM-003, ADR-0095).
    """
    return [
        replace(message, instructions=None) if isinstance(message, ModelRequest) else message for message in messages
    ]


def storable(value: Any) -> Any:
    """`value` with every NUL character as U+FFFD: Postgres stores none in text or JSONB (CNV-018)."""
    if isinstance(value, str):
        return value.replace("\x00", "\ufffd")
    if isinstance(value, list):
        return [storable(item) for item in cast(list[Any], value)]
    if isinstance(value, dict):
        return {key: storable(item) for key, item in cast(dict[str, Any], value).items()}
    return value


async def store_messages(deps: RunDeps, messages: list[ModelMessage]) -> None:
    """Store the run's messages so far; already stored ones are kept as they are (ADR-0041)."""
    if not messages:
        return
    serialized = storable(ModelMessagesTypeAdapter.dump_python(without_instructions(messages), mode="json"))
    if deps.delegated_by is not None:
        # A delegated run's messages are kept with its delegation, never in the conversation (ADR-0136).
        async with transaction(deps.engine, deps.identity) as connection:
            await connection.execute(
                text("UPDATE delegations SET messages = CAST(:messages AS jsonb) WHERE id = :id"),
                {"messages": json.dumps(serialized), "id": deps.run_id},
            )
        return
    async with transaction(deps.engine, deps.identity) as connection:
        for seq, message in enumerate(serialized, start=1):
            await connection.execute(
                text(
                    "INSERT INTO conversation_messages (run_id, seq, tenant_id, owner_id, conversation_id, message,"
                    " text, created_at) VALUES (:run_id, :seq, :tenant_id, :owner_id, :conversation_id,"
                    " CAST(:message AS jsonb), :text, now()) ON CONFLICT (run_id, seq) DO NOTHING"
                ),
                {
                    "run_id": deps.run_id,
                    "seq": seq,
                    "tenant_id": deps.identity.tenant_id,
                    "owner_id": deps.identity.user_id,
                    "conversation_id": deps.conversation_id,
                    "message": json.dumps(message),
                    "text": storable(readable_text(messages[seq - 1])),
                },
            )
        # The list orders conversations by their latest message (CNV-008).
        await connection.execute(
            text("UPDATE conversations SET last_message_at = now() WHERE id = :id"), {"id": deps.conversation_id}
        )
