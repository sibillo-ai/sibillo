"""Voice turns in the web client: dictation, reading aloud, hands-free mode and its approval requests (UX-005,
UX-041, ADR-0088, ADR-0113).

The model the tests serve transcribes any recording as `Heard <bytes> bytes of
<format>` and speaks silence; Chromium records a tone from a fake microphone
(tests/support/model.py, specs/contracts/test-harness.md).
"""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Iterator

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.support.accounts import Account
from tests.support.fixtures import HarnessModel, TenantModel
from tests.support.server import Server
from tests.web.conftest import accessibility_violations, sign_in

# Records every sound the hands-free button plays, in order.
WATCH_CUES = """() => {
    window.__cues = [];
    new MutationObserver((changes) => {
        for (const change of changes) {
            const cue = change.target.getAttribute("data-voice-cue");
            if (cue) window.__cues.push(cue);
        }
    }).observe(document.body, {subtree: true, attributes: true, attributeFilter: ["data-voice-cue"]});
}"""


# A microphone the test speaks into: a tone while it speaks, silence while it pauses (ADR-0163).
SPOKEN_MICROPHONE = """(() => {
    navigator.mediaDevices.getUserMedia = async () => {
        const context = new AudioContext();
        await context.resume();
        const tone = context.createOscillator();
        const gain = context.createGain();
        gain.gain.value = 0;
        const destination = context.createMediaStreamDestination();
        tone.connect(gain).connect(destination);
        tone.start();
        window.__voice = {speak: () => { gain.gain.value = 0.5; }, pause: () => { gain.gain.value = 0; }};
        return destination.stream;
    };
})();"""
PIECE = r"Heard \d+ bytes of \w+"


@pytest.fixture
def page(page: Page) -> Iterator[Page]:
    """The page, failing its test if the app logs an error, such as audio it may not play."""
    errors: list[str] = []
    # A failed request the test arranges is logged by the browser, not the app.
    page.on(
        "console",
        lambda message: (
            errors.append(message.text)
            if message.type == "error" and not message.text.startswith("Failed to load resource")
            else None
        ),
    )
    yield page
    assert errors == []


def _speech(server: Server, tenant: TenantModel, *, remote: bool = False) -> None:
    """Give the tenant its speech models: the test server's, or OpenRouter's."""
    with server.client(tenant.admin_token) as client:
        connection_id = tenant.connection_id
        if remote:
            created = client.post(
                "/tenant/connections",
                json={
                    "name": "OpenRouter",
                    "kind": "openrouter",
                    "base_url": tenant.endpoint.openrouter_url,
                    "api_key": f"sk-or-v1-{secrets.token_hex(8)}",
                },
            )
            assert created.status_code == 201, created.text
            connection_id = created.json()["id"]
        settings = {
            "transcription": {
                "connection_id": connection_id,
                "model": "test/transcribe" if remote else "test-transcribe",
            },
            "speech": {
                "connection_id": connection_id,
                "model": "test/voice" if remote else "test-tts",
                "voice": "nova",
            },
        }
        response = client.patch("/tenant/speech", json=settings)
        assert response.status_code == 200, response.text


def _send(page: Page, text: str) -> None:
    page.get_by_label("Message").fill(text)
    page.get_by_role("button", name="Send").click()


def _answer(page: Page, text: str | re.Pattern[str]) -> None:
    expect(page.get_by_role("main")).to_contain_text(text, timeout=30_000)


@pytest.mark.spec("UX-005")
def test_without_speech_models_there_is_no_voice(page: Page, member: Account) -> None:
    sign_in(page, member)
    _send(page, "quiet please")
    _answer(page, "Echo: quiet please")
    expect(page.get_by_role("button", name="Dictate")).to_have_count(0)
    expect(page.get_by_role("button", name="Hands-free")).to_have_count(0)
    expect(page.get_by_role("button", name="Read aloud")).to_have_count(0)


@pytest.mark.spec("UX-005", "API-006", "UX-007")
def test_dictation_puts_the_spoken_turn_in_the_message_box(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    sign_in(page, member)
    page.get_by_role("button", name="Dictate").click()
    # In the message box: the voice as it is captured, and a button to stop.
    box = page.locator("form").filter(has=page.get_by_role("img", name="Your voice, as it is captured"))
    expect(box).to_be_visible()
    stop = box.get_by_role("button", name="Stop dictating")
    expect(stop).to_be_visible()
    assert accessibility_violations(page) == []
    page.wait_for_timeout(800)
    stop.click()
    # Shown as it was heard, for the user to review: nothing is sent.
    expect(page.get_by_label("Message")).to_have_value(re.compile(r"^Heard \d+ bytes of \w+$"), timeout=15_000)
    assert tenant.endpoint.speech("/audio/transcriptions")[-1].body["model"] == "test-transcribe"
    expect(page.get_by_role("main").get_by_role("listitem")).to_have_count(0)
    # Sent, the assistant is told it was dictated.
    said = page.get_by_label("Message").input_value()
    page.get_by_role("button", name="Send").click()
    _answer(page, f"Echo: {said}")
    assert "dictated" in tenant.endpoint.requests_with(said)[0].system_text()


@pytest.mark.spec("UX-005", "UX-007")
def test_an_answer_is_read_aloud_naming_what_is_not_read(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    sign_in(page, member)
    _send(page, "Here is the script.\n\n```python\nprint('not read')\n```\n\nThat is all.")
    _answer(page, "That is all.")
    page.get_by_role("button", name="Read aloud").click()
    expect(page.get_by_role("button", name="Stop reading")).to_be_visible()
    assert accessibility_violations(page) == []
    expect(page.get_by_role("button", name="Read aloud")).to_be_visible(timeout=15_000)
    said = " ".join(str(r.body["input"]) for r in tenant.endpoint.speech("/audio/speech"))
    assert "Here is the script." in said
    assert "That is all." in said
    assert "not read" not in said
    assert "code" in said.lower()
    assert "```" not in said


def _hands_free(page: Page) -> Locator:
    page.get_by_role("button", name="Hands-free").click()
    button = page.locator("[data-voice-state]")
    expect(button).to_have_attribute("data-voice-state", "idle")
    return button


@pytest.mark.spec("UX-005", "UX-007")
def test_hands_free_turns_with_one_large_button_and_sounds(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    sign_in(page, member)
    page.evaluate(WATCH_CUES)
    button = _hands_free(page)
    # Large enough not to miss.
    box = button.bounding_box()
    viewport = page.viewport_size
    assert box is not None
    assert viewport is not None
    assert box["width"] >= viewport["width"] * 0.5
    assert box["height"] >= 200
    # Above the button, the sprite acts out what happens.
    sprite = page.locator("[data-sprite-pose]").last
    sprite_box = sprite.bounding_box()
    assert sprite_box is not None
    assert sprite_box["y"] + sprite_box["height"] <= box["y"] + 1
    assert accessibility_violations(page) == []
    button.click()
    expect(button).to_have_attribute("data-voice-state", "listening")
    expect(sprite).to_have_attribute("data-sprite-pose", "listening")
    # The screen shows that the microphone hears, as dictation does, on the button.
    level = page.get_by_role("region", name="Hands-free").get_by_role("img", name="Your voice, as it is captured")
    expect(level).to_be_visible()
    level_box = level.bounding_box()
    assert level_box is not None
    assert box["y"] <= level_box["y"] <= box["y"] + box["height"]
    page.wait_for_timeout(800)
    button.click()
    # Sent at once, answered, and read aloud.
    _answer(page, re.compile(r"Echo: Heard \d+ bytes"))
    expect(button).to_have_attribute("data-voice-state", "reading", timeout=30_000)
    # Once the answer is read, the next turn starts by itself, with the sound of a turn starting.
    expect(button).to_have_attribute("data-voice-state", "listening", timeout=30_000)
    said = " ".join(str(r.body["input"]) for r in tenant.endpoint.speech("/audio/speech"))
    assert "Echo: Heard" in said
    # The assistant was told its answer is read aloud.
    sent = re.search(r"Echo: (Heard \d+ bytes of \w+)", said)
    assert sent is not None
    assert "read aloud" in tenant.endpoint.requests_with(sent.group(1))[0].system_text()
    cues: list[str] = page.evaluate("window.__cues")
    assert cues[:2] == ["start", "end"]
    assert cues[-2:] == ["answer", "start"]


@pytest.mark.spec("UX-005", "UX-007")
def test_hands_free_mode_says_which_step_a_turn_is_at_and_why_it_failed(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    _speech(server, default_model.connect(member.tenant_id))
    sign_in(page, member)
    # A speech model that fails, as one that takes too long does.
    detail = "The speech model took more than 120 seconds to answer."
    page.route(
        "**/v1/speech/synthesis",
        lambda route: route.fulfill(
            status=502,
            content_type="application/problem+json",
            body=json.dumps(
                {
                    "type": "about:blank",
                    "title": "Speech failed",
                    "status": 502,
                    "code": "model.request_failed",
                    "detail": detail,
                }
            ),
        ),
    )
    region = page.get_by_role("region", name="Hands-free")
    button = _hands_free(page)
    button.click()
    expect(region.get_by_role("status")).to_contain_text("Listening")
    page.wait_for_timeout(600)
    button.click()
    # Each step in words, with how long it has taken.
    expect(region.get_by_role("status")).to_contain_text(
        re.compile(r"(Transcribing|Writing the answer|Preparing the voice)")
    )
    expect(region.get_by_role("status")).to_contain_text(re.compile(r"\d+ s"))
    # The step that failed, and why.
    expect(button).to_have_attribute("data-voice-state", "failed", timeout=30_000)
    expect(region).to_contain_text("Preparing the voice failed")
    expect(region).to_contain_text(detail)
    assert accessibility_violations(page) == []


@pytest.mark.spec("UX-005")
def test_media_buttons_start_and_end_a_turn_and_stop_the_reading(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    sign_in(page, member)
    # The served model is shared by every test of the session.
    before = len(tenant.endpoint.speech("/audio/transcriptions"))
    button = _hands_free(page)
    page.keyboard.press("MediaTrackNext")
    expect(button).to_have_attribute("data-voice-state", "listening")
    page.wait_for_timeout(800)
    page.keyboard.press("MediaTrackNext")
    _answer(page, re.compile(r"Echo: Heard \d+ bytes"))
    # A press while the answer is read stops the reading and starts the next turn.
    expect(button).to_have_attribute("data-voice-state", "reading", timeout=30_000)
    page.keyboard.press("MediaPlayPause")
    expect(button).to_have_attribute("data-voice-state", "listening")
    page.wait_for_timeout(500)
    page.keyboard.press("MediaTrackNext")
    # The second turn is answered and read in turn, and the third starts by itself.
    expect(button).to_have_attribute("data-voice-state", "reading", timeout=30_000)
    expect(button).to_have_attribute("data-voice-state", "listening", timeout=30_000)
    assert len(tenant.endpoint.speech("/audio/transcriptions")) - before == 2


@pytest.mark.spec("UX-005", "MOD-010")
def test_remote_speech_is_said_to_be_remote(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    _speech(server, default_model.connect(member.tenant_id), remote=True)
    sign_in(page, member)
    _hands_free(page)
    expect(page.get_by_role("main")).to_contain_text("Your voice goes to OpenRouter.")


@pytest.mark.spec("UX-005", "UX-007")
def test_hands_free_mode_fills_a_phones_screen(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    _speech(server, default_model.connect(member.tenant_id))
    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page, member)
    button = _hands_free(page)
    box = button.bounding_box()
    assert box is not None
    # The lower half of the screen, the sprite above it.
    assert box["width"] >= 300
    assert box["height"] >= 844 * 0.35
    assert box["y"] >= 844 * 0.4
    assert accessibility_violations(page) == []


def _transcribed_as(page: Page, text: str) -> None:
    """Every recording is heard as `text`, so that a spoken turn calls a tool (tests/support/model.py)."""
    page.route(
        "**/v1/speech/transcriptions",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"text": text})),
    )


def _spoken(tenant: TenantModel, before: int) -> list[str]:
    """What the client asked the speech model to say since `before` requests."""
    return [str(request.body["input"]) for request in tenant.endpoint.speech("/audio/speech")[before:]]


def _asked_hands_free(page: Page, tenant: TenantModel, text: str) -> tuple[Locator, int]:
    """Say a turn hands-free that ends with an approval request: the request, and the speech requests before it."""
    _transcribed_as(page, text)
    page.evaluate(WATCH_CUES)
    button = _hands_free(page)
    before = len(tenant.endpoint.speech("/audio/speech"))
    button.click()
    expect(button).to_have_attribute("data-voice-state", "listening")
    page.wait_for_timeout(600)
    button.click()
    request = page.get_by_role("region", name="Hands-free").get_by_role("group", name="Approval needed")
    expect(request).to_be_visible(timeout=30_000)
    return request, before


@pytest.mark.spec("UX-041", "AGT-034", "UX-007")
def test_a_request_for_internet_access_is_heard_and_answered_only_by_its_buttons(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page, member)
    request, before = _asked_hands_free(page, tenant, "tool:request_internet_access {}")
    # In place of the large button: one large button for each answer, Deny first, none chosen.
    expect(page.locator("[data-voice-state]")).to_have_attribute("data-voice-state", "asking")
    buttons = request.get_by_role("button")
    expect(buttons).to_have_text(["Deny", "Allow for this turn", "Allow in this chat"])
    for index in range(3):
        box = buttons.nth(index).bounding_box()
        assert box is not None
        assert box["height"] >= 64
        assert box["width"] >= 300
        assert box["y"] >= 844 * 0.4
    focused = page.evaluate("document.activeElement?.closest('[data-voice-request]') !== null")
    assert focused is False
    assert accessibility_violations(page) == []
    # A sound of its own, and a sentence of the client's said aloud, nothing the model wrote.
    expect(page.locator("[data-voice-cue]")).to_have_attribute("data-voice-cue", "request", timeout=10_000)
    spoken: list[str] = []
    for _ in range(50):
        spoken = _spoken(tenant, before)
        if spoken:
            break
        page.wait_for_timeout(200)
    assert spoken == ["The assistant asks to access the internet. Answer on the screen."], spoken
    cues: list[str] = page.evaluate("window.__cues")
    assert "request" in cues
    # The microphone stays closed: a media button says the request again, and starts no turn.
    transcriptions = len(tenant.endpoint.speech("/audio/transcriptions"))
    page.keyboard.press("MediaTrackNext")
    for _ in range(50):
        if len(_spoken(tenant, before)) >= 2:
            break
        page.wait_for_timeout(200)
    assert _spoken(tenant, before)[1:2] == [spoken[0]]
    expect(page.locator("[data-voice-state]")).to_have_attribute("data-voice-state", "asking")
    assert len(tenant.endpoint.speech("/audio/transcriptions")) == transcriptions
    # Answered by its button: the turn goes on, its answer is read aloud, and the next turn starts.
    buttons.nth(1).click()
    state = page.locator("[data-voice-state]")
    expect(state).to_have_attribute("data-voice-state", "reading", timeout=30_000)
    expect(state).to_have_attribute("data-voice-state", "listening", timeout=30_000)
    assert any("internet access" in said for said in _spoken(tenant, before)[2:])


@pytest.mark.spec("UX-041")
def test_another_request_says_that_a_request_waits_on_the_screen_with_the_tools_name(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    sign_in(page, member)
    proposal: dict[str, object] = {
        "name": "Spoken",
        "instructions": "Say hello.",
        "time_zone": "Europe/Rome",
        "triggers": [],
    }
    request, before = _asked_hands_free(page, tenant, f"tool:propose_task {json.dumps(proposal)}")
    expect(request.get_by_role("button")).to_have_text(["Deny", "Allow once"])
    spoken: list[str] = []
    for _ in range(50):
        spoken = _spoken(tenant, before)
        if spoken:
            break
        page.wait_for_timeout(200)
    assert spoken == ["A request waits on the screen: Propose a task."], spoken
    request.get_by_role("button", name="Deny").click()
    expect(page.locator("[data-voice-state]")).to_have_attribute("data-voice-state", "reading", timeout=30_000)


@pytest.mark.spec("UX-005")
def test_hands_free_reads_the_answer_while_it_is_written_in_growing_pieces(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    # The model's server is shared: only what this test asks for counts.
    earlier = len(tenant.endpoint.speech("/audio/speech"))
    sign_in(page, member)
    # What the user says asks for an answer written a sentence at a time, over six seconds.
    page.route(
        "**/v1/speech/transcriptions",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps({"text": "sentences:12"})
        ),
    )
    button = _hands_free(page)
    button.click()
    expect(button).to_have_attribute("data-voice-state", "listening")
    page.wait_for_timeout(600)
    button.click()
    # The reading starts while the answer is still being written.
    expect(button).to_have_attribute("data-voice-state", "reading", timeout=5_000)
    assert "Sentence 11 of the answer." not in page.get_by_role("main").inner_text()
    # The app says it reads just before it asks for the first sound: give the request the time to arrive.
    for _ in range(100):
        if len(tenant.endpoint.speech("/audio/speech")) > earlier:
            break
        page.wait_for_timeout(50)
    first = tenant.endpoint.speech("/audio/speech")[earlier]
    assert "Sentence 0 of the answer." in str(first.body["input"])
    assert "Sentence 11" not in str(first.body["input"])
    # Once all of it is written and read, the next turn starts by itself.
    expect(button).to_have_attribute("data-voice-state", "listening", timeout=60_000)
    said = [str(r.body["input"]) for r in tenant.endpoint.speech("/audio/speech")[earlier:]]
    for index, piece in enumerate(said):
        assert len(piece) <= min(200 * 2**index, 1000), (index, piece)
    # Every sentence once, in order.
    heard = re.findall(r"Sentence (\d+) of the answer\.", " ".join(said))
    assert heard == [str(index) for index in range(12)]


@pytest.mark.spec("UX-005", "API-006")
def test_hands_free_says_how_long_the_reading_of_the_whole_answer_still_lasts(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    sign_in(page, member)
    page.route(
        "**/v1/speech/transcriptions",
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps({"text": "sentences:12"})
        ),
    )
    region = page.get_by_role("region", name="Hands-free")
    button = _hands_free(page)
    button.click()
    expect(button).to_have_attribute("data-voice-state", "listening")
    page.wait_for_timeout(600)
    button.click()
    expect(button).to_have_attribute("data-voice-state", "reading", timeout=5_000)
    status = region.get_by_role("status")
    # While the answer is still written, the time left counts what is written so far, and says so.
    expect(status).to_contain_text(re.compile(r"^Reading the answer · at least (\d+ min )?\d+ s left$"))
    expect(status).not_to_contain_text("part")
    # How much of the whole answer has been read.
    progress = region.get_by_role("progressbar", name="Read so far")
    expect(progress).to_be_visible()
    assert 0 <= int(progress.get_attribute("aria-valuenow") or "-1") <= 100
    assert accessibility_violations(page) == []
    expect(button).to_have_attribute("data-voice-state", "listening", timeout=60_000)


@pytest.mark.spec("UX-005", "API-006")
def test_a_dictation_shows_what_was_said_before_each_pause_while_the_user_speaks(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    page.add_init_script(SPOKEN_MICROPHONE)
    sign_in(page, member)
    # The model's server is shared: only what this test asks for counts.
    earlier = len(tenant.endpoint.speech("/audio/transcriptions"))
    box = page.get_by_label("Message")
    box.fill("Typed first.")
    page.get_by_role("button", name="Dictate").click()
    stop = page.get_by_role("button", name="Stop dictating")
    expect(stop).to_be_visible()
    page.wait_for_timeout(300)
    page.evaluate("window.__voice.speak()")
    page.wait_for_timeout(1_000)
    page.evaluate("window.__voice.pause()")
    # After the pause, what was said appears after what was typed, while the user still dictates.
    expect(box).to_have_value(re.compile(rf"^Typed first\. {PIECE}$"), timeout=10_000)
    expect(stop).to_be_visible()
    page.evaluate("window.__voice.speak()")
    page.wait_for_timeout(1_000)
    page.evaluate("window.__voice.pause()")
    page.wait_for_timeout(1_500)
    # A pause with no voice after it sends nothing; the end of the turn waits only for its last piece.
    stop.click()
    expect(box).to_have_value(re.compile(rf"^Typed first\. {PIECE} {PIECE}$"), timeout=10_000)
    assert len(tenant.endpoint.speech("/audio/transcriptions")[earlier:]) == 2
    expect(page.get_by_role("main").get_by_role("listitem")).to_have_count(0)


@pytest.mark.spec("UX-005", "API-006")
def test_a_hands_free_turn_shows_what_was_said_before_each_pause_and_sends_all_of_it(
    page: Page, server: Server, member: Account, default_model: HarnessModel
) -> None:
    tenant = default_model.connect(member.tenant_id)
    _speech(server, tenant)
    page.add_init_script(SPOKEN_MICROPHONE)
    sign_in(page, member)
    button = _hands_free(page)
    button.click()
    expect(button).to_have_attribute("data-voice-state", "listening")
    page.evaluate("window.__voice.speak()")
    page.wait_for_timeout(1_000)
    page.evaluate("window.__voice.pause()")
    # Under the large button, what was said so far, while the turn is open.
    region = page.get_by_role("region", name="Hands-free")
    expect(region.get_by_text(re.compile(rf"^{PIECE}$"))).to_be_visible(timeout=10_000)
    expect(button).to_have_attribute("data-voice-state", "listening")
    page.evaluate("window.__voice.speak()")
    page.wait_for_timeout(1_000)
    button.click()
    # The turn is all of it, in order.
    _answer(page, re.compile(rf"Echo: {PIECE} {PIECE}(?! Heard)"))
