"""Connections to the main providers, each reached in its own protocol (MOD-022, MOD-023, MOD-010, ADR-0159).

The served model answers as each provider does under a prefix of its own
(tests/support/providers.py); a connection given that address stands for
the provider. The admin is also the instance admin, so that the loopback
address and `http` are allowed (MOD-009). Tests never reach a provider.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, cast

import pytest

from tests.support.accounts import assert_problem, body, create_account, create_tenant, login
from tests.support.database import Database
from tests.support.fixtures import HarnessModel
from tests.support.model import REJECTED_KEY, ModelServer
from tests.support.providers import (
    ANTHROPIC_MODELS,
    DEEPSEEK_MODELS,
    DWARFSTAR_CONTEXT,
    DWARFSTAR_MODELS,
    GOOGLE_CHAT_MODELS,
    LLAMACPP_CONTEXT,
    LLAMACPP_MODELS,
    MISTRAL_CHAT_MODELS,
    OPENAI_CHAT_MODELS,
    SIGNATURE,
    VLLM_MODELS,
)
from tests.support.runs import create_conversation, start_run, text_of, wait_for_run
from tests.support.server import Server

# The window a test gives a local server's connection, used where the server reports none.
CONNECTION_WINDOW = 65536
REMOTE = ("openai", "anthropic", "google", "mistral", "deepseek")
PRESETS = ("xai", "groq", "cerebras", "together", "fireworks", "moonshot", "zai", "alibaba")


@dataclass(frozen=True)
class Tenant:
    admin: str
    member: str


@pytest.fixture
def tenant(database: Database, server: Server) -> Tenant:
    tenant_id = create_tenant(database)
    admin = create_account(database, tenant_id, "tenant_admin", instance_admin=True)
    return Tenant(login(server, admin), login(server, create_account(database, tenant_id)))


# Each provider as the served model answers it: its address, and the models a connection to it offers, with
# (name, context window, tools, images) where the provider or the price catalog says.
PROVIDERS: dict[str, tuple[str, dict[str, tuple[str, int | None, bool | None, bool | None]]]] = {
    "openai": (
        "/openai/v1",
        {"gpt-5-mini": ("gpt-5-mini", 400000, None, None), "gpt-4o-mini": ("gpt-4o-mini", 128000, None, None)},
    ),
    "anthropic": (
        "/anthropic",
        {model_id: (name, window, True, True) for model_id, name, window in ANTHROPIC_MODELS},
    ),
    "google": (
        "/google",
        {
            "gemini-2.5-flash": ("Gemini 2.5 Flash", 1048576, True, True),
            "gemini-2.5-pro": ("Gemini 2.5 Pro", 1048576, True, True),
        },
    ),
    "mistral": (
        "/mistral",
        {
            "mistral-small-latest": ("mistral-small-latest", 131072, True, True),
            "open-mistral-notools": ("open-mistral-notools", 32768, False, False),
        },
    ),
    "deepseek": (
        "/deepseek",
        {
            "deepseek-chat": ("deepseek-chat", 64000, None, None),
            "deepseek-reasoner": ("deepseek-reasoner", 64000, None, None),
        },
    ),
    # DwarfStar says the window it runs with, which is used before the connection's, and that its models call tools.
    "dwarfstar": (
        "/dwarfstar/v1",
        {name: (name, DWARFSTAR_CONTEXT, True, False) for name in DWARFSTAR_MODELS},
    ),
    "lmstudio": (
        "/lmstudio/v1",
        {
            # A loaded model runs with its instance's window; another, with the connection's.
            "qwen/qwen3-4b": ("Qwen3 4B", 8192, True, False),
            "google/gemma-3-4b": ("Gemma 3 4B", CONNECTION_WINDOW, False, True),
        },
    ),
    "llamacpp": ("/llamacpp/v1", {LLAMACPP_MODELS[0]: (LLAMACPP_MODELS[0], LLAMACPP_CONTEXT, None, True)}),
    "vllm": ("/vllm/v1", {name: (name, window, None, None) for name, window in VLLM_MODELS}),
}
LOCAL = ("dwarfstar", "lmstudio", "llamacpp", "vllm")


def _connection(endpoint: ModelServer, kind: str, **fields: Any) -> dict[str, Any]:
    path, _ = PROVIDERS[kind]
    connection: dict[str, Any] = {"name": f"{kind} {uuid.uuid4().hex[:6]}", "kind": kind, "base_url": endpoint.at(path)}
    if kind in LOCAL:
        connection["context_window"] = CONNECTION_WINDOW
    else:
        connection["api_key"] = f"key-{uuid.uuid4().hex}"
    return connection | fields


def _add(server: Server, token: str, connection: dict[str, Any]) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.post("/tenant/connections", json=connection)
    assert response.status_code == 201, response.text
    return body(response)


def _models(server: Server, token: str, connection_id: str) -> dict[str, dict[str, Any]]:
    with server.client(token) as client:
        response = client.get("/models")
    assert response.status_code == 200, response.text
    return {item["model"]: item for item in body(response)["items"] if item["connection_id"] == connection_id}


@pytest.mark.spec("MOD-022", "MOD-011", "MOD-010")
@pytest.mark.parametrize("kind", list(PROVIDERS))
def test_a_provider_offers_its_chat_models_with_what_it_says_of_them(
    server: Server, tenant: Tenant, harness_model: HarnessModel, kind: str
) -> None:
    connection = _add(server, tenant.admin, _connection(harness_model.endpoint, kind))
    assert connection["kind"] == kind
    # A local server runs locally unless its admin says otherwise; a remote provider always runs remotely.
    assert connection["location"] == ("local" if kind in LOCAL else "remote")
    _, expected = PROVIDERS[kind]
    models = _models(server, tenant.admin, connection["id"])
    # Embedding, image and moderation models are not offered: they do not answer with text.
    assert sorted(models) == sorted(expected)
    for model, (name, window, tools, images) in expected.items():
        option = models[model]
        found = (option["name"], option["context_window"], option["images"])
        assert found == (name, window, images), model
        if tools is not None:
            assert option["tools"] is tools, model


@pytest.mark.spec("MOD-022")
def test_the_models_of_each_remote_provider_are_listed_as_documented(
    server: Server, tenant: Tenant, harness_model: HarnessModel
) -> None:
    lists = {
        "openai": OPENAI_CHAT_MODELS,
        "anthropic": tuple(model_id for model_id, _, _ in ANTHROPIC_MODELS),
        "google": GOOGLE_CHAT_MODELS,
        "mistral": MISTRAL_CHAT_MODELS,
        "deepseek": DEEPSEEK_MODELS,
    }
    for kind, expected in lists.items():
        connection = _add(server, tenant.admin, _connection(harness_model.endpoint, kind))
        assert sorted(_models(server, tenant.admin, connection["id"])) == sorted(expected)
    reads = {request.path.split("?")[0] for request in harness_model.endpoint.requests if request.method == "GET"}
    assert {
        "/openai/v1/models",
        "/anthropic/v1/models",
        "/google/v1beta/models",
        "/mistral/v1/models",
        "/deepseek/models",
    } <= reads


@pytest.mark.spec("MOD-022", "MOD-002")
def test_each_provider_gets_its_key_where_it_takes_it(
    server: Server, tenant: Tenant, harness_model: HarnessModel
) -> None:
    endpoint = harness_model.endpoint
    for kind in ("anthropic", "google", "mistral"):
        _add(server, tenant.admin, _connection(endpoint, kind))
    for request in endpoint.requests:
        path = request.path.split("?")[0]
        if path.startswith("/google/"):
            assert "x-goog-api-key" in request.headers
            assert request.authorization is None
            assert "key=" not in request.path, "the key is in the address"
        elif path.startswith("/anthropic/") and request.method == "GET":
            assert "x-api-key" in request.headers
            assert "anthropic-version" in request.headers
        elif path.startswith("/mistral/"):
            assert (request.authorization or "").startswith("Bearer key-")


@pytest.mark.spec("MOD-022", "MOD-013")
@pytest.mark.parametrize("kind", ["anthropic", "google", "openai", "mistral", "deepseek"])
def test_a_rejected_key_is_named_whatever_the_provider_answers(
    server: Server, tenant: Tenant, harness_model: HarnessModel, kind: str
) -> None:
    with server.client(tenant.admin) as client:
        response = client.post(
            "/tenant/connection-tests", json=_connection(harness_model.endpoint, kind, api_key=REJECTED_KEY)
        )
    assert response.status_code == 200, response.text
    result = body(response)
    # Gemini answers 400 to a key it does not know, and says why.
    assert (result["passed"], result["reason"]) == (False, "unauthorized")
    assert REJECTED_KEY not in json.dumps(result)


@pytest.mark.spec("MOD-022", "MOD-010")
@pytest.mark.parametrize("kind", [*REMOTE, *PRESETS, "openrouter"])
def test_a_remote_provider_needs_a_key_and_runs_remotely(server: Server, tenant: Tenant, kind: str) -> None:
    connection = {"name": f"{kind} {uuid.uuid4().hex[:6]}", "kind": kind}
    with server.client(tenant.admin) as client:
        # Refused before any request: tests never reach the provider.
        without_key = client.post("/tenant/connections", json=connection)
        local = client.post("/tenant/connections", json=connection | {"api_key": "key", "location": "local"})
        window = client.post("/tenant/connections", json=connection | {"api_key": "key", "context_window": 32768})
    assert assert_problem(without_key, 422, "request.validation_failed")["errors"] == [
        {"location": "/api_key", "code": "required"}
    ]
    assert assert_problem(local, 422, "request.validation_failed")["errors"] == [
        {"location": "/location", "code": "remote_provider"}
    ]
    # The provider, or the price catalog, says each model's window.
    assert assert_problem(window, 422, "request.validation_failed")["errors"] == [
        {"location": "/context_window", "code": "listed_by_provider"}
    ]


@pytest.mark.spec("MOD-022")
@pytest.mark.parametrize("kind", ["ollama", *LOCAL])
def test_a_local_server_needs_an_address(server: Server, tenant: Tenant, kind: str) -> None:
    with server.client(tenant.admin) as client:
        response = client.post("/tenant/connections", json={"name": f"{kind} {uuid.uuid4().hex[:6]}", "kind": kind})
    assert assert_problem(response, 422, "request.validation_failed")["errors"] == [
        {"location": "/base_url", "code": "required"}
    ]


@pytest.mark.spec("MOD-022", "MOD-002")
@pytest.mark.parametrize("kind", PRESETS)
def test_a_preset_is_reached_with_its_key_at_its_address(
    server: Server, tenant: Tenant, harness_model: HarnessModel, kind: str
) -> None:
    key = f"key-{uuid.uuid4().hex}"
    connection = _add(
        server,
        tenant.admin,
        {
            "name": f"{kind} {uuid.uuid4().hex[:6]}",
            "kind": kind,
            "base_url": harness_model.endpoint.url,
            "api_key": key,
        },
    )
    assert (connection["kind"], connection["location"], connection["has_api_key"]) == (kind, "remote", True)
    assert any(request.authorization == f"Bearer {key}" for request in harness_model.endpoint.requests)


def _use(server: Server, tenant: Tenant, connection_id: str, model: str) -> str:
    conversation = create_conversation(server, tenant.member)["id"]
    with server.client(tenant.member) as client:
        response = client.patch(
            f"/conversations/{conversation}", json={"model": {"connection_id": connection_id, "model": model}}
        )
    assert response.status_code == 200, response.text
    return str(conversation)


# The model each provider is asked, and the path its protocol posts to.
PROTOCOLS = {
    "openai": ("gpt-5-mini", "/openai/v1/responses"),
    "anthropic": ("claude-sonnet-4-5", "/anthropic/v1/messages"),
    "google": ("gemini-2.5-flash", ":streamGenerateContent"),
    "mistral": ("mistral-small-latest", "/mistral/v1/chat/completions"),
    "deepseek": ("deepseek-chat", "/deepseek/chat/completions"),
    "dwarfstar": (DWARFSTAR_MODELS[0], "/dwarfstar/v1/chat/completions"),
}


@pytest.mark.spec("MOD-023")
@pytest.mark.parametrize("kind", list(PROTOCOLS))
def test_a_provider_is_reached_in_its_own_protocol_with_its_reasoning_sent_back(
    server: Server, tenant: Tenant, harness_model: HarnessModel, kind: str
) -> None:
    connection = _add(server, tenant.admin, _connection(harness_model.endpoint, kind))
    model, path = PROTOCOLS[kind]
    conversation = _use(server, tenant, connection["id"], model)
    # The model reasons, calls a tool, then reasons about its result: a provider that wants its reasoning back
    # refuses the second request without it, as Anthropic, Gemini and DeepSeek do.
    run_id, events = start_run(server, tenant.member, conversation, "think-run:echo provider")
    run = wait_for_run(server, tenant.member, run_id)
    assert run["status"] == "completed", run
    # The command's output came back to the model, which answered with it.
    assert "Tool said: [stdout]\nprovider" in text_of(events)
    posted = [
        request for request in harness_model.endpoint.requests if request.method == "POST" and path in request.path
    ]
    assert len(posted) >= 2


@pytest.mark.spec("MOD-023")
def test_openai_stores_nothing_and_gets_its_reasoning_back(
    server: Server, tenant: Tenant, harness_model: HarnessModel
) -> None:
    connection = _add(server, tenant.admin, _connection(harness_model.endpoint, "openai"))
    conversation = _use(server, tenant, connection["id"], "gpt-5-mini")
    run_id, _ = start_run(server, tenant.member, conversation, "think-run:echo stored")
    assert wait_for_run(server, tenant.member, run_id)["status"] == "completed"
    posted = [
        request.body
        for request in harness_model.endpoint.requests
        if request.path == "/openai/v1/responses" and "think-run:echo stored" in json.dumps(request.body)
    ]
    assert len(posted) >= 2
    assert all(request.get("store") is False for request in posted)
    assert all("reasoning.encrypted_content" in (request.get("include") or []) for request in posted)
    # The second request carries the reasoning of the first, encrypted, as OpenAI sent it.
    sent = cast(list[Any], posted[-1]["input"])
    items = [cast(dict[str, Any], item) for item in sent if isinstance(item, dict)]
    reasoning = [item.get("encrypted_content") for item in items if item.get("type") == "reasoning"]
    assert reasoning == [f"{SIGNATURE}:Planning: echo stored"]
