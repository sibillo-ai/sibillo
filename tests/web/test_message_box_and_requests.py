"""The message box that stays, the requests that scroll with the thread, a message that answers them, and what an
approval request shows first (UX-009, UX-022, UX-053, CNV-021, ADR-0160).

The model the tests serve calls the tool named in a message `tool:<name> <arguments>`, calls several at once with
`calls:<name> <arguments> ||| …`, and echoes anything else as `Echo: <message>` (tests/support/model.py).
"""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, Locator, Page, expect

from tests.support.accounts import Account, login
from tests.support.devices import SERVICE_STATUS, SERVICE_TOOLS, FakeDevice, device_named, wait_until
from tests.support.fixtures import HarnessModel
from tests.support.pairing import pair
from tests.support.server import Server
from tests.web.conftest import accessibility_violations, sign_in

QUESTION = {
    "questions": [
        {
            "header": "Colour",
            "question": "Which colour do you like?",
            "options": [{"label": "Red"}, {"label": "Blue", "description": "Like the sea"}],
            "multi_select": False,
        }
    ]
}
PLAN = {
    "items": [
        {"id": f"step-{n}", "content": f"Step number {n} of a long piece of work", "status": "pending"}
        for n in range(1, 9)
    ]
}
# Elements inside `el`, `el` included, that scroll: their content is larger than they are, and they let it scroll.
SCROLLING_INSIDE = """el => [el, ...el.querySelectorAll('*')].filter(e => {
    const style = getComputedStyle(e);
    const tall = e.scrollHeight > e.clientHeight + 1 && ['auto', 'scroll'].includes(style.overflowY);
    const wide = e.scrollWidth > e.clientWidth + 1 && ['auto', 'scroll'].includes(style.overflowX);
    return tall || wide;
}).length"""


def _send(page: Page, text: str) -> None:
    page.get_by_label("Message").fill(text)
    page.get_by_role("button", name="Send").click()


def _width(locator: Locator) -> float:
    box = locator.bounding_box()
    assert box is not None
    return float(box["width"])


def _service(server: Server, token: str, credential: str, device_id: str) -> FakeDevice:
    """A paired device service, played by the test: it offers commands and files (DEV-003)."""
    return FakeDevice(
        server,
        token,
        credential=credential,
        device_id=device_id,
        kind="sibillo-device",
        tools=[dict(tool) for tool in SERVICE_TOOLS],
        status=dict(SERVICE_STATUS),
        protocols="1-1",
    )


@pytest.mark.spec("UX-022", "UX-053", "CNV-021", "UX-007")
def test_a_command_on_a_device_shows_the_device_and_the_whole_command_and_a_message_denies_it(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    token = login(server, member)
    paired = pair(server, token, name="Garage NAS")
    mark = uuid4().hex[:8]
    # A long command, as an assistant writes them to look at a server.
    command = (
        f"journalctl --unit nginx.service --since '2 hours ago' --no-pager --output short-iso | grep --ignore-case "
        f"--extended-regexp 'error|warn|crit' | tail --lines 200 && systemctl status nginx --no-pager && echo {mark}"
    )
    with _service(server, token, paired.credential, paired.device_id) as service:
        wait_until(lambda: device_named(server, token, paired.device_id)["online"])
        sign_in(page, member)
        page.set_viewport_size({"width": 390, "height": 760})
        arguments: dict[str, Any] = {"device": paired.device_id, "command": command}
        _send(page, f"tool:device_run_command {json.dumps(arguments)}")
        approval = page.get_by_role("region", name="Approval needed")
        expect(approval).to_be_visible(timeout=30_000)
        # The device by its name, on its own, and the command in full.
        expect(approval.get_by_text("Garage NAS", exact=True)).to_be_visible()
        expect(approval.get_by_text(command, exact=True)).to_be_visible()
        # Nothing in the request scrolls, sideways or within it.
        assert approval.evaluate(SCROLLING_INSIDE) == 0
        # The tool's own name and its arguments are one press away.
        details = approval.get_by_role("button", name="Details")
        expect(details).to_have_attribute("aria-expanded", "false")
        expect(approval.get_by_text("device_run_command")).to_be_hidden()
        expect(approval.get_by_text(paired.device_id)).to_be_hidden()
        details.click()
        expect(details).to_have_attribute("aria-expanded", "true")
        expect(approval.get_by_text("device_run_command")).to_be_visible()
        # Deny first, never preselected.
        expect(approval.get_by_role("button").filter(has_not_text="Details").first).to_have_text("Deny")
        # The message box stays, and says what a message does to the request.
        expect(page.get_by_label("Message")).to_be_visible()
        expect(page.get_by_text(re.compile(r"sending a message denies", re.IGNORECASE))).to_be_visible()
        assert accessibility_violations(page) == []
        question = f"why do you need this? {mark}"
        _send(page, question)
        main = page.get_by_role("main")
        expect(main).to_contain_text(f"Echo: {question}", timeout=30_000)
        expect(approval).to_have_count(0)
        expect(main).to_contain_text("Denied")
        # The device never received the command.
        assert service.received() == []


@pytest.mark.spec("UX-053", "UX-009", "CNV-021", "UX-007")
def test_on_a_phone_the_task_list_and_a_question_scroll_away_and_the_message_box_stays(
    browser: Browser, web_origin: str, member: Account, default_model: HarnessModel
) -> None:
    context = browser.new_context(base_url=web_origin, viewport={"width": 390, "height": 700})
    page = context.new_page()
    try:
        sign_in(page, member)
        mark = uuid4().hex[:8]
        # A long answer first, whose start is what the user scrolls back to.
        first = f"Opening line {mark}. " + " ".join(f"Sentence {n} of a long message." for n in range(60))
        _send(page, first)
        main = page.get_by_role("main")
        expect(main).to_contain_text("Sentence 59 of a long message.", timeout=30_000)
        expect(page.get_by_role("button", name="Send")).to_be_visible(timeout=30_000)
        _send(page, f"calls:write_plan {json.dumps(PLAN)} ||| ask_user_question {json.dumps(QUESTION)}")
        asks = page.get_by_role("region", name="The assistant asks")
        expect(asks).to_contain_text("Which colour do you like?", timeout=30_000)
        expect(page.get_by_role("list", name="Task list")).to_contain_text("Step number 8")
        message_box = page.get_by_label("Message")
        expect(message_box).to_be_in_viewport()
        # At the end of the thread, the request is in view, with its controls.
        expect(asks.get_by_role("button", name="Skip")).to_be_in_viewport()
        assert accessibility_violations(page) == []
        # Scrolling back reaches the first answer; the task list and the question go out of view, the box stays.
        for _ in range(30):
            page.mouse.move(195, 250)
            page.mouse.wheel(0, -1500)
        # The top of the thread: the user's own long message, before the answer that echoes it.
        expect(page.get_by_text(first, exact=True)).to_be_in_viewport()
        expect(asks).not_to_be_in_viewport()
        expect(page.get_by_role("list", name="Task list")).not_to_be_in_viewport()
        expect(message_box).to_be_in_viewport()
        # A message declines the question.
        _send(page, f"something else {mark}")
        expect(main).to_contain_text(f"Echo: something else {mark}", timeout=30_000)
        expect(asks).to_have_count(0)
    finally:
        context.close()


@pytest.mark.spec("UX-053")
def test_the_conversation_widens_with_the_window(
    browser: Browser, web_origin: str, member: Account, default_model: HarnessModel
) -> None:
    for width, at_least, at_most in ((1680, 800, 1000), (390, 200, 390)):
        context = browser.new_context(base_url=web_origin, viewport={"width": width, "height": 900})
        page = context.new_page()
        try:
            sign_in(page, member)
            _send(page, "hello")
            expect(page.get_by_role("main")).to_contain_text("Echo: hello", timeout=30_000)
            box = _width(page.get_by_label("Message"))
            assert at_least <= box <= at_most, (width, box)
        finally:
            context.close()


@pytest.mark.spec("UX-003", "DEV-004")
def test_a_command_on_a_device_is_labelled_as_one_not_as_a_sandbox_command(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    token = login(server, member)
    paired = pair(server, token, name="Garage NAS")
    with _service(server, token, paired.credential, paired.device_id) as service:
        wait_until(lambda: device_named(server, token, paired.device_id)["online"])
        sign_in(page, member)
        arguments: dict[str, Any] = {"device": paired.device_id, "command": "uptime"}
        _send(page, f"tool:device_run_command {json.dumps(arguments)}")
        approval = page.get_by_role("region", name="Approval needed")
        expect(approval).to_be_visible(timeout=30_000)
        approval.get_by_role("button", name="Deny").click()
        main = page.get_by_role("main")
        # The step's line says where the command was meant to run, and names the device.
        step = main.locator("summary", has_text="Command on a device")
        expect(step).to_be_visible(timeout=30_000)
        expect(step).to_contain_text("Garage NAS")
        expect(main.locator("summary", has_text="Sandbox command")).to_have_count(0)
        # The same once the history takes the place of the streamed answer.
        page.reload()
        expect(page.get_by_role("main").locator("summary", has_text="Command on a device")).to_be_visible(
            timeout=30_000
        )
        assert service.received() == []
