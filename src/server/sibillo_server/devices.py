"""Connected devices in the API: the device connection, its calls, and the user's devices (DEV-001 to DEV-006,
DEV-008, DEV-011, DEV-014, ADR-0147, ADR-0148).

A device opens a WebSocket to `/v1/devices/connect` and is the MCP server of
the connection (specs/contracts/device-protocol.md). The handshake is
authenticated before it is accepted: the web app's session cookie, from the
instance's public origin only, or a paired device's credential, as
`Authorization: Bearer`, from anywhere; then the device protocol versions
of both sides must meet. The API records the connection, initializes
MCP, keeps the tools of the device's kind that it lists, and keeps its
status. Calls that wait for the device are stored by the worker and
announced on the stream of changes; the API that holds the device's
connection sends them, checks and bounds each result, keeps it, and starts
the resume run once nothing else of the run is pending.

The endpoint is an ASGI middleware, not a route: the API contract describes
HTTP operations, and the device protocol has a contract of its own.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import datetime
import json
import logging
import math
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, cast
from urllib.parse import unquote, urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState

from sibillo_server import errors, schemas
from sibillo_server.auth import SESSION_COOKIE, Authenticated, Engine
from sibillo_server.changes import Listener, announce, event
from sibillo_server.conversations import find_conversation
from sibillo_server.credentials import token_hash, uuid7
from sibillo_server.database import Identity, transaction
from sibillo_server.device_events import EVENT_TYPE, EXTENSION, MAX_EVENTS, checked_events, record, stored_cursor
from sibillo_server.device_runs import (
    DEVICE_PREFIX,
    OFFERED_DAYS,
    RESULT_CHARS,
    SERVICE_KIND,
    STALE_SECONDS,
    TOOLS_OF_KIND,
    WEB_KIND,
    arrived_results,
    device_call_of,
)
from sibillo_server.questions import REQUESTS, answer
from sibillo_server.releases import release_version
from sibillo_server.workspace import save_upload

logger = logging.getLogger(__name__)
router = APIRouter()

CONNECT_PATH = "/v1/devices/connect"
SUBPROTOCOL = "mcp"
MCP_VERSION = "2025-11-25"
# How long the device may take to answer `initialize` and `tools/list`.
HANDSHAKE_SECONDS = 10
# How often a connection checks that its session is still valid, and whether its status is late (DEV-011).
CHECK_SECONDS = 15
# A status is announced on the stream of changes at most this often, but the first (ADR-0147).
ANNOUNCE_SECONDS = 10
STATUS_CHARS = 200
TEXT_CHARS = 500
# Close codes of the device protocol.
CLOSE_REVOKED = 4401
CLOSE_UNKNOWN_KIND = 4400
CLOSE_LATE = 4408
CLOSE_REPLACED = 4409
CLOSE_GOING_AWAY = 1001
# The media types of a photo, and the extensions its file gets.
PHOTO_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
STATUS_STRINGS = ("kind", "version", "os", "browser", "hostname", "account")
STATUS_FLAGS = ("visible", "sudo")
STATUS_NUMBERS = ("uptime_s", "disk_free_bytes", "temperature_c", "events_queued", "events_dropped")
# The device protocol versions this instance supports (DEV-014, ADR-0148).
PROTOCOLS = (1, 1)
PROTOCOLS_HEADER = "sibillo-device-protocols"
PROTOCOLS_RANGE = re.compile(r"^\s*(\d{1,4})-(\d{1,4})\s*$")
# The device's cut of a long text, and the instance's own: the head and the tail kept (DEV-003, AGT-014).
HEAD_CHARS = 6_000
TAIL_CHARS = 3_000


def instance_version() -> str:
    """The instance's release version, as devices are told it (ADR-0149)."""
    return release_version()


def protocol_problem() -> dict[str, Any]:
    """What a refusal for the protocol version says of the instance (DEV-014)."""
    return {"instance_protocols": {"min": PROTOCOLS[0], "max": PROTOCOLS[1]}, "instance_version": instance_version()}


def common_protocol(low: int, high: int) -> int | None:
    """The highest device protocol version both sides support, or None."""
    best = min(high, PROTOCOLS[1])
    return best if best >= max(low, PROTOCOLS[0]) else None


def needs_update(high: int) -> str:
    """Which side needs an update when the ranges do not meet: the device when its newest version is older."""
    return "device" if high < PROTOCOLS[0] else "instance"


def bounded(text: str) -> str:
    """A device's text, cut to its beginning and end when it is longer than the bound (DEV-003, AGT-014)."""
    if len(text) <= RESULT_CHARS:
        return text
    omitted = len(text) - HEAD_CHARS - TAIL_CHARS
    return f"{text[:HEAD_CHARS]}\n[{omitted} characters omitted by the instance]\n{text[-TAIL_CHARS:]}"


def _problem(status_code: int, code: str, title: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        {"type": "about:blank", "title": title, "status": status_code, "code": code, **extra},
        status_code=status_code,
        media_type="application/problem+json",
    )


async def _authenticated_device(engine: AsyncEngine, credential: str) -> Identity | None:
    """The identity of the paired device whose credential the handshake presents (DEV-001, DEV-011)."""
    if not credential:
        return None
    async with transaction(engine, None) as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT session_id, user_id, tenant_id, role, instance_admin FROM auth_find_device(:token_hash)"
                    " WHERE NOT revoked"
                ),
                {"token_hash": token_hash(credential.strip())},
            )
        ).one_or_none()
    if row is None:
        return None
    return Identity(row.session_id, row.user_id, row.tenant_id, row.role, row.instance_admin, False)


async def _authenticated(engine: AsyncEngine, token: str | None) -> Identity | None:
    """The identity of the device session the handshake presents; None when there is none (DEV-011)."""
    if not token:
        return None
    async with transaction(engine, None) as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT session_id, user_id, tenant_id, role, instance_admin, password_change_required"
                    " FROM auth_find_session(:token_hash) WHERE NOT revoked AND expires_at > now()"
                ),
                {"token_hash": token_hash(token.strip())},
            )
        ).one_or_none()
        if row is None or row.password_change_required:
            return None
        await connection.execute(text("SELECT auth_touch_session(:session_id)"), {"session_id": row.session_id})
    return Identity(row.session_id, row.user_id, row.tenant_id, row.role, row.instance_admin, False)


def _status(params: Any) -> dict[str, Any]:
    """A device status, as the contract lists it: unknown fields dropped, strings cut (DEV-006)."""
    if not isinstance(params, dict):
        return {}
    given = cast(dict[str, Any], params)
    found: dict[str, Any] = {}
    for name in STATUS_STRINGS:
        if isinstance(given.get(name), str):
            found[name] = given[name][:STATUS_CHARS]
    for name in STATUS_FLAGS:
        if isinstance(given.get(name), bool):
            found[name] = given[name]
    for name in STATUS_NUMBERS:
        value = given.get(name)
        if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
            found[name] = value
    battery = given.get("battery")
    if isinstance(battery, dict):
        level, charging = cast(dict[str, Any], battery).get("level"), cast(dict[str, Any], battery).get("charging")
        if isinstance(level, int | float) and not isinstance(level, bool) and 0 <= level <= 1:
            found["battery"] = {"level": level, "charging": bool(charging)}
    return found


def _text_of(result: dict[str, Any]) -> str:
    content: Any = result.get("content")
    blocks = cast(list[Any], content) if isinstance(content, list) else []
    said = " ".join(
        str(cast(dict[str, Any], block).get("text", ""))
        for block in blocks
        if isinstance(block, dict) and cast(dict[str, Any], block).get("type") == "text"
    )
    return said.strip()[:TEXT_CHARS]


def _first(result: dict[str, Any], kind: str) -> dict[str, Any] | None:
    content: Any = result.get("content")
    for block in cast(list[Any], content) if isinstance(content, list) else []:
        if isinstance(block, dict) and cast(dict[str, Any], block).get("type") == kind:
            return cast(dict[str, Any], block)
    return None


def _decoded(data: Any, limit: int) -> bytes | str:
    """The bytes of a base64 field, or why they cannot be kept."""
    if not isinstance(data, str):
        return "The device's answer carried no data."
    if len(data) > (limit * 4) // 3 + 4:
        return "The file is larger than the instance's uploads may be, so it was not kept."
    try:
        decoded = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        return "The device's answer could not be read."
    if len(decoded) > limit:
        return "The file is larger than the instance's uploads may be, so it was not kept."
    return decoded


def _service_result(result: dict[str, Any], device: str) -> str:
    """A device service's result: its text, bounded, and the exit code of a command (DEV-003, AGT-014)."""
    content: Any = result.get("content")
    blocks = cast(list[Any], content) if isinstance(content, list) else []
    said = "".join(
        str(cast(dict[str, Any], block).get("text", ""))
        for block in blocks
        if isinstance(block, dict) and cast(dict[str, Any], block).get("type") == "text"
    )
    raw: Any = result.get("structuredContent")
    structured = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
    facts = ""
    exit_code = structured.get("exit_code")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool):
        facts = f" (exit code {exit_code}{', timed out' if structured.get('timed_out') is True else ''})"
    return f"From the device {device}{facts}:\n{bounded(said)}"


def _location(result: dict[str, Any], device: str) -> str:
    raw: Any = result.get("structuredContent")
    given = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
    latitude, longitude = given.get("latitude"), given.get("longitude")
    if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in (latitude, longitude)):
        return "The device's answer could not be read."
    if not (-90 <= cast(float, latitude) <= 90 and -180 <= cast(float, longitude) <= 180):
        return "The device's answer could not be read."
    where: dict[str, Any] = {"latitude": latitude, "longitude": longitude}
    accuracy = given.get("accuracy_m")
    if isinstance(accuracy, int | float) and not isinstance(accuracy, bool) and accuracy >= 0:
        where["accuracy_m"] = accuracy
    measured = given.get("measured_at")
    if isinstance(measured, str):
        where["measured_at"] = measured[:40]
    return f"The location of the device {device}: {json.dumps(where)}"


@dataclass
class _Call:
    id: uuid.UUID
    conversation_id: uuid.UUID
    run_id: uuid.UUID
    tool_call_id: str
    tool: str


@dataclass(eq=False)
class DeviceConnection:
    """One open device connection, in this API process."""

    websocket: WebSocket
    identity: Identity
    hub: DeviceHub
    id: uuid.UUID = field(default_factory=uuid7)
    # The kind its credential allows: a session cookie the web app, a device credential the device service.
    kind: str = WEB_KIND
    protocol: int = PROTOCOLS[1]
    name: str = ""
    ready: bool = False
    closed: bool = False
    last_status: float = 0.0
    last_announced: float = 0.0
    # Whether the device declared the MCP Events extension; whether to ask for its events, and whether asking runs.
    events: bool = False
    _events_wanted: bool = False
    _events_running: bool = False
    _answers: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict[str, asyncio.Future[Any]])
    _delivering: asyncio.Lock = field(default_factory=asyncio.Lock)
    _results: asyncio.Lock = field(default_factory=asyncio.Lock)
    _tasks: set[asyncio.Task[Any]] = field(default_factory=set[asyncio.Task[Any]])

    @property
    def session_id(self) -> uuid.UUID:
        return self.identity.session_id

    @property
    def engine(self) -> AsyncEngine:
        return self.hub.engine

    def spawn(self, work: Any) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def send(self, message: dict[str, Any]) -> None:
        if not self.closed:
            await self.websocket.send_text(json.dumps(message, separators=(",", ":")))

    async def close(self, code: int) -> None:
        if self.closed:
            return
        self.closed = True
        with contextlib.suppress(Exception):
            if self.websocket.application_state != WebSocketState.DISCONNECTED:
                await self.websocket.close(code)

    async def request(self, request_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._answers[request_id] = future
        await self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        try:
            return await asyncio.wait_for(future, HANDSHAKE_SECONDS)
        finally:
            self._answers.pop(request_id, None)

    # Reading.

    async def read(self) -> None:
        """Read the device's messages until the connection closes."""
        while True:
            try:
                raw = await self.websocket.receive_text()
            except (WebSocketDisconnect, RuntimeError):
                return
            try:
                message: Any = json.loads(raw)
            except ValueError:
                continue
            if isinstance(message, dict):
                self._received(cast(dict[str, Any], message))

    def _received(self, message: dict[str, Any]) -> None:
        if message.get("method") == "notifications/sibillo/status":
            self.spawn(self.report(message.get("params")))
            return
        if message.get("method") == "notifications/sibillo/events":
            if self.ready and self.events:
                self.want_events()
            return
        request_id = message.get("id")
        if not isinstance(request_id, str):
            return
        if request_id in self._answers:
            future = self._answers[request_id]
            if not future.done():
                future.set_result(message)
        elif request_id.startswith(DEVICE_PREFIX) and isinstance(message.get("result"), dict):
            self.spawn(self.answered(request_id.removeprefix(DEVICE_PREFIX), cast(dict[str, Any], message["result"])))

    # The connection's life.

    async def open(self) -> None:
        """Record the connection; an older one of the device is replaced (DEV-002, ADR-0147)."""
        async with transaction(self.engine, self.identity) as connection:
            replaced = (
                await connection.execute(
                    text(
                        "UPDATE device_connections SET closed_at = now() WHERE session_id = :device"
                        " AND closed_at IS NULL RETURNING id"
                    ),
                    {"device": self.session_id},
                )
            ).all()
            await connection.execute(
                text(
                    "DELETE FROM device_connections WHERE closed_at < now() - make_interval(days => :days)"
                    " OR (closed_at IS NULL AND seen_at < now() - make_interval(days => :days))"
                ),
                {"days": OFFERED_DAYS},
            )
            await connection.execute(
                text("UPDATE device_sessions SET needs_update = NULL WHERE id = :id AND needs_update IS NOT NULL"),
                {"id": self.session_id},
            )
            await connection.execute(
                text(
                    "INSERT INTO device_connections (id, tenant_id, user_id, session_id, opened_at, seen_at)"
                    " VALUES (:id, :tenant, :user, :device, now(), now())"
                ),
                {
                    "id": self.id,
                    "tenant": self.identity.tenant_id,
                    "user": self.identity.user_id,
                    "device": self.session_id,
                },
            )
            self.name = (
                await connection.execute(
                    text("SELECT device_name FROM device_sessions WHERE id = :id"), {"id": self.session_id}
                )
            ).scalar_one()
            await announce(connection, self.identity, event("device_changed", device_id=self.session_id))
        if replaced:
            for other in list(self.hub.connections.get(self.session_id, ())):
                if other is not self:
                    await other.close(CLOSE_REPLACED)

    async def initialize(self) -> bool:
        """MCP's handshake, as the instance is the client: whether the device is of a known kind."""
        answer_ = await self.request(
            "initialize",
            "initialize",
            {
                "protocolVersion": MCP_VERSION,
                "capabilities": {
                    "experimental": {"sibillo/device-protocol": {"version": self.protocol}},
                    # Paired devices deliver device events (DEV-010, ADR-0150).
                    **({"extensions": {EXTENSION: {}}} if self.kind == SERVICE_KIND else {}),
                },
                "clientInfo": {"name": "sibillo", "version": instance_version()},
            },
        )
        result: Any = answer_.get("result")
        info: Any = cast(dict[str, Any], result).get("serverInfo") if isinstance(result, dict) else None
        kind = cast(dict[str, Any], info).get("name") if isinstance(info, dict) else None
        # A device is of the kind its credential allows, and of no other (DEV-011, ADR-0148).
        if kind != self.kind:
            return False
        capabilities: Any = cast(dict[str, Any], result).get("capabilities")
        extensions: Any = (
            cast(dict[str, Any], capabilities).get("extensions") if isinstance(capabilities, dict) else None
        )
        self.events = self.kind == SERVICE_KIND and isinstance(extensions, dict) and EXTENSION in extensions
        await self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        listing = await self.request("tools/list", "tools/list", {})
        listed: Any = cast(dict[str, Any], listing.get("result") or {}).get("tools")
        names = {
            str(cast(dict[str, Any], tool).get("name"))
            for tool in (cast(list[Any], listed) if isinstance(listed, list) else [])
            if isinstance(tool, dict)
        }
        # Only Sibillo's own tools of the kind, never what the device says of them (DEV-004); kept by the names
        # the model is offered.
        tools = sorted(name for name, tool in TOOLS_OF_KIND[self.kind].items() if tool.device_name in names)
        async with transaction(self.engine, self.identity) as connection:
            await connection.execute(
                text("UPDATE device_sessions SET device_tools = CAST(:tools AS text[]) WHERE id = :id"),
                {"tools": tools, "id": self.session_id},
            )
            await announce(connection, self.identity, event("device_changed", device_id=self.session_id))
        return True

    # Device events (DEV-010, ADR-0150).

    def want_events(self) -> None:
        """Ask the device for its events, now or as soon as the asking under way ends."""
        self._events_wanted = True
        if not self._events_running:
            self._events_running = True
            self.spawn(self._poll_events())

    async def _poll_events(self) -> None:
        """Ask for the device's events after the stored cursor, one poll at a time, until an answer holds none."""
        try:
            while self._events_wanted and not self.closed:
                self._events_wanted = False
                cursor = await stored_cursor(self.engine, self.identity)
                while not self.closed:
                    answer_ = await self.request(
                        f"events-{uuid7()}",
                        "events/poll",
                        {"name": EVENT_TYPE, "arguments": {}, "cursor": cursor, "maxEvents": MAX_EVENTS},
                    )
                    result: Any = answer_.get("result")
                    if not isinstance(result, dict):
                        break
                    events, next_cursor, count = checked_events(cast(dict[str, Any], result))
                    await record(self.engine, self.identity, self.name, events, next_cursor)
                    # Again while there were events: the new cursor tells the device it may remove them.
                    if count == 0 or next_cursor is None or next_cursor == cursor:
                        break
                    cursor = next_cursor
        except Exception:
            logger.warning("the device events of a device could not be received", exc_info=True)
        finally:
            self._events_running = False

    async def report(self, params: Any) -> None:
        """Keep the latest status, and refresh the connection (DEV-006)."""
        found = _status(params)
        loop = asyncio.get_running_loop()
        self.last_status = loop.time()
        announcing = loop.time() - self.last_announced >= ANNOUNCE_SECONDS
        async with transaction(self.engine, self.identity) as connection:
            await connection.execute(
                text(
                    "UPDATE device_sessions SET device_status = CAST(:status AS jsonb), status_at = now()"
                    " WHERE id = :id"
                ),
                {"status": json.dumps(found), "id": self.session_id},
            )
            await connection.execute(
                text("UPDATE device_connections SET seen_at = now() WHERE id = :id AND closed_at IS NULL"),
                {"id": self.id},
            )
            if announcing:
                await announce(connection, self.identity, event("device_changed", device_id=self.session_id))
        if announcing:
            self.last_announced = loop.time()

    async def check(self) -> None:
        """Close the connection if its session ended, it was replaced, or its status is late (DEV-002, DEV-011)."""
        async with transaction(self.engine, self.identity) as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT s.revoked_at IS NULL AND s.expires_at > now() AS valid,"
                        " (SELECT c.closed_at IS NOT NULL FROM device_connections c WHERE c.id = :connection)"
                        " AS replaced FROM device_sessions s WHERE s.id = :id"
                    ),
                    {"id": self.session_id, "connection": self.id},
                )
            ).one_or_none()
        if row is None or not row.valid:
            await self.close(CLOSE_REVOKED)
        elif row.replaced:
            await self.close(CLOSE_REPLACED)
        elif asyncio.get_running_loop().time() - self.last_status > STALE_SECONDS:
            await self.close(CLOSE_LATE)

    async def watchdog(self) -> None:
        while not self.closed:
            await asyncio.sleep(CHECK_SECONDS)
            with contextlib.suppress(Exception):
                await self.check()

    def changed(self, change: dict[str, Any]) -> None:
        """A change of the user: a call for this device, or a change of the device (ADR-0147)."""
        if change.get("device_id") != str(self.session_id) or self.closed:
            return
        if change.get("type") == "device_call" and self.ready:
            self.spawn(self.deliver())
        elif change.get("type") == "device_changed":
            self.spawn(self.check())

    async def finish(self) -> None:
        self.closed = True
        for task in list(self._tasks):
            task.cancel()
        with contextlib.suppress(Exception):
            async with transaction(self.engine, self.identity) as connection:
                await connection.execute(
                    text("UPDATE device_connections SET closed_at = now() WHERE id = :id AND closed_at IS NULL"),
                    {"id": self.id},
                )
                await announce(connection, self.identity, event("device_changed", device_id=self.session_id))

    # Calls.

    async def deliver(self) -> None:
        """Send the device each call that waits for it and was not sent on this connection (DEV-005)."""
        async with self._delivering:
            async with transaction(self.engine, self.identity) as connection:
                rows = (
                    await connection.execute(
                        text(
                            "UPDATE device_calls SET sent_connection_id = :connection WHERE session_id = :device"
                            " AND status = 'pending' AND sent_connection_id IS DISTINCT FROM :connection"
                            " RETURNING tool_call_id, tool, arguments, created_at"
                        ),
                        {"device": self.session_id, "connection": self.id},
                    )
                ).all()
            for row in sorted(rows, key=lambda r: r.created_at):
                defined = TOOLS_OF_KIND[self.kind].get(row.tool)
                await self.send(
                    {
                        "jsonrpc": "2.0",
                        "id": f"{DEVICE_PREFIX}{row.tool_call_id}",
                        "method": "tools/call",
                        "params": {
                            "name": defined.device_name if defined is not None else row.tool,
                            "arguments": row.arguments or {},
                        },
                    }
                )

    async def answered(self, tool_call_id: str, result: dict[str, Any]) -> None:
        """A device's result: kept only for a pending call sent on this connection, the first time (DEV-005)."""
        async with self._results:
            async with transaction(self.engine, self.identity) as connection:
                row = (
                    await connection.execute(
                        text(
                            "SELECT id, conversation_id, run_id, tool_call_id, tool FROM device_calls"
                            " WHERE session_id = :device AND tool_call_id = :call AND status = 'pending'"
                            " AND sent_connection_id = :connection"
                        ),
                        {"device": self.session_id, "call": tool_call_id, "connection": self.id},
                    )
                ).one_or_none()
            if row is None:
                return
            call = _Call(row.id, row.conversation_id, row.run_id, row.tool_call_id, row.tool)
            told = await self.result_for(call, result)
            async with transaction(self.engine, self.identity) as connection:
                kept = (
                    await connection.execute(
                        text(
                            "UPDATE device_calls SET status = 'answered', result = CAST(:result AS jsonb),"
                            " answered_at = now() WHERE id = :id AND status = 'pending'"
                            " AND sent_connection_id = :connection RETURNING id"
                        ),
                        {"id": call.id, "result": json.dumps(told), "connection": self.id},
                    )
                ).one_or_none()
            if kept is not None:
                await self.hub.continue_run(self.identity, call.conversation_id, call.run_id)

    async def result_for(self, call: _Call, result: dict[str, Any]) -> str:
        """What the model receives of a device's result: checked, bounded, files kept in the workspace (DEV-008)."""
        name = self.name
        if result.get("isError") is True:
            return f"The device {name} answered that the call did not run: {_text_of(result) or 'declined'}"
        if self.kind == SERVICE_KIND:
            return _service_result(result, name)
        if call.tool == "current_location":
            return _location(result, name)
        limit = self.hub.upload_limit
        if call.tool == "take_photo":
            image = _first(result, "image")
            if image is None or image.get("mimeType") not in PHOTO_TYPES:
                return "The device's answer carried no photo."
            data = _decoded(image.get("data"), limit)
            if isinstance(data, str):
                return data
            taken = datetime.datetime.now(datetime.UTC)
            file_name = f"photo-{taken:%Y%m%d-%H%M%S}.{PHOTO_TYPES[str(image['mimeType'])]}"
            path = await self._save(call, file_name, data)
            return f"The photo taken with the device {name} is saved at {path} ({len(data)} bytes)."
        if call.tool == "pick_file":
            resource = _first(result, "resource")
            raw: Any = resource.get("resource") if resource is not None else None
            picked = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
            data = _decoded(picked.get("blob"), limit)
            if isinstance(data, str):
                return data
            uri = str(picked.get("uri", ""))
            file_name = unquote(urlsplit(uri).path.rsplit("/", 1)[-1])[:255] or "file"
            path = await self._save(call, file_name, data)
            return f"The user picked a file on the device {name}, saved at {path} ({len(data)} bytes)."
        return "The device's answer could not be read."

    async def _save(self, call: _Call, file_name: str, data: bytes) -> str:
        try:
            return await save_upload(self.hub.configuration, self.identity, call.conversation_id, file_name, data)
        except errors.ApiError as error:
            logger.warning("a device's file could not be kept: %s", error.code)
            return "(not kept: the workspace refused the file)"


class DeviceHub:
    """The device connections of one API process."""

    def __init__(self, engine: AsyncEngine, durable: Any, listener: Listener, configuration: Any) -> None:
        self.engine = engine
        self.durable = durable
        self.listener = listener
        self.configuration = configuration
        self.connections: dict[uuid.UUID, set[DeviceConnection]] = {}

    @property
    def upload_limit(self) -> int:
        return int(self.configuration.upload_max_mb) * 1024 * 1024

    async def _identify(self, websocket: WebSocket) -> tuple[Identity, str] | JSONResponse:
        """Who the handshake is, and the kind of device it may be; or why it is refused (DEV-011, ADR-0148)."""
        authorization = websocket.headers.get("authorization")
        if authorization is not None:
            # A device credential, alone, whatever the origin and the cookies: a browser cannot send one.
            scheme, _, credential = authorization.partition(" ")
            identity = await _authenticated_device(self.engine, credential) if scheme.lower() == "bearer" else None
            if identity is None:
                return _problem(401, "auth.unauthenticated", "Authentication required")
            return identity, SERVICE_KIND
        public_origin = self.configuration.public_origin
        if public_origin is None or websocket.headers.get("origin") != public_origin:
            return _problem(403, "device.origin_refused", "The device connection must come from the instance's origin")
        identity = await _authenticated(self.engine, websocket.cookies.get(SESSION_COOKIE))
        if identity is None:
            return _problem(401, "auth.unauthenticated", "Authentication required")
        return identity, WEB_KIND

    async def _protocol(self, websocket: WebSocket, identity: Identity) -> int | JSONResponse:
        """The device protocol version to use, or why the handshake is refused (DEV-014, ADR-0148)."""
        given = websocket.headers.get(PROTOCOLS_HEADER)
        if given is None:
            # The web app, served by the instance, speaks its version.
            return PROTOCOLS[1]
        match = PROTOCOLS_RANGE.match(given)
        if match is None or int(match.group(1)) > int(match.group(2)) or int(match.group(1)) < 1:
            return _problem(422, "request.validation_failed", "Sibillo-Device-Protocols is <min>-<max>")
        low, high = int(match.group(1)), int(match.group(2))
        chosen = common_protocol(low, high)
        if chosen is not None:
            return chosen
        async with transaction(self.engine, identity) as connection:
            await connection.execute(
                text("UPDATE device_sessions SET needs_update = :side WHERE id = :id"),
                {"side": needs_update(high), "id": identity.session_id},
            )
            await announce(connection, identity, event("device_changed", device_id=identity.session_id))
        return _problem(409, "device.protocol_unsupported", "Unsupported device protocol", **protocol_problem())

    async def serve(self, websocket: WebSocket) -> None:
        identified = await self._identify(websocket)
        if isinstance(identified, JSONResponse):
            await websocket.send_denial_response(identified)
            return
        identity, kind = identified
        requested: list[str] = list(websocket.scope.get("subprotocols") or [])
        if SUBPROTOCOL not in requested:
            await websocket.send_denial_response(
                _problem(422, "request.validation_failed", "The device protocol is offered as the subprotocol mcp")
            )
            return
        protocol = await self._protocol(websocket, identity)
        if isinstance(protocol, JSONResponse):
            await websocket.send_denial_response(protocol)
            return
        await websocket.accept(
            subprotocol=SUBPROTOCOL,
            headers=[
                (b"sibillo-device-protocol", str(protocol).encode()),
                (b"sibillo-device-protocols", f"{PROTOCOLS[0]}-{PROTOCOLS[1]}".encode()),
                (b"sibillo-version", instance_version().encode()),
            ],
        )
        device = DeviceConnection(websocket, identity, self, kind=kind, protocol=protocol)
        reading = asyncio.create_task(device.read())
        try:
            # The handshake comes first: a device counts as online only once its tools are known (DEV-002).
            try:
                known = await device.initialize()
            except TimeoutError:
                known = False
            if not known:
                await device.close(CLOSE_UNKNOWN_KIND)
                return
            await device.open()
            self.connections.setdefault(device.session_id, set()).add(device)
            stop_watching = self.listener.watch(identity, device.changed)
            watching = asyncio.create_task(device.watchdog())
            try:
                device.ready = True
                device.last_status = asyncio.get_running_loop().time()
                if device.events:
                    # What the device queued while it was offline arrives first (DEV-010).
                    device.want_events()
                await device.deliver()
                await reading
            finally:
                stop_watching()
                watching.cancel()
                self.connections.get(device.session_id, set()).discard(device)
                await device.finish()
        finally:
            reading.cancel()
            await device.close(CLOSE_GOING_AWAY)

    async def close_all(self) -> None:
        for devices in list(self.connections.values()):
            for device in list(devices):
                await device.close(CLOSE_GOING_AWAY)

    async def continue_run(self, identity: Identity, conversation_id: uuid.UUID, run_id: uuid.UUID) -> None:
        """Start the resume run once every interrupt of the run is a device call that its device answered."""
        # Imported here: `runs` imports what imports this module's neighbours.
        from sibillo_server.runs import create_run, enqueue, fail_unqueued

        resume_id = uuid7()
        try:
            async with transaction(self.engine, identity) as connection:
                conversation = await find_conversation(connection, conversation_id, lock=True)
                if conversation.active_run_id != run_id or conversation.pending_interrupts is None:
                    return
                requests = REQUESTS.validate_python(conversation.pending_interrupts)
                if requests.approvals or any(device_call_of(requests, c) is None for c in requests.calls):
                    # The user answers the rest, and their answer brings the device's result (DEV-005).
                    return
                arrived = await arrived_results(connection, run_id)
                if any(call.tool_call_id not in arrived for call in requests.calls):
                    return
                answers = answer(conversation.pending_interrupts, [], conversation.approvals_expire_at, arrived)
                workflow_input = await create_run(connection, identity, conversation, run_id=resume_id, answers=answers)
        except errors.ApiError as error:
            logger.warning("the run a device's result continues could not start: %s", error.code)
            return
        try:
            await enqueue(self.durable, workflow_input)
        except Exception:
            logger.exception("the run a device's result continues could not be queued")
            await fail_unqueued(self.engine, identity, resume_id)


class DeviceEndpoint:
    """The device connection's endpoint, in front of the API's routes (ADR-0147)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "websocket" or scope["path"] != CONNECT_PATH:
            await self.app(scope, receive, send)
            return
        hub = scope["app"].state.devices
        if not isinstance(hub, DeviceHub):
            raise RuntimeError("the device connections are not started")
        await hub.serve(WebSocket(scope, receive, send))


# The user's devices.

DEVICES = (
    "SELECT s.id, s.device_name, s.device_status, s.status_at, s.kind, s.needs_update,"
    " max(c.seen_at) AS last_seen_at,"
    " coalesce(bool_or(c.closed_at IS NULL AND c.seen_at > now() - make_interval(secs => :stale)), false) AS online"
    " FROM device_sessions s LEFT JOIN device_connections c ON c.session_id = s.id"
    " WHERE s.revoked_at IS NULL AND s.expires_at > now()"
)


def _device(row: Any, identity: Identity) -> schemas.Device:
    reported: dict[str, Any] | None = None
    if row.device_status is not None:
        reported = {**cast(dict[str, Any], row.device_status), "reported_at": row.status_at}
    return schemas.Device(
        id=row.id,
        name=row.device_name,
        kind=row.kind,
        online=bool(row.online),
        last_seen_at=row.last_seen_at,
        status=reported,
        current=row.id == identity.session_id,
        needs_update=row.needs_update,
    )


async def device_of(connection: AsyncConnection, identity: Identity, device_id: uuid.UUID) -> schemas.Device:
    """One of the user's devices, as the list gives it."""
    row = (
        await connection.execute(
            text(f"{DEVICES} AND s.id = :id GROUP BY s.id"),
            {"stale": STALE_SECONDS, "id": device_id},
        )
    ).one_or_none()
    if row is None:
        raise errors.not_found()
    return _device(row, identity)


@router.get("/me/devices", response_model=schemas.DeviceList)
async def list_my_devices(identity: Authenticated, engine: Engine, request: Request) -> schemas.DeviceList:
    # Row-level security limits the rows to the user's own devices (TEN-006).
    async with transaction(engine, identity) as connection:
        rows = (
            await connection.execute(
                text(f"{DEVICES} GROUP BY s.id ORDER BY max(c.seen_at) DESC NULLS LAST, s.created_at"),
                {"stale": STALE_SECONDS},
            )
        ).all()
    return schemas.DeviceList(
        items=[_device(row, identity) for row in rows], connect_origin=request.app.state.configuration.public_origin
    )


@router.patch("/me/devices/{device_id}", response_model=schemas.Device)
async def rename_my_device(
    device_id: uuid.UUID, body: schemas.DeviceName, identity: Authenticated, engine: Engine
) -> schemas.Device:
    cleaned = body.name.strip()
    if not cleaned:
        raise errors.invalid("/name", "blank")
    async with transaction(engine, identity) as connection:
        renamed = await connection.execute(
            text(
                "UPDATE device_sessions SET device_name = :name WHERE id = :id AND revoked_at IS NULL"
                " AND expires_at > now()"
            ),
            {"name": cleaned, "id": device_id},
        )
        if renamed.rowcount == 0:
            raise errors.not_found()
        await announce(connection, identity, event("device_changed", device_id=device_id))
        return await device_of(connection, identity, device_id)


@router.delete("/me/devices/{device_id}", status_code=204, response_class=Response)
async def revoke_my_device(device_id: uuid.UUID, identity: Authenticated, engine: Engine) -> Response:
    """A paired device's credential ends, or a web app's session; its connection closes at once (DEV-001,
    DEV-011, ADR-0148)."""
    async with transaction(engine, identity) as connection:
        revoked = await connection.execute(
            text(
                "UPDATE device_sessions SET revoked_at = now() WHERE id = :id AND revoked_at IS NULL"
                " AND expires_at > now()"
            ),
            {"id": device_id},
        )
        if revoked.rowcount == 0:
            raise errors.not_found()
        await connection.execute(
            text("DELETE FROM notification_subscriptions WHERE device_session_id = :id"), {"id": device_id}
        )
        await announce(connection, identity, event("device_changed", device_id=device_id))
    return Response(status_code=204)


@router.get("/me/devices/{device_id}/connections", response_model=schemas.DeviceConnectionList)
async def list_my_device_connections(
    device_id: uuid.UUID, identity: Authenticated, engine: Engine
) -> schemas.DeviceConnectionList:
    async with transaction(engine, identity) as connection:
        await device_of(connection, identity, device_id)
        rows = (
            await connection.execute(
                text(
                    "SELECT id, opened_at, seen_at, CASE WHEN closed_at IS NULL AND seen_at <"
                    " now() - make_interval(secs => :stale) THEN seen_at ELSE closed_at END AS closed_at"
                    " FROM device_connections WHERE session_id = :id"
                    " AND coalesce(closed_at, seen_at) > now() - make_interval(days => :days)"
                    " ORDER BY opened_at DESC"
                ),
                {"id": device_id, "stale": STALE_SECONDS, "days": OFFERED_DAYS},
            )
        ).all()
    return schemas.DeviceConnectionList(
        items=[
            schemas.DeviceConnection(id=row.id, opened_at=row.opened_at, seen_at=row.seen_at, closed_at=row.closed_at)
            for row in rows
        ]
    )
