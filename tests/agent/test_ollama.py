"""Ollama servers, and prompts a server cut to fit its window (MOD-018, MOD-019, ADR-0093).

The model the tests serve answers as an Ollama server under `/ollama`, with
every model it has answered with loaded with a 4096-token window, and
reports the prompt tokens a test asks for with `prompt-tokens:N`
(tests/support/model.py).
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from typing import Any

import pytest

from tests.support.accounts import Account, body, create_account, create_tenant, login
from tests.support.database import Database
from tests.support.fixtures import HarnessModel, TenantModel
from tests.support.model import OLLAMA_CONTEXT_LENGTH, OLLAMA_VERSION
from tests.support.runs import Event, create_conversation, messages, start_run, wait_for_run
from tests.support.server import Server

# The window of a connection to your own server unless set (ADR-0168).
DEFAULT_CONTEXT_WINDOW = 32768
# A token is at least three characters of a request, on average, for the models we measured.
CHARS_PER_TOKEN = 3
# The window an admin gives the Ollama connection, larger than the one the server runs with.
CONNECTION_WINDOW = 32768


@dataclass(frozen=True)
class Tenant:
    member: Account
    token: str
    model: TenantModel
    ollama_id: str


@pytest.fixture
def tenant(database: Database, server: Server, default_model: HarnessModel) -> Tenant:
    member = create_account(database, create_tenant(database))
    model = default_model.connect(member.tenant_id)
    with server.client(model.admin_token) as client:
        response = client.post(
            "/tenant/connections",
            json={
                "name": "Ollama",
                "kind": "openai_compatible",
                "base_url": model.endpoint.ollama_url,
                "location": "local",
                "context_window": CONNECTION_WINDOW,
            },
        )
    assert response.status_code == 201, response.text
    return Tenant(member, login(server, member), model, body(response)["id"])


def _on_ollama(server: Server, tenant: Tenant, model: str = "test-model") -> str:
    """A conversation of the member on a model of the Ollama connection."""
    conversation = create_conversation(server, tenant.token)["id"]
    with server.client(tenant.token) as client:
        response = client.patch(
            f"/conversations/{conversation}", json={"model": {"connection_id": tenant.ollama_id, "model": model}}
        )
    assert response.status_code == 200, response.text
    return conversation


def _option(server: Server, token: str, connection_id: str, model: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.get("/models")
    assert response.status_code == 200, response.text
    (option,) = [
        item for item in body(response)["items"] if item["connection_id"] == connection_id and item["model"] == model
    ]
    return option


def _usage(events: list[Event]) -> list[dict[str, Any]]:
    return [
        event.data["value"] for event in events if event.type == "CUSTOM" and event.data.get("name") == "sibillo.usage"
    ]


def _connection(server: Server, token: str, connection_id: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.get("/tenant/connections")
    assert response.status_code == 200, response.text
    (connection,) = [item for item in body(response)["items"] if item["id"] == connection_id]
    return connection


@pytest.mark.spec("MOD-018")
def test_a_prompt_that_reached_the_window_fails_the_run(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)["id"]
    text = f"prompt-tokens:{DEFAULT_CONTEXT_WINDOW - 1}"
    run_id, events = start_run(server, tenant.token, conversation, text)
    run = wait_for_run(server, tenant.token, run_id)
    assert run["status"] == "failed"
    assert run["error_code"] == "model.context_exceeded"
    assert events[-1].type == "RUN_ERROR"
    assert events[-1].data.get("code") == "model.context_exceeded"
    # The answer to the cut prompt is not kept.
    history = str(messages(server, tenant.token, conversation)["items"])
    assert f"Echo: {text}" not in history


@pytest.mark.spec("MOD-018")
def test_a_prompt_that_fits_the_window_is_answered(server: Server, tenant: Tenant) -> None:
    conversation = create_conversation(server, tenant.token)["id"]
    run_id, _ = start_run(server, tenant.token, conversation, f"prompt-tokens:{DEFAULT_CONTEXT_WINDOW - 2}")
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"


@pytest.mark.spec("MOD-018")
def test_a_first_request_takes_at_most_half_of_the_window_a_connection_starts_with(
    server: Server, tenant: Tenant
) -> None:
    conversation = create_conversation(server, tenant.token)["id"]
    text = f"how much room {secrets.token_hex(4)}"
    run_id, _ = start_run(server, tenant.token, conversation, text)
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    (request,) = tenant.model.endpoint.requests_with(text)
    assert len(request.tool_names()) > 20
    sent = len(json.dumps([request.body["messages"], request.body["tools"]], ensure_ascii=False))
    assert sent / CHARS_PER_TOKEN <= DEFAULT_CONTEXT_WINDOW / 2


@pytest.mark.spec("MOD-019")
def test_the_test_of_a_connection_learns_the_window_again(server: Server, tenant: Tenant) -> None:
    endpoint = tenant.model.endpoint
    endpoint.ollama_context_length = CONNECTION_WINDOW
    try:
        with server.client(tenant.model.admin_token) as client:
            tested = client.post(f"/tenant/connections/{tenant.ollama_id}/test")
        assert body(tested)["passed"] is True
    finally:
        endpoint.ollama_context_length = OLLAMA_CONTEXT_LENGTH
    option = _option(server, tenant.token, tenant.ollama_id, "test-model")
    assert option["served_context_window"] == option["context_window"] == CONNECTION_WINDOW


@pytest.mark.spec("MOD-019")
def test_an_ollama_server_is_recognized(server: Server, tenant: Tenant) -> None:
    ollama = _connection(server, tenant.model.admin_token, tenant.ollama_id)
    assert ollama["server"] == {"product": "ollama", "version": OLLAMA_VERSION}
    # Any other server is not.
    other = _connection(server, tenant.model.admin_token, tenant.model.connection_id)
    assert other["server"] is None


@pytest.mark.spec("MOD-019", "MOD-014", "CNV-013")
def test_ollama_says_which_models_call_tools_and_reason(server: Server, tenant: Tenant) -> None:
    capable = _option(server, tenant.token, tenant.ollama_id, "test-model")
    assert (capable["tools"], capable["reasoning"]) == (True, True)
    assert _option(server, tenant.token, tenant.ollama_id, "small-notools")["tools"] is False
    assert _option(server, tenant.token, tenant.ollama_id, "plain-nothink")["reasoning"] is False


@pytest.mark.spec("MOD-019", "MOD-007")
def test_the_window_ollama_serves_is_used_once_known(server: Server, tenant: Tenant) -> None:
    # The test of the connection asked its first model, and so loaded it (ADR-0168).
    asked = _option(server, tenant.token, tenant.ollama_id, "test-model")
    assert (asked["served_context_window"], asked["context_window"]) == (OLLAMA_CONTEXT_LENGTH, OLLAMA_CONTEXT_LENGTH)
    before = _option(server, tenant.token, tenant.ollama_id, "plain-nothink")
    assert before["served_context_window"] is None
    assert before["context_window"] == CONNECTION_WINDOW
    conversation = _on_ollama(server, tenant, "plain-nothink")
    run_id, _ = start_run(server, tenant.token, conversation, "hello")
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    after = _option(server, tenant.token, tenant.ollama_id, "plain-nothink")
    assert after["served_context_window"] == OLLAMA_CONTEXT_LENGTH
    assert after["context_window"] == OLLAMA_CONTEXT_LENGTH
    # The context meter shows the window the model is served with.
    run_id, events = start_run(server, tenant.token, conversation, "again")
    assert wait_for_run(server, tenant.token, run_id)["status"] == "completed"
    assert {usage["context_window"] for usage in _usage(events)} == {OLLAMA_CONTEXT_LENGTH}


@pytest.mark.spec("MOD-018", "MOD-019")
def test_a_prompt_the_ollama_server_cut_fails_the_first_run(server: Server, tenant: Tenant) -> None:
    # Smaller than the connection's window, but it filled the one the server runs the model with.
    conversation = _on_ollama(server, tenant)
    run_id, _ = start_run(server, tenant.token, conversation, f"prompt-tokens:{OLLAMA_CONTEXT_LENGTH - 1}")
    run = wait_for_run(server, tenant.token, run_id)
    assert run["status"] == "failed"
    assert run["error_code"] == "model.context_exceeded"


@pytest.mark.spec("MOD-020")
def test_an_ollama_server_says_which_models_accept_images(server: Server, tenant: Tenant) -> None:
    assert _option(server, tenant.token, tenant.ollama_id, "test-model")["images"] is True
    assert _option(server, tenant.token, tenant.ollama_id, "small-notools")["images"] is False
    # What a recognized server says wins over what an admin says (ADR-0110).
    with server.client(tenant.model.admin_token) as client:
        response = client.patch(f"/tenant/connections/{tenant.ollama_id}", json={"image_models": ["small-notools"]})
        assert response.status_code == 200, response.text
    assert _option(server, tenant.token, tenant.ollama_id, "small-notools")["images"] is False
    assert _option(server, tenant.token, tenant.ollama_id, "test-model")["images"] is True
