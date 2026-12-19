"""The tenant admin chooses how tool calls are approved, and what a reviewed call shows (AGT-042, UX-022, ADR-0164).

The model the tests serve calls the tool named in a message `tool:<name> <arguments>`, and, as a reviewing model,
answers with the verdict a reviewed call's text holds as `verdict:<verdict>` (tests/support/model.py).
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.support.accounts import Account, body, login
from tests.support.devices import SERVICE_STATUS, SERVICE_TOOLS, FakeDevice, device_named, wait_until
from tests.support.pairing import pair
from tests.support.server import Server
from tests.web.conftest import accessibility_violations, sign_in


def _settings(server: Server, token: str) -> dict[str, Any]:
    with server.client(token) as client:
        return body(client.get("/tenant/approvals"))


@pytest.mark.spec("AGT-042", "UX-022")
def test_the_admin_turns_on_the_reviewing_model_and_a_harmful_call_waits_with_a_warning(
    page: Page, server: Server, admin: Account
) -> None:
    token = login(server, admin)
    sign_in(page, admin)
    page.goto("/settings?section=permissions")
    main = page.get_by_role("main")
    always = main.get_by_role("radio", name="Always ask")
    review = main.get_by_role("radio", name="Auto-approve read-only calls")
    # Asking every time is the default.
    expect(always).to_be_checked()
    expect(main).to_contain_text("can be misled")
    assert accessibility_violations(page) == []
    review.check()
    deadline = time.monotonic() + 10
    while _settings(server, token)["mode"] != "review" and time.monotonic() < deadline:
        time.sleep(0.2)
    assert _settings(server, token) == {"mode": "review", "model": None}
    # Reloaded, the choice stays.
    page.reload()
    expect(page.get_by_role("main").get_by_role("radio", name="Auto-approve read-only calls")).to_be_checked()

    paired = pair(server, token, name="Garage NAS")
    device = FakeDevice(
        server,
        token,
        credential=paired.credential,
        device_id=paired.device_id,
        kind="sibillo-device",
        tools=[dict(tool) for tool in SERVICE_TOOLS],
        status=dict(SERVICE_STATUS),
        protocols="1-1",
    )
    with device:
        wait_until(lambda: device_named(server, token, paired.device_id)["online"])
        page.goto("/")
        arguments = {"device": paired.device_id, "command": "rm -rf /srv/backups # verdict:harmful"}
        page.get_by_label("Message").fill(f"tool:device_run_command {json.dumps(arguments)}")
        page.get_by_role("button", name="Send", exact=True).click()
        approval = page.get_by_role("region", name="Approval needed")
        expect(approval).to_be_visible(timeout=30_000)
        # The reviewing model's warning, in view, before the answers.
        expect(approval.get_by_role("alert")).to_contain_text("could cause harm")
        assert accessibility_violations(page) == []
        assert device.received() == []
