"""On a phone, a model's name shows in full, unsqueezed in the top bar, and a connection's address is not squeezed
(UX-015, UX-039).

A model's version usually ends its name, so a name cut short hides which model it is.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Locator, Page, Route, ViewportSize, expect

from tests.support.accounts import Account
from tests.support.fixtures import HarnessModel
from tests.web.conftest import sign_in

PHONE: ViewportSize = {"width": 390, "height": 760}
LONG_NAME = "Test: A Model With A Rather Long Name, Version 4.1 Flash Preview 2026-12"
# A name as long as many real ones: it fits a phone's line alone, but not beside the cost and the context.
MEDIUM_NAME = "DeepSeek: DeepSeek V4.1 Flash Preview"

# Whether any element under it hides some of its content: cut with an ellipsis, clamped or clipped.
CLIPPED = """(root) => [root, ...root.querySelectorAll('*')].some((node) => {
  const style = getComputedStyle(node);
  const hides = style.overflow !== 'visible' || style.overflowX !== 'visible' || style.textOverflow === 'ellipsis';
  return hides && (node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1);
})"""
# How many lines of its own text an element takes.
LINES = "(node) => Math.round(node.getBoundingClientRect().height / parseFloat(getComputedStyle(node).lineHeight))"


def _default_named(name: str) -> Callable[[Route], None]:
    """The models as the API lists them, with the default model's name changed."""

    def fulfil(route: Route) -> None:
        response = route.fetch()
        data: dict[str, Any] = response.json()
        default: dict[str, Any] = data.get("default") or {}
        for item in data["items"]:
            if item["connection_id"] == default.get("connection_id") and item["model"] == default.get("model"):
                item["name"] = name
        route.fulfill(response=response, body=json.dumps(data), content_type="application/json")

    return fulfil


_long_default_name = _default_named(LONG_NAME)


def _not_clipped(locator: Locator) -> None:
    expect(locator).to_be_visible()
    assert locator.evaluate(CLIPPED) is False, locator.inner_text()


@pytest.mark.spec("UX-015")
def test_a_long_model_name_shows_in_full_on_a_phone(page: Page, member: Account, default_model: HarnessModel) -> None:
    page.set_viewport_size(PHONE)
    page.route("**/v1/models", _long_default_name)
    sign_in(page, member)
    chosen = page.get_by_role("main").get_by_role("button", name=LONG_NAME)
    expect(chosen).to_contain_text(LONG_NAME)
    _not_clipped(chosen)
    chosen.click()
    option = page.get_by_role("dialog").get_by_role("button", name=LONG_NAME)
    expect(option).to_contain_text(LONG_NAME)
    _not_clipped(option)


@pytest.mark.spec("UX-039")
def test_a_connection_keeps_its_address_readable_on_a_phone(
    page: Page, admin: Account, default_model: HarnessModel
) -> None:
    page.set_viewport_size(PHONE)
    sign_in(page, admin)
    page.goto("/settings?section=models")
    connections = page.get_by_role("list", name="Connections")
    address = connections.get_by_text(default_model.endpoint.url, exact=True).first
    expect(address).to_be_visible()
    # The address takes the row's width, its state and count of models under it.
    assert address.evaluate(LINES) <= 2
    # The group's button goes under what the group is for.
    add = page.get_by_role("button", name="Add a connection")
    hint = page.get_by_text("Each connection brings all of its models")
    hint_box, add_box = hint.bounding_box(), add.bounding_box()
    assert hint_box is not None
    assert add_box is not None
    assert add_box["y"] >= hint_box["y"] + hint_box["height"] - 1


@pytest.mark.spec("UX-039", "UX-015")
def test_on_a_phone_the_top_bar_gives_a_model_name_its_line(
    page: Page, member: Account, default_model: HarnessModel
) -> None:
    page.set_viewport_size(PHONE)
    page.route("**/v1/models", _default_named(MEDIUM_NAME))
    sign_in(page, member)
    page.get_by_label("Message").fill("a name in the top bar")
    page.get_by_role("button", name="Send").click()
    main = page.get_by_role("main")
    expect(main).to_contain_text("Echo: a name in the top bar", timeout=30_000)
    model = main.get_by_role("button", name=re.compile(re.escape(MEDIUM_NAME))).filter(visible=True).first
    name = model.get_by_text(MEDIUM_NAME, exact=True)
    expect(name).to_be_visible()
    _not_clipped(model)
    # The name on one line of its own, not squeezed beside the cost and the context.
    assert name.evaluate(LINES) == 1
    cost = main.get_by_text(re.compile(r"^\$\d[\d.,]*$")).filter(visible=True).first
    expect(cost).to_be_visible()
    box = cost.bounding_box()
    assert box is not None
    # The cost whole on the screen, beside the name where both fit, else under it.
    assert box["x"] >= 0
    assert box["x"] + box["width"] <= PHONE["width"]
