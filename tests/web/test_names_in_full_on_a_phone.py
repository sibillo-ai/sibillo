"""On a phone, a model's name shows in full, and a connection's address is not squeezed (UX-015, UX-039).

A model's version usually ends its name, so a name cut short hides which model it is.
"""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import Locator, Page, Route, expect

from tests.support.accounts import Account
from tests.support.fixtures import HarnessModel
from tests.web.conftest import sign_in

PHONE = {"width": 390, "height": 760}
LONG_NAME = "Test: A Model With A Rather Long Name, Version 4.1 Flash Preview 2026-12"

# Whether any element under it hides some of its content: cut with an ellipsis, clamped or clipped.
CLIPPED = """(root) => [root, ...root.querySelectorAll('*')].some((node) => {
  const style = getComputedStyle(node);
  const hides = style.overflow !== 'visible' || style.overflowX !== 'visible' || style.textOverflow === 'ellipsis';
  return hides && (node.scrollWidth > node.clientWidth + 1 || node.scrollHeight > node.clientHeight + 1);
})"""
# How many lines of its own text an element takes.
LINES = "(node) => Math.round(node.getBoundingClientRect().height / parseFloat(getComputedStyle(node).lineHeight))"


def _long_default_name(route: Route) -> None:
    """The models as the API lists them, with the default model's name made long."""
    response = route.fetch()
    data = response.json()
    default = data.get("default") or {}
    for item in data["items"]:
        if item["connection_id"] == default.get("connection_id") and item["model"] == default.get("model"):
            item["name"] = LONG_NAME
    route.fulfill(response=response, body=json.dumps(data), content_type="application/json")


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
