"""Device events on the instance: recorded once, firing the tasks of the device's owner, and kept for them to read
(DEV-010, DEV-015, DEV-016, ADR-0150).

The API process that holds a paired device's connection asks it for its
events with `events/poll` of the MCP Events extension (devices.py). This
module checks and bounds what an answer holds, and records, in one
transaction, each new event, the firing of every task with a trigger on the
device's events, what came of each, and the cursor that acknowledges them;
then it keeps the device's latest 100 events of the last 30 days.
"""

from __future__ import annotations

import datetime
import json
import uuid
from dataclasses import dataclass
from typing import Any, cast

from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sibillo_server import errors, schemas
from sibillo_server.auth import Authenticated, Engine
from sibillo_server.changes import announce, event
from sibillo_server.credentials import uuid7
from sibillo_server.database import Identity, transaction
from sibillo_server.tasks import firing_outcome

router = APIRouter()

EVENT_TYPE = "device_event"
EXTENSION = "io.modelcontextprotocol/events"
# How many events one poll asks for; the instance asks again while an answer is full.
MAX_EVENTS = 20
DESCRIPTION_CHARS = 200
DATA_BYTES = 64 * 1024
ACCOUNT_CHARS = 64
EVENT_ID_CHARS = 100
CURSOR_CHARS = 200
# What the instance keeps of a device's events (DEV-016).
KEPT_EVENTS = 100
KEPT_DAYS = 30
# The outcomes of a firing that the list of events shows (DEV-016).
SHOWN_OUTCOMES = ("fired", "paused", "over_limit")


@dataclass(frozen=True)
class DeviceEvent:
    """An event of an answer to `events/poll`, checked and bounded."""

    event_id: str
    description: str
    data: str
    account: str
    emitted_at: datetime.datetime


def _cut_bytes(value: str, limit: int) -> str:
    encoded = value.encode()
    if len(encoded) <= limit:
        return value
    return encoded[:limit].decode(errors="ignore")


def _cut_data(data: str) -> str:
    """The data within its bound: cut to its beginning and end when longer (AGT-014)."""
    if len(data.encode()) <= DATA_BYTES:
        return data
    head = _cut_bytes(data, DATA_BYTES * 3 // 4)
    tail = data[-(DATA_BYTES // 5) :]
    while len(tail.encode()) > DATA_BYTES // 5:
        tail = tail[1:]
    return f"{head}\n[cut by the instance]\n{tail}"


def _timestamp(value: Any) -> datetime.datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            parsed = None
        if parsed is not None:
            return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=datetime.UTC)
    return datetime.datetime.now(datetime.UTC)


def checked_events(answer: dict[str, Any]) -> tuple[list[DeviceEvent], str | None, int]:
    """The events of an answer, of the shape device-protocol.md gives, bounded; the answer's cursor; and how many
    events it held, the malformed included, so that the instance knows whether to ask again."""
    raw: Any = answer.get("events")
    items = cast(list[Any], raw) if isinstance(raw, list) else []
    found: list[DeviceEvent] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        given = cast(dict[str, Any], item)
        event_id, data = given.get("eventId"), given.get("data")
        if given.get("name") != EVENT_TYPE or not isinstance(event_id, str) or not event_id:
            continue
        if len(event_id) > EVENT_ID_CHARS or not isinstance(data, dict):
            continue
        fields = cast(dict[str, Any], data)
        description, content, account = fields.get("description"), fields.get("data", ""), fields.get("account")
        if not isinstance(description, str) or not description.strip() or not isinstance(content, str):
            continue
        found.append(
            DeviceEvent(
                event_id=event_id,
                description=" ".join(description.split())[:DESCRIPTION_CHARS],
                data=_cut_data(content),
                account=(account if isinstance(account, str) and account else "unknown")[:ACCOUNT_CHARS],
                emitted_at=_timestamp(given.get("timestamp")),
            )
        )
    cursor: Any = answer.get("cursor")
    kept_cursor = cursor if isinstance(cursor, str) and 0 < len(cursor) <= CURSOR_CHARS else None
    return found, kept_cursor, len(items)


async def stored_cursor(engine: AsyncEngine, identity: Identity) -> str | None:
    """The cursor the instance last recorded for the device of `identity`."""
    async with transaction(engine, identity) as connection:
        found: str | None = (
            await connection.execute(
                text("SELECT event_cursor FROM device_sessions WHERE id = :id"), {"id": identity.session_id}
            )
        ).scalar_one_or_none()
        return found


async def record(
    engine: AsyncEngine, identity: Identity, device_name: str, events: list[DeviceEvent], cursor: str | None
) -> None:
    """Record the events of one answer, fire the tasks that listen to the device, and keep the cursor."""
    async with transaction(engine, identity) as connection:
        device = identity.session_id
        listening = list(
            (
                await connection.execute(
                    text(
                        "SELECT g.id, g.task_id FROM task_triggers g WHERE g.kind = 'device_event'"
                        " AND g.device_id = :device ORDER BY g.created_at, g.id"
                    ),
                    {"device": device},
                )
            ).all()
        )
        for found in events:
            known = (
                await connection.execute(
                    text("SELECT 1 FROM device_events WHERE session_id = :device AND event_id = :event_id"),
                    {"device": device, "event_id": found.event_id},
                )
            ).one_or_none()
            if known is not None:
                # Answered again after a lost acknowledgment: recorded, and fired, already (DEV-010).
                continue
            outcomes = await _fire(connection, identity, listening, device_name, found)
            await connection.execute(
                text(
                    "INSERT INTO device_events (id, tenant_id, owner_id, session_id, event_id, description, data,"
                    " account, emitted_at, received_at, outcomes) VALUES (:id, :tenant, :owner, :device, :event_id,"
                    " :description, :data, :account, :emitted_at, clock_timestamp(), CAST(:outcomes AS jsonb))"
                    " ON CONFLICT (session_id, event_id) DO NOTHING"
                ),
                {
                    "id": uuid7(),
                    "tenant": identity.tenant_id,
                    "owner": identity.user_id,
                    "device": device,
                    "event_id": found.event_id,
                    "description": found.description,
                    "data": found.data,
                    "account": found.account,
                    "emitted_at": found.emitted_at,
                    "outcomes": json.dumps(outcomes),
                },
            )
        if cursor is not None:
            await connection.execute(
                text("UPDATE device_sessions SET event_cursor = :cursor WHERE id = :id"),
                {"cursor": cursor, "id": device},
            )
        if events:
            await _keep_latest(connection, device)
            await announce(connection, identity, event("device_changed", device_id=device))


async def _fire(
    connection: AsyncConnection, identity: Identity, listening: list[Any], device_name: str, found: DeviceEvent
) -> list[dict[str, str]]:
    """Fire every task with a trigger on the device's events, once per event: what came of each (DEV-015)."""
    outcomes: list[dict[str, str]] = []
    for trigger in listening:
        outcome = await firing_outcome(
            connection,
            identity,
            task_id=trigger.task_id,
            trigger_id=trigger.id,
            kind="device_event",
            fire_key=f"{trigger.id}:{found.event_id}",
            # Untrusted content, apart from the task's instructions (TSK-002, AGT-003).
            event={
                "device": device_name,
                "description": found.description,
                "data": found.data,
                "account": found.account,
                "emitted_at": found.emitted_at.isoformat(),
            },
        )
        if outcome in SHOWN_OUTCOMES:
            outcomes.append({"task_id": str(trigger.task_id), "outcome": outcome})
    return outcomes


async def _keep_latest(connection: AsyncConnection, device: uuid.UUID) -> None:
    """The device's events of the last 30 days, at most the latest 100 (DEV-016)."""
    await connection.execute(
        text(
            "DELETE FROM device_events WHERE session_id = :device"
            " AND (received_at < now() - make_interval(days => :days) OR id NOT IN (SELECT id FROM device_events"
            " WHERE session_id = :device ORDER BY received_at DESC, id DESC LIMIT :kept))"
        ),
        {"device": device, "days": KEPT_DAYS, "kept": KEPT_EVENTS},
    )


@router.get("/me/devices/{device_id}/events", response_model=schemas.DeviceEventList)
async def list_my_device_events(
    device_id: uuid.UUID, identity: Authenticated, engine: Engine
) -> schemas.DeviceEventList:
    """The device events one of the user's devices delivered, newest first (DEV-016)."""
    async with transaction(engine, identity) as connection:
        device = (
            await connection.execute(
                text("SELECT 1 FROM device_sessions WHERE id = :id AND revoked_at IS NULL"), {"id": device_id}
            )
        ).one_or_none()
        if device is None:
            raise errors.not_found()
        rows = (
            await connection.execute(
                text(
                    "SELECT id, description, data, account, emitted_at, received_at, outcomes FROM device_events"
                    " WHERE session_id = :device AND received_at >= now() - make_interval(days => :days)"
                    " ORDER BY received_at DESC, id DESC LIMIT :kept"
                ),
                {"device": device_id, "days": KEPT_DAYS, "kept": KEPT_EVENTS},
            )
        ).all()
        names = {
            str(row.id): row.name
            for row in await connection.execute(
                text("SELECT id, name FROM tasks WHERE id = ANY(CAST(:ids AS uuid[]))"),
                {"ids": sorted({str(o["task_id"]) for row in rows for o in row.outcomes})},
            )
        }
    return schemas.DeviceEventList(
        items=[
            schemas.DeviceEvent(
                id=row.id,
                description=row.description,
                data=row.data,
                account=row.account,
                emitted_at=row.emitted_at,
                received_at=row.received_at,
                outcomes=[
                    schemas.DeviceEventOutcome(
                        task_id=uuid.UUID(str(item["task_id"])),
                        task_name=names.get(str(item["task_id"])),
                        outcome=item["outcome"],
                    )
                    for item in row.outcomes
                ],
            )
            for row in rows
        ]
    )
