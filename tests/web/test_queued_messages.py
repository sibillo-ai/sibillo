"""Messages written while the assistant works wait in a queue, or stop the answer to be sent at once (UX-054,
ADR-0161).

The model the tests serve waits `N` seconds before every answer for a message `wait:N ||| <script>`, and echoes
anything else as `Echo: <message>` (tests/support/model.py).
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.support.accounts import Account
from tests.support.fixtures import HarnessModel
from tests.web.conftest import accessibility_violations, sign_in


def _write(page: Page, text: str) -> None:
    page.get_by_label("Message").fill(text)
    page.get_by_role("button", name="Send", exact=True).click()


def _queue(page: Page) -> Locator:
    return page.get_by_role("list", name="Waiting to be sent")


def _working(page: Page, mark: str, seconds: int) -> None:
    """Start an answer that takes `seconds` before it says anything."""
    _write(page, f"wait:{seconds} ||| working {mark}")
    expect(page.get_by_role("button", name="Stop")).to_be_visible(timeout=30_000)


@pytest.mark.spec("UX-054", "UX-007")
def test_messages_written_while_the_assistant_works_are_sent_together_when_it_ends(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:8]
    _working(page, mark, 4)
    _write(page, f"second {mark}")
    _write(page, f"third {mark}")
    queue = _queue(page)
    expect(queue.get_by_role("listitem")).to_have_count(2)
    expect(queue.get_by_role("listitem").first).to_contain_text(f"second {mark}")
    expect(queue.get_by_role("listitem").last).to_contain_text(f"third {mark}")
    # The box is empty again, and stopping is still one press away.
    expect(page.get_by_label("Message")).to_have_value("")
    expect(page.get_by_role("button", name="Stop")).to_be_visible()
    assert accessibility_violations(page) == []
    # Once the answer ends, both go as one message.
    together = f"second {mark}\n\nthird {mark}"
    expect(page.get_by_role("main")).to_contain_text(f"Echo: working {mark}", timeout=30_000)
    expect(page.get_by_role("main")).to_contain_text(f"third {mark}", timeout=30_000)
    expect(queue).to_have_count(0, timeout=30_000)
    expect(page.get_by_role("button", name="Stop")).to_have_count(0, timeout=30_000)
    assert len(default_model.endpoint.requests_with(together)) == 1
    assert default_model.endpoint.requests_with(f"second {mark}") == []


@pytest.mark.spec("UX-054")
def test_a_queued_message_can_be_removed(page: Page, member: Account, default_model: HarnessModel) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:8]
    _working(page, mark, 3)
    _write(page, f"never mind {mark}")
    queue = _queue(page)
    queue.get_by_role("button", name="Remove").click()
    expect(queue).to_have_count(0)
    expect(page.get_by_role("main")).to_contain_text(f"Echo: working {mark}", timeout=30_000)
    expect(page.get_by_role("button", name="Stop")).to_have_count(0, timeout=30_000)
    assert default_model.endpoint.requests_with(f"never mind {mark}") == []


@pytest.mark.spec("UX-054", "CNV-003")
def test_send_now_stops_the_answer_and_sends_the_queue(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:8]
    _working(page, mark, 40)
    _write(page, f"change of plan {mark}")
    _queue(page).get_by_role("button", name="Send now").click()
    # Long before the first answer would have ended, the queued message is answered.
    expect(page.get_by_role("main")).to_contain_text(f"Echo: change of plan {mark}", timeout=20_000)
    expect(_queue(page)).to_have_count(0)
    expect(page.get_by_role("main")).not_to_contain_text(f"Echo: working {mark}")


@pytest.mark.spec("UX-054", "CNV-003")
def test_a_stopped_answer_leaves_the_queue_which_is_kept_on_reload(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    sign_in(page, member)
    mark = uuid4().hex[:8]
    _working(page, mark, 40)
    _write(page, f"later {mark}")
    page.get_by_role("button", name="Stop").click()
    expect(page.get_by_role("button", name="Stop")).to_have_count(0, timeout=30_000)
    queue = _queue(page)
    expect(queue).to_contain_text(f"later {mark}")
    page.reload()
    expect(queue).to_contain_text(f"later {mark}", timeout=30_000)
    assert default_model.endpoint.requests_with(f"later {mark}") == []
    # Sent when the user says so.
    queue.get_by_role("button", name="Send now").click()
    expect(page.get_by_role("main")).to_contain_text(f"Echo: later {mark}", timeout=30_000)
    expect(queue).to_have_count(0)
