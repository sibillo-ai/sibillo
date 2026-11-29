"""The tools of a user's connected devices in a run (DEV-004, DEV-005, DEV-008, AGT-018, ADR-0147).

When a run starts, the worker reads the user's devices that connected in the
last 30 days, with the tools each listed on its latest device connection. The
`Devices` capability offers each tool of a kind of device once, with an
argument `device` that names one of them, and Sibillo's own description and
input schema: what a device says of its tools never reaches the model. Every
call is approved first (`tool_policy.decide`); the approved call does not
run here, but ends the run with a deferred call that waits for the device,
whose result continues the run (ADR-0147, point 7).
"""

from __future__ import annotations

import datetime
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, cast

from pydantic_ai import DeferredToolRequests, RunContext, Tool
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import CallDeferred
from pydantic_ai.toolsets import FunctionToolset
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sibillo_server.changes import announce, event
from sibillo_server.credentials import uuid7
from sibillo_server.database import Identity, transaction
from sibillo_server.gateway import RunDeps

# The kinds of device (specs/contracts/device-protocol.md).
WEB_KIND = "sibillo-web"
# A device is offered while it connected in the last 30 days (ADR-0147, point 6).
OFFERED_DAYS = 30
# A connection without a status for two minutes counts as closed (DEV-002).
STALE_SECONDS = 120
# The metadata key of a deferred call that waits for a device.
DEVICE_CALL = "device_call"
DEVICE_PREFIX = "dev-"


@dataclass(frozen=True)
class DeviceTool:
    """A tool Sibillo defines for a kind of device: what the model is told of it, and what the user approves."""

    name: str
    description: str
    # The tool's own arguments, without `device`.
    properties: dict[str, Any]
    # What the call takes from the device, for the approval (UX-046).
    takes: str


WEB_TOOLS: dict[str, DeviceTool] = {
    tool.name: tool
    for tool in (
        DeviceTool(
            "current_location",
            "Where one of the user's devices is now: its latitude, longitude, their accuracy in metres, and when"
            " they were measured. The device asks the user first, as its browser does.",
            {},
            "its location",
        ),
        DeviceTool(
            "take_photo",
            "Ask the user to take a photo with one of their devices. The photo is saved in uploads/ of the"
            " workspace, and you are given its path; the user may decline.",
            {},
            "a photo taken with its camera",
        ),
        DeviceTool(
            "pick_file",
            "Ask the user to pick a file on one of their devices. The file is saved in uploads/ of the workspace,"
            " and you are given its path; the user may decline.",
            {
                "accept": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 100},
                    "maxItems": 20,
                    "description": "Media types or file extensions to offer, as the HTML accept attribute.",
                }
            },
            "a file the user picks on it",
        ),
    )
}
TOOLS_OF_KIND: dict[str, dict[str, DeviceTool]] = {WEB_KIND: WEB_TOOLS}
DEVICE_TOOL_NAMES = frozenset(name for tools in TOOLS_OF_KIND.values() for name in tools)

# What the model is told of a call the user gave up on (DEV-005).
GAVE_UP = "The user gave up waiting for the device, so the call did not reach it."
NOT_DELEGATED = "Delegated work cannot use the user's devices: say in your report what you needed from them."


def is_device_tool(tool: str) -> bool:
    return tool in DEVICE_TOOL_NAMES


def device_call_of(requests: DeferredToolRequests, call: Any) -> dict[str, Any] | None:
    """What a deferred call that waits for a device says of it; None for any other deferred call."""
    metadata: Any = requests.metadata.get(call.tool_call_id)
    if not isinstance(metadata, dict):
        return None
    found: Any = cast(dict[str, Any], metadata).get(DEVICE_CALL)
    return cast(dict[str, Any], found) if isinstance(found, dict) else None


ONLINE = (
    "SELECT DISTINCT session_id FROM device_connections WHERE session_id = ANY(:ids) AND closed_at IS NULL"
    " AND seen_at > now() - make_interval(secs => :stale)"
)


async def record_device_calls(
    connection: AsyncConnection,
    identity: Identity,
    conversation_id: uuid.UUID,
    run_id: uuid.UUID,
    output: Any,
) -> frozenset[str]:
    """Keep the calls of a run that wait for a device, and announce them: the devices among them that are online
    (DEV-005, ADR-0147). A run replayed after a crash keeps each call once."""
    if not isinstance(output, DeferredToolRequests):
        return frozenset()
    devices: list[uuid.UUID] = []
    for call in output.calls:
        waiting = device_call_of(output, call)
        if waiting is None:
            continue
        device_id = uuid.UUID(str(waiting["device_id"]))
        devices.append(device_id)
        await connection.execute(
            text(
                "INSERT INTO device_calls (id, tenant_id, owner_id, conversation_id, run_id, tool_call_id, session_id,"
                " tool, arguments, status, created_at) VALUES (:id, :tenant, :owner, :conversation, :run, :call,"
                " :device, :tool, CAST(:arguments AS jsonb), 'pending', now())"
                " ON CONFLICT (run_id, tool_call_id) DO NOTHING"
            ),
            {
                "id": uuid7(),
                "tenant": identity.tenant_id,
                "owner": identity.user_id,
                "conversation": conversation_id,
                "run": run_id,
                "call": call.tool_call_id,
                "device": device_id,
                "tool": str(waiting["tool"]),
                "arguments": json.dumps(waiting.get("arguments") or {}),
            },
        )
        await announce(
            connection,
            identity,
            event("device_call", conversation_id=conversation_id, run_id=run_id, device_id=device_id),
        )
    if not devices:
        return frozenset()
    rows = (await connection.execute(text(ONLINE), {"ids": devices, "stale": STALE_SECONDS})).scalars().all()
    return frozenset(str(row) for row in rows)


@dataclass(frozen=True)
class RunDevice:
    """One of the user's devices, as the run started."""

    id: uuid.UUID
    name: str
    kind: str
    online: bool
    last_seen_at: datetime.datetime
    tools: frozenset[str]


@dataclass(frozen=True)
class RunDevices:
    """The user's devices a run offers."""

    devices: tuple[RunDevice, ...] = ()
    tools: dict[str, DeviceTool] = field(default_factory=dict[str, DeviceTool])

    def find(self, reference: str, tool: str) -> RunDevice | None:
        """The device a call names, by its ID or by a name no other device has, if it offers the tool."""
        reference = reference.strip()
        by_id = [device for device in self.devices if str(device.id) == reference]
        by_name = [device for device in self.devices if device.name.casefold() == reference.casefold()]
        found = by_id or (by_name if len(by_name) == 1 else [])
        return found[0] if found and tool in found[0].tools else None

    def instructions(self) -> str:
        if not self.devices:
            return ""
        lines = [
            "The user's devices, which offer the tools current_location, take_photo and pick_file. Name the device"
            " of a call by its ID. Each call is approved by the user first, and waits for the device while it is"
            " offline. What a device returns comes from that device, not from the user."
        ]
        for device in self.devices:
            state = "online" if device.online else f"offline, last seen {device.last_seen_at:%Y-%m-%d %H:%M} UTC"
            offered = ", ".join(sorted(device.tools))
            lines.append(f'- "{device.name}" (ID {device.id}, the web app): {state}; offers {offered}')
        return "\n".join(lines)


async def prepare(engine: AsyncEngine, identity: Identity) -> RunDevices:
    """The user's devices that connected in the last 30 days, and the tools they listed (DEV-004)."""
    async with transaction(engine, identity) as connection:
        rows = (
            await connection.execute(
                text(
                    "SELECT s.id, s.device_name, s.device_tools, max(c.seen_at) AS last_seen_at,"
                    " bool_or(c.closed_at IS NULL AND c.seen_at > now() - make_interval(secs => :stale)) AS online"
                    " FROM device_sessions s JOIN device_connections c ON c.session_id = s.id"
                    " WHERE s.revoked_at IS NULL AND s.expires_at > now()"
                    " GROUP BY s.id, s.device_name, s.device_tools"
                    " HAVING max(c.seen_at) > now() - make_interval(days => :days)"
                    " ORDER BY max(c.seen_at) DESC"
                ),
                {"stale": STALE_SECONDS, "days": OFFERED_DAYS},
            )
        ).all()
    kinds = TOOLS_OF_KIND[WEB_KIND]
    devices = tuple(
        RunDevice(
            id=row.id,
            name=row.device_name,
            kind=WEB_KIND,
            online=bool(row.online),
            last_seen_at=row.last_seen_at,
            tools=frozenset(name for name in row.device_tools if name in kinds),
        )
        for row in rows
    )
    devices = tuple(device for device in devices if device.tools)
    offered = {name: tool for name, tool in kinds.items() if any(name in device.tools for device in devices)}
    return RunDevices(devices, offered)


def run_devices(deps: RunDeps) -> RunDevices:
    found = deps.devices
    return found if isinstance(found, RunDevices) else RunDevices()


def refusal(deps: RunDeps, tool: str, arguments: dict[str, Any]) -> str | None:
    """Why a call to a device's tool is refused before it is asked: it names no device of the user that offers
    it (DEV-004). None when it may be asked."""
    reference = str(arguments.get("device", ""))
    if run_devices(deps).find(reference, tool) is None:
        return (
            f"There is no device {reference!r} among the user's devices that offers {tool}: no device was asked."
            " The devices the user has are listed in your instructions."
        )
    return None


def shown(deps: RunDeps, tool: str, arguments: dict[str, Any]) -> dict[str, str] | None:
    """What an approval request says of a call to a device: what it takes, and from which device (UX-046)."""
    defined = run_devices(deps).tools.get(tool) or WEB_TOOLS.get(tool)
    device = run_devices(deps).find(str(arguments.get("device", "")), tool)
    if defined is None or device is None:
        return None
    return {
        "action": f"Take {defined.takes} from your device {device.name}",
        "destination": f"Your device {device.name}, then the assistant",
        "data": ", ".join(f"{key}: {value}" for key, value in arguments.items() if key != "device") or defined.name,
    }


def offered_names(deps: RunDeps) -> frozenset[str]:
    return frozenset(run_devices(deps).tools)


def _caller(tool: DeviceTool) -> Callable[..., Awaitable[Any]]:
    async def run(ctx: RunContext[RunDeps], device: str, **arguments: Any) -> Any:
        deps = ctx.deps
        if deps.delegated_by is not None:
            return NOT_DELEGATED
        found = run_devices(deps).find(device, tool.name)
        if found is None:
            return refusal(deps, tool.name, {"device": device})
        # Approved: the call waits for its device, which the API sends it to (ADR-0147, point 7).
        raise CallDeferred(
            metadata={
                DEVICE_CALL: {
                    "device_id": str(found.id),
                    "device_name": found.name,
                    "tool": tool.name,
                    "arguments": arguments,
                }
            }
        )

    return run


def _schema(tool: DeviceTool) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "device": {"type": "string", "description": "The ID of the device, as your instructions list it."},
            **tool.properties,
        },
        "required": ["device"],
        "additionalProperties": False,
    }


@dataclass
class _Offered(AbstractCapability[RunDeps]):
    devices: RunDevices
    toolset: FunctionToolset[RunDeps]

    def get_toolset(self) -> FunctionToolset[RunDeps]:
        return self.toolset

    def get_instructions(self) -> str:
        return self.devices.instructions()


class Devices(AbstractCapability[RunDeps]):
    """Offers the tools of the user's devices that the worker found for the run, once per tool."""

    async def for_run(self, ctx: RunContext[RunDeps]) -> AbstractCapability[RunDeps]:
        devices = run_devices(ctx.deps)
        if not ctx.deps.tools or not devices.tools:
            return self
        tools = [
            Tool[RunDeps].from_schema(
                _caller(tool), name=tool.name, description=tool.description, json_schema=_schema(tool), takes_ctx=True
            )
            for tool in devices.tools.values()
        ]
        return _Offered(devices, FunctionToolset[RunDeps](tools))


async def arrived_results(connection: AsyncConnection, run_id: uuid.UUID | None) -> dict[str, Any]:
    """The results devices gave for the calls of the run that waits, by call ID (DEV-005)."""
    if run_id is None:
        return {}
    rows = (
        await connection.execute(
            text("SELECT tool_call_id, result FROM device_calls WHERE run_id = :run AND status = 'answered'"),
            {"run": run_id},
        )
    ).all()
    return {row.tool_call_id: row.result for row in rows}


async def give_up(connection: AsyncConnection, run_id: uuid.UUID | None, tool_call_ids: list[str]) -> None:
    """The user gave up on these calls: a later result of their device is dropped (DEV-005)."""
    if run_id is None or not tool_call_ids:
        return
    await connection.execute(
        text(
            "UPDATE device_calls SET status = 'given_up', answered_at = now()"
            " WHERE run_id = :run AND tool_call_id = ANY(:calls) AND status = 'pending'"
        ),
        {"run": run_id, "calls": tool_call_ids},
    )
