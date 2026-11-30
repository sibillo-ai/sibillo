"""A connected device the tests play: the device's side of the device protocol (DEV-002, DEV-001, ADR-0147,
ADR-0148).

See specs/contracts/device-protocol.md. A `FakeDevice` opens the device
connection with a session's cookie, as the web app does, or with a device
credential, as the device service does; answers `initialize` and
`tools/list`, reports its status, and keeps the device calls it receives,
which the test answers. It reads the connection in a thread of its own.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from tests.support.accounts import body
from tests.support.server import Server

SESSION_COOKIE = "__Host-sibillo_session"
# How long a test waits for something the instance does over the connection.
ARRIVAL_SECONDS = 5
EVENTS_EXTENSION = "io.modelcontextprotocol/events"

# The tools of the web app, as it lists them: Sibillo's own definitions are what the instance offers (DEV-004).
WEB_TOOLS: list[dict[str, Any]] = [
    {"name": "current_location", "description": "Where the device is.", "inputSchema": {"type": "object"}},
    {"name": "take_photo", "description": "Take a photo.", "inputSchema": {"type": "object"}},
    {
        "name": "pick_file",
        "description": "Pick a file.",
        "inputSchema": {"type": "object", "properties": {"accept": {"type": "array", "items": {"type": "string"}}}},
    },
]

# The tools of the device service, as it lists them (DEV-003).
SERVICE_TOOLS: list[dict[str, Any]] = [
    {"name": name, "description": f"The device's own {name}.", "inputSchema": {"type": "object"}}
    for name in (
        "run_command",
        "read_file",
        "write_file",
        "edit_file",
        "list_directory",
        "find_files",
        "search_text",
    )
]

SERVICE_STATUS: dict[str, Any] = {
    "kind": "sibillo-device",
    "version": "0.0.0-test",
    "os": "Debian GNU/Linux 13 (trixie)",
    "hostname": "nas",
    "uptime_s": 3600,
    "disk_free_bytes": 10_000_000_000,
    "account": "sibillo-device",
    "sudo": False,
}

DEFAULT_STATUS: dict[str, Any] = {
    "kind": "sibillo-web",
    "version": "0.0.0-test",
    "os": "Linux",
    "browser": "Chromium 140",
    "visible": True,
    "battery": {"level": 0.5, "charging": False},
}


def websocket_url(server: Server) -> str:
    return server.base_url.replace("http://", "ws://", 1) + "/devices/connect"


def origin_of(server: Server) -> str:
    assert server.public_origin is not None
    return server.public_origin


def connect(
    server: Server,
    token: str | None,
    *,
    origin: str | None = None,
    subprotocols: tuple[str, ...] = ("mcp",),
    credential: str | None = None,
    protocols: str | None = None,
    no_origin: bool = False,
) -> Any:
    """A WebSocket to the device endpoint, with `token` as the session cookie, from `origin`; with `credential`,
    a device credential as `Authorization: Bearer`, and `protocols` as `Sibillo-Device-Protocols` (ADR-0148).

    Raises what the client library raises when the handshake is refused.
    """
    from websockets.sync.client import connect as open_websocket
    from websockets.typing import Origin, Subprotocol

    headers: dict[str, str] = {}
    if token is not None:
        headers["Cookie"] = f"{SESSION_COOKIE}={token}"
    if credential is not None:
        headers["Authorization"] = f"Bearer {credential}"
    if protocols is not None:
        headers["Sibillo-Device-Protocols"] = protocols
    return open_websocket(
        websocket_url(server),
        subprotocols=[Subprotocol(name) for name in subprotocols],
        additional_headers=headers,
        origin=None if no_origin else Origin(origin if origin is not None else origin_of(server)),
        open_timeout=10,
        max_size=None,
    )


def refusal(
    server: Server,
    token: str | None,
    *,
    origin: str | None = None,
    credential: str | None = None,
    protocols: str | None = None,
    no_origin: bool = False,
) -> tuple[int, dict[str, Any]]:
    """The status and the problem of a refused handshake."""
    from websockets.exceptions import InvalidStatus

    try:
        websocket = connect(
            server, token, origin=origin, credential=credential, protocols=protocols, no_origin=no_origin
        )
    except InvalidStatus as error:
        response = error.response
        problem: dict[str, Any] = json.loads(response.body or b"{}")
        return response.status_code, problem
    websocket.close()
    raise AssertionError("the handshake was accepted")


@dataclass
class FakeDevice:
    """One device connection of the web app, played by the test; with `credential`, of a paired device, whose
    owner's session is `token` (ADR-0148)."""

    server: Server
    token: str
    tools: list[dict[str, Any]] = field(default_factory=lambda: [dict(tool) for tool in WEB_TOOLS])
    status: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_STATUS))
    kind: str = "sibillo-web"
    # Whether to answer a call by itself, with what `answer` returns.
    answer: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    calls: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    close_code: int | None = None
    initialized: threading.Event = field(default_factory=threading.Event)
    credential: str | None = None
    device_id: str | None = None
    protocols: str | None = None
    # The headers of the instance's answer to the handshake.
    response_headers: dict[str, str] = field(default_factory=dict[str, str])
    initialize_params: dict[str, Any] = field(default_factory=dict[str, Any])
    # Device events (DEV-010, ADR-0150): whether the device declares the MCP Events extension, the events it
    # holds, oldest first, the `params` of every `events/poll` it received, and, when `forget`, answers that
    # ignore the cursor, as a device that lost the acknowledgment does.
    events: bool = False
    queued: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    polls: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    forget: bool = False
    _websocket: Any = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _closed: threading.Event = field(default_factory=threading.Event)

    def __enter__(self) -> FakeDevice:
        self.open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def open(self) -> None:
        """Connect, and return once the instance has recorded the connection, after `tools/list`."""
        before = self._connection_ids()
        if self.credential is None:
            self._websocket = connect(self.server, self.token)
        else:
            self._websocket = connect(
                self.server, None, credential=self.credential, protocols=self.protocols, no_origin=True
            )
        assert self._websocket.subprotocol == "mcp"
        response = self._websocket.response
        self.response_headers = {name.lower(): value for name, value in response.headers.raw_items()}
        threading.Thread(target=self._read, daemon=True).start()
        assert self.initialized.wait(ARRIVAL_SECONDS), "the instance did not initialize the device"
        deadline = time.monotonic() + ARRIVAL_SECONDS
        while not self._connection_ids() - before:
            assert time.monotonic() < deadline, "the instance did not record the connection"
            time.sleep(0.05)

    def _connection_ids(self) -> set[str]:
        device_id = self.device_id or current_device(self.server, self.token)["id"]
        with self.server.client(self.token) as client:
            response = client.get(f"/me/devices/{device_id}/connections")
        assert response.status_code == 200, response.text
        return {str(connection["id"]) for connection in body(response)["items"]}

    def close(self) -> None:
        if self._websocket is not None:
            self._websocket.close()
            self._closed.wait(ARRIVAL_SECONDS)

    def send(self, message: dict[str, Any]) -> None:
        self._websocket.send(json.dumps(message))

    def report(self, status: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "method": "notifications/sibillo/status", "params": status})

    def result(self, call_id: str, result: dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "id": call_id, "result": result})

    def emit(self, *events: dict[str, Any], announce: bool = True) -> None:
        """Queue device events and, unless told not to, announce them (device-protocol.md)."""
        with self._lock:
            self.queued.extend(events)
        if announce:
            self.send({"jsonrpc": "2.0", "method": "notifications/sibillo/events"})

    def received_polls(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.polls)

    def _answer_poll(self, message: dict[str, Any]) -> None:
        params: dict[str, Any] = message.get("params") or {}
        with self._lock:
            self.polls.append(params)
            cursor = None if self.forget else params.get("cursor")
            limit = int(params.get("maxEvents") or 20)
            after = [event for event in self.queued if cursor is None or str(event["eventId"]) > str(cursor)]
            answered = after[:limit]
            # The cursor acknowledges every event up to it: the device forgets them.
            if params.get("cursor") is not None and not self.forget:
                self.queued = [event for event in self.queued if str(event["eventId"]) > str(params["cursor"])]
        next_cursor = answered[-1]["eventId"] if answered else params.get("cursor")
        self.result(message["id"], {"events": answered, "cursor": next_cursor})

    def wait_for_call(self, timeout: float = ARRIVAL_SECONDS) -> dict[str, Any]:
        """The first device call received, once it arrives."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if self.calls:
                    return self.calls[0]
            time.sleep(0.05)
        raise AssertionError("no device call arrived")

    def received(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.calls)

    def wait_closed(self, timeout: float = ARRIVAL_SECONDS) -> int | None:
        assert self._closed.wait(timeout), "the instance did not close the connection"
        return self.close_code

    def _read(self) -> None:
        from websockets.exceptions import ConnectionClosed

        try:
            for raw in self._websocket:
                message: dict[str, Any] = json.loads(raw)
                method = message.get("method")
                if method == "initialize":
                    self.initialize_params = message["params"]
                    self.result(
                        message["id"],
                        {
                            "protocolVersion": message["params"]["protocolVersion"],
                            "serverInfo": {"name": self.kind, "version": "0.0.0-test"},
                            "capabilities": {"tools": {}}
                            | ({"extensions": {EVENTS_EXTENSION: {}}} if self.events else {}),
                        },
                    )
                elif method == "notifications/initialized":
                    self.report(self.status)
                elif method == "tools/list":
                    self.result(message["id"], {"tools": self.tools})
                    self.initialized.set()
                elif method == "events/poll":
                    self._answer_poll(message)
                elif method == "tools/call":
                    with self._lock:
                        self.calls.append(message)
                    if self.answer is not None:
                        self.result(message["id"], self.answer(message))
        except ConnectionClosed:
            pass
        finally:
            close = getattr(self._websocket, "close_code", None)
            self.close_code = close
            self._closed.set()


def device_event(
    description: str,
    data: str = "",
    *,
    account: str = "backup",
    event_id: str | None = None,
    timestamp: str = "2026-11-30T03:00:00Z",
) -> dict[str, Any]:
    """A device event as a device service delivers it in an answer to `events/poll` (device-protocol.md)."""
    global _sequence
    _sequence += 1
    return {
        "eventId": event_id or f"{time.time_ns():020d}-{_sequence:08x}",
        "name": "device_event",
        "timestamp": timestamp,
        "data": {"description": description, "data": data, "account": account},
    }


_sequence = 0


def device_events(server: Server, token: str, device_id: str) -> list[dict[str, Any]]:
    """The device events the instance keeps of the device, newest first (DEV-016)."""
    with server.client(token) as client:
        response = client.get(f"/me/devices/{device_id}/events")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = body(response)["items"]
    return items


def location(latitude: float = 45.4642, longitude: float = 9.19) -> dict[str, Any]:
    """A result of `current_location`."""
    return {
        "content": [{"type": "text", "text": json.dumps({"latitude": latitude, "longitude": longitude})}],
        "structuredContent": {
            "latitude": latitude,
            "longitude": longitude,
            "accuracy_m": 12.0,
            "measured_at": "2026-11-29T10:00:00Z",
        },
    }


def picked_file(name: str, data: bytes, mime_type: str = "text/plain") -> dict[str, Any]:
    """A result of `pick_file`."""
    blob = base64.b64encode(data).decode()
    return {
        "content": [{"type": "resource", "resource": {"uri": f"file:///{name}", "mimeType": mime_type, "blob": blob}}]
    }


def photo(data: bytes) -> dict[str, Any]:
    """A result of `take_photo`."""
    return {"content": [{"type": "image", "data": base64.b64encode(data).decode(), "mimeType": "image/jpeg"}]}


def declined() -> dict[str, Any]:
    return {"isError": True, "content": [{"type": "text", "text": "declined"}]}


def devices(server: Server, token: str) -> list[dict[str, Any]]:
    with server.client(token) as client:
        response = client.get("/me/devices")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = body(response)["items"]
    return items


def current_device(server: Server, token: str) -> dict[str, Any]:
    """The device of the session `token`."""
    (device,) = [device for device in devices(server, token) if device["current"]]
    return device


def device_named(server: Server, token: str, device_id: str) -> dict[str, Any]:
    (device,) = [device for device in devices(server, token) if device["id"] == device_id]
    return device


def wait_until(check: Callable[[], bool], timeout: float = ARRIVAL_SECONDS) -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError("the condition did not hold in time")
        time.sleep(0.05)
