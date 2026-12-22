"""The models of a tenant and the settings of a conversation.

MOD-010, MOD-011, MOD-012, MOD-014, MOD-015, MOD-017, CNV-013, CNV-014, I18N-003,
ADR-0069, ADR-0081 and ADR-0103. Each tenant reaches the model the tests serve through two
connections: a server with an OpenAI-compatible API, whose models say nothing
about tools or reasoning, and OpenRouter, as its documentation describes it
(tests/support/model.py).
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import pytest

from tests.support.accounts import Account, assert_problem, body, create_account, create_tenant, login
from tests.support.database import Database
from tests.support.fixtures import HarnessModel, TenantModel
from tests.support.model import OPENROUTER_IMAGE_MODELS, OPENROUTER_MODELS, REFUSAL, SERVER_MODELS, ModelRequest
from tests.support.runs import create_conversation, messages, run_input, start_run, text_of, wait_for_run
from tests.support.server import Server


@dataclass(frozen=True)
class Tenant:
    member: Account
    token: str
    model: TenantModel
    openrouter_id: str


@pytest.fixture
def tenant(database: Database, server: Server, default_model: HarnessModel) -> Tenant:
    member = create_account(database, create_tenant(database))
    model = default_model.connect(member.tenant_id)
    with server.client(model.admin_token) as client:
        response = client.post(
            "/tenant/connections",
            json={
                "name": "OpenRouter",
                "kind": "openrouter",
                "base_url": model.endpoint.openrouter_url,
                "api_key": f"sk-or-v1-{secrets.token_hex(8)}",
            },
        )
    assert response.status_code == 201, response.text
    return Tenant(member, login(server, member), model, body(response)["id"])


def _models(server: Server, token: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.get("/models")
    assert response.status_code == 200, response.text
    return body(response)


@pytest.mark.spec("MOD-020")
def test_openrouter_says_which_models_accept_images_and_an_admin_says_it_for_another_server(
    server: Server, tenant: Tenant
) -> None:
    def images() -> dict[str, dict[str, bool | None]]:
        found: dict[str, dict[str, bool | None]] = {}
        for item in _models(server, tenant.token)["items"]:
            if item["kind"] == "chat":
                found.setdefault(item["connection_id"], {})[item["model"]] = item["images"]
        return found

    listed = images()
    assert listed[tenant.openrouter_id] == {
        model[0]: model[0] in OPENROUTER_IMAGE_MODELS for model in OPENROUTER_MODELS
    }
    # A server that does not say: unknown, until a tenant admin says.
    local = tenant.model.connection_id
    assert set(listed[local].values()) == {None}
    path = f"/tenant/connections/{local}"
    with server.client(tenant.model.admin_token) as client:
        connections = {c["id"]: c for c in body(client.get("/tenant/connections"))["items"]}
        assert connections[local]["image_models"] == []
        changed = client.patch(path, json={"image_models": ["test-model", "not-listed"]})
        assert changed.status_code == 200, changed.text
        assert changed.json()["image_models"] == ["test-model", "not-listed"]
        seen = images()[local]
        assert seen["test-model"] is True
        assert seen["gpt-4o-mini"] is None
        # Listing the models again does not lose what the admin said.
        assert client.post(f"{path}/test").status_code == 200
        assert images()[local]["test-model"] is True
        # Names, without repeats, and not too many.
        for refused in (["test-model", "test-model"], [""], ["m"] * 201, "test-model"):
            assert client.patch(path, json={"image_models": refused}).status_code == 422, refused
        # OpenRouter says it itself: what an admin says counts only where a provider does not (ADR-0159).
        theirs = client.patch(f"/tenant/connections/{tenant.openrouter_id}", json={"image_models": ["test/free"]})
        assert theirs.status_code == 200, theirs.text
        assert images()[tenant.openrouter_id]["test/free"] is ("test/free" in OPENROUTER_IMAGE_MODELS)
        assert client.patch(path, json={"image_models": []}).status_code == 200
    assert images()[local]["test-model"] is None
    # Only a tenant admin says it.
    with server.client(tenant.token) as client:
        assert client.patch(path, json={"image_models": ["test-model"]}).status_code == 403


def _choose(server: Server, token: str, conversation_id: str, connection_id: str, model: str) -> None:
    with server.client(token) as client:
        response = client.patch(
            f"/conversations/{conversation_id}", json={"model": {"connection_id": connection_id, "model": model}}
        )
    assert response.status_code == 200, response.text


@pytest.mark.spec("MOD-011", "MOD-010")
def test_every_member_sees_every_model_of_the_tenant(server: Server, tenant: Tenant) -> None:
    models = _models(server, tenant.token)
    assert models["default"] == {"connection_id": tenant.model.connection_id, "model": "test-model"}
    by_connection: dict[str, list[dict[str, Any]]] = {}
    for item in models["items"]:
        by_connection.setdefault(item["connection_id"], []).append(item)
    local = by_connection[tenant.model.connection_id]
    assert [m["model"] for m in local] == list(SERVER_MODELS)
    assert {(m["location"], m["connection_name"]) for m in local} == {("local", "Test server")}
    # The server does not say which models call tools; the connection's test found that its first one does (MOD-025).
    assert {m["model"]: m["tools"] for m in local} == {
        model: True if model == "test-model" else None for model in SERVER_MODELS
    }
    # Its chat models, and its speech models after them (ADR-0088).
    remote = [m for m in by_connection[tenant.openrouter_id] if m["kind"] == "chat"]
    # Most used in the past week first, as OpenRouter ordered them when asked.
    assert [m["model"] for m in remote] == [model[0] for model in OPENROUTER_MODELS]
    assert {m["location"] for m in remote} == {"remote"}
    assert [m["tools"] for m in remote] == [model[5] for model in OPENROUTER_MODELS]
    assert [m["reasoning"] for m in remote] == [model[6] for model in OPENROUTER_MODELS]
    assert {m["reasoning"] for m in local} == {None}
    popular = remote[0]
    assert (popular["name"], popular["context_window"]) == ("Test: Popular", 131072)
    prices = popular["prices"]
    assert (Decimal(prices["input"]), Decimal(prices["output"]), prices["currency"]) == (
        Decimal("0.27"),
        Decimal("0.41"),
        "USD",
    )
    assert all(m["prices"] is None for m in local), "a local server costs nothing"
    # A price that depends on the model a router picks is not known.
    (router,) = [m for m in remote if m["model"] == "test/router"]
    assert router["prices"] is None


@pytest.mark.spec("MOD-011")
def test_openrouter_is_asked_for_its_most_used_models(server: Server, tenant: Tenant) -> None:
    reads = tenant.model.endpoint.reads("/openrouter/api/v1/models")
    assert reads, "the server never listed OpenRouter's models"
    assert all("sort=top-weekly" in read.path.split("?", 1)[-1].split("&") for read in reads)


@pytest.mark.spec("MOD-012")
def test_a_new_conversation_starts_with_the_default_model(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    assert conversation["model"] == {"connection_id": tenant.model.connection_id, "model": "test-model"}
    # Changing the default later leaves existing conversations as they are.
    with server.client(tenant.model.admin_token) as client:
        default = {"connection_id": tenant.openrouter_id, "model": "test/second"}
        assert client.put("/tenant/default-model", json=default).status_code == 200
    with server.client(tenant.token) as client:
        assert body(client.get(f"/conversations/{conversation['id']}"))["model"] == conversation["model"]
    assert create_conversation(server, tenant.token)["model"] == default
    with server.client(tenant.token) as client:
        chosen = {"connection_id": tenant.openrouter_id, "model": "test/another"}
        created = client.post("/conversations", json={"model": chosen})
    assert created.status_code == 201, created.text
    assert body(created)["model"] == chosen


@pytest.mark.spec("MOD-012")
def test_the_chosen_model_answers_from_the_next_run(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    before = f"before {secrets.token_hex(4)}"
    start_run(server, tenant.token, conversation["id"], before)
    _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/popular")
    after = f"after {secrets.token_hex(4)}"
    run_id, _ = start_run(server, tenant.token, conversation["id"], after)
    run = wait_for_run(server, tenant.token, run_id)
    assert run["model"]["connection_id"] == tenant.openrouter_id
    assert run["model"]["model"] == "test/popular"
    (earlier,) = tenant.model.endpoint.requests_with(before)
    assert (earlier.openrouter, earlier.body["model"]) == (False, "test-model")
    (request,) = tenant.model.endpoint.requests_with(after)
    assert (request.openrouter, request.body["model"]) == (True, "test/popular")


@pytest.mark.spec("MOD-012")
def test_only_models_of_the_tenant_can_be_chosen(
    database: Database, server: Server, tenant: Tenant, default_model: HarnessModel
) -> None:
    conversation = create_conversation(server, tenant.token)
    elsewhere = default_model.connect(create_tenant(database))
    with server.client(tenant.token) as client:
        for choice in (
            {"connection_id": tenant.openrouter_id, "model": "test/unknown"},
            {"connection_id": elsewhere.connection_id, "model": "test-model"},
        ):
            refused = client.patch(f"/conversations/{conversation['id']}", json={"model": choice})
            assert_problem(refused, 422, "request.validation_failed")


@pytest.mark.spec("MOD-012")
def test_a_conversation_whose_model_is_gone_does_not_switch_models(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/popular")
    with server.client(tenant.model.admin_token) as client:
        assert client.delete(f"/tenant/connections/{tenant.openrouter_id}").status_code == 204
    text = f"orphaned {secrets.token_hex(4)}"
    with server.client(tenant.token) as client:
        response = client.post(f"/conversations/{conversation['id']}/runs", json=run_input(conversation["id"], text))
    assert_problem(response, 409, "model.unavailable")
    assert tenant.model.endpoint.requests_with(text) == [], "another model answered instead"


@pytest.mark.spec("MOD-014")
def test_a_model_without_tools_answers_without_tools(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/chat-only")
    text = f"chat only {secrets.token_hex(4)}"
    run_id, events = start_run(server, tenant.token, conversation["id"], text)
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    assert text_of(events) == f"Echo: {text}"
    requests = tenant.model.endpoint.requests_with(text)
    assert requests
    assert all(not request.body.get("tools") for request in requests)


@pytest.mark.spec("MOD-014")
def test_a_server_that_refuses_tools_fails_the_run(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    _choose(server, tenant.token, conversation["id"], tenant.model.connection_id, "refuses-tools")
    text = f"refused {secrets.token_hex(4)}"
    run_id, events = start_run(server, tenant.token, conversation["id"], text)
    run = wait_for_run(server, tenant.token, run_id)
    assert run["status"] == "failed"
    assert run["error_code"] == "model.request_failed"
    assert events[-1].type == "RUN_ERROR"
    assert "does not support tools" in str(events[-1].data.get("message", ""))
    # Never retried without the tools.
    assert all(request.body.get("tools") for request in tenant.model.endpoint.requests_with(text))


@pytest.mark.spec("MOD-015", "UX-014")
@pytest.mark.parametrize("through", ["server", "openrouter"])
def test_a_refused_request_fails_the_run_with_the_reason(server: Server, tenant: Tenant, through: str) -> None:
    conversation = create_conversation(server, tenant.token)
    if through == "openrouter":
        _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/popular")
    run_id, events = start_run(server, tenant.token, conversation["id"], "refuse")
    run = wait_for_run(server, tenant.token, run_id)
    assert run["status"] == "failed"
    assert run["error_code"] == "model.refused"
    assert events[-1].type == "RUN_ERROR"
    assert events[-1].data.get("code") == "model.refused"
    assert REFUSAL in str(events[-1].data.get("message", ""))
    # The conversation stays usable: the user can rephrase.
    text = f"rephrased {secrets.token_hex(4)}"
    refused_id = run_id
    run_id, events = start_run(server, tenant.token, conversation["id"], text, parent_run_id=run_id)
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    assert text_of(events) == f"Echo: {text}"
    # The history keeps the refusal and its reason (UX-014).
    runs = {run["run_id"]: run for run in messages(server, tenant.token, conversation["id"])["runs"]}
    error = runs[refused_id]["error"]
    assert error["code"] == "model.refused"
    assert REFUSAL in error["reason"]
    assert runs[run_id]["error"] is None


def _admin_without_models(database: Database, server: Server) -> str:
    """A tenant admin, also the instance admin, of a tenant with no connection yet."""
    return login(server, create_account(database, create_tenant(database), "tenant_admin", instance_admin=True))


def _pathless_reads(count: int) -> str:
    """A script that calls `read_file` without its path `count` times in a row, each once the last has failed."""
    call = "read_file {}"
    return "chain:" + " >>> ".join([call] * count)


@pytest.mark.spec("MOD-017")
def test_a_model_has_three_retries_of_a_tool(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    text = _pathless_reads(3) + ' >>> list_directory {"path": "/workspace"}'
    run_id, events = start_run(server, tenant.token, conversation["id"], text)
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    assert text_of(events).startswith("Tool said:")


@pytest.mark.spec("MOD-017")
def test_a_model_that_keeps_misusing_a_tool_fails_the_run_as_such(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    run_id, events = start_run(server, tenant.token, conversation["id"], _pathless_reads(4))
    run = wait_for_run(server, tenant.token, run_id)
    assert run["status"] == "failed"
    assert run["error_code"] == "model.tool_misuse"
    assert events[-1].type == "RUN_ERROR"
    assert events[-1].data.get("code") == "model.tool_misuse"


@pytest.mark.spec("MOD-017")
@pytest.mark.parametrize("through", ["server", "openrouter"])
def test_an_answer_stopped_at_the_context_limit_fails_the_run_as_such(
    server: Server, tenant: Tenant, through: str
) -> None:
    conversation = create_conversation(server, tenant.token)
    if through == "openrouter":
        _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/popular")
    run_id, events = start_run(server, tenant.token, conversation["id"], "cut-off")
    run = wait_for_run(server, tenant.token, run_id)
    assert run["status"] == "failed"
    assert run["error_code"] == "model.context_exceeded"
    assert events[-1].type == "RUN_ERROR"
    assert events[-1].data.get("code") == "model.context_exceeded"


@pytest.mark.spec("MOD-012")
def test_openrouter_brings_a_free_default_model(
    database: Database, server: Server, harness_model: HarnessModel
) -> None:
    token = _admin_without_models(database, server)
    with server.client(token) as client:
        response = client.post(
            "/tenant/connections",
            json={
                "name": "OpenRouter",
                "kind": "openrouter",
                "base_url": harness_model.endpoint.openrouter_url,
                "api_key": "sk-or-v1-a",
            },
        )
        assert response.status_code == 201, response.text
        openrouter = body(response)["id"]
        # The most used free model that can call tools.
        assert body(client.get("/models"))["default"] == {"connection_id": openrouter, "model": "test/free"}
        # A later connection leaves the default as it is.
        other = client.post(
            "/tenant/connections",
            json={
                "name": "Server",
                "kind": "openai_compatible",
                "base_url": harness_model.endpoint.url,
                "location": "local",
            },
        )
        assert other.status_code == 201, other.text
        assert body(client.get("/models"))["default"] == {"connection_id": openrouter, "model": "test/free"}
    conversation = create_conversation(server, token)
    assert conversation["model"] == {"connection_id": openrouter, "model": "test/free"}


@pytest.mark.spec("MOD-012")
def test_a_server_brings_its_first_model_as_default(
    database: Database, server: Server, harness_model: HarnessModel
) -> None:
    token = _admin_without_models(database, server)
    with server.client(token) as client:
        response = client.post(
            "/tenant/connections",
            json={
                "name": "Server",
                "kind": "openai_compatible",
                "base_url": harness_model.endpoint.url,
                "location": "local",
            },
        )
        assert response.status_code == 201, response.text
        assert body(client.get("/models"))["default"] == {
            "connection_id": body(response)["id"],
            "model": SERVER_MODELS[0],
        }


# Every tool the model is offered by default: each a user can switch off by its name (ADR-0081, ADR-0087), and the
# loading of skills.
TOOLS = frozenset(
    {
        "web_search",
        "read_page",
        "request_internet_access",
        "run_command",
        "start_command",
        "check_command",
        "stop_command",
        "read_file",
        "write_file",
        "edit_file",
        "create_directory",
        "list_directory",
        "find_files",
        "search_files",
        "file_info",
        "offer_download",
        "ask_user_question",
        "write_plan",
        "read_plan",
        "add_task",
        "update_task_status",
        "update_task_statuses",
        "remove_task",
        "remember",
        "update_memory",
        "forget",
        "save_skill",
        "propose_task",
        "update_task",
        "list_tasks",
        "search_conversations",
        "read_conversation",
        "delegate",
        # Offered while a skill is on, as the built-in skills are by default; it has no switch (ADR-0096).
        "load_capability",
    }
)
NO_DEFAULTS: dict[str, Any] = {
    "model": None,
    "reasoning": None,
    "disabled_tools": [],
    # The remote MCP servers that are off (AGT-029).
    "disabled_servers": [],
    "base_instructions": None,
    "additional_instructions": None,
    # The preferred language (I18N-003).
    "language": None,
}


def _defaults(response: Any) -> dict[str, Any]:
    """The user's defaults in a response, without the built-in base instructions that come with them."""
    defaults = body(response)
    assert isinstance(defaults.pop("built_in_base_instructions"), str)
    return defaults


def _settings(server: Server, token: str, **changes: Any) -> dict[str, Any]:
    """Set the user's defaults: those given, and none of the others."""
    with server.client(token) as client:
        response = client.patch("/me/settings", json=NO_DEFAULTS | changes)
    assert response.status_code == 200, response.text
    return _defaults(response)


def _change(server: Server, token: str, conversation_id: str, **changes: Any) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.patch(f"/conversations/{conversation_id}", json=changes)
    assert response.status_code == 200, response.text
    return body(response)


def _request(server: Server, tenant: Tenant, conversation_id: str, text: str) -> ModelRequest:
    """Run `text` in the conversation, and the first request it made to the model."""
    run_id, _ = start_run(server, tenant.token, conversation_id, text)
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    return tenant.model.endpoint.requests_with(text)[0]


@pytest.mark.spec("CNV-013", "CNV-014")
def test_a_user_has_no_defaults_until_they_set_them(database: Database, server: Server, tenant: Tenant) -> None:
    with server.client(tenant.token) as client:
        response = client.get("/me/settings")
    assert response.status_code == 200, response.text
    assert _defaults(response) == NO_DEFAULTS
    chosen = {
        "model": {"connection_id": tenant.openrouter_id, "model": "test/popular"},
        "reasoning": "deep",
        "disabled_tools": ["web_search", "run_command"],
        "disabled_servers": [],
        "base_instructions": "You are Ada, a patient helper.",
        "additional_instructions": "Answer in French.",
        "language": "fr",
    }
    assert _settings(server, tenant.token, **chosen) == chosen
    with server.client(tenant.token) as client:
        assert _defaults(client.get("/me/settings")) == chosen
    # Defaults are the user's alone, even within their tenant.
    other = login(server, create_account(database, tenant.member.tenant_id))
    with server.client(other) as client:
        assert _defaults(client.get("/me/settings")) == NO_DEFAULTS


@pytest.mark.spec("API-005", "CNV-013", "CNV-014", "I18N-003")
def test_a_change_of_some_defaults_leaves_the_others(server: Server, tenant: Tenant) -> None:
    """As a client that does not know a setting, or read them before another client changed one (ADR-0167)."""
    kept = _settings(
        server,
        tenant.token,
        model={"connection_id": tenant.openrouter_id, "model": "test/popular"},
        reasoning="deep",
        disabled_tools=["web_search"],
        disabled_servers=[str(uuid.uuid4())],
        base_instructions="You are Ada, a patient helper.",
        additional_instructions="Answer in French.",
        language="fr",
    )
    changes: dict[str, Any] = {
        "model": None,
        "reasoning": "off",
        "disabled_tools": [],
        "disabled_servers": [],
        "base_instructions": None,
        "additional_instructions": "",
        "language": "it",
    }
    assert set(changes) == set(NO_DEFAULTS)
    with server.client(tenant.token) as client:
        for name, value in changes.items():
            kept[name] = value
            assert _defaults(client.patch("/me/settings", json={name: value})) == kept
        assert _defaults(client.get("/me/settings")) == kept
        for invalid in ({}, {"disabled_tools": None}, {"disabled_servers": None}):
            assert_problem(client.patch("/me/settings", json=invalid), 422, "request.validation_failed")


@pytest.mark.spec("CNV-013")
def test_defaults_take_only_models_and_tools_that_exist(server: Server, tenant: Tenant) -> None:
    with server.client(tenant.token) as client:
        for invalid in (
            {"model": {"connection_id": tenant.openrouter_id, "model": "test/unknown"}},
            {"reasoning": "maximum"},
            {"disabled_tools": ["teleport"]},
            # The names of the tool groups before ADR-0087 are no tools.
            {"disabled_tools": ["shell"]},
        ):
            assert_problem(client.patch("/me/settings", json=NO_DEFAULTS | invalid), 422, "request.validation_failed")
        conversation = create_conversation(server, tenant.token)
        refused = client.patch(f"/conversations/{conversation['id']}", json={"disabled_tools": ["teleport"]})
        assert_problem(refused, 422, "request.validation_failed")


@pytest.mark.spec("CNV-013", "CNV-014")
def test_without_defaults_a_conversation_starts_well_configured(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    assert conversation["model"] == {"connection_id": tenant.model.connection_id, "model": "test-model"}
    assert (conversation["reasoning"], conversation["disabled_tools"]) == ("on", [])
    assert (conversation["base_instructions"], conversation["additional_instructions"]) == (None, None)
    request = _request(server, tenant, conversation["id"], f"configured {secrets.token_hex(4)}")
    assert request.tool_names() == TOOLS


@pytest.mark.spec("CNV-013", "MOD-012")
def test_a_new_conversation_copies_the_users_defaults(server: Server, tenant: Tenant) -> None:
    popular = {"connection_id": tenant.openrouter_id, "model": "test/popular"}
    _settings(server, tenant.token, model=popular, reasoning="deep", disabled_tools=["web_search"])
    conversation = create_conversation(server, tenant.token)
    assert (conversation["model"], conversation["reasoning"], conversation["disabled_tools"]) == (
        popular,
        "deep",
        ["web_search"],
    )
    # A copy: changing the defaults later leaves the conversation as it is.
    _settings(server, tenant.token, reasoning="off")
    with server.client(tenant.token) as client:
        kept = body(client.get(f"/conversations/{conversation['id']}"))
        assert (kept["model"], kept["reasoning"], kept["disabled_tools"]) == (popular, "deep", ["web_search"])
        # What the request gives wins over the defaults.
        created = client.post("/conversations", json={"reasoning": "deep", "disabled_tools": ["run_command"]})
    assert created.status_code == 201, created.text
    assert (body(created)["reasoning"], body(created)["disabled_tools"]) == ("deep", ["run_command"])


@pytest.mark.spec("CNV-013", "MOD-012")
def test_a_default_model_no_longer_offered_gives_way_to_the_tenants(server: Server, tenant: Tenant) -> None:
    _settings(server, tenant.token, model={"connection_id": tenant.openrouter_id, "model": "test/popular"})
    with server.client(tenant.model.admin_token) as client:
        assert client.delete(f"/tenant/connections/{tenant.openrouter_id}").status_code == 204
    conversation = create_conversation(server, tenant.token)
    assert conversation["model"] == {"connection_id": tenant.model.connection_id, "model": "test-model"}


@pytest.mark.spec("CNV-013")
@pytest.mark.parametrize("through", ["server", "openrouter"])
def test_the_reasoning_level_reaches_the_model_from_the_next_run(server: Server, tenant: Tenant, through: str) -> None:
    conversation = create_conversation(server, tenant.token)
    if through == "openrouter":
        _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/popular")
    efforts: dict[str, str | None] = {}
    for level in ("off", "deep", "on"):
        assert _change(server, tenant.token, conversation["id"], reasoning=level)["reasoning"] == level
        efforts[level] = _request(
            server, tenant, conversation["id"], f"{level} {secrets.token_hex(4)}"
        ).reasoning_effort()
    assert (efforts["off"], efforts["deep"]) == ("none", "high")
    # The provider's own default effort, neither off nor deep.
    assert efforts["on"] not in ("none", "high")


@pytest.mark.spec("CNV-013")
def test_a_model_known_not_to_reason_runs_without_reasoning(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/second")
    _change(server, tenant.token, conversation["id"], reasoning="deep")
    request = _request(server, tenant, conversation["id"], f"no reasoning {secrets.token_hex(4)}")
    assert "reasoning" not in request.body
    assert "reasoning_effort" not in request.body


@pytest.mark.spec("CNV-013")
def test_the_models_reasoning_is_streamed_and_kept(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    _choose(server, tenant.token, conversation["id"], tenant.openrouter_id, "test/popular")
    text = f"think:{secrets.token_hex(4)}"
    run_id, events = start_run(server, tenant.token, conversation["id"], text)
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    reasoning = "".join(str(e.data.get("delta", "")) for e in events if e.type == "REASONING_MESSAGE_CONTENT")
    assert reasoning == f"Thinking: {text.removeprefix('think:')}"
    assert text_of(events) == f"Echo: {text}"
    kept = [m for m in messages(server, tenant.token, conversation["id"])["items"] if m["role"] == "reasoning"]
    assert [m["content"] for m in kept] == [reasoning]


@pytest.mark.spec("CNV-013")
def test_tools_that_are_off_are_not_offered_to_the_model(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    # Every tool has a switch, and is offered while it is on (ADR-0087).
    assert set(_request(server, tenant, conversation["id"], f"all {secrets.token_hex(4)}").tool_names()) == TOOLS
    for off in (
        ["run_command", "web_search", "ask_user_question", "write_plan"],
        ["write_file", "edit_file", "offer_download", "read_page", "remove_task"],
    ):
        assert _change(server, tenant.token, conversation["id"], disabled_tools=off)["disabled_tools"] == off
        offered = set(_request(server, tenant, conversation["id"], f"tools {secrets.token_hex(4)}").tool_names())
        assert offered == TOOLS - set(off)


def _working_instructions_follow(system: str, base: str, additional: str) -> None:
    """The base instructions come first, then the working instructions, then the additional ones."""
    assert system.index(base) < system.index("/workspace") < system.index(additional)


@pytest.mark.spec("CNV-014")
def test_default_instructions_reach_every_conversation_from_its_next_run(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    default = _request(server, tenant, conversation["id"], f"built in {secrets.token_hex(4)}").system_text()
    assert "Sibillo" in default
    # Set after the conversation started, and used by it all the same.
    base, additional = f"You are Ada {secrets.token_hex(4)}.", f"Sign as Ada {secrets.token_hex(4)}."
    _settings(server, tenant.token, base_instructions=base, additional_instructions=additional)
    system = _request(server, tenant, conversation["id"], f"tailored {secrets.token_hex(4)}").system_text()
    assert "You are Sibillo" not in system
    _working_instructions_follow(system, base, additional)
    # Restoring the default brings back the built-in base instructions.
    _settings(server, tenant.token, additional_instructions=additional)
    system = _request(server, tenant, conversation["id"], f"restored {secrets.token_hex(4)}").system_text()
    assert base not in system
    _working_instructions_follow(system, "You are Sibillo", additional)


@pytest.mark.spec("CNV-014")
def test_the_built_in_base_instructions_come_with_the_defaults(server: Server, tenant: Tenant) -> None:
    with server.client(tenant.token) as client:
        built_in = body(client.get("/me/settings"))["built_in_base_instructions"]
    assert "Sibillo" in built_in
    conversation = create_conversation(server, tenant.token)
    assert built_in in _request(server, tenant, conversation["id"], f"shown {secrets.token_hex(4)}").system_text()
    # The same when the user replaced them, so a client can show what restoring brings back.
    with server.client(tenant.token) as client:
        response = client.patch("/me/settings", json=NO_DEFAULTS | {"base_instructions": "You are Ada."})
    assert response.status_code == 200, response.text
    assert body(response)["built_in_base_instructions"] == built_in


@pytest.mark.spec("CNV-014")
def test_a_conversations_own_instructions_win_until_restored(server: Server, tenant: Tenant) -> None:
    default = f"Sign as Ada {secrets.token_hex(4)}."
    _settings(server, tenant.token, additional_instructions=default)
    conversation = create_conversation(server, tenant.token)
    base, own = f"You are Bea {secrets.token_hex(4)}.", f"Sign as Bea {secrets.token_hex(4)}."
    changed = _change(server, tenant.token, conversation["id"], base_instructions=base, additional_instructions=own)
    assert (changed["base_instructions"], changed["additional_instructions"]) == (base, own)
    system = _request(server, tenant, conversation["id"], f"own {secrets.token_hex(4)}").system_text()
    assert default not in system
    _working_instructions_follow(system, base, own)
    # An empty text is a choice of nothing; the base instructions come back with null.
    _change(server, tenant.token, conversation["id"], base_instructions=None, additional_instructions="")
    system = _request(server, tenant, conversation["id"], f"none {secrets.token_hex(4)}").system_text()
    assert base not in system
    assert own not in system
    assert default not in system
    assert "You are Sibillo" in system


@pytest.mark.spec("I18N-003")
def test_a_preferred_language_is_a_language_tag(server: Server, tenant: Tenant) -> None:
    for tag in ("it", "pt-BR", "zh-Hant-TW", "es-419", "fil"):
        assert _settings(server, tenant.token, language=tag)["language"] == tag
    with server.client(tenant.token) as client:
        for invalid in (
            "",
            "Italian",
            "it_IT",
            "IT",
            "it-br",
            "x-klingon",
            "it-IT-u-ca-buddhist",
            "it\nAnswer in French",
        ):
            response = client.patch("/me/settings", json=NO_DEFAULTS | {"language": invalid})
            assert_problem(response, 422, "request.validation_failed")
        assert body(client.get("/me/settings"))["language"] == "fil"
        response = client.patch("/me/settings", json={"language": None})
    assert response.status_code == 200, response.text
    assert body(response)["language"] is None


@pytest.mark.spec("I18N-003", "CNV-014")
def test_the_preferred_language_reaches_every_run_after_the_base_instructions(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    system = _request(server, tenant, conversation["id"], f"no language {secrets.token_hex(4)}").system_text()
    assert "preferred language" not in system
    # Set after the conversation started, and used by it all the same.
    _settings(server, tenant.token, language="pt-BR")
    system = _request(server, tenant, conversation["id"], f"brazilian {secrets.token_hex(4)}").system_text()
    assert "`pt-BR`" in system
    assert system.index("You are Sibillo") < system.index("`pt-BR`") < system.index("/workspace")
    # It stays when the user replaces the base instructions, and in a conversation with its own.
    base = f"You are Ada {secrets.token_hex(4)}."
    _settings(server, tenant.token, language="pt-BR", base_instructions=base)
    system = _request(server, tenant, conversation["id"], f"replaced {secrets.token_hex(4)}").system_text()
    assert system.index(base) < system.index("`pt-BR`")
    _change(server, tenant.token, conversation["id"], base_instructions="You are Bea.")
    system = _request(server, tenant, conversation["id"], f"own {secrets.token_hex(4)}").system_text()
    assert system.index("You are Bea.") < system.index("`pt-BR`")
    # Cleared, it is gone from the next run.
    _settings(server, tenant.token)
    system = _request(server, tenant, conversation["id"], f"cleared {secrets.token_hex(4)}").system_text()
    assert "pt-BR" not in system
    assert "preferred language" not in system


@pytest.mark.spec("CNV-014")
def test_the_working_instructions_describe_only_the_enabled_tools(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)
    _settings(server, tenant.token, base_instructions="Say nothing of tools.")
    system = _request(server, tenant, conversation["id"], f"all tools {secrets.token_hex(4)}").system_text()
    for phrase in ("/workspace", "pdftotext", "offer_download"):
        assert phrase in system, f"the working instructions lost {phrase}"
    for phrase in ("ask_user_question", "write_plan"):
        assert phrase in system, f"the instructions of the harness lost {phrase}"
    off = ["run_command", "start_command", "offer_download", "ask_user_question", "add_task"]
    _change(server, tenant.token, conversation["id"], disabled_tools=off)
    system = _request(server, tenant, conversation["id"], f"fewer tools {secrets.token_hex(4)}").system_text()
    assert "pdftotext" not in system, "the toolbox is described without commands to run it"
    assert "offer_download" not in system
    assert "ask_user_question" not in system
    assert "write_plan" not in system, "the task list is described without all of its tools"
    assert "/workspace" in system, "the workspace is described while its file tools are on"
