"""The web client in Chromium (ADR-0067).

The model the tests serve answers `Echo: <message>`, and scripts such as
`slow:N` and `run:<command>` (tests/support/model.py).
"""

from __future__ import annotations

import json
import re
import socket
import time
from collections.abc import Callable
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from playwright.sync_api import Browser, Locator, Page, Route, expect

from tests.support.accounts import Account
from tests.support.fixtures import HarnessModel, TenantModel
from tests.support.model import REFUSAL, SERVER_MODELS
from tests.support.server import RUN_REQUEST_LIMIT, Server
from tests.web.conftest import accessibility_violations, sign_in


def _send(page: Page, text: str) -> None:
    page.get_by_label("Message").fill(text)
    page.get_by_role("button", name="Send").click()


def _answer(page: Page, text: str) -> None:
    expect(page.get_by_role("main")).to_contain_text(text, timeout=30_000)


@pytest.mark.spec("UX-001", "AUTH-005", "UX-007")
def test_signing_in_and_chatting(page: Page, member: Account, default_model: HarnessModel) -> None:
    page.goto("/")
    assert accessibility_violations(page) == []
    sign_in(page, member, form=True)
    # The session is a cookie that scripts cannot read (AUTH-005).
    assert "sibillo_session" not in page.evaluate("document.cookie")
    mark = uuid4().hex[:8]
    _send(page, f"hello {mark}")
    _answer(page, f"Echo: hello {mark}")
    expect(page).to_have_url(re.compile(r"/c/[0-9a-f-]+$"))
    # The conversation is listed, under the title its model gives it (CNV-006).
    expect(page.get_by_role("navigation").locator(f"a[href='{urlsplit(page.url).path}']")).to_be_visible()
    assert accessibility_violations(page) == []
    page.reload()
    _answer(page, f"Echo: hello {mark}")


@pytest.mark.spec("UX-001", "AUTH-005")
def test_signing_out_returns_to_sign_in_at_once(page: Page, member: Account) -> None:
    sign_in(page, member, form=True)
    page.get_by_role("button", name=re.compile("^Sign out")).click()
    expect(page.get_by_label("Username")).to_be_visible()
    page.reload()
    expect(page.get_by_label("Username")).to_be_visible()


@pytest.mark.spec("UX-002")
def test_messages_render_markdown_but_no_html_or_images(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    sign_in(page, member)
    # The served model answers `Echo: <message>`: the table starts on a line of its own.
    message = (
        "markdown\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```python\nprint(1)\n```\n\n$x^2$\n\n"
        "![remote](http://203.0.113.9/x.png) <img src=x onerror=alert(1)>\n\n"
        "[Open the report](https://attacker.example/?d=secret) and https://example.org/page"
    )
    _send(page, message)
    answer = page.get_by_role("main")
    expect(answer.locator("table")).to_have_count(1, timeout=30_000)
    expect(answer.get_by_role("button", name="Copy", exact=True)).to_have_count(1)
    expect(answer.locator(".katex").first).to_be_visible()
    expect(answer.locator("img")).to_have_count(0)
    # A link shows the host it goes to, unless its text is its address (ADR-0126).
    expect(answer.locator("[data-link-host]", has_text="attacker.example").first).to_be_visible()
    expect(answer.locator("[data-link-host]", has_text="example.org")).to_have_count(0)


@pytest.mark.spec("UX-003")
def test_tool_activity_is_summarized_and_expands(page: Page, member: Account, default_model: HarnessModel) -> None:
    sign_in(page, member)
    _send(page, "run:echo tool-output-42")
    summary = page.locator("summary", has_text="Sandbox command")
    expect(summary).to_be_visible(timeout=30_000)
    # Collapsed by default; its details expand on request.
    expect(page.locator("details[open]")).to_have_count(0)
    summary.click()
    expect(page.locator("details[open]")).to_contain_text("tool-output-42")


@pytest.mark.spec("UX-003", "UX-007")
def test_tool_activity_shows_where_it_happened_and_whether_it_runs(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    sign_in(page, member)
    call = {"command": "sleep 3; echo tool-output-7\necho more", "description": "Looking around"}
    _send(page, f"say:Let me look. ||| tool:run_command {json.dumps(call)}")
    summary = page.locator("summary", has_text="Sandbox command: Looking around")
    # Running, with the command's first line below what it is for.
    expect(summary).to_contain_text("Running", timeout=30_000)
    expect(summary).to_contain_text("sleep 3; echo tool-output-7")
    expect(summary).not_to_contain_text("echo more")
    assert accessibility_violations(page) == []
    expect(summary).to_contain_text("Done", timeout=30_000)
    # Where it happened: after what was said before it, before the answer that followed.
    main = page.get_by_role("main")
    expect(main).to_contain_text("Tool said:", timeout=30_000)
    said = main.get_by_text("Let me look.", exact=True).bounding_box()
    tool = summary.bounding_box()
    after = main.get_by_text("Tool said:").bounding_box()
    assert said is not None
    assert tool is not None
    assert after is not None
    assert said["y"] < tool["y"] < after["y"]


# Records, at every change of the page, which of the marks the thread shows.
WATCH_THREAD = """(marks) => {
    window.__shown = [];
    const record = () => {
        const thread = document.querySelector("main ol");
        const text = thread ? thread.innerText : "";
        window.__shown.push(marks.filter((mark) => text.includes(mark)));
    };
    new MutationObserver(record).observe(document.body, {subtree: true, childList: true, characterData: true});
}"""


@pytest.mark.spec("UX-003")
def test_nothing_of_an_answer_disappears_when_it_ends(page: Page, member: Account, default_model: HarnessModel) -> None:
    sign_in(page, member)
    marks = ["Sandbox command", "Tool said:"]
    page.evaluate(WATCH_THREAD, marks)
    # The first message of a chat, whose title arrives while it is answered.
    _send(page, "run:sleep 2; echo acted")
    _answer(page, "Tool said:")
    expect(page.get_by_role("button", name="Send")).to_be_visible(timeout=30_000)
    page.wait_for_timeout(1_500)
    shown: list[list[str]] = page.evaluate("window.__shown")
    for mark in marks:
        first = next(index for index, seen in enumerate(shown) if mark in seen)
        gone = [index for index, seen in enumerate(shown[first:], first) if mark not in seen]
        assert gone == [], f"{mark!r} disappeared after it was shown"


@pytest.mark.spec("UX-001")
def test_a_run_can_be_stopped(page: Page, member: Account, default_model: HarnessModel) -> None:
    sign_in(page, member)
    _send(page, "slow:20")
    page.get_by_role("button", name="Stop").click()
    expect(page.get_by_role("status")).to_contain_text("Stopped.", timeout=30_000)
    expect(page.get_by_role("button", name="Send")).to_be_visible()


@pytest.mark.spec("CNV-003", "UX-001")
def test_stopping_before_the_server_has_the_run(page: Page, member: Account, default_model: HarnessModel) -> None:
    sign_in(page, member)

    # The request that starts the run is slow to arrive, so Stop comes first.
    def slow_start(route: Route) -> None:
        if route.request.method == "POST" and route.request.url.endswith("/runs"):
            time.sleep(1.5)
        route.continue_()

    page.route("**/v1/conversations/**", slow_start)
    _send(page, "slow:20")
    page.get_by_role("button", name="Stop").click()
    expect(page.get_by_role("status")).to_contain_text("Stopped.", timeout=15_000)
    expect(page.get_by_role("main")).not_to_contain_text("Echo: slow:20")


@pytest.mark.spec("CNV-016", "UX-010", "UX-007")
def test_editing_a_message_asks_first_and_replaces_what_followed(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:8]
    _send(page, f"first {mark}")
    _answer(page, f"Echo: first {mark}")
    _send(page, f"second {mark}")
    _answer(page, f"Echo: second {mark}")
    page.get_by_role("button", name="Edit").first.click()
    page.get_by_label("Edit your message").fill(f"first, edited {mark}")
    page.get_by_role("button", name="Send").first.click()
    # Sending asks first: what will be deleted, and that files stay (UX-010).
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_contain_text("3 messages")
    expect(dialog).to_contain_text("Files in your workspace")
    assert accessibility_violations(page) == []
    dialog.get_by_role("button", name="Delete and send").click()
    _answer(page, f"Echo: first, edited {mark}")
    expect(page.get_by_role("main")).not_to_contain_text(f"second {mark}")
    expect(page.get_by_text("1 / 2")).to_have_count(0)
    page.reload()
    _answer(page, f"Echo: first, edited {mark}")
    expect(page.get_by_role("main")).not_to_contain_text(f"Echo: first {mark}")
    (request,) = default_model.endpoint.requests_with(f"first, edited {mark}")
    assert request.user_texts() == [f"first, edited {mark}"]


@pytest.mark.spec("CNV-016")
def test_cancelling_the_confirmation_keeps_everything(page: Page, member: Account) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:8]
    _send(page, f"keep {mark}")
    _answer(page, f"Echo: keep {mark}")
    page.get_by_role("button", name="Edit").first.click()
    page.get_by_label("Edit your message").fill(f"changed {mark}")
    page.get_by_role("button", name="Send").first.click()
    page.get_by_role("alertdialog").get_by_role("button", name="Cancel").click()
    page.reload()
    _answer(page, f"Echo: keep {mark}")


def _add_openrouter(server: Server, tenant: TenantModel) -> None:
    with server.client(tenant.admin_token) as client:
        response = client.post(
            "/tenant/connections",
            json={
                "name": "OpenRouter",
                "kind": "openrouter",
                "base_url": tenant.endpoint.openrouter_url,
                "api_key": f"sk-or-v1-{uuid4().hex}",
            },
        )
    assert response.status_code == 201, response.text


@pytest.mark.spec("UX-015", "MOD-010", "MOD-012", "MOD-014")
def test_choosing_the_model_of_a_conversation(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _add_openrouter(server, tenant)
    sign_in(page, member)
    page.get_by_role("button", name=re.compile("test-model")).click()
    picker = page.get_by_role("dialog", name="Choose a model")
    expect(picker).to_be_visible()
    popular = picker.get_by_role("button", name=re.compile("Test: Popular"))
    expect(popular).to_contain_text("OpenRouter")
    expect(popular).to_contain_text("0.27")
    expect(picker.get_by_role("button", name=re.compile("Test: Chat only"))).to_contain_text(re.compile("chat", re.I))
    expect(picker.get_by_role("button", name=re.compile("test-model"))).to_contain_text("Test server")
    assert accessibility_violations(page) == []
    picker.get_by_role("searchbox").fill("second")
    expect(picker.get_by_role("button", name=re.compile("Test: Second"))).to_be_visible()
    expect(picker.get_by_role("button", name=re.compile("Test: Popular"))).to_have_count(0)
    picker.get_by_role("searchbox").fill("")
    picker.get_by_role("button", name=re.compile("Test: Popular")).click()
    # The data of this conversation now leaves the tenant, and its model's button says so, in words too (MOD-010).
    chosen = page.get_by_role("button", name=re.compile(r"Test: Popular.*remotely, at OpenRouter"))
    expect(chosen).to_be_visible()
    expect(chosen).to_have_attribute("title", re.compile("OpenRouter"))
    expect(page.get_by_role("main")).not_to_contain_text("Messages go to")
    mark = uuid4().hex[:8]
    _send(page, f"through openrouter {mark}")
    _answer(page, f"Echo: through openrouter {mark}")
    (request,) = tenant.endpoint.requests_with(f"through openrouter {mark}")
    assert (request.openrouter, request.body["model"]) == (True, "test/popular")


@pytest.mark.spec("MOD-020", "UX-015")
def test_the_picker_says_which_models_accept_images(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    _add_openrouter(server, default_model.connect(member.tenant_id))
    sign_in(page, member)
    page.get_by_role("button", name=re.compile("test-model")).click()
    picker = page.get_by_role("dialog", name="Choose a model")
    expect(picker.get_by_role("button", name=re.compile("Test: Popular"))).to_contain_text("Sees images")
    expect(picker.get_by_role("button", name=re.compile("Test: Another"))).not_to_contain_text("Sees images")
    expect(picker.get_by_role("button", name=re.compile("test-model"))).not_to_contain_text("Sees images")
    assert accessibility_violations(page) == []


@pytest.mark.spec("UX-016", "MOD-013", "UX-007")
def test_adding_a_connection_shows_its_test(page: Page, admin: Account, default_model: HarnessModel) -> None:
    sign_in(page, admin)
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("button", name="Add a connection").click()
    dialog = page.get_by_role("dialog")
    # OpenRouter needs only its key.
    dialog.get_by_role("button", name="OpenRouter").click()
    expect(dialog.get_by_label("API key")).to_be_visible()
    expect(dialog.get_by_label("Address")).to_have_count(0)
    dialog.get_by_role("button", name="Choose another provider").click()
    dialog.get_by_role("button", name="Other OpenAI-compatible server").click()
    name = f"Gaming PC {uuid4().hex[:6]}"
    dialog.get_by_label("Name", exact=True).fill(name)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed = probe.getsockname()[1]
    dialog.get_by_label("Address").fill(f"http://127.0.0.1:{closed}/v1")
    dialog.get_by_role("button", name="Test connection").click()
    result = dialog.get_by_role("alert")
    expect(result).to_contain_text("Connect", timeout=30_000)
    expect(result).to_contain_text(str(closed))
    result.get_by_text("Technical details").click()
    expect(result).to_contain_text(re.compile("refused", re.I))
    assert accessibility_violations(page) == []
    dialog.get_by_label("Address").fill(default_model.endpoint.url)
    dialog.get_by_role("button", name="Connect", exact=True).click()
    # The name also appears in the default model list and the notice: look in the connections.
    expect(page.get_by_role("main")).to_contain_text(f"{name}Local", timeout=30_000)
    expect(page.get_by_role("main")).to_contain_text(f"{len(SERVER_MODELS)} models")


@pytest.mark.spec("UX-001")
def test_the_app_is_installable(page: Page, member: Account) -> None:
    page.goto("/")
    manifest = page.evaluate("fetch(document.querySelector('link[rel=manifest]').href).then(r => r.json())")
    assert manifest["display"] == "standalone"
    assert {icon["sizes"] for icon in manifest["icons"]} >= {"192x192", "512x512"}
    assert page.evaluate("navigator.serviceWorker.ready.then(r => Boolean(r.active))")


@pytest.mark.spec("UX-001", "UX-007")
def test_on_a_phone_the_list_opens_over_the_conversation(
    browser: Browser, web_origin: str, member: Account, default_model: HarnessModel
) -> None:
    context = browser.new_context(base_url=web_origin, viewport={"width": 390, "height": 844}, has_touch=True)
    page = context.new_page()
    try:
        sign_in(page, member)
        expect(page.get_by_role("link", name="New chat")).to_be_hidden()
        _send(page, "from the phone")
        _answer(page, "Echo: from the phone")
        page.get_by_role("button", name="Open the conversation list").click()
        expect(page.get_by_role("link", name="New chat")).to_be_visible()
        assert accessibility_violations(page) == []
        page.get_by_role("button", name="Close the conversation list").click()
        expect(page.get_by_role("link", name="New chat")).to_be_hidden()
    finally:
        context.close()


@pytest.mark.spec("UX-011", "UX-007")
def test_light_and_dark_themes(browser: Browser, web_origin: str, member: Account) -> None:
    context = browser.new_context(base_url=web_origin, color_scheme="dark")
    page = context.new_page()
    try:
        sign_in(page, member)
        dark = page.evaluate("getComputedStyle(document.body).backgroundColor")
        assert _luminance(dark) < 0.2, f"the device asks for dark, the app is {dark}"
        assert accessibility_violations(page) == []
        page.get_by_role("link", name="Settings").click()
        page.get_by_role("button", name="Appearance").click()
        page.get_by_role("button", name="Light").click()
        page.reload()
        light = page.evaluate("getComputedStyle(document.body).backgroundColor")
        assert _luminance(light) > 0.8, f"the user chose light, the app is {light}"
        assert accessibility_violations(page) == []
    finally:
        context.close()


def _luminance(color: str) -> float:
    red, green, blue = (int(value) / 255 for value in re.findall(r"\d+", color)[:3])
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


@pytest.mark.spec("UX-012")
def test_the_sprite_greets_with_a_quote(page: Page, member: Account) -> None:
    sign_in(page, member)
    sprite = page.get_by_role("main").locator("[data-sprite-pose]").first
    expect(sprite).to_have_attribute("data-sprite-pose", "greeting")
    expect(sprite).to_have_attribute("aria-hidden", "true")
    quote = page.get_by_role("main").locator("blockquote")
    expect(quote).to_be_visible()
    assert len(quote.inner_text().strip()) > 10
    expect(page.get_by_role("main").locator("figcaption")).not_to_be_empty()


@pytest.mark.spec("UX-013")
def test_the_sprite_acts_out_the_run_and_then_waits(page: Page, member: Account) -> None:
    sign_in(page, member)
    _send(page, "run:sleep 2; echo acted")
    sprite = page.get_by_role("main").locator("[data-sprite-pose]").last
    expect(sprite).to_have_attribute("data-sprite-pose", "running", timeout=30_000)
    # The same activity is given as text.
    expect(page.get_by_role("status")).to_contain_text(re.compile("command", re.I))
    _answer(page, "acted")
    expect(sprite).to_have_attribute("data-sprite-pose", "waiting", timeout=30_000)


@pytest.mark.spec("UX-013", "UX-007")
def test_the_sprite_keeps_still_with_reduced_motion(browser: Browser, web_origin: str, member: Account) -> None:
    context = browser.new_context(base_url=web_origin, reduced_motion="reduce")
    page = context.new_page()
    try:
        sign_in(page, member)
        expect(page.locator("[data-sprite-pose]").first).to_be_visible()
        moving = page.evaluate(
            "[...document.querySelectorAll('[data-sprite-pose], [data-sprite-pose] *')]"
            ".some((element) => element.getAnimations().length > 0)"
        )
        assert moving is False
    finally:
        context.close()


@pytest.mark.spec("UX-014", "UX-007")
def test_errors_say_what_happened_and_what_to_do(page: Page, member: Account) -> None:
    sign_in(page, member)
    _send(page, "fail")
    # In the conversation, where the answer would be: not a notice.
    error = page.get_by_role("main").get_by_role("alert")
    expect(error).to_be_visible(timeout=30_000)
    text = error.inner_text()
    assert len(text.strip()) > 30, text
    assert "model.request_failed" not in text, "the error shows a code instead of words"
    expect(error.locator("[data-sprite-pose]")).to_have_attribute("data-sprite-pose", "error")
    expect(page.get_by_role("button", name="Dismiss")).to_have_count(0)
    assert accessibility_violations(page) == []
    # It stays in the conversation, with what went wrong and what to do.
    title, explanation = [line.strip() for line in text.splitlines() if line.strip()][:2]
    page.reload()
    after = page.get_by_role("main").get_by_role("alert")
    expect(after).to_contain_text(title, timeout=30_000)
    expect(after).to_contain_text(explanation)


@pytest.mark.spec("MOD-015")
def test_a_refusal_shows_the_providers_reason(page: Page, member: Account) -> None:
    sign_in(page, member)
    _send(page, "refuse")
    error = page.get_by_role("main").get_by_role("alert")
    expect(error).to_contain_text(REFUSAL, timeout=30_000)
    assert "model.refused" not in error.inner_text(), "the error shows a code instead of words"
    # The reason stays in the conversation.
    page.reload()
    expect(page.get_by_role("main").get_by_role("alert")).to_contain_text(REFUSAL, timeout=30_000)
    # The user can rephrase at once.
    _send(page, "rephrased")
    _answer(page, "Echo: rephrased")
    expect(page.get_by_role("main").get_by_role("alert")).to_contain_text(REFUSAL)


@pytest.mark.spec("MOD-017", "UX-014")
def test_a_model_that_cannot_go_on_says_what_to_do(page: Page, member: Account) -> None:
    sign_in(page, member)
    _send(page, "cut-off")
    error = page.get_by_role("main").get_by_role("alert")
    expect(error).to_contain_text("context window", timeout=30_000)
    # Also when a new conversation would not help (ADR-0168).
    expect(error).to_contain_text("OLLAMA_CONTEXT_LENGTH")
    assert "model.context_exceeded" not in error.inner_text(), "the error shows a code instead of words"
    _send(page, "chain:" + " >>> ".join(["read_file {}"] * 4))
    expect(page.get_by_role("main").get_by_role("alert").last).to_contain_text("another model", timeout=30_000)
    assert "model.tool_misuse" not in page.get_by_role("main").get_by_role("alert").last.inner_text()


@pytest.mark.spec("AGT-027", "UX-014")
def test_a_run_stopped_by_its_limit_says_the_user_can_ask_to_continue(page: Page, member: Account) -> None:
    sign_in(page, member)
    _send(page, "chain:" + " >>> ".join(["read_plan {}"] * (RUN_REQUEST_LIMIT + 5)))
    error = page.get_by_role("main").get_by_role("alert").last
    expect(error).to_contain_text("many steps", timeout=30_000)
    expect(error).to_contain_text("continue")
    assert "run.step_limit" not in error.inner_text(), "the error shows a code instead of words"


@pytest.mark.spec("UX-018")
def test_typing_starts_in_the_expected_field(page: Page, member: Account) -> None:
    page.goto("/")
    expect(page.get_by_label("Username")).to_be_focused()
    sign_in(page, member, form=True)
    expect(page.get_by_label("Message")).to_be_focused()


@pytest.mark.spec("MOD-010")
def test_a_local_model_says_it_runs_at_home(page: Page, member: Account) -> None:
    sign_in(page, member)
    model = page.get_by_role("button", name=re.compile(r"test-model.*on your own server"))
    expect(model).to_be_visible()
    expect(model).to_have_attribute("title", re.compile("own server"))


@pytest.mark.spec("UX-018")
def test_the_focus_stays_in_the_message_box_after_sending(page: Page, member: Account) -> None:
    sign_in(page, member)
    box = page.get_by_label("Message")
    expect(box).to_be_focused()
    # The first message opens its conversation, whose message box takes the focus.
    box.fill("first")
    box.press("Enter")
    expect(page).to_have_url(re.compile("/c/"))
    _answer(page, "Echo: first")
    expect(page.get_by_label("Message")).to_be_focused()
    # Sent with the button, the next message leaves the focus in the box as well.
    page.get_by_label("Message").fill("second")
    page.get_by_role("button", name="Send").click()
    _answer(page, "Echo: second")
    expect(page.get_by_label("Message")).to_be_focused()


@pytest.mark.spec("UX-018")
def test_touch_screens_keep_the_keyboard_open_after_sending(browser: Browser, web_origin: str, member: Account) -> None:
    context = browser.new_context(
        base_url=web_origin, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    try:
        sign_in(page, member)
        box = page.get_by_label("Message")
        box.tap()
        box.fill("first")
        page.get_by_role("button", name="Send").tap()
        expect(page).to_have_url(re.compile("/c/"))
        _answer(page, "Echo: first")
        expect(page.get_by_label("Message")).to_be_focused()
    finally:
        context.close()


@pytest.mark.spec("UX-018")
def test_touch_screens_keep_the_keyboard_closed(browser: Browser, web_origin: str, member: Account) -> None:
    context = browser.new_context(
        base_url=web_origin, viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True
    )
    page = context.new_page()
    try:
        page.goto("/")
        expect(page.get_by_label("Username")).not_to_be_focused()
        sign_in(page, member, form=True)
        expect(page.get_by_label("Message")).not_to_be_focused()
    finally:
        context.close()


def _openrouter_default(server: Server, tenant: TenantModel) -> None:
    _add_openrouter(server, tenant)
    with server.client(tenant.admin_token) as client:
        (option,) = [m for m in client.get("/models").json()["items"] if m["model"] == "test/popular"]
        assert client.put(
            "/tenant/default-model", json={"connection_id": option["connection_id"], "model": "test/popular"}
        ).is_success


@pytest.mark.spec("UX-008", "MOD-007")
def test_costs_and_context_are_in_view(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    _openrouter_default(server, default_model.connect(member.tenant_id))
    sign_in(page, member)
    # A command that takes a while: the run's first model response, its tool call, is already priced.
    _send(page, "run:sleep 2; echo priced")
    # While it runs: how much of the context window is used, and the run's cost so far.
    expect(page.get_by_role("meter", name="Context used")).to_be_visible(timeout=30_000)
    expect(page.get_by_role("status")).to_contain_text("$", timeout=30_000)
    expect(page.get_by_role("button", name="Send")).to_be_visible(timeout=30_000)
    # After the run, the context stays in view: tokens used, the window, and the share of it.
    expect(page.get_by_role("main")).to_contain_text(re.compile(r"Context \d[\d.]*k? of 131k tokens · \d+%"))
    expect(page.get_by_role("meter", name="Context used")).to_be_visible()
    # Each answer's cost beside it, the conversation's, and the last 24 hours' and 30 days'.
    # Two priced requests: the tool call and the answer.
    expect(page.get_by_role("main").get_by_text("$0.00084").first).to_be_visible()
    expect(page.get_by_text("This conversation", exact=True)).to_be_visible()
    expect(page.get_by_text("Last 24 hours", exact=True)).to_be_visible()
    expect(page.get_by_text("Last 30 days", exact=True)).to_be_visible()
    assert accessibility_violations(page) == []


@pytest.mark.spec("CNV-005", "UX-007")
def test_forking_from_an_answer(page: Page, member: Account) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:8]
    _send(page, f"fork one {mark}")
    _answer(page, f"Echo: fork one {mark}")
    _send(page, f"fork two {mark}")
    _answer(page, f"Echo: fork two {mark}")
    original = page.url
    page.get_by_role("button", name="Fork from here").first.click()
    expect(page).not_to_have_url(original)
    _answer(page, f"Echo: fork one {mark}")
    expect(page.get_by_role("main")).not_to_contain_text(f"fork two {mark}")
    expect(page.get_by_role("main")).to_contain_text("Forked from")
    assert accessibility_violations(page) == []


@pytest.mark.spec("CNV-007", "CNV-008", "UX-007")
def test_folders_pins_and_collapsing(page: Page, member: Account) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:6]
    _send(page, f"folder talk {mark}")
    _answer(page, f"Echo: folder talk {mark}")
    nav = page.get_by_role("navigation", name="Conversations")
    nav.get_by_role("button", name="New folder").click()
    page.get_by_label("Folder name").fill(f"Family {mark}")
    page.get_by_role("button", name="Create").click()
    folder = nav.get_by_role("button", name=f"Family {mark}")
    expect(folder).to_be_visible()
    menu = nav.get_by_role("button", name=re.compile("^Options for"))
    menu.first.click()
    page.get_by_role("menuitem", name="Move to folder").click()
    page.get_by_role("menuitem", name=f"Family {mark}").click()
    expect(folder).to_have_attribute("aria-expanded", "true")
    folder.click()
    expect(folder).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(nav.get_by_role("button", name=f"Family {mark}")).to_have_attribute("aria-expanded", "false")
    assert accessibility_violations(page) == []


@pytest.mark.spec("CNV-008")
def test_pinning_a_conversation(page: Page, member: Account) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:6]
    for text in (f"first {mark}", f"second {mark}"):
        page.goto("/")
        page.get_by_label("Message").fill(text)
        page.get_by_role("button", name="Send").click()
        _answer(page, f"Echo: {text}")
    nav = page.get_by_role("navigation", name="Conversations")
    links = nav.get_by_role("link")
    # Pin the older one: it moves to the top.
    nav.get_by_role("button", name=re.compile("^Options for")).nth(1).click()
    page.get_by_role("menuitem", name="Pin").click()
    expect(nav.get_by_text("Pinned")).to_be_visible()
    assert links.count() >= 2


def _drag(page: Page, source: Locator, target: Callable[[], Locator]) -> None:
    """Drag with the mouse; the target is looked up once the drag has started, as it may appear only then."""
    source.hover()
    page.mouse.down()
    box = source.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 + 12, steps=4)
    place = target()
    expect(place).to_be_visible()
    place.hover()
    place.hover(position={"x": 12, "y": 6})
    page.mouse.up()


@pytest.mark.spec("CNV-019", "CNV-007", "CNV-008")
def test_dragging_a_conversation_into_a_folder_and_to_pin_it(page: Page, member: Account) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:6]
    paths: list[str] = []
    for text in (f"dragged {mark}", f"stays {mark}"):
        page.goto("/")
        _send(page, text)
        _answer(page, f"Echo: {text}")
        paths.append(urlsplit(page.url).path)
    nav = page.get_by_role("navigation", name="Conversations")
    nav.get_by_role("button", name="New folder").click()
    page.get_by_label("Folder name").fill(f"Trips {mark}")
    page.get_by_role("button", name="Create").click()
    folder = nav.get_by_role("button", name=f"Trips {mark}")
    expect(folder).to_be_visible()
    link = f"a[href='{paths[0]}']"
    dragged = nav.locator(link)
    # Onto a folder: into it.
    _drag(page, dragged, lambda: folder)
    in_folder = nav.get_by_role("list", name=f"Trips {mark}")
    expect(in_folder.locator(link)).to_be_visible()
    # Onto the top of the list, where pinned entries go though none is pinned yet: pinned, out of its folder.
    _drag(page, dragged, lambda: nav.get_by_text("Drop here to pin"))
    pinned = nav.get_by_role("region", name="Pinned")
    expect(pinned.locator(link)).to_be_visible()
    expect(in_folder.locator(link)).to_have_count(0)
    # Onto the other entries, under today's heading: unpinned (CNV-008).
    _drag(page, dragged, lambda: nav.get_by_role("region", name="Today"))
    expect(pinned).to_have_count(0)
    expect(dragged).to_be_visible()
    expect(in_folder.locator(link)).to_have_count(0)
    # It lasts.
    page.reload()
    expect(dragged).to_be_visible(timeout=15_000)
    expect(nav.get_by_role("region", name="Pinned")).to_have_count(0)
    assert accessibility_violations(page) == []


def _width(locator: Locator) -> float:
    box = locator.bounding_box()
    assert box is not None
    return box["width"]


@pytest.mark.spec("UX-021", "UX-007")
def test_the_conversation_list_is_resized_by_dragging_its_edge(page: Page, member: Account) -> None:
    sign_in(page, member)
    sidebar = page.get_by_role("navigation", name="Conversations")
    edge = page.get_by_role("separator", name="Resize the conversation list")
    expect(edge).to_be_visible()
    start = _width(sidebar)
    box = edge.bounding_box()
    assert box is not None
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2 + 80, box["y"] + box["height"] / 2, steps=5)
    page.mouse.up()
    wider = _width(sidebar)
    assert 70 <= wider - start <= 90
    assert edge.get_attribute("aria-valuenow") == str(round(wider))
    # Kept on the device.
    page.reload()
    expect(edge).to_be_visible()
    assert abs(_width(sidebar) - wider) <= 1
    # With the keyboard too, and never beyond its bounds.
    edge.focus()
    page.keyboard.press("ArrowLeft")
    assert _width(sidebar) < wider
    for _ in range(80):
        page.keyboard.press("ArrowRight")
    assert abs(_width(sidebar) - float(edge.get_attribute("aria-valuemax") or 0)) <= 1
    # A double click brings back the default.
    edge.dblclick()
    assert abs(_width(sidebar) - start) <= 1
    assert accessibility_violations(page) == []


@pytest.mark.spec("CNV-009", "UX-007")
def test_searching_conversations(page: Page, member: Account) -> None:
    sign_in(page, member)
    word = f"rosemary{uuid4().hex[:6]}"
    _send(page, f"a recipe with {word}")
    _answer(page, f"Echo: a recipe with {word}")
    page.goto("/")
    page.get_by_role("searchbox", name="Search conversations").fill(word)
    result = page.get_by_role("link", name=re.compile(word))
    expect(result).to_be_visible(timeout=15_000)
    assert accessibility_violations(page) == []
    result.click()
    expect(page).to_have_url(re.compile(r"/c/[0-9a-f-]+$"))


def _inside_window(page: Page, element: str) -> bool:
    """Whether the element is wholly in the window, and on top of what it covers."""
    return bool(
        page.evaluate(
            """(element) => {
                const box = element.getBoundingClientRect();
                // An open menu turns off pointer events around it, which would hide what covers it.
                const pointerEvents = document.body.style.pointerEvents;
                document.body.style.pointerEvents = "auto";
                const points = [[0.5, 0.5], [0.1, 0.1], [0.9, 0.1], [0.1, 0.9], [0.9, 0.9]];
                const onTop = points.every(([x, y]) =>
                    element.contains(document.elementFromPoint(box.left + box.width * x, box.top + box.height * y)));
                document.body.style.pointerEvents = pointerEvents;
                return box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight && box.right <= innerWidth && onTop;
            }""",
            page.locator(element).element_handle(),
        )
    )


@pytest.mark.spec("UX-001", "UX-015")
def test_the_model_picker_fits_in_the_window(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    _add_openrouter(server, default_model.connect(member.tenant_id))
    sign_in(page, member)
    # The message box is in the middle of a new chat, and at the bottom of a short window.
    for height in (900, 560):
        page.set_viewport_size({"width": 1280, "height": height})
        page.get_by_role("button", name=re.compile("test-model")).click()
        expect(page.get_by_role("dialog", name="Choose a model")).to_be_visible()
        assert _inside_window(page, "[role=dialog]")
        page.keyboard.press("Escape")
        expect(page.get_by_role("dialog", name="Choose a model")).to_have_count(0)


@pytest.mark.spec("UX-001")
def test_a_long_conversation_scrolls_in_one_place(page: Page, member: Account, default_model: HarnessModel) -> None:
    page.set_viewport_size({"width": 1280, "height": 600})
    sign_in(page, member)
    # A long message and its echo are taller than the window; the next message is below them.
    for text in ("long " + "word " * 400, "short"):
        _send(page, text)
        _answer(page, f"Echo: {text[:5]}")
        expect(page.get_by_role("button", name="Send")).to_be_visible(timeout=30_000)
    assert page.evaluate("document.querySelector('[aria-busy]').scrollHeight > innerHeight")
    # Only the conversation scrolls; the page itself does not.
    assert page.evaluate("document.scrollingElement.scrollHeight <= innerHeight")


@pytest.mark.spec("UX-001", "CNV-007")
def test_the_conversation_menu_opens_over_the_list(page: Page, member: Account, default_model: HarnessModel) -> None:
    page.set_viewport_size({"width": 1280, "height": 800})
    sign_in(page, member)
    _send(page, "a conversation with a menu")
    _answer(page, "Echo: a conversation with a menu")
    # On a computer, and on a phone, where the list slides over the conversation.
    for width, height in ((1280, 800), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        if width < 768:
            page.get_by_role("button", name="Open the conversation list").click()
        page.get_by_role("button", name=re.compile("^Options for")).first.click()
        expect(page.get_by_role("menuitem", name="Rename")).to_be_visible()
        assert _inside_window(page, "[role=menu]")
        page.get_by_role("menuitem", name="Move to folder").hover()
        expect(page.get_by_text("No folders yet.")).to_be_visible()
        assert _inside_window(page, "[role=menu] >> nth=1")
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        expect(page.get_by_role("menu")).to_have_count(0)


@pytest.mark.spec("UX-015", "MOD-012")
def test_the_default_model_is_chosen_with_the_model_picker(
    page: Page, server: Server, admin: Account, default_model: HarnessModel
) -> None:
    _add_openrouter(server, default_model.connect(admin.tenant_id))
    sign_in(page, admin)
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("button", name="Default model for everyone").click()
    picker = page.get_by_role("dialog", name="Choose a model")
    expect(picker).to_be_visible()
    picker.get_by_role("searchbox").fill("popular")
    picker.get_by_role("button", name=re.compile("Test: Popular")).click()
    expect(page.get_by_role("button", name="Default model for everyone")).to_contain_text("Test: Popular")
    page.get_by_role("link", name="New chat").click()
    expect(page.get_by_role("button", name=re.compile("Test: Popular"))).to_be_visible()


# How far, in pixels, the thread is from its end.
FROM_END = """(() => {
    const thread = document.querySelector("[aria-busy]");
    return thread.scrollHeight - thread.clientHeight - thread.scrollTop;
})()"""


@pytest.mark.spec("UX-030")
def test_the_thread_follows_the_answer_only_from_its_end(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    page.set_viewport_size({"width": 390, "height": 600})
    sign_in(page, member)
    # A long message and its echo are taller than the window.
    _send(page, "long " + "word " * 300)
    _answer(page, "Echo: long")
    expect(page.get_by_role("button", name="Send")).to_be_visible(timeout=30_000)
    new_text = page.get_by_role("button", name="New text")
    # At the end, the thread follows the answer as it streams.
    _send(page, "slow:24")
    _answer(page, "piece 3 ")
    page.wait_for_timeout(300)
    assert page.evaluate(FROM_END) <= 2
    expect(new_text).to_have_count(0)
    # Scrolled up, new text leaves the thread where it is and a sign says it arrived.
    thread = page.locator("[aria-busy]")
    thread.hover()
    page.mouse.wheel(0, -1_000)
    page.wait_for_timeout(300)
    top = page.evaluate("document.querySelector('[aria-busy]').scrollTop")
    _answer(page, "piece 8 ")
    page.wait_for_timeout(300)
    assert page.evaluate("document.querySelector('[aria-busy]').scrollTop") == top
    expect(new_text).to_be_visible()
    # The sign takes the user back to the end, from where the thread follows again.
    new_text.click()
    expect(new_text).to_have_count(0)
    _answer(page, "piece 13 ")
    page.wait_for_timeout(300)
    assert page.evaluate(FROM_END) <= 2
    expect(new_text).to_have_count(0)


@pytest.mark.spec("UX-034")
def test_escape_stops_the_answer(page: Page, member: Account, default_model: HarnessModel) -> None:
    sign_in(page, member)
    _send(page, "slow:40")
    _answer(page, "piece 1 ")
    page.keyboard.press("Escape")
    expect(page.get_by_role("status")).to_contain_text("Stopped.", timeout=30_000)
    expect(page.get_by_role("button", name="Send")).to_be_visible()


@pytest.mark.spec("UX-034")
def test_escape_closes_an_open_dialog_before_it_stops_the_answer(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    sign_in(page, member)
    _send(page, "slow:40")
    _answer(page, "piece 1 ")
    page.get_by_role("button", name="Chat settings").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    # The first Escape closes the dialog and the run goes on; the second one stops it.
    page.keyboard.press("Escape")
    expect(dialog).to_have_count(0)
    page.wait_for_timeout(1_000)
    expect(page.get_by_role("button", name="Stop")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.get_by_role("status")).to_contain_text("Stopped.", timeout=30_000)


@pytest.mark.spec("UX-035")
def test_the_end_of_an_answer_leaves_the_thread_where_it_is(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    page.set_viewport_size({"width": 390, "height": 600})
    sign_in(page, member)
    # A long message and its echo are taller than the window.
    _send(page, "long " + "word " * 300)
    _answer(page, "Echo: long")
    expect(page.get_by_role("button", name="Send")).to_be_visible(timeout=30_000)
    _send(page, "slow:6")
    _answer(page, "piece 1 ")
    # The user scrolls up to read while the answer streams; the run then ends and the history is reloaded.
    page.locator("[aria-busy]").hover()
    page.mouse.wheel(0, -1_000)
    page.wait_for_timeout(300)
    top = page.evaluate("document.querySelector('[aria-busy]').scrollTop")
    with page.expect_response(lambda response: "/messages?" in response.url and response.ok):
        expect(page.get_by_role("button", name="Send")).to_be_visible(timeout=30_000)
    page.wait_for_timeout(500)
    assert page.evaluate("document.querySelector('[aria-busy]').scrollTop") == top
