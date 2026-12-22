"""Connections of a tenant, their models, tests and status (MOD-008, MOD-009, MOD-011 to MOD-013, MOD-022 to
MOD-025, ADR-0069, ADR-0159).

A tenant admin manages the connections of their tenant; row-level security
enforces it, and the role checks here only choose between `403` and trying.
Every user of the tenant reads the models the connections offer, which the
server lists from each provider, completes from the price catalog, and keeps
in `connection_models`.
"""

from __future__ import annotations

import asyncio
import collections
import json
import logging
import re
import ssl
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, cast
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Request, Response, status
from pydantic_ai.direct import model_request
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError, UnexpectedModelBehavior
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import ToolDefinition
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sibillo_server import egress, errors, schemas
from sibillo_server.auth import Authenticated, Engine
from sibillo_server.credentials import uuid7
from sibillo_server.database import UNIQUE_VIOLATION, Identity, sqlstate, transaction
from sibillo_server.encryption import decrypt, encrypt
from sibillo_server.endpoints import Address, bounded_client, is_public, resolve
from sibillo_server.gateway import (
    IMAGES,
    NO_API_KEY,
    WINDOW,
    connection_failure,
    cost_of,
    provider_model,
    provider_settings,
    record_served_window,
    served_window,
    set_status,
)
from sibillo_server.providers import Provider, catalog_model, provider

logger = logging.getLogger(__name__)
router = APIRouter()

COLUMNS = (
    "c.id, c.name, c.kind, c.base_url, c.location, c.api_key_ciphertext IS NOT NULL AS has_api_key,"
    " c.private_network, c.context_window, c.image_models, c.models_refreshed_at, c.server_product, c.server_version,"
    " c.created_at, c.updated_at,"
    " (SELECT count(*) FROM connection_models m WHERE m.connection_id = c.id) AS model_count,"
    " s.state AS status_state, s.since AS status_since, s.checked_at AS status_checked_at,"
    " s.reason AS status_reason"
)
# The connections with their status, which a connection has from its first test or request (MOD-024).
FROM_CONNECTIONS = "FROM connections c LEFT JOIN connection_statuses s ON s.connection_id = c.id"
CONNECT_SECONDS = 10
READ_SECONDS = 20
RESOLVE_SECONDS = 5
# The most of a response a test quotes, and the longest technical detail.
EXCERPT_CHARS = 500
DETAIL_CHARS = 2000
# Lists older than this are listed again when someone reads them (ADR-0069).
REFRESH_SECONDS = 24 * 3600
TESTS_PER_MINUTE = 20
# The context window of a server's models until its admin sets it (ADR-0073).
DEFAULT_CONTEXT_WINDOW = 32768
TOKENS_PER_PRICE = Decimal(1_000_000)
# Recognizing an Ollama server, and asking it about its models (MOD-019, ADR-0093); asking a local server
# about the window and abilities of its models (ADR-0159).
OLLAMA_SECONDS = 5
OLLAMA_SHOWS_AT_ONCE = 8
DETAILS_SECONDS = 5
# Anthropic's API version, which its model list requires (ADR-0159).
ANTHROPIC_VERSION = "2023-06-01"
# A connection test's request: one tool to call, and a few hundred tokens (MOD-025, ADR-0159).
CHECK_TOOL = ToolDefinition(
    name="connection_check",
    description="Confirms that Sibillo reaches the model. Call it, with no arguments.",
    parameters_json_schema={"type": "object", "properties": {}, "additionalProperties": False},
)
CHECK_PROMPT = "This is a connection test from Sibillo. Call the tool connection_check once, then answer: Connected."
CHECK_TOKENS = 300
CHECK_SECONDS = 60


def secret_key_of(request: Request) -> bytes:
    """The key that encrypts API keys, from the process configuration (ADR-0051)."""
    key = request.app.state.configuration.secret_key
    if not isinstance(key, bytes):
        raise RuntimeError("the secret key is not configured")
    return key


type SecretKey = Annotated[bytes, Depends(secret_key_of)]


@dataclass(frozen=True)
class Target:
    """What a test or a model request reaches: a connection's address, credentials and rules."""

    kind: str
    base_url: str
    api_key: str | None
    # Set by the instance admin: any address is allowed (MOD-009).
    private_network: bool
    # Where its inference runs, which says whether a test's request costs anything (ADR-0069).
    location: str = "remote"

    @property
    def provider(self) -> Provider:
        return provider(self.kind)


@dataclass(frozen=True)
class ListedModel:
    model: str
    name: str
    context_window: int | None = None
    tools: bool | None = None
    reasoning: bool | None = None
    # Whether the model accepts images, when its provider says (MOD-020, ADR-0110).
    images: bool | None = None
    input_price: Decimal | None = None
    cached_input_price: Decimal | None = None
    output_price: Decimal | None = None
    currency: str | None = None
    kind: schemas.ModelKind = "chat"
    voices: tuple[str, ...] | None = None


# What an OpenAI-compatible server's model does, by its name: its list does not say (ADR-0088).
TRANSCRIPTION_NAMES = re.compile(r"whisper|transcri|parakeet|stt|asr", re.IGNORECASE)
SPEECH_NAMES = re.compile(r"tts|speech|voice|kokoro|piper", re.IGNORECASE)
# Models that do not answer with text, which are not offered (MOD-022, ADR-0159).
NOT_TEXT_NAMES = re.compile(r"embed|dall-e|gpt-image|moderation|rerank|sora", re.IGNORECASE)
# OpenRouter lists each kind by its output modality; text is a chat model.
OPENROUTER_KINDS: dict[str, schemas.ModelKind] = {"transcription": "transcription", "speech": "speech", "text": "chat"}


def kind_by_name(model: str) -> schemas.ModelKind:
    if TRANSCRIPTION_NAMES.search(model):
        return "transcription"
    return "speech" if SPEECH_NAMES.search(model) else "chat"


@dataclass
class Probe:
    """A connection test under way: its steps so far and what it found."""

    steps: list[schemas.ConnectionTestStep] = field(default_factory=list[schemas.ConnectionTestStep])
    models: list[ListedModel] = field(default_factory=list[ListedModel])
    # The model the request step asked, whether it called the tool, and its response (MOD-025).
    asked: str | None = None
    called_tool: bool | None = None
    response: ModelResponse | None = None


class _StepError(Exception):
    def __init__(self, reason: str, detail: str, technical: str, http_status: int | None = None) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail
        self.technical = technical
        self.http_status = http_status


def _scrub(value: str, api_key: str | None) -> str:
    """Never repeat the key (MOD-013)."""
    if api_key:
        value = value.replace(api_key, "…")
    return value[:DETAIL_CHARS]


async def _step(probe: Probe, name: str, action: Callable[[], Awaitable[str]]) -> None:
    started = time.monotonic()
    try:
        detail = await action()
    except _StepError as failure:
        probe.steps.append(_record(name, "failed", started, failure.detail))
        raise
    probe.steps.append(_record(name, "passed", started, detail))


def _record(name: str, outcome: str, started: float, detail: str) -> schemas.ConnectionTestStep:
    return schemas.ConnectionTestStep.model_validate(
        {"step": name, "outcome": outcome, "duration_ms": int((time.monotonic() - started) * 1000), "detail": detail}
    )


def connection_client(target: Target, timeout: httpx.Timeout | None = None) -> httpx.AsyncClient:
    """The HTTP client that reaches a connection, by its rules (MOD-009, ADR-0061)."""
    limit = timeout or httpx.Timeout(READ_SECONDS, connect=CONNECT_SECONDS)
    # Checked addresses only unless the instance admin set it, no redirects, bounded (ADR-0061, ADR-0128).
    return bounded_client(private_network=target.private_network, timeout=limit)


def _headers(target: Target) -> dict[str, str]:
    """The key, where the provider takes it (MOD-022): never in the address."""
    if target.api_key is None:
        return {}
    auth = target.provider.auth
    if auth == "anthropic":
        return {"x-api-key": target.api_key, "anthropic-version": ANTHROPIC_VERSION}
    if auth == "google":
        return {"x-goog-api-key": target.api_key}
    return {"Authorization": f"Bearer {target.api_key}"}


async def _get(
    target: Target, path: str, params: dict[str, str] | None = None, *, root: bool = False
) -> httpx.Response:
    base = server_root(target.base_url) if root else target.base_url.rstrip("/")
    url = base + path
    try:
        async with connection_client(target) as client:
            return await client.get(url, params=params, headers=_headers(target))
    except httpx.TimeoutException as error:
        raise _StepError("timeout", f"no answer from {url}", _scrub(repr(error), target.api_key)) from None
    except httpx.HTTPError as error:
        raise _StepError("connection_refused", f"GET {path} failed", _scrub(str(error), target.api_key)) from None


def _excerpt(response: httpx.Response) -> str:
    return f"HTTP {response.status_code} {response.reason_phrase}\n{response.text[:EXCERPT_CHARS]}"


def _decimal(value: object) -> Decimal | None:
    """A price, or None when it is missing or not a price.

    OpenRouter lists `-1` for a router whose price depends on the model it
    picks: that price is not known.
    """
    try:
        price = None if value is None else Decimal(str(value))
    except InvalidOperation:
        return None
    return price if price is not None and price.is_finite() and price >= 0 else None


def _openrouter_models(payload: list[Any]) -> list[ListedModel]:
    models: list[ListedModel] = []
    for item in payload:
        entry = cast(dict[str, Any], item) if isinstance(item, dict) else {}
        outputs = cast(dict[str, Any], entry.get("architecture") or {}).get("output_modalities") or ["text"]
        kind: schemas.ModelKind | None = next(
            (OPENROUTER_KINDS[output] for output in OPENROUTER_KINDS if output in outputs), None
        )
        if not isinstance(entry.get("id"), str) or kind is None:
            continue
        name = str(entry.get("name") or entry["id"])
        if kind != "chat":
            # Priced per second or per character, which the contract's prices do not say (ADR-0088).
            voices = entry.get("supported_voices")
            listed = tuple(str(voice) for voice in cast(list[Any], voices)) if isinstance(voices, list) else None
            models.append(
                ListedModel(model=entry["id"], name=name, kind=kind, voices=listed if kind == "speech" else None)
            )
            continue
        pricing = cast(dict[str, Any], entry.get("pricing") or {})
        prompt, completion = _decimal(pricing.get("prompt")), _decimal(pricing.get("completion"))
        cached = _decimal(pricing.get("input_cache_read"))
        priced = prompt is not None and completion is not None
        models.append(
            ListedModel(
                model=entry["id"],
                name=name,
                context_window=entry.get("context_length") if isinstance(entry.get("context_length"), int) else None,
                tools="tools" in (entry.get("supported_parameters") or []),
                reasoning="reasoning" in (entry.get("supported_parameters") or []),
                images="image" in (cast(dict[str, Any], entry.get("architecture") or {}).get("input_modalities") or []),
                # OpenRouter prices one token; the contract prices a million.
                input_price=prompt * TOKENS_PER_PRICE if priced and prompt is not None else None,
                cached_input_price=cached * TOKENS_PER_PRICE if priced and cached is not None else None,
                output_price=completion * TOKENS_PER_PRICE if priced and completion is not None else None,
                currency="USD" if priced else None,
            )
        )
    return models


def _entries(payload: object, key: str) -> list[dict[str, Any]] | None:
    found = cast(dict[str, Any], payload).get(key) if isinstance(payload, dict) else None
    if not isinstance(found, list):
        return None
    return [cast(dict[str, Any], item) for item in cast(list[Any], found) if isinstance(item, dict)]


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _listed(target: Target, payload: object) -> list[ListedModel] | None:
    """The models in a provider's list, as its documentation says it lists them; `None` when it is no list."""
    listing = target.provider.listing
    if listing == "openrouter":
        entries = _entries(payload, "data")
        return None if entries is None else _openrouter_models(cast(list[Any], entries))
    if listing == "google":
        entries = _entries(payload, "models")
        if entries is None:
            return None
        return [
            ListedModel(
                model=str(entry["name"]).removeprefix("models/"),
                name=str(entry.get("displayName") or entry["name"]),
                context_window=_int(entry.get("inputTokenLimit")),
            )
            for entry in entries
            if isinstance(entry.get("name"), str)
            and "generateContent" in cast(list[Any], entry.get("supportedGenerationMethods") or [])
        ]
    entries = _entries(payload, "data")
    if entries is None:
        return None
    models: list[ListedModel] = []
    for entry in entries:
        model = entry.get("id")
        if not isinstance(model, str) or not model:
            continue
        if listing == "anthropic":
            name = str(entry.get("display_name") or model)
            models.append(ListedModel(model=model, name=name, context_window=_int(entry.get("max_input_tokens"))))
        elif listing == "dwarfstar":
            # As ds4-server lists them: the window it runs with, and what the model takes (ADR-0159).
            architecture = cast(dict[str, Any], entry.get("architecture") or {})
            inputs = cast(list[Any], architecture.get("input_modalities") or [])
            parameters = cast(list[Any], entry.get("supported_parameters") or [])
            models.append(
                ListedModel(
                    model=model,
                    name=model,
                    context_window=_int(entry.get("context_length")),
                    tools="tools" in parameters,
                    images="image" in inputs,
                )
            )
        elif listing == "mistral":
            capabilities = cast(dict[str, Any], entry.get("capabilities") or {})
            if capabilities.get("completion_chat") is not True:
                continue
            models.append(
                ListedModel(
                    model=model,
                    name=model,
                    context_window=_int(entry.get("max_context_length")),
                    tools=capabilities.get("function_calling") is True,
                    images=capabilities.get("vision") is True,
                )
            )
        else:
            kind = kind_by_name(model) if target.provider.speech else "chat"
            # vLLM says the window it runs each model with (ADR-0159).
            models.append(
                ListedModel(model=model, name=model, kind=kind, context_window=_int(entry.get("max_model_len")))
            )
    return [listed for listed in models if not NOT_TEXT_NAMES.search(listed.model)]


def _from_catalog(target: Target, models: list[ListedModel]) -> list[ListedModel]:
    """What a provider's list does not say, from what the provider documents and the price catalog (ADR-0159)."""
    known = target.provider
    completed: list[ListedModel] = []
    for listed in models:
        if listed.kind != "chat":
            completed.append(listed)
            continue
        listed = replace(
            listed,
            tools=listed.tools if listed.tools is not None else known.tools,
            images=listed.images if listed.images is not None else known.images,
        )
        found = catalog_model(known.catalog, listed.model)
        if found is not None:
            priced = listed.currency is None and found.input_price is not None and found.output_price is not None
            listed = replace(
                listed,
                context_window=listed.context_window or found.context_window,
                input_price=found.input_price if priced else listed.input_price,
                cached_input_price=found.cached_input_price if priced else listed.cached_input_price,
                output_price=found.output_price if priced else listed.output_price,
                currency="USD" if priced else listed.currency,
            )
        completed.append(listed)
    return completed


async def _details(target: Target, models: list[ListedModel]) -> list[ListedModel]:
    """What LM Studio and llama.cpp say of their models in their own APIs: the window each runs with, and
    whether it calls tools and sees images (ADR-0159). Only what they answer in time is used."""
    listing = target.provider.listing
    if listing not in ("lmstudio", "llamacpp"):
        return models
    limit = httpx.Timeout(DETAILS_SECONDS, connect=DETAILS_SECONDS)
    root = server_root(target.base_url)
    try:
        async with connection_client(target, limit) as client:
            path = "/api/v1/models" if listing == "lmstudio" else "/props"
            response = await client.get(root + path, headers=_headers(target))
            payload: object = response.json() if response.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return models
    if listing == "llamacpp":
        details = cast(dict[str, Any], payload) if isinstance(payload, dict) else {}
        settings = cast(dict[str, Any], details.get("default_generation_settings") or {})
        modalities = cast(dict[str, Any], details.get("modalities") or {})
        window, vision = _int(settings.get("n_ctx")), modalities.get("vision")
        return [
            replace(
                listed,
                context_window=window or listed.context_window,
                images=vision if isinstance(vision, bool) else listed.images,
            )
            if listed.kind == "chat"
            else listed
            for listed in models
        ]
    entries = _entries(payload, "models")
    if entries is None:
        return models
    shown = {str(entry.get("key")): entry for entry in entries}
    detailed: list[ListedModel] = []
    for listed in models:
        entry = shown.get(listed.model)
        if entry is None:
            detailed.append(listed)
            continue
        # LM Studio says what each model is: only its language models answer with text.
        if entry.get("type") != "llm":
            continue
        capabilities = cast(dict[str, Any], entry.get("capabilities") or {})
        loaded = _entries(entry, "loaded_instances") or []
        config = cast(dict[str, Any], loaded[0].get("config") or {}) if loaded else {}
        tools, vision = capabilities.get("trained_for_tool_use"), capabilities.get("vision")
        detailed.append(
            replace(
                listed,
                kind="chat",
                name=str(entry.get("display_name") or listed.name),
                # A loaded model runs with its instance's window; another with the one it is loaded with.
                context_window=_int(config.get("context_length")) or listed.context_window,
                tools=tools if isinstance(tools, bool) else listed.tools,
                images=vision if isinstance(vision, bool) else listed.images,
            )
        )
    return detailed


def pick(kind: str, models: list[ListedModel]) -> ListedModel | None:
    """The model a tenant without a default gets from a connection (MOD-012, ADR-0069).

    For OpenRouter, its most used free model that can call tools, which costs
    nothing until an admin chooses; for another provider, the first model it lists.
    """
    chat = [listed for listed in models if listed.kind == "chat"]
    if not chat:
        return None
    if kind == "openrouter":
        free = [listed for listed in chat if listed.input_price == 0 and listed.output_price == 0]
        return next((listed for listed in free if listed.tools), free[0] if free else chat[0])
    return chat[0]


def _request_failure(error: Exception, api_key: str | None) -> _StepError:
    """Why a test's request failed: the connection itself, or the model's refusal (MOD-025, ADR-0159)."""
    if isinstance(error, ModelHTTPError):
        detail = f"HTTP {error.status_code}\n{json.dumps(error.body)[:EXCERPT_CHARS] if error.body else ''}"
        reason = connection_failure(error) or "model_refused"
        return _StepError(reason, f"the model answered {error.status_code}", _scrub(detail, api_key), error.status_code)
    if isinstance(error, ModelAPIError):
        reason = connection_failure(error) or "connection_refused"
        return _StepError(reason, "the request did not reach the model", _scrub(str(error), api_key))
    if isinstance(error, TimeoutError):
        return _StepError("timeout", "the model did not answer in time", f"no answer in {CHECK_SECONDS} seconds")
    return _StepError("model_refused", "the model did not answer", _scrub(str(error), api_key))


async def probe(
    target: Target, *, ask: bool = False, preferred: str | None = None
) -> tuple[schemas.ConnectionTest, list[ListedModel], Probe]:
    """Test a connection step by step, as a request would reach it, and list its models (MOD-013); with `ask`,
    end with a request to a model: `preferred` when the connection offers it (MOD-025)."""
    result = Probe()
    parts = urlsplit(target.base_url)
    host = parts.hostname or ""
    https = parts.scheme == "https"
    port = parts.port or (443 if https else 80)
    addresses: list[Address] = []

    async def find() -> str:
        try:
            found = await asyncio.wait_for(resolve(host, port), RESOLVE_SECONDS)
        except TimeoutError:
            raise _StepError(
                "timeout", f"{host} could not be looked up in time", f"lookup of {host} timed out"
            ) from None
        if not found:
            raise _StepError("name_not_found", f"{host} was not found", f"getaddrinfo found no address for {host}")
        addresses.extend(found)
        listed = ", ".join(str(address) for address in found[:3])
        # Requests leave from the control plane: only the instance admin's addresses may be private (MOD-009).
        if not target.private_network:
            if not https:
                raise _StepError(
                    "address_not_allowed", "only https addresses are allowed", "plain http needs the instance admin"
                )
            if not all(is_public(address) for address in found):
                raise _StepError(
                    "address_not_allowed",
                    f"{host} is on a private network",
                    f"{host} resolves to {listed}, which is not a public address",
                )
        return listed

    async def connect() -> str:
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(str(addresses[0]), port), CONNECT_SECONDS)
        except TimeoutError:
            raise _StepError(
                "timeout", f"no answer from {host}:{port}", f"connect to {addresses[0]}:{port} timed out"
            ) from None
        except OSError as error:
            if addresses[0].is_loopback:
                # Sibillo runs in its containers: their loopback address is not the computer's (ADR-0159).
                raise _StepError(
                    "loopback_unreachable",
                    f"{host}:{port} refused the connection: it is Sibillo's own address",
                    str(error),
                ) from None
            raise _StepError("connection_refused", f"{host}:{port} refused the connection", str(error)) from None
        writer.close()
        return f"port {port}"

    async def secure() -> str:
        context = ssl.create_default_context()
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(str(addresses[0]), port, ssl=context, server_hostname=host), CONNECT_SECONDS
            )
        except ssl.SSLCertVerificationError as error:
            raise _StepError("tls_untrusted", "the certificate is not trusted", str(error)) from None
        except TimeoutError:
            raise _StepError("timeout", "the secure connection timed out", f"TLS to {host}:{port} timed out") from None
        except OSError as error:
            raise _StepError("tls_untrusted", "the secure connection failed", str(error)) from None
        writer.close()
        return "certificate valid"

    async def authenticate() -> str:
        response = await _get(target, "/key")
        if response.status_code in (401, 403):
            raise _StepError(
                "unauthorized",
                f"GET /key → {response.status_code} {response.reason_phrase}",
                _scrub(_excerpt(response), target.api_key),
                response.status_code,
            )
        if not response.is_success:
            raise _StepError(
                "http_error",
                f"GET /key → {response.status_code} {response.reason_phrase}",
                _scrub(_excerpt(response), target.api_key),
                response.status_code,
            )
        return f"GET /key → {response.status_code} {response.reason_phrase}"

    async def list_models() -> str:
        known = target.provider
        params: dict[str, str] | None = None
        if known.listing == "openrouter":
            # OpenRouter lists chat models unless asked for the others too (ADR-0088).
            params = {"sort": "top-weekly", "output_modalities": "text,transcription,speech"}
        elif known.listing == "anthropic":
            params = {"limit": "1000"}
        elif known.listing == "google":
            params = {"pageSize": "1000"}
        response = await _get(target, known.models_path, params)
        line = f"GET {parts.path.rstrip('/')}{known.models_path} → {response.status_code} {response.reason_phrase}"
        # Gemini answers 400 to a key it does not know, and says so (ADR-0159).
        rejected = response.status_code == 400 and "API_KEY_INVALID" in response.text
        if response.status_code in (401, 403) or rejected:
            raise _StepError("unauthorized", line, _scrub(_excerpt(response), target.api_key), response.status_code)
        if not response.is_success:
            raise _StepError("http_error", line, _scrub(_excerpt(response), target.api_key), response.status_code)
        try:
            payload: object = response.json()
        except ValueError:
            payload = None
        models = _listed(target, payload)
        if models is None:
            raise _StepError(
                "not_a_model_server", f"{line}, not a model list", _scrub(_excerpt(response), target.api_key)
            )
        result.models = _from_catalog(target, await _details(target, models))
        return f"{line}, {len(result.models)} models"

    async def request() -> str:
        chat = [listed for listed in result.models if listed.kind == "chat"]
        chosen = next((listed for listed in chat if listed.model == preferred), None) or pick(target.kind, chat)
        if chosen is None:
            raise _StepError("not_a_model_server", "no chat model to ask", "the server lists no chat model")
        result.asked = chosen.model
        model = provider_model(
            target.kind,
            target.base_url,
            target.api_key or NO_API_KEY,
            private_network=target.private_network,
            model=chosen.model,
        )
        settings = provider_settings(target.kind)
        settings.update(ModelSettings(max_tokens=CHECK_TOKENS, thinking=False, timeout=CHECK_SECONDS))
        try:
            async with asyncio.timeout(CHECK_SECONDS):
                response = await model_request(
                    model,
                    [ModelRequest.user_text_prompt(CHECK_PROMPT)],
                    model_settings=settings,
                    model_request_parameters=ModelRequestParameters(
                        function_tools=[CHECK_TOOL], allow_text_output=True
                    ),
                )
        except (ModelAPIError, UnexpectedModelBehavior, TimeoutError) as error:
            raise _request_failure(error, target.api_key) from None
        result.response = response
        result.called_tool = any(
            isinstance(part, ToolCallPart) and part.tool_name == CHECK_TOOL.name for part in response.parts
        )
        # What the provider did not say of the model, the request found (MOD-014, MOD-025).
        if chosen.tools is None:
            result.models = [
                replace(listed, tools=result.called_tool) if listed is chosen else listed for listed in result.models
            ]
        if result.called_tool:
            return f"{chosen.model} answered and called the tool"
        return f"{chosen.model} answered without calling the tool"

    actions: list[tuple[str, Callable[[], Awaitable[str]]]] = [("resolve", find), ("connect", connect)]
    if https:
        actions.append(("tls", secure))
    if target.kind == "openrouter":
        actions.append(("authenticate", authenticate))
    actions.append(("list_models", list_models))
    if ask:
        actions.append(("request", request))
    for index, (name, action) in enumerate(actions):
        if name == "request" and not any(listed.kind == "chat" for listed in result.models):
            # A connection with no chat model has nothing to ask (MOD-025).
            result.steps.append(
                schemas.ConnectionTestStep.model_validate(
                    {"step": name, "outcome": "skipped", "duration_ms": None, "detail": "No chat model to ask"}
                )
            )
            continue
        try:
            await _step(result, name, action)
        except _StepError as failure:
            for skipped, _ in actions[index + 1 :]:
                result.steps.append(
                    schemas.ConnectionTestStep.model_validate(
                        {"step": skipped, "outcome": "skipped", "duration_ms": None, "detail": "Not tried"}
                    )
                )
            test = schemas.ConnectionTest.model_validate(
                {
                    "passed": False,
                    "steps": result.steps,
                    "reason": failure.reason,
                    "http_status": failure.http_status,
                    "technical_detail": _scrub(failure.technical or failure.detail, target.api_key),
                    "model_count": None,
                    "model": result.asked,
                    "called_tool": None,
                }
            )
            return test, [], result
    test = schemas.ConnectionTest(
        passed=True,
        steps=result.steps,
        reason=None,
        http_status=None,
        technical_detail=None,
        model_count=len(result.models),
        model=result.asked,
        called_tool=result.called_tool,
    )
    return test, result.models, result


class _TestLimit:
    """At most `TESTS_PER_MINUTE` tests per tenant and minute, per API process (T-31)."""

    def __init__(self) -> None:
        self._times: dict[uuid.UUID, collections.deque[float]] = collections.defaultdict(collections.deque)

    def take(self, tenant_id: uuid.UUID) -> None:
        now = time.monotonic()
        times = self._times[tenant_id]
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) >= TESTS_PER_MINUTE:
            raise errors.rate_limited(max(1, int(times[0] + 60 - now) + 1))
        times.append(now)


_LIMIT = _TestLimit()


def _connection(row: Any) -> schemas.Connection:
    return schemas.Connection(
        id=row.id,
        name=row.name,
        kind=row.kind,
        base_url=row.base_url,
        location=row.location,
        has_api_key=row.has_api_key,
        private_network=row.private_network,
        context_window=row.context_window,
        image_models=list(row.image_models),
        server=None
        if row.server_product is None
        else schemas.Server(product=row.server_product, version=row.server_version),
        model_count=row.model_count,
        models_refreshed_at=row.models_refreshed_at,
        status=schemas.ConnectionStatus.model_validate(
            {
                "state": row.status_state or "untested",
                "since": row.status_since,
                "checked_at": row.status_checked_at,
                "reason": row.status_reason,
            }
        ),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _check_admin(identity: Identity) -> None:
    if not identity.tenant_admin:
        raise errors.permission_denied()


_ADDRESS = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b|\b[0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{0,4}){2,7}\b")


def shown_to(identity: Identity, test: schemas.ConnectionTest) -> schemas.ConnectionTest:
    """A test as the caller may see it: addresses and excerpts of an answer only for the instance admin, whose
    connections may reach the local network (MOD-013, ADR-0128)."""
    if identity.instance_admin:
        return test
    steps = [step.model_copy(update={"detail": _ADDRESS.sub("an address", step.detail)}) for step in test.steps]
    return test.model_copy(update={"steps": steps, "technical_detail": None})


def _refused(test: schemas.ConnectionTest, identity: Identity) -> errors.ApiError:
    return errors.ApiError(
        422,
        "connection.test_failed",
        "The connection failed its test",
        test=shown_to(identity, test).model_dump(mode="json"),
    )


def _remote_rules(known: Provider, location: str | None, context_window: int | None) -> None:
    """A remote provider runs remotely, and says each model's window (MOD-010, MOD-022)."""
    if not known.remote:
        return
    if location == "local":
        raise errors.invalid("/location", "remote_provider")
    if context_window is not None:
        raise errors.invalid("/context_window", "listed_by_provider")


def _new_target(body: schemas.CreateConnectionRequest, identity: Identity) -> tuple[Target, str]:
    """The target of a new connection, and where its inference runs (MOD-010, MOD-022, ADR-0159)."""
    known = provider(body.kind)
    if known.remote:
        if body.api_key is None:
            raise errors.invalid("/api_key", "required")
        _remote_rules(known, body.location, body.context_window)
        # Its documented address, unless another is given, for a proxy or a test (ADR-0057).
        base_url, location = str(body.base_url or known.base_url), "remote"
    else:
        if body.base_url is None:
            raise errors.invalid("/base_url", "required")
        # A local server runs locally unless its admin says otherwise; any other server, as they say.
        location = body.location or ("local" if known.location == "local" else None)
        if location is None:
            raise errors.invalid("/location", "required")
        base_url = str(body.base_url)
    return Target(body.kind, base_url.rstrip("/"), body.api_key, identity.instance_admin, location), location


def server_root(base_url: str) -> str:
    """The root of a server, where its own API is: its address without a final `/v1` (ADR-0093, ADR-0159)."""
    return base_url.rstrip("/").removesuffix("/v1")


ollama_root = server_root


async def recognize(
    target: Target, models: list[ListedModel], asked: str | None = None
) -> tuple[schemas.Server | None, list[ListedModel], int | None]:
    """Whether the server is Ollama, and then its chat models' tools and reasoning, and the window it runs the
    model `asked` with, which its request loaded (MOD-019, ADR-0093, ADR-0168).

    Only what the server answers in time is used: anything else leaves the
    server unrecognized, or a model's capabilities unknown, as before.
    """
    if target.kind not in ("ollama", "openai_compatible"):
        return None, models, None
    root = ollama_root(target.base_url)
    headers = _headers(target)
    limit = httpx.Timeout(OLLAMA_SECONDS, connect=OLLAMA_SECONDS)
    try:
        async with connection_client(target, limit) as client:
            response = await client.get(f"{root}/api/version", headers=headers)
            answer = response.json() if response.status_code == 200 else None
            version = cast(dict[str, Any], answer).get("version") if isinstance(answer, dict) else None
            if not isinstance(version, str) or not version:
                return None, models, None
            gate = asyncio.Semaphore(OLLAMA_SHOWS_AT_ONCE)

            async def show(listed: ListedModel) -> ListedModel:
                if listed.kind != "chat":
                    return listed
                async with gate:
                    try:
                        shown = await client.post(f"{root}/api/show", json={"model": listed.model}, headers=headers)
                        details = shown.json() if shown.status_code == 200 else None
                    except (httpx.HTTPError, ValueError):
                        return listed
                found = cast(dict[str, Any], details).get("capabilities") if isinstance(details, dict) else None
                if not isinstance(found, list):
                    return listed
                capabilities = {str(item) for item in cast(list[Any], found)}
                return replace(
                    listed,
                    tools="tools" in capabilities,
                    reasoning="thinking" in capabilities,
                    images="vision" in capabilities,
                )

            shown_models = list(await asyncio.gather(*(show(listed) for listed in models)))
            window = None if asked is None else await served_window(client, root, asked, headers)
    except (httpx.HTTPError, ValueError):
        return None, models, None
    return schemas.Server(product="ollama", version=version[:100]), shown_models, window


@dataclass(frozen=True)
class Listing:
    test: schemas.ConnectionTest
    models: list[ListedModel]
    server: schemas.Server | None
    probe: Probe
    # The window an Ollama server runs the asked model with.
    served_window: int | None = None


async def listing(target: Target, *, ask: bool = True, preferred: str | None = None) -> Listing:
    """Test a connection, list its models, recognizing its server, and, with `ask`, ask one of them (MOD-013,
    MOD-019, MOD-025)."""
    test, models, probed = await probe(target, ask=ask, preferred=preferred)
    if not test.passed:
        return Listing(test, models, None, probed)
    server, models, window = await recognize(target, models, probed.asked)
    return Listing(test, models, server, probed, window)


async def record_test(engine: AsyncEngine, identity: Identity, target: Target, probed: Probe) -> None:
    """Record a test's request in the cost ledger of the admin who asked (MOD-006, MOD-025)."""
    response = probed.response
    if response is None or probed.asked is None:
        return
    cost, currency, price_source = cost_of(
        response, location=target.location, kind=target.kind, base_url=target.base_url
    )
    usage = response.usage
    async with transaction(engine, identity) as connection:
        await connection.execute(
            text(
                "INSERT INTO usage_ledger (id, tenant_id, owner_id, purpose, provider, model, input_tokens,"
                " cached_input_tokens, cache_write_tokens, output_tokens, cost, currency, price_source, created_at)"
                " VALUES (:id, :tenant_id, :owner_id, 'connection_test', :provider, :model, :input, :cached,"
                " :cache_write, :output, :cost, :currency, :price_source, now())"
            ),
            {
                "id": uuid7(),
                "tenant_id": identity.tenant_id,
                "owner_id": identity.user_id,
                "provider": target.kind,
                "model": probed.asked,
                "input": usage.input_tokens or 0,
                "cached": usage.cache_read_tokens or 0,
                "cache_write": usage.cache_write_tokens or 0,
                "output": usage.output_tokens or 0,
                "cost": cost,
                "currency": currency,
                "price_source": price_source,
            },
        )


async def store_listing(
    connection: AsyncConnection, tenant_id: uuid.UUID, connection_id: uuid.UUID, listed: Listing
) -> None:
    """Replace the models of a connection with those just listed, and record its server and the window it runs
    the asked model with (MOD-019, ADR-0168).

    Whether a model calls tools, once a test found it, stays known until its
    provider says otherwise (MOD-025).
    """
    learned = {
        row.model: row.tools
        for row in await connection.execute(
            text("SELECT model, tools FROM connection_models WHERE connection_id = :id AND tools IS NOT NULL"),
            {"id": connection_id},
        )
    }
    await connection.execute(text("DELETE FROM connection_models WHERE connection_id = :id"), {"id": connection_id})
    for position, model in enumerate(listed.models, start=1):
        await connection.execute(
            text(
                "INSERT INTO connection_models (tenant_id, connection_id, model, name, position, context_window, tools,"
                " reasoning, images, kind, voices, input_price, cached_input_price, output_price, currency)"
                " VALUES (:tenant_id, :connection_id, :model, :name, :position, :context_window, :tools,"
                " :reasoning, :images, :kind, :voices,"
                " :input_price, :cached_input_price, :output_price, :currency)"
                " ON CONFLICT (connection_id, model) DO NOTHING"
            ),
            {
                "tenant_id": tenant_id,
                "connection_id": connection_id,
                "model": model.model,
                "name": model.name,
                "position": position,
                "context_window": model.context_window,
                "tools": model.tools if model.tools is not None else learned.get(model.model),
                "reasoning": model.reasoning,
                "images": model.images,
                "kind": model.kind,
                "voices": None if model.voices is None else list(model.voices),
                "input_price": model.input_price,
                "cached_input_price": model.cached_input_price,
                "output_price": model.output_price,
                "currency": model.currency,
            },
        )
    await connection.execute(
        text(
            "UPDATE connections SET models_refreshed_at = clock_timestamp(), server_product = :product,"
            " server_version = :version WHERE id = :id"
        ),
        {
            "id": connection_id,
            "product": None if listed.server is None else listed.server.product,
            "version": None if listed.server is None else listed.server.version,
        },
    )
    if listed.probe.asked is not None and listed.served_window is not None:
        await record_served_window(connection, tenant_id, connection_id, listed.probe.asked, listed.served_window)


async def _default_if_none(
    connection: AsyncConnection, connection_id: uuid.UUID, kind: str, models: list[ListedModel]
) -> None:
    """Give a tenant without a default model one of the connection's models (MOD-012, ADR-0069)."""
    chosen = pick(kind, models)
    if chosen is None or await default_model(connection) is not None:
        return
    await connection.execute(
        text("UPDATE connections SET default_model = :model WHERE id = :id"),
        {"model": chosen.model, "id": connection_id},
    )


async def _preferred(connection: AsyncConnection, connection_id: uuid.UUID | None) -> str | None:
    """The tenant's default model, when it is the connection's: the model its test asks (MOD-025)."""
    default = await default_model(connection)
    return default.model if default is not None and default.connection_id == connection_id else None


async def _read(connection: AsyncConnection, connection_id: uuid.UUID) -> schemas.Connection:
    row = (
        await connection.execute(text(f"SELECT {COLUMNS} {FROM_CONNECTIONS} WHERE c.id = :id"), {"id": connection_id})
    ).one_or_none()
    if row is None:
        raise errors.not_found()
    return _connection(row)


def _unique(error: DBAPIError) -> errors.ApiError | None:
    return errors.conflict() if sqlstate(error) == UNIQUE_VIOLATION else None


@router.post("/tenant/connections", status_code=status.HTTP_201_CREATED, response_model=schemas.Connection)
async def create_connection(
    body: schemas.CreateConnectionRequest, identity: Authenticated, engine: Engine, secret: SecretKey
) -> schemas.Connection:
    _check_admin(identity)
    target, location = _new_target(body, identity)
    # Only an address the instance admin set may be local: the data egress policy trusts it (ADR-0128).
    if location == "local" and not target.private_network:
        raise errors.invalid("/location", "local_needs_instance_admin")
    # Creating tests the connection, which counts toward the limit (T-31, ADR-0128).
    _LIMIT.take(identity.tenant_id)
    async with transaction(engine, identity) as connection:
        preferred = await _preferred(connection, None)
    listed = await listing(target, preferred=preferred)
    await record_test(engine, identity, target, listed.probe)
    if not listed.test.passed:
        raise _refused(listed.test, identity)
    connection_id = uuid7()
    try:
        async with transaction(engine, identity) as connection:
            await connection.execute(
                text(
                    "INSERT INTO connections (id, tenant_id, name, kind, base_url, location, context_window,"
                    " image_models, api_key_ciphertext, private_network, created_at, updated_at) VALUES (:id,"
                    " :tenant_id, :name, :kind, :base_url, :location, :context_window, :image_models, :key,"
                    " :private_network, now(), now())"
                ),
                {
                    "id": connection_id,
                    "tenant_id": identity.tenant_id,
                    "name": body.name,
                    "kind": body.kind,
                    "base_url": target.base_url,
                    "location": location,
                    # A remote provider says each model's window; a server's, until the admin says, is 32768
                    # where the server does not say (ADR-0168, ADR-0159).
                    "context_window": None if target.provider.remote else body.context_window or DEFAULT_CONTEXT_WINDOW,
                    "image_models": body.image_models or [],
                    "key": None if body.api_key is None else encrypt(secret, connection_id, body.api_key),
                    "private_network": target.private_network,
                },
            )
            await store_listing(connection, identity.tenant_id, connection_id, listed)
            await _default_if_none(connection, connection_id, body.kind, listed.models)
            await set_status(connection, identity.tenant_id, connection_id, None)
            return await _read(connection, connection_id)
    except DBAPIError as error:
        if (refusal := _unique(error)) is not None:
            raise refusal from None
        raise


@router.get("/tenant/connections", response_model=schemas.ConnectionList)
async def list_connections(identity: Authenticated, engine: Engine) -> schemas.ConnectionList:
    _check_admin(identity)
    async with transaction(engine, identity) as connection:
        rows = (
            await connection.execute(
                # Names sort as people read them, at query time; the database orders by code point (ADR-0156).
                text(f'SELECT {COLUMNS} {FROM_CONNECTIONS} ORDER BY c.name COLLATE "und-x-icu", c.id')
            )
        ).all()
    return schemas.ConnectionList(items=[_connection(row) for row in rows])


async def _stored_target(connection: AsyncConnection, connection_id: uuid.UUID, secret: bytes) -> tuple[Any, Target]:
    row = (
        await connection.execute(
            text(
                "SELECT id, kind, base_url, location, api_key_ciphertext, private_network FROM connections"
                " WHERE id = :id FOR UPDATE"
            ),
            {"id": connection_id},
        )
    ).one_or_none()
    if row is None:
        raise errors.not_found()
    key = None if row.api_key_ciphertext is None else decrypt(secret, row.id, bytes(row.api_key_ciphertext))
    return row, Target(row.kind, row.base_url, key, row.private_network, row.location)


@router.patch("/tenant/connections/{connection_id}", response_model=schemas.Connection)
async def update_connection(
    connection_id: uuid.UUID,
    body: schemas.UpdateConnectionRequest,
    identity: Authenticated,
    engine: Engine,
    secret: SecretKey,
) -> schemas.Connection:
    _check_admin(identity)
    present = body.model_fields_set
    if not present:
        raise errors.invalid("/", "empty")
    for name in ("name", "base_url", "location", "context_window", "image_models"):
        if name in present and getattr(body, name) is None:
            raise errors.invalid(f"/{name}", "null")
    async with transaction(engine, identity) as connection:
        row, target = await _stored_target(connection, connection_id, secret)
    _remote_rules(target.provider, body.location, body.context_window if "context_window" in present else None)
    if "base_url" in present and str(body.base_url).rstrip("/") == target.base_url:
        # The same address is no change: the key stays where it was given (ADR-0117).
        present = present - {"base_url"}
    if "base_url" in present:
        # A stored key goes only to the address it was given for: a new address needs a new key, or none
        # (MOD-008, ADR-0117).
        if target.api_key is not None and "api_key" not in present:
            raise errors.invalid("/api_key", "required_with_new_address")
        # A new address is private only when the instance admin sets it (MOD-009).
        target = replace(target, base_url=str(body.base_url).rstrip("/"), private_network=identity.instance_admin)
    if "api_key" in present:
        if body.api_key is None and target.provider.remote:
            raise errors.invalid("/api_key", "required")
        target = replace(target, api_key=body.api_key)
    # Only an address the instance admin set may be local (ADR-0128).
    location_after = body.location if "location" in present else row.location
    target = replace(target, location=location_after)
    if location_after == "local" and not target.private_network:
        raise errors.invalid("/location", "local_needs_instance_admin")
    listed: Listing | None = None
    if "base_url" in present or "api_key" in present:
        _LIMIT.take(identity.tenant_id)
        async with transaction(engine, identity) as connection:
            preferred = await _preferred(connection, connection_id)
        listed = await listing(target, preferred=preferred)
        await record_test(engine, identity, target, listed.probe)
        if not listed.test.passed:
            raise _refused(listed.test, identity)
    changes: dict[str, object] = {}
    if "name" in present:
        changes["name"] = body.name
    if "location" in present:
        changes["location"] = body.location
    if "context_window" in present:
        changes["context_window"] = body.context_window
    if "image_models" in present:
        changes["image_models"] = body.image_models
    if "base_url" in present:
        changes["base_url"] = target.base_url
        changes["private_network"] = target.private_network
    if "api_key" in present:
        changes["api_key_ciphertext"] = None if body.api_key is None else encrypt(secret, connection_id, body.api_key)
    assignments = ", ".join(f"{column} = :{column}" for column in changes)
    try:
        async with transaction(engine, identity) as connection:
            if changes:
                result = await connection.execute(
                    text(f"UPDATE connections SET {assignments}, updated_at = now() WHERE id = :id"),  # noqa: S608
                    changes | {"id": connection_id},
                )
                if result.rowcount == 0:
                    raise errors.not_found()
            if listed is not None:
                await store_listing(connection, identity.tenant_id, connection_id, listed)
                await _default_if_none(connection, connection_id, row.kind, listed.models)
                await set_status(connection, identity.tenant_id, connection_id, None)
            return await _read(connection, connection_id)
    except DBAPIError as error:
        if (refusal := _unique(error)) is not None:
            raise refusal from None
        raise


@router.delete("/tenant/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_connection(connection_id: uuid.UUID, identity: Authenticated, engine: Engine) -> Response:
    _check_admin(identity)
    async with transaction(engine, identity) as connection:
        result = await connection.execute(text("DELETE FROM connections WHERE id = :id"), {"id": connection_id})
    if result.rowcount == 0:
        raise errors.not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/tenant/connections/{connection_id}/test", response_model=schemas.ConnectionTest)
async def test_connection(
    connection_id: uuid.UUID, identity: Authenticated, engine: Engine, secret: SecretKey
) -> schemas.ConnectionTest:
    _check_admin(identity)
    async with transaction(engine, identity) as connection:
        _, target = await _stored_target(connection, connection_id, secret)
        preferred = await _preferred(connection, connection_id)
    _LIMIT.take(identity.tenant_id)
    listed = await listing(target, preferred=preferred)
    await record_test(engine, identity, target, listed.probe)
    async with transaction(engine, identity) as connection:
        if listed.test.passed:
            await store_listing(connection, identity.tenant_id, connection_id, listed)
            await _default_if_none(connection, connection_id, target.kind, listed.models)
        # The test says whether the connection works (MOD-024).
        await set_status(connection, identity.tenant_id, connection_id, listed.test.reason)
    return shown_to(identity, listed.test)


@router.post("/tenant/connection-tests", response_model=schemas.ConnectionTest)
async def test_new_connection(
    body: schemas.CreateConnectionRequest, identity: Authenticated, engine: Engine
) -> schemas.ConnectionTest:
    _check_admin(identity)
    target, _ = _new_target(body, identity)
    _LIMIT.take(identity.tenant_id)
    async with transaction(engine, identity) as connection:
        preferred = await _preferred(connection, None)
    listed = await listing(target, preferred=preferred)
    await record_test(engine, identity, target, listed.probe)
    return shown_to(identity, listed.test)


async def offered(connection: AsyncConnection, choice: schemas.ModelChoice, kind: schemas.ModelKind = "chat") -> bool:
    """Whether a connection of the tenant offers the model, of that kind; row-level security scopes the lookup."""
    row = (
        await connection.execute(
            text(
                "SELECT 1 FROM connection_models WHERE connection_id = :connection AND model = :model AND kind = :kind"
            ),
            {"connection": choice.connection_id, "model": choice.model, "kind": kind},
        )
    ).one_or_none()
    return row is not None


async def allowed(connection: AsyncConnection, choice: schemas.ModelChoice | schemas.ModelChoiceOut) -> bool:
    """Whether the user's data egress policy allows the model's connection (MOD-003, ADR-0091)."""
    location = (
        await connection.execute(text("SELECT location FROM connections WHERE id = :id"), {"id": choice.connection_id})
    ).scalar_one_or_none()
    return location is not None and await egress.allows(connection, location)


async def default_model(connection: AsyncConnection) -> schemas.ModelChoiceOut | None:
    row = (
        await connection.execute(text("SELECT id, default_model FROM connections WHERE default_model IS NOT NULL"))
    ).one_or_none()
    return None if row is None else schemas.ModelChoiceOut(connection_id=row.id, model=row.default_model)


async def speech_settings(connection: AsyncConnection) -> schemas.SpeechSettings:
    """The tenant's speech models (API-006, ADR-0088)."""
    transcription = (
        await connection.execute(
            text("SELECT id, transcription_model FROM connections WHERE transcription_model IS NOT NULL")
        )
    ).one_or_none()
    speech = (
        await connection.execute(
            text("SELECT id, speech_model, speech_voice FROM connections WHERE speech_model IS NOT NULL")
        )
    ).one_or_none()
    return schemas.SpeechSettings(
        transcription=None
        if transcription is None
        else schemas.ModelChoice(connection_id=transcription.id, model=transcription.transcription_model),
        speech=None
        if speech is None
        else schemas.SpeechChoice(connection_id=speech.id, model=speech.speech_model, voice=speech.speech_voice),
    )


@router.patch("/tenant/speech", response_model=schemas.SpeechSettings)
async def update_speech_settings(
    body: schemas.UpdateSpeechSettingsRequest, identity: Authenticated, engine: Engine
) -> schemas.SpeechSettings:
    """Choose the tenant's transcription model, or its speech model with a voice (API-006, ADR-0088, ADR-0167)."""
    _check_admin(identity)
    present = errors.present(body)
    async with transaction(engine, identity) as connection:
        if body.transcription is not None and not await offered(connection, body.transcription, "transcription"):
            raise errors.invalid("/transcription/model", "not_offered")
        if body.speech is not None and not await offered(
            connection, schemas.ModelChoice(connection_id=body.speech.connection_id, model=body.speech.model), "speech"
        ):
            raise errors.invalid("/speech/model", "not_offered")
        if "transcription" in present:
            await connection.execute(
                text("UPDATE connections SET transcription_model = NULL WHERE transcription_model IS NOT NULL")
            )
        if "speech" in present:
            await connection.execute(
                text("UPDATE connections SET speech_model = NULL, speech_voice = NULL WHERE speech_model IS NOT NULL")
            )
        if body.transcription is not None:
            await connection.execute(
                text("UPDATE connections SET transcription_model = :model, updated_at = now() WHERE id = :id"),
                {"id": body.transcription.connection_id, "model": body.transcription.model},
            )
        if body.speech is not None:
            await connection.execute(
                text(
                    "UPDATE connections SET speech_model = :model, speech_voice = :voice, updated_at = now()"
                    " WHERE id = :id"
                ),
                {"id": body.speech.connection_id, "model": body.speech.model, "voice": body.speech.voice},
            )
        return await speech_settings(connection)


@router.put("/tenant/default-model", response_model=schemas.ModelChoiceOut)
async def set_default_model(
    body: schemas.ModelChoice, identity: Authenticated, engine: Engine
) -> schemas.ModelChoiceOut:
    _check_admin(identity)
    async with transaction(engine, identity) as connection:
        if not await offered(connection, body):
            raise errors.invalid("/model", "not_offered")
        await connection.execute(
            text("UPDATE connections SET default_model = NULL WHERE default_model IS NOT NULL AND id <> :id"),
            {"id": body.connection_id},
        )
        await connection.execute(
            text("UPDATE connections SET default_model = :model, updated_at = now() WHERE id = :id"),
            {"id": body.connection_id, "model": body.model},
        )
    return schemas.ModelChoiceOut(connection_id=body.connection_id, model=body.model)


def _prices(row: Any) -> schemas.ModelPricesOut | None:
    if row.currency is None or row.input_price is None or row.output_price is None:
        return None

    def decimal(value: Decimal | None) -> str | None:
        return None if value is None else format(value.normalize(), "f")

    return schemas.ModelPricesOut(
        input=decimal(row.input_price) or "0",
        cached_input=decimal(row.cached_input_price),
        output=decimal(row.output_price) or "0",
        currency=row.currency,
    )


async def _refresh_stale(engine: AsyncEngine, identity: Identity, secret: bytes) -> None:
    """List again the models of connections whose list is older than a day (ADR-0069).

    The refresh changes the tenant's own rows on behalf of whoever read the
    list, so it acts as a tenant admin of the same tenant; row-level security
    still scopes it to that tenant.
    """
    acting = Identity(
        session_id=identity.session_id,
        user_id=identity.user_id,
        tenant_id=identity.tenant_id,
        role="tenant_admin",
        instance_admin=False,
    )
    async with transaction(engine, acting) as connection:
        stale = (
            await connection.execute(
                text(
                    "SELECT id, kind, base_url, api_key_ciphertext, private_network FROM connections"
                    " WHERE models_refreshed_at IS NULL OR models_refreshed_at < now() - make_interval(secs => :age)"
                ),
                {"age": REFRESH_SECONDS},
            )
        ).all()
    for row in stale:
        key = None if row.api_key_ciphertext is None else decrypt(secret, row.id, bytes(row.api_key_ciphertext))
        # The daily listing asks no model (ADR-0159).
        listed = await listing(Target(row.kind, row.base_url, key, row.private_network), ask=False)
        if not listed.test.passed:
            logger.info("the models of connection %s could not be listed: %s", row.id, listed.test.reason)
            continue
        async with transaction(engine, acting) as connection:
            await store_listing(connection, identity.tenant_id, row.id, listed)


_REFRESHING: set[asyncio.Task[None]] = set()
# One refresh of a tenant's connections at a time, and none again within a few minutes of the last (ADR-0128).
_REFRESHING_TENANTS: set[uuid.UUID] = set()
_LAST_REFRESH: dict[uuid.UUID, float] = {}
REFRESH_BACKOFF_SECONDS = 300


def _may_refresh(tenant_id: uuid.UUID) -> bool:
    now = time.monotonic()
    if tenant_id in _REFRESHING_TENANTS or now - _LAST_REFRESH.get(tenant_id, -REFRESH_BACKOFF_SECONDS) < (
        REFRESH_BACKOFF_SECONDS
    ):
        return False
    _REFRESHING_TENANTS.add(tenant_id)
    _LAST_REFRESH[tenant_id] = now
    return True


@router.get("/models", response_model=schemas.ModelList)
async def list_models(identity: Authenticated, engine: Engine, secret: SecretKey) -> schemas.ModelList:
    async with transaction(engine, identity) as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT m.connection_id, c.name AS connection_name, c.location, m.model, m.name,"  # noqa: S608
                    # The smaller of the model's window and the one its server runs it with (MOD-019, ADR-0159).
                    f" least({WINDOW}, s.context_window) AS context_window,"
                    " s.context_window AS served_context_window,"
                    " m.tools, m.reasoning, m.kind, m.voices, m.input_price, m.cached_input_price, m.output_price,"
                    f" m.currency, {IMAGES} AS images,"
                    " c.models_refreshed_at < now() - make_interval(secs => :age) AS stale"
                    " FROM connection_models m JOIN connections c ON c.id = m.connection_id"
                    " LEFT JOIN served_context_windows s ON s.connection_id = m.connection_id AND s.model = m.model"
                    ' ORDER BY c.name COLLATE "und-x-icu", c.id, m.position'
                ),
                {"age": REFRESH_SECONDS},
            )
        ).all()
        default = await default_model(connection)
        speech = await speech_settings(connection)
        policies = await egress.policies(connection)
    if any(row.stale for row in rows) and _may_refresh(identity.tenant_id):
        task = asyncio.create_task(_refresh_stale(engine, identity, secret))
        _REFRESHING.add(task)
        task.add_done_callback(_REFRESHING.discard)
        task.add_done_callback(lambda _done: _REFRESHING_TENANTS.discard(identity.tenant_id))
    items = [
        schemas.ModelOption(
            connection_id=row.connection_id,
            connection_name=row.connection_name,
            model=row.model,
            name=row.name,
            location=row.location,
            # A local server costs nothing (ADR-0069).
            prices=None if row.location == "local" else _prices(row),
            context_window=row.context_window,
            served_context_window=row.served_context_window,
            tools=row.tools,
            reasoning=row.reasoning,
            images=row.images,
            kind=row.kind,
            voices=None if row.voices is None else list(row.voices),
        )
        for row in rows
    ]
    return schemas.ModelList(items=items, default=default, speech=speech, egress=policies)
