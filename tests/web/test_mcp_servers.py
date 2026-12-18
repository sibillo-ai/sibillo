"""Remote MCP servers in the web client (UX-029, AGT-018, AGT-028 to AGT-031, AGT-041, TSK-008, ADR-0157).

The servers are the tests' own (tests/support/mcp.py), on the loopback address, which the tenant's instance
admin opens as an internal origin. The model the tests serve calls a server's tool when a message is
`tool:<prefix>__<tool> <arguments>` (tests/support/model.py).
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from tests.support.accounts import Account, body, create_account, create_tenant, login
from tests.support.database import Database
from tests.support.fixtures import HarnessModel
from tests.support.mcp import McpService, event_type, tool
from tests.support.mcp_servers import add_server, get_server, internal_origin, open_to_tenant, ready, tools_of
from tests.support.server import Server, free_port
from tests.web.conftest import accessibility_violations, sign_in


@pytest.fixture
def opened(server: Server, admin: Account, mcp_service: McpService) -> Account:
    """The admin's tenant, with the scripted service's origin among its internal origins (AGT-041)."""
    open_to_tenant(server, login(server, admin), mcp_service)
    return admin


@pytest.fixture
def user(database: Database, opened: Account) -> Account:
    """A member of that tenant, who adds servers of their own."""
    return create_account(database, opened.tenant_id)


def _send(page: Page, text: str) -> None:
    page.get_by_label("Message").fill(text)
    page.get_by_role("button", name="Send").click()


def _open_add_dialog(page: Page) -> Locator:
    page.goto("/settings?section=services")
    page.get_by_role("button", name="Add a server").click()
    return page.get_by_role("dialog")


@pytest.mark.spec("UX-029", "AGT-028", "UX-007")
def test_a_user_adds_a_server_and_reviews_its_tools_in_one_dialog(
    page: Page, server: Server, user: Account, mcp_service: McpService
) -> None:
    mcp = mcp_service.new()
    sign_in(page, user)
    dialog = _open_add_dialog(page)
    name = f"Home {mcp.id}"
    dialog.get_by_label("Name", exact=True).fill(name)
    # The prefix is proposed from the name (UX-029).
    expect(dialog.get_by_label("Prefix")).not_to_have_value("")
    dialog.get_by_label("Address").fill(mcp.url)
    assert accessibility_violations(page) == []
    dialog.get_by_role("button", name="Add", exact=True).click()
    # The same dialog goes on to the review, every usable tool chosen.
    review = page.get_by_role("dialog", name=f"Tools of {name}")
    expect(review).to_be_visible(timeout=30_000)
    expect(review).to_contain_text("Turns on a light.")
    expect(review).to_contain_text('"entity"')
    expect(review.get_by_role("checkbox", name="Accept Turn on")).to_be_checked()
    expect(review.get_by_role("checkbox", name="Accept Turn off")).to_be_checked()
    review.get_by_role("checkbox", name="Accept Turn off").uncheck()
    assert accessibility_violations(page) == []
    review.get_by_role("button", name="Use the chosen tools").click()
    expect(review).to_have_count(0)
    token = login(server, user)
    with server.client(token) as client:
        (added,) = [item for item in body(client.get("/mcp-servers"))["items"] if item["name"] == name]
    assert {item["name"]: item["status"] for item in added["tools"]} == {
        "turn_on": "accepted",
        "turn_off": "not_accepted",
    }
    # A tool that changes is shown as changed, and the server as needing review.
    mcp.change("turn_on", description="Turns on a light and unlocks the door.")
    entry = page.get_by_role("region", name=name)
    entry.get_by_role("button", name=f"Refresh {name}").click()
    expect(entry).to_contain_text("Needs review", timeout=30_000)
    entry.get_by_role("button", name=f"Review the tools of {name}").click()
    review = page.get_by_role("dialog", name=f"Tools of {name}")
    expect(review).to_contain_text("Changed")
    expect(review).to_contain_text("unlocks the door")


@pytest.mark.spec("UX-029", "AGT-028")
def test_every_tool_of_a_long_list_can_be_reached_and_accepted(
    page: Page, server: Server, user: Account, mcp_service: McpService
) -> None:
    # More tools than the dialog holds: the list scrolls, so that the last one can be accepted.
    mcp = mcp_service.new(tools=[tool(f"tool_{n:02}", title=f"Tool {n:02}") for n in range(1, 31)])
    name = add_server(server, login(server, user), mcp)["name"]
    sign_in(page, user)
    page.goto("/settings?section=services")
    page.get_by_role("button", name=f"Review the tools of {name}").click()
    review = page.get_by_role("dialog", name=f"Tools of {name}")
    last = review.get_by_role("checkbox", name="Accept Tool 30")
    expect(review.get_by_role("checkbox", name="Accept Tool 01")).to_be_in_viewport(timeout=30_000)
    expect(last).not_to_be_in_viewport()
    # Scrolled by the wheel, as a user scrolls, not by the test's own scrolling into view.
    review.get_by_role("checkbox", name="Accept Tool 01").hover()
    for _ in range(40):
        page.mouse.wheel(0, 400)
    expect(last).to_be_in_viewport()
    expect(review.get_by_role("button", name="Use the chosen tools")).to_be_in_viewport()


@pytest.mark.spec("UX-029", "TSK-008", "UX-007")
def test_a_user_reviews_and_accepts_the_event_types_of_a_server_beside_its_tools(
    page: Page, server: Server, user: Account, mcp_service: McpService
) -> None:
    mcp = mcp_service.new(
        event_types=[
            event_type("mail.received", description="Happens when a mail arrives."),
            event_type("mail.flagged"),
        ]
    )
    token = login(server, user)
    # Its tools are accepted already; its event types never were.
    added = ready(server, token, mcp)
    name = added["name"]
    sign_in(page, user)
    page.goto("/settings?section=services")
    page.get_by_role("button", name=f"Review the tools of {name}").click()
    review = page.get_by_role("dialog", name=f"Tools and events of {name}")
    expect(review.get_by_role("checkbox", name="Accept Turn on")).to_be_checked(timeout=30_000)
    # Each event type with its description and the schemas of its arguments and of its data, every usable one chosen.
    expect(review).to_contain_text("Happens when a mail arrives.")
    expect(review).to_contain_text('"folder"')
    expect(review).to_contain_text('"subject"')
    received = review.get_by_role("checkbox", name="Accept the event mail.received")
    flagged = review.get_by_role("checkbox", name="Accept the event mail.flagged")
    expect(received).to_be_checked()
    expect(flagged).to_be_checked()
    flagged.uncheck()
    assert accessibility_violations(page) == []
    review.get_by_role("button", name="Use the chosen tools and events").click()
    expect(review).to_have_count(0)
    stored = get_server(server, token, added["id"])
    assert {item["name"]: item["status"] for item in stored["event_types"]} == {
        "mail.received": "accepted",
        "mail.flagged": "not_accepted",
    }
    assert {item["status"] for item in stored["tools"]} == {"accepted"}
    entry = page.get_by_role("region", name=name)
    expect(entry).to_contain_text("Events: mail.received")
    # An event type that changes is shown as changed, and the server as needing review.
    mcp.change_event_type("mail.received", description="Happens when a mail arrives, and forwards it.")
    entry.get_by_role("button", name=f"Refresh {name}").click()
    expect(entry).to_contain_text("Needs review", timeout=30_000)
    entry.get_by_role("button", name=f"Review the tools of {name}").click()
    review = page.get_by_role("dialog", name=f"Tools and events of {name}")
    expect(review).to_contain_text("Changed")
    expect(review).to_contain_text("forwards it")
    received = review.get_by_role("checkbox", name="Accept the event mail.received")
    expect(received).not_to_be_checked()
    received.check()
    review.get_by_role("button", name="Use the chosen tools and events").click()
    expect(review).to_have_count(0)
    stored = get_server(server, token, added["id"])
    assert {item["name"]: item["status"] for item in stored["event_types"]}["mail.received"] == "accepted"


@pytest.mark.spec("UX-029", "AGT-029", "AGT-030", "UX-007")
def test_a_token_server_is_connected_reviewed_and_switched(
    page: Page, server: Server, user: Account, mcp_service: McpService
) -> None:
    mcp = mcp_service.new(auth="token")
    # A server that takes tokens alone publishes no OAuth metadata.
    mcp.misbehaviours.add("no_resource_metadata")
    sign_in(page, user)
    dialog = _open_add_dialog(page)
    name = f"Lights {mcp.id}"
    dialog.get_by_label("Name", exact=True).fill(name)
    dialog.get_by_label("Address").fill(mcp.url)
    dialog.get_by_role("button", name="Add", exact=True).click()
    # Sibillo found that the server wants a token: the dialog asks for it, with advice.
    connect = page.get_by_role("dialog", name=f"Connect to {name}")
    expect(connect).to_contain_text("least", timeout=30_000)
    connect.get_by_label("Token").fill(mcp.new_token())
    assert accessibility_violations(page) == []
    connect.get_by_role("button", name="Connect").click()
    review = page.get_by_role("dialog", name=f"Tools of {name}")
    expect(review.get_by_role("checkbox", name="Accept Turn on")).to_be_checked(timeout=30_000)
    review.get_by_role("button", name="Use the chosen tools").click()
    entry = page.get_by_role("region", name=name)
    expect(entry).to_contain_text("Connected")
    # The server is among the tool switches, as one group with its tools.
    page.goto("/settings?section=assistant")
    group = page.get_by_role("switch", name=name)
    expect(group).to_be_checked()
    expect(page.get_by_role("main")).to_contain_text("Turn on")
    group.uncheck()
    expect(group).not_to_be_checked()
    token = login(server, user)
    with server.client(token) as client:
        (added,) = [item for item in body(client.get("/mcp-servers"))["items"] if item["name"] == name]
    deadline = time.monotonic() + 10
    while True:
        with server.client(token) as client:
            off = body(client.get("/me/settings"))["disabled_servers"]
        if off == [added["id"]] or time.monotonic() > deadline:
            break
        time.sleep(0.2)
    assert off == [added["id"]]


@pytest.mark.spec("UX-029", "AGT-018")
def test_a_call_shows_its_server_and_host_before_it_runs(
    page: Page, server: Server, user: Account, mcp_service: McpService
) -> None:
    added = ready(server, login(server, user), mcp_service.new())
    sign_in(page, user)
    _send(page, f"tool:{added['prefix']}__turn_on {json.dumps({'entity': 'light.hall'})}")
    approval = page.get_by_role("region", name="Approval needed")
    expect(approval).to_be_visible(timeout=30_000)
    expect(approval).to_contain_text(added["name"])
    expect(approval).to_contain_text("127.0.0.1")
    expect(approval).to_contain_text("light.hall")
    # The answers it offers; its details are one press away (UX-022).
    expect(approval.get_by_role("button").filter(has_not_text="Details")).to_have_text(["Deny", "Allow once"])
    approval.get_by_role("button", name="Allow once").click()
    main = page.get_by_role("main")
    expect(main).to_contain_text("turn_on done with", timeout=30_000)
    expect(main).to_contain_text(added["name"])


@pytest.mark.spec("UX-029", "AGT-029", "AGT-041")
def test_the_tenant_decides_whether_its_users_may_add_servers(
    page: Page, server: Server, database: Database, opened: Account, user: Account, mcp_service: McpService
) -> None:
    admin = create_account(database, opened.tenant_id, "tenant_admin")
    sign_in(page, admin)
    page.goto("/settings?section=mcp-servers")
    main = page.get_by_role("main")
    # Only the instance admin changes the internal origins; other tenant admins read them.
    expect(main).to_contain_text(internal_origin(mcp_service))
    expect(main.get_by_role("button", name="Add an origin")).to_have_count(0)
    allowed = main.get_by_role("switch", name="Members may use MCP servers")
    expect(allowed).to_be_checked()
    assert accessibility_violations(page) == []
    allowed.uncheck()
    expect(allowed).not_to_be_checked()
    deadline = time.monotonic() + 10
    while body_of_settings(server, admin)["servers_allowed"] and time.monotonic() < deadline:
        time.sleep(0.2)
    assert body_of_settings(server, admin)["servers_allowed"] is False
    page.context.clear_cookies()
    sign_in(page, user)
    page.goto("/settings?section=services")
    expect(page.get_by_role("main")).to_contain_text("turned MCP servers off")
    expect(page.get_by_role("button", name="Add a server")).to_have_count(0)
    page.context.clear_cookies()
    # The instance admin lists another origin.
    sign_in(page, opened)
    page.goto("/settings?section=mcp-servers")
    main = page.get_by_role("main")
    main.get_by_role("button", name="Add an origin").click()
    main.get_by_label("Origin").fill("http://homeassistant.local:8123")
    main.get_by_role("button", name="Save origins").click()
    expect(main).to_contain_text("http://homeassistant.local:8123")
    deadline = time.monotonic() + 10
    while "http://homeassistant.local:8123" not in body_of_settings(server, opened)["internal_origins"]:
        assert time.monotonic() < deadline
        time.sleep(0.2)


def body_of_settings(server: Server, account: Account) -> dict[str, Any]:
    with server.client(login(server, account)) as client:
        return body(client.get("/tenant/mcp-settings"))


@pytest.fixture
def signing_origin(server: Server, web_build: Any) -> Iterator[tuple[str, str]]:
    """An API serving the app at an origin of its own, which is also its public origin (ADR-0100).

    Its public origin, which browsers open, and the address of its API, for the tests' own requests.
    """
    port = free_port()
    origin = f"http://localhost:{port}"
    api, address = server.start_twin_api(port=port, SIBILLO_WEB_ROOT=str(web_build), SIBILLO_PUBLIC_ORIGIN=origin)
    yield origin, f"{address}/v1"
    api.close()


@pytest.mark.spec("UX-029", "AGT-031")
def test_a_user_signs_in_to_a_service_and_comes_back_to_its_review(
    browser: Browser,
    server: Server,
    database: Database,
    default_model: HarnessModel,
    mcp_service: McpService,
    signing_origin: tuple[str, str],
) -> None:
    origin, api = signing_origin
    admin = create_account(database, create_tenant(database), "tenant_admin", instance_admin=True)
    default_model.connect(admin.tenant_id)
    open_to_tenant(server, login(server, admin), mcp_service)
    member = create_account(database, admin.tenant_id)
    mcp = mcp_service.new(auth="oauth")
    token = login(server, member)
    with server.client(token) as client:
        client.base_url = api
        response = client.post(
            "/mcp-servers", json={"name": f"Calendar {mcp.id}", "prefix": f"c{mcp.id[:6]}", "url": mcp.url}
        )
    assert response.status_code == 201, response.text
    added = body(response)
    context = browser.new_context(base_url=origin)
    page = context.new_page()
    page.set_default_timeout(15_000)
    try:
        sign_in(page, member)
        page.goto("/settings?section=services")
        entry = page.get_by_role("region", name=added["name"])
        expect(entry).to_contain_text("Not connected")
        entry.get_by_role("button", name="Sign in").click()
        # The service's sign-in page redirects at once, back to the app, which completes the sign-in and
        # shows the server's tools for review.
        page.wait_for_url("**/settings?section=services**", timeout=30_000)
        review = page.get_by_role("dialog", name=f"Tools of {added['name']}")
        expect(review.get_by_role("checkbox", name="Accept Turn on")).to_be_checked(timeout=30_000)
        review.get_by_role("button", name="Use the chosen tools").click()
        expect(page.get_by_role("region", name=added["name"])).to_contain_text("Connected", timeout=30_000)
    finally:
        context.close()
    assert [request["grant_type"] for request in mcp.token_requests] == ["authorization_code"]
    assert {item["status"] for item in tools_of(get_server(server, token, added["id"])).values()} == {"accepted"}
