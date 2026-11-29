"""A client's reading of the user's stream of changes (API-008, ADR-0108)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Any

import httpx

from tests.support.server import Server

# A change reaches the stream within a second; the test allows for a busy machine.
ARRIVAL_SECONDS = 3


class Changes:
    """The change events one client received so far."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.opened = threading.Event()
        self._lock = threading.Lock()

    def add(self, event: dict[str, Any]) -> None:
        with self._lock:
            self.events.append(event)

    def wait_for(self, predicate: Callable[[dict[str, Any]], bool], timeout: float = ARRIVAL_SECONDS) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                found = [event for event in self.events if predicate(event)]
            if found:
                return found[0]
            time.sleep(0.05)
        raise AssertionError(f"no such change arrived; received {self.events}")


@contextmanager
def following(server: Server, token: str) -> Generator[Changes]:
    """Read the user's stream of changes in the background while the block runs."""
    changes = Changes()
    stop = threading.Event()

    def read() -> None:
        with (
            httpx.Client(
                base_url=server.base_url,
                headers={"Authorization": f"Bearer {token}"},
                timeout=httpx.Timeout(10, read=60),
            ) as client,
            client.stream("GET", "/me/events") as response,
        ):
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            changes.opened.set()
            name, data = "", ""
            for line in response.iter_lines():
                if stop.is_set():
                    return
                if line.startswith("event:"):
                    name = line.removeprefix("event:").strip()
                elif line.startswith("data:"):
                    data += line.removeprefix("data:").strip()
                elif line == "" and data:
                    event = json.loads(data)
                    assert event["type"] == name
                    changes.add(event)
                    name, data = "", ""

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    assert changes.opened.wait(10), "the stream did not open"
    # The API listens before it answers; a moment more for the stream to be registered.
    time.sleep(0.3)
    try:
        yield changes
    finally:
        stop.set()
