"""The web app as a connected device, and devices in the app (DEV-005, DEV-008, UX-046, UX-047, UX-049, ADR-0147,
ADR-0148, ADR-0150).

The app is opened at `http://localhost:PORT/`, the public origin of the API
that serves it, as the device connection requires (DEV-011). The model the
tests serve calls a device's tool when a message is `tool:<name> <arguments>`
(tests/support/model.py).
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Locator, Page, expect

from tests.support.accounts import Account, body, login
from tests.support.approvals import approve, asked, interrupts, resumed
from tests.support.devices import SERVICE_STATUS, SERVICE_TOOLS, FakeDevice, current_device, device_event, refusal
from tests.support.pairing import claim, pair, start
from tests.support.runs import create_conversation, messages
from tests.support.server import Server, free_port
from tests.support.tasks import create_task, on_device, wait_for_conversations
from tests.web.conftest import accessibility_violations, sign_in

LATITUDE = 45.4642
LONGITUDE = 9.19


@pytest.fixture(scope="module")
def device_origin(server: Server, web_build: Any) -> Iterator[str]:
    """An API serving the app at an origin of its own, which is also its public origin."""
    port = free_port()
    origin = f"http://localhost:{port}"
    api, _ = server.start_twin_api(port=port, SIBILLO_WEB_ROOT=str(web_build), SIBILLO_PUBLIC_ORIGIN=origin)
    yield origin
    api.close()


@pytest.fixture
def context(browser: Browser, device_origin: str) -> Iterator[BrowserContext]:
    context = browser.new_context(
        base_url=device_origin,
        locale="en-US",
        geolocation={"latitude": LATITUDE, "longitude": LONGITUDE, "accuracy": 10},
        permissions=["geolocation"],
    )
    yield context
    context.close()


@pytest.fixture
def device_page(context: BrowserContext) -> Page:
    page = context.new_page()
    page.set_default_timeout(15_000)
    return page


def _send(page: Page, text: str) -> None:
    page.get_by_label("Message").fill(text)
    page.get_by_role("button", name="Send").click()


def _this_device(page: Page) -> dict[str, Any]:
    """This page's device, once it is online."""
    deadline = time.monotonic() + 15
    while True:
        response = page.request.get("/v1/me/devices")
        assert response.ok, response.text()
        (device,) = [d for d in response.json()["items"] if d["current"]]
        if device["online"] or time.monotonic() > deadline:
            assert device["online"], device
            return device
        time.sleep(0.2)


def _call(tool: str, device_id: str) -> str:
    return f"tool:{tool} {json.dumps({'device': device_id})}"


def _approval(page: Page) -> Locator:
    approval = page.get_by_role("region", name="Approval needed")
    expect(approval).to_be_visible(timeout=30_000)
    return approval


@pytest.mark.spec("UX-046", "DEV-006", "DEV-008", "UX-007")
def test_the_settings_show_this_device_online_and_rename_it(device_page: Page, member: Account) -> None:
    sign_in(device_page, member)
    _this_device(device_page)
    device_page.goto("/settings?section=devices")
    device = device_page.get_by_role("region", name="browser test")
    expect(device).to_contain_text("This device")
    expect(device).to_contain_text("Online")
    expect(device).to_contain_text("Chrome")
    assert accessibility_violations(device_page) == []
    device.get_by_role("button", name="Rename").click()
    device_page.get_by_label("Device name").fill("Hall tablet")
    device_page.get_by_role("button", name="Save").click()
    renamed = device_page.get_by_role("region", name="Hall tablet")
    expect(renamed).to_contain_text("This device")
    # Its connections of the last 30 days.
    renamed.get_by_role("button", name="Connections").click()
    expect(renamed).to_contain_text("Connected")
    assert accessibility_violations(device_page) == []


@pytest.mark.spec("DEV-008", "UX-046", "UX-043")
def test_the_assistant_learns_where_this_device_is_after_one_approval(device_page: Page, member: Account) -> None:
    sign_in(device_page, member)
    device = _this_device(device_page)
    _send(device_page, _call("current_location", device["id"]))
    approval = _approval(device_page)
    expect(approval).to_contain_text("browser test")
    expect(approval).to_contain_text("location")
    # The answers it offers; its details are one press away (UX-022).
    expect(approval.get_by_role("button").filter(has_not_text="Details")).to_have_text(["Deny", "Allow once"])
    approval.get_by_role("button", name="Allow once").click()
    main = device_page.get_by_role("main")
    expect(main).to_contain_text(str(LATITUDE), timeout=30_000)
    expect(device_page.get_by_label("Message")).to_be_visible()
    # The call's line names the device, never by its ID (UX-043).
    lines = main.locator("summary")
    expect(lines.filter(has_text="browser test")).to_have_count(1)
    expect(lines.filter(has_text=device["id"])).to_have_count(0)


@pytest.mark.spec("DEV-008", "UX-046")
def test_signing_in_names_this_device_by_its_browser_and_system(device_page: Page, member: Account) -> None:
    sign_in(device_page, member, form=True)
    device = _this_device(device_page)
    assert re.fullmatch(r"Chrome on \w+", device["name"]), device["name"]
    device_page.goto("/settings?section=devices")
    expect(device_page.get_by_role("region", name=device["name"])).to_contain_text("This device")


@pytest.mark.spec("DEV-008", "UX-046")
def test_approving_on_this_device_opens_the_file_picker_with_the_same_press(device_page: Page, member: Account) -> None:
    sign_in(device_page, member)
    device = _this_device(device_page)
    _send(device_page, _call("pick_file", device["id"]))
    approval = _approval(device_page)
    expect(approval).to_contain_text("file")
    with device_page.expect_file_chooser() as chooser:
        approval.get_by_role("button", name="Allow once").click()
    chooser.value.set_files(files=[{"name": "notes.txt", "mimeType": "text/plain", "buffer": b"milk, eggs"}])
    expect(device_page.get_by_role("main")).to_contain_text("uploads/notes.txt", timeout=30_000)


@pytest.mark.spec("DEV-005", "UX-046", "UX-053", "UX-007")
def test_a_call_waiting_for_another_device_says_so_and_is_given_up(
    device_page: Page, server: Server, member: Account
) -> None:
    sign_in(device_page, member)
    # Another device of the member, which connected once and is closed now.
    tablet_token = login(server, member, "Kitchen tablet")
    with FakeDevice(server, tablet_token):
        pass
    tablet = current_device(server, tablet_token)
    _send(device_page, _call("take_photo", tablet["id"]))
    approval = _approval(device_page)
    expect(approval).to_contain_text("Kitchen tablet")
    approval.get_by_role("button", name="Allow once").click()
    waiting = device_page.get_by_role("region", name="Waiting for a device")
    expect(waiting).to_be_visible(timeout=30_000)
    expect(waiting).to_contain_text("Kitchen tablet")
    expect(waiting).to_contain_text("photo")
    expect(device_page.get_by_label("Message")).to_be_visible()
    assert accessibility_violations(device_page) == []
    waiting.get_by_role("button", name="Give up").click()
    expect(device_page.get_by_role("main")).to_contain_text("gave up", timeout=30_000)
    expect(device_page.get_by_label("Message")).to_be_visible()


@pytest.mark.spec("UX-046", "DEV-005", "UX-007")
def test_a_call_approved_elsewhere_is_shown_on_this_device_which_declines_it(
    device_page: Page, server: Server, member: Account
) -> None:
    sign_in(device_page, member)
    device = _this_device(device_page)
    # Approved from another device of the member, through the API.
    token = login(server, member, "phone")
    conversation_id = create_conversation(server, token)["id"]
    _, request = asked(server, token, conversation_id, _call("take_photo", device["id"]))
    events = resumed(server, token, conversation_id, [approve(request["id"])])
    (waiting,) = interrupts(events)
    assert waiting["reason"] == "device_call"
    asked_here = device_page.get_by_role("region", name="Asked of this device")
    expect(asked_here).to_be_visible(timeout=30_000)
    expect(asked_here).to_contain_text("photo")
    expect(asked_here.get_by_role("button")).to_have_text(["Decline", "Take photo"])
    assert accessibility_violations(device_page) == []
    asked_here.get_by_role("button", name="Decline").click()
    expect(asked_here).to_have_count(0)
    deadline = time.monotonic() + 30
    while True:
        with server.client(token) as client:
            conversation = body(client.get(f"/conversations/{conversation_id}"))
        said = json.dumps(messages(server, token, conversation_id))
        if not conversation["interrupts"] and "declined" in said:
            break
        assert time.monotonic() < deadline, conversation["interrupts"]
        time.sleep(0.2)


@pytest.mark.spec("UX-047", "DEV-001", "DEV-007", "DEV-014")
def test_the_settings_pair_a_device_service_show_its_account_and_revoke_it(
    device_page: Page, member: Account, server: Server
) -> None:
    sign_in(device_page, member)
    pairing = body(start(server, hostname="garage-nas", os="Debian GNU/Linux 13 (trixie)", source="198.51.100.7"))
    device_page.goto("/settings?section=devices")
    device_page.get_by_role("button", name="Pair a device").click()
    device_page.get_by_label("Pairing code").fill(pairing["code"].lower())
    device_page.get_by_role("button", name="Look up").click()
    # What the device said of itself, where it asked from, and a warning, before anything is paired.
    found = device_page.get_by_role("region", name="Pair this device?")
    expect(found).to_contain_text("garage-nas")
    expect(found).to_contain_text("Debian GNU/Linux 13 (trixie)")
    expect(found).to_contain_text("198.51.100.7")
    expect(found).to_contain_text("your own")
    assert accessibility_violations(device_page) == []
    found.get_by_label("Device name").fill("Garage NAS")
    found.get_by_role("button", name="Pair").click()
    paired = device_page.get_by_role("region", name="Garage NAS")
    expect(paired).to_contain_text("Never connected")
    claimed = body(claim(server, pairing["poll_token"]))
    status = dict(SERVICE_STATUS) | {"account": "root", "sudo": True}
    with FakeDevice(
        server,
        login(server, member),
        credential=claimed["credential"],
        device_id=claimed["device_id"],
        kind="sibillo-device",
        tools=[dict(tool) for tool in SERVICE_TOOLS],
        status=status,
        protocols="1-1",
    ):
        expect(paired).to_contain_text("Online")
        expect(paired).to_contain_text("root")
        expect(paired).to_contain_text("sudo")
    # A device the instance refused for its protocol version says which side needs an update.
    refusal(server, None, credential=claimed["credential"], protocols="3-4", no_origin=True)
    device_page.reload()
    expect(device_page.get_by_role("region", name="Garage NAS")).to_contain_text("The instance needs an update")
    device_page.get_by_role("region", name="Garage NAS").get_by_role("button", name="Revoke").click()
    device_page.get_by_role("dialog").get_by_role("button", name="Revoke").click()
    expect(device_page.get_by_role("region", name="Garage NAS")).to_have_count(0)
    assert accessibility_violations(device_page) == []


@pytest.mark.spec("UX-049", "DEV-016", "DEV-015", "DEV-010")
def test_a_paired_devices_events_are_listed_and_its_events_can_trigger_a_task(
    device_page: Page, member: Account, server: Server
) -> None:
    token = login(server, member)
    paired = pair(server, token, name="Garage NAS")
    task = create_task(
        server, token, "Tell me what went wrong.", name="Watch the NAS", triggers=[on_device(paired.device_id)]
    )
    status = dict(SERVICE_STATUS) | {"events_queued": 0, "events_dropped": 12}
    marker = "tar: /srv: No space left on device"
    with FakeDevice(
        server,
        token,
        credential=paired.credential,
        device_id=paired.device_id,
        kind="sibillo-device",
        tools=[dict(tool) for tool in SERVICE_TOOLS],
        status=status,
        protocols="1-1",
        events=True,
    ) as device:
        device.emit(device_event("Nightly backup failed", marker, account="backup"))
        wait_for_conversations(server, token, task["id"])
        sign_in(device_page, member)
        device_page.goto("/settings?section=devices")
        region = device_page.get_by_role("region", name="Garage NAS")
        expect(region).to_contain_text("12 events dropped")
        region.get_by_role("button", name="Events").click()
        events = device_page.get_by_role("dialog", name="Events of Garage NAS")
        expect(events).to_contain_text("Nightly backup failed")
        expect(events).to_contain_text("backup")
        expect(events).to_contain_text("Fired Watch the NAS")
        expect(events).not_to_contain_text(marker)
        events.get_by_role("button", name="Show data").first.click()
        expect(events).to_contain_text(marker)
        assert accessibility_violations(device_page) == []
        events.get_by_role("button", name="Close").click()

    # Among a task's triggers, the events of each paired device.
    device_page.goto("/settings?section=tasks")
    tasks = device_page.get_by_role("region", name="Tasks")
    tasks.get_by_role("button", name="New task").click()
    dialog = device_page.get_by_role("dialog", name="New task")
    dialog.get_by_label("Name").fill("Watch it again")
    dialog.get_by_label("Instructions").fill("Tell me what happened.")
    dialog.get_by_role("button", name="Add device events").click()
    dialog.get_by_label("Device").select_option(label="Garage NAS")
    assert accessibility_violations(device_page) == []
    dialog.get_by_role("button", name="Save").click()
    expect(dialog).to_be_hidden()
    item = tasks.get_by_role("list", name="Your tasks").get_by_role("listitem").filter(has_text="Watch it again")
    expect(item).to_contain_text("Events of Garage NAS")
