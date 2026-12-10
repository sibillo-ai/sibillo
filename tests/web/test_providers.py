"""Choosing a provider, and a connection's status, in the app (UX-051, UX-052, MOD-022, MOD-024, MOD-025).

The served model answers as DwarfStar under `/dwarfstar/v1`
(tests/support/providers.py); the admin is also the instance admin, so the
loopback address is allowed (MOD-009).
"""

from __future__ import annotations

import re
import socket
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.support.accounts import Account, body, login
from tests.support.database import Database
from tests.support.fixtures import HarnessModel
from tests.support.server import Server
from tests.web.conftest import accessibility_violations, sign_in

REMOTE = (
    "OpenRouter",
    "OpenAI",
    "Anthropic",
    "Google Gemini",
    "Mistral",
    "DeepSeek",
    "xAI",
    "Groq",
    "Cerebras",
    "Together AI",
    "Fireworks AI",
    "Moonshot AI",
    "Z.ai",
    "Alibaba Cloud",
)
LOCAL = ("Ollama", "DwarfStar", "LM Studio", "llama.cpp", "vLLM")
OTHER = "Other OpenAI-compatible server"


def _adding(page: Page, admin: Account) -> Locator:
    sign_in(page, admin)
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("button", name="Add a connection").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    return dialog


def _connections(server: Server, admin: Account) -> dict[str, dict[str, Any]]:
    with server.client(login(server, admin)) as client:
        response = client.get("/tenant/connections")
    assert response.status_code == 200, response.text
    return {item["name"]: item for item in body(response)["items"]}


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.mark.spec("UX-051")
def test_providers_are_shown_remote_and_on_the_network(page: Page, admin: Account) -> None:
    dialog = _adding(page, admin)
    remote = dialog.get_by_role("group", name="Remote providers")
    local = dialog.get_by_role("group", name="On your network")
    for name in REMOTE:
        expect(remote.get_by_role("button", name=name, exact=True)).to_be_visible()
    for name in LOCAL:
        expect(local.get_by_role("button", name=name, exact=True)).to_be_visible()
    # Any other server comes last, after the servers it knows.
    names = [text.strip() for text in dialog.get_by_role("button").all_inner_texts()]
    others = [index for index, text in enumerate(names) if OTHER in text]
    assert others, names
    assert others[0] > max(index for index, text in enumerate(names) if any(name in text for name in LOCAL))
    assert accessibility_violations(page) == []


@pytest.mark.spec("UX-051")
def test_a_remote_provider_asks_only_for_its_key_and_says_where_to_get_it(page: Page, admin: Account) -> None:
    dialog = _adding(page, admin)
    dialog.get_by_role("button", name="Anthropic", exact=True).click()
    link = dialog.get_by_role("link", name=re.compile("Create an API key"))
    expect(link).to_have_attribute("href", re.compile(r"^https://platform\.claude\.com/"))
    expect(dialog.get_by_label("API key")).to_be_visible()
    expect(dialog.get_by_label("Address")).to_have_count(0)
    expect(dialog.get_by_label("Context window")).to_have_count(0)
    assert accessibility_violations(page) == []
    # Another provider can still be chosen.
    dialog.get_by_role("button", name="Choose another provider").click()
    expect(dialog.get_by_role("group", name="Remote providers")).to_be_visible()


@pytest.mark.spec("UX-051", "MOD-022", "MOD-025")
def test_adding_a_dwarfstar_server_by_its_steps(
    page: Page, server: Server, admin: Account, default_model: HarnessModel
) -> None:
    dialog = _adding(page, admin)
    dialog.get_by_role("button", name="DwarfStar", exact=True).click()
    # How to start it so that Sibillo reaches it, and serves several people at once.
    expect(dialog).to_contain_text("--host 0.0.0.0")
    expect(dialog).to_contain_text("--batched-session")
    address = dialog.get_by_label("Address")
    expect(address).to_have_attribute("placeholder", re.compile(r":8000/v1$"))
    expect(dialog.get_by_label("API key")).to_have_count(0)
    # It says the window it runs with, set by `--ctx`.
    expect(dialog.get_by_label("Context window")).to_have_count(0)
    assert accessibility_violations(page) == []
    address.fill(default_model.endpoint.at("/dwarfstar/v1"))
    dialog.get_by_role("button", name="Test connection").click()
    result = dialog.get_by_role("status").filter(has_text="answered")
    expect(result).to_contain_text("deepseek-v4-flash answered and called a tool", timeout=30_000)
    dialog.get_by_role("button", name="Connect", exact=True).click()
    expect(dialog).to_be_hidden(timeout=30_000)
    added = _connections(server, admin)["DwarfStar"]
    assert (added["kind"], added["location"]) == ("dwarfstar", "local")
    row = page.get_by_role("main").get_by_role("listitem").filter(has_text="DwarfStar")
    expect(row).to_contain_text("Working")


@pytest.mark.spec("UX-051", "MOD-025")
def test_a_loopback_address_says_to_use_the_address_on_the_network(page: Page, admin: Account) -> None:
    dialog = _adding(page, admin)
    dialog.get_by_role("button", name="Ollama", exact=True).click()
    expect(dialog).to_contain_text("OLLAMA_HOST=0.0.0.0")
    dialog.get_by_label("Address").fill(f"http://127.0.0.1:{_closed_port()}/v1")
    dialog.get_by_role("button", name="Test connection").click()
    result = dialog.get_by_role("alert")
    expect(result).to_contain_text("use the address of the computer on your network", timeout=30_000)
    assert accessibility_violations(page) == []


@pytest.mark.spec("UX-052", "MOD-024")
def test_a_failing_connection_says_why_since_when_and_can_be_tested_again(
    page: Page, database: Database, server: Server, admin: Account, default_model: HarnessModel
) -> None:
    (connection,) = _connections(server, admin).values()
    # The connection failed a run a while ago, as a worker records it.
    with database.superuser() as superuser:
        superuser.execute(
            "UPDATE connection_statuses SET state = 'failing', reason = 'connection_refused',"
            " since = now() - interval '2 hours', checked_at = now() - interval '1 hour' WHERE connection_id = %s",
            (connection["id"],),
        )
    sign_in(page, admin)
    page.get_by_role("link", name="Settings").click()
    row = page.get_by_role("main").get_by_role("listitem").filter(has_text=connection["name"])
    expect(row).to_contain_text("Failing since")
    expect(row).to_contain_text("Nothing answered")
    assert accessibility_violations(page) == []
    row.get_by_role("button", name="Test again").click()
    expect(row.get_by_role("status").filter(has_text="answered")).to_contain_text(
        "test-model answered and called a tool", timeout=30_000
    )
    expect(row).to_contain_text("Working")
    expect(row).not_to_contain_text("Failing since")
