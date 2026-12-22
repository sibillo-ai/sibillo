"""The app's own files kept by its service worker (UX-001, ADR-0067, ADR-0166).

The service worker answers for the app's files and pages from its cache,
never for the API, and a new version leaves nothing of the earlier ones.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import cast

import pytest
from playwright.sync_api import Page, expect

from tests.support.accounts import Account
from tests.web.conftest import sign_in

# Waits until the service worker controls the page.
CONTROLLED = """async () => {
  await navigator.serviceWorker.ready;
  if (!navigator.serviceWorker.controller) {
    const container = navigator.serviceWorker;
    await new Promise((resolve) => container.addEventListener("controllerchange", resolve, { once: true }));
  }
}"""
# The path of every file kept, by the name of its cache.
KEPT = """async () => {
  const kept = {};
  for (const name of await caches.keys()) {
    kept[name] = (await (await caches.open(name)).keys()).map((request) => new URL(request.url).pathname);
  }
  return kept;
}"""
# The caches an earlier version left, made by Workbox and by the app, and one that is not the app's files.
LEFT = """async () => {
  for (const name of [`workbox-precache-v2-${location.origin}/`, "sibillo-app-earlier", "something-else"]) {
    await (await caches.open(name)).put("/assets/old.js", new Response("old"));
  }
}"""
UPDATED = """async () => {
  const taken = new Promise((resolve) =>
    navigator.serviceWorker.addEventListener("controllerchange", resolve, { once: true }));
  await (await navigator.serviceWorker.getRegistration()).update();
  await taken;
  // It takes over while it still deletes: it is done once it is activated.
  const worker = navigator.serviceWorker.controller;
  while (worker.state !== "activated") await new Promise((resolve) => setTimeout(resolve, 50));
}"""


@pytest.fixture
def worker(web_build: Path) -> Iterator[Path]:
    """The service worker the server serves, put back after the test."""
    path = web_build / "sw.js"
    old = path.read_text()
    yield path
    path.write_text(old)


def _kept(page: Page) -> dict[str, list[str]]:
    return cast("dict[str, list[str]]", page.evaluate(KEPT))


@pytest.mark.spec("UX-001")
def test_the_app_opens_without_the_network_from_its_own_files(page: Page, member: Account, web_build: Path) -> None:
    sign_in(page, member)
    page.evaluate(CONTROLLED)
    kept = [path for paths in _kept(page).values() for path in paths]
    index = (web_build / "index.html").read_text()
    assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', index)
    assert assets
    for path in ("/index.html", "/manifest.webmanifest", *assets):
        assert path in kept, f"{path} is not kept"
    assert "/sw.js" not in kept
    assert not [path for path in kept if path.startswith("/v1/")]
    page.context.set_offline(True)
    for path in ("/", "/settings"):
        page.goto(path)
        expect(page).to_have_title("Sibillo")
        for asset in assets:
            assert page.evaluate("(path) => fetch(path).then((answer) => answer.ok, () => false)", asset), asset
    # The API is asked, never answered for.
    assert page.evaluate("fetch('/v1/me').then(() => 'answered', () => 'unreachable')") == "unreachable"
    assert not [path for paths in _kept(page).values() for path in paths if path.startswith("/v1/")]


@pytest.mark.spec("UX-001", "UX-040")
def test_a_new_version_leaves_no_files_of_earlier_ones(page: Page, member: Account, worker: Path) -> None:
    sign_in(page, member)
    page.evaluate(CONTROLLED)
    page.evaluate(LEFT)
    before = set(_kept(page))
    worker.write_text(worker.read_text() + "\n// a new version\n")
    page.evaluate(UPDATED)
    after = set(_kept(page))
    assert before - after == {name for name in before if name.startswith("workbox-") or name == "sibillo-app-earlier"}
