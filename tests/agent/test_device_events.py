"""Device events on the instance: polled over the device connection, recorded once, firing the tasks of the
device's owner, and listed (DEV-010, DEV-015, DEV-016, TSK-002, TSK-005, TSK-009, ADR-0150).

The test plays the device service's side of the device protocol with the
device credential of a pairing (tests/support/devices.py): the fake device
declares the MCP Events extension, queues events, announces them and answers
`events/poll` as device-protocol.md says.
"""

from __future__ import annotations

import datetime
import secrets
import time
import uuid
from typing import Any

import pytest

from tests.support.accounts import assert_problem, body
from tests.support.approvals import fresh_query, internet_request, search
from tests.support.database import Database
from tests.support.devices import (
    EVENTS_EXTENSION,
    SERVICE_STATUS,
    SERVICE_TOOLS,
    FakeDevice,
    device_event,
    device_events,
    device_named,
    wait_until,
)
from tests.support.fixtures import HarnessModel
from tests.support.households import Member, new_member
from tests.support.pairing import Paired, pair
from tests.support.runs import create_conversation, start_run, wait_for_run
from tests.support.server import Server
from tests.support.tasks import (
    arrange_done_firings,
    conversations_of,
    create_task,
    get_task,
    on_device,
    stays_quiet,
    task_request,
    try_create,
    update_task,
    wait_for_conversations,
    webhook,
)

ARRIVAL = 10


@pytest.fixture
def member(database: Database, server: Server, default_model: HarnessModel) -> Member:
    return new_member(database, server, default_model)


def _service(server: Server, member: Member, paired: Paired, **changes: Any) -> FakeDevice:
    arguments: dict[str, Any] = {
        "credential": paired.credential,
        "device_id": paired.device_id,
        "kind": "sibillo-device",
        "tools": [dict(tool) for tool in SERVICE_TOOLS],
        "status": dict(SERVICE_STATUS),
        "protocols": "1-1",
        "events": True,
    }
    return FakeDevice(server, member.token, **(arguments | changes))


def _listed(server: Server, member: Member, device_id: str, count: int) -> list[dict[str, Any]]:
    """The device's events, once there are `count` of them."""
    found: list[dict[str, Any]] = []

    def enough() -> bool:
        nonlocal found
        found = device_events(server, member.token, device_id)
        return len(found) >= count

    wait_until(enough, timeout=ARRIVAL)
    return found


def _reached_model(model: HarnessModel, text: str) -> bool:
    return any(text in "".join(request.user_texts()[-1:]) for request in model.endpoint.requests)


# Polling and recording (DEV-010).


@pytest.mark.spec("DEV-010")
def test_the_instance_declares_the_extension_and_polls_a_device_when_it_connects(
    server: Server, member: Member
) -> None:
    paired = pair(server, member.token)
    with _service(server, member, paired) as device:
        assert device.initialize_params["capabilities"]["extensions"] == {EVENTS_EXTENSION: {}}
        wait_until(lambda: bool(device.received_polls()))
        (poll,) = device.received_polls()
    assert poll == {"name": "device_event", "arguments": {}, "cursor": None, "maxEvents": 20}


@pytest.mark.spec("DEV-010")
def test_a_device_without_the_extension_is_never_polled(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    with _service(server, member, paired, events=False) as device:
        device.send({"jsonrpc": "2.0", "method": "notifications/sibillo/events"})
        time.sleep(2)
        assert device.received_polls() == []


@pytest.mark.spec("DEV-010", "DEV-016")
def test_announced_events_are_recorded_and_the_next_poll_starts_after_them(server: Server, member: Member) -> None:
    paired = pair(server, member.token, name="Garage NAS")
    with _service(server, member, paired) as device:
        wait_until(lambda: bool(device.received_polls()))
        failed = device_event("Nightly backup failed", "tar: /srv: Cannot open", account="backup")
        back = device_event("Backup retried", account="root")
        device.emit(failed, back)
        listed = _listed(server, member, paired.device_id, 2)
        device.emit(device_event("Third"))
        wait_until(lambda: any(poll["cursor"] == back["eventId"] for poll in device.received_polls()))
    newest, oldest = listed
    assert newest["description"] == "Backup retried"
    assert oldest["description"] == "Nightly backup failed"
    assert oldest["data"] == "tar: /srv: Cannot open"
    assert oldest["account"] == "backup"
    assert oldest["emitted_at"].startswith("2026-11-30T03:00:00")
    assert oldest["received_at"]
    # No task listens: recorded all the same.
    assert oldest["outcomes"] == []


@pytest.mark.spec("DEV-010")
def test_the_instance_polls_again_while_an_answer_is_full(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    with _service(server, member, paired) as device:
        wait_until(lambda: bool(device.received_polls()))
        device.emit(*[device_event(f"event {n}") for n in range(45)])
        listed = _listed(server, member, paired.device_id, 45)
    assert len(listed) == 45
    assert listed[0]["description"] == "event 44"


@pytest.mark.spec("DEV-010")
def test_the_cursor_is_kept_across_connections(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    # Event IDs grow in the order of emission, as a device service makes them.
    first = device_event("First")
    last = device_event("Last of the first connection")
    with _service(server, member, paired) as device:
        wait_until(lambda: bool(device.received_polls()))
        device.emit(first, last)
        _listed(server, member, paired.device_id, 2)
    with _service(server, member, paired) as again:
        wait_until(lambda: bool(again.received_polls()))
        assert again.received_polls()[0]["cursor"] == last["eventId"]


@pytest.mark.spec("DEV-010", "DEV-015")
def test_an_event_answered_again_is_recorded_and_fires_its_task_once(
    server: Server, member: Member, database: Database
) -> None:
    paired = pair(server, member.token)
    task = create_task(server, member.token, triggers=[on_device(paired.device_id)])
    # A device that lost the acknowledgment answers every event it holds, every time.
    with _service(server, member, paired, forget=True) as device:
        wait_until(lambda: bool(device.received_polls()))
        device.emit(device_event("Only once"))
        _listed(server, member, paired.device_id, 1)
        device.emit(announce=True)
        wait_until(lambda: len(device.received_polls()) >= 3)
        wait_for_conversations(server, member.token, task["id"])
    assert len(device_events(server, member.token, paired.device_id)) == 1
    stays_quiet(server, member.token, task["id"], count=1)


@pytest.mark.spec("DEV-010", "AGT-014", "AGT-003")
def test_long_descriptions_and_data_are_cut_and_malformed_events_are_dropped(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    long_event = device_event("d" * 500, "x" * (100 * 1024))
    malformed = device_event("ignored")
    malformed["data"] = "not an object"
    no_description = device_event("ignored")
    del no_description["data"]["description"]
    with _service(server, member, paired) as device:
        wait_until(lambda: bool(device.received_polls()))
        device.emit(malformed, no_description, long_event, device_event("After them"))
        listed = _listed(server, member, paired.device_id, 2)
        time.sleep(1)
    assert [event["description"] for event in device_events(server, member.token, paired.device_id)] == [
        "After them",
        "d" * 200,
    ]
    assert len(listed[-1]["data"].encode()) <= 64 * 1024


# Tasks fired by a device's events (DEV-015).


@pytest.mark.spec("DEV-015", "TSK-002", "AGT-003")
def test_an_event_fires_the_listening_task_with_the_event_as_untrusted_content(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    paired = pair(server, member.token, name="Garage NAS")
    task = create_task(server, member.token, "Tell me what went wrong.", triggers=[on_device(paired.device_id)])
    marker = f"No space left on device {secrets.token_hex(4)}"
    with _service(server, member, paired) as device:
        wait_until(lambda: bool(device.received_polls()))
        device.emit(device_event("Nightly backup failed", marker, account="backup"))
        (item,) = wait_for_conversations(server, member.token, task["id"])
    assert item["trigger_kind"] == "device_event"
    assert _reached_model(default_model, marker)
    assert _reached_model(default_model, "Nightly backup failed")
    assert _reached_model(default_model, "Garage NAS")
    assert _reached_model(default_model, "backup")
    (event,) = device_events(server, member.token, paired.device_id)
    assert event["outcomes"] == [{"task_id": task["id"], "task_name": task["name"], "outcome": "fired"}]
    # The event is untrusted content: a later request for internet access says so (AGT-003).
    run_id, events = start_run(server, member.token, item["conversation_id"], search(fresh_query()))
    assert wait_for_run(server, member.token, run_id)["status"] == "interrupted"
    assert internet_request(events)["metadata"]["internet_access"]["untrusted_content"] is True


@pytest.mark.spec("DEV-015", "DEV-016", "TSK-009")
def test_every_listening_task_fires_unless_paused_or_over_its_limit(
    server: Server, member: Member, database: Database
) -> None:
    paired = pair(server, member.token)
    listening = create_task(server, member.token, triggers=[on_device(paired.device_id)])
    paused = create_task(server, member.token, triggers=[on_device(paired.device_id)])
    update_task(server, member.token, paused["id"], paused=True)
    busy = create_task(server, member.token, triggers=[on_device(paired.device_id)])
    arrange_done_firings(database, busy["id"], 10)
    with _service(server, member, paired) as device:
        wait_until(lambda: bool(device.received_polls()))
        device.emit(device_event("Something happened"))
        wait_for_conversations(server, member.token, listening["id"])
    (event,) = device_events(server, member.token, paired.device_id)
    outcomes = {item["task_id"]: item["outcome"] for item in event["outcomes"]}
    assert outcomes == {listening["id"]: "fired", paused["id"]: "paused", busy["id"]: "over_limit"}
    assert conversations_of(server, member.token, paused["id"]) == []
    assert get_task(server, member.token, busy["id"])["skipped"]["count"] >= 1


@pytest.mark.spec("DEV-015", "TEN-007")
def test_only_the_owner_may_choose_a_device_and_only_a_paired_one(
    database: Database, server: Server, member: Member, default_model: HarnessModel
) -> None:
    paired = pair(server, member.token)
    other = new_member(database, server, default_model)
    refused = try_create(server, other.token, task_request(triggers=[on_device(paired.device_id)]))
    assert_problem(refused, 422, "request.validation_failed")
    unknown = try_create(server, member.token, task_request(triggers=[on_device(str(uuid.uuid4()))]))
    assert_problem(unknown, 422, "request.validation_failed")
    # A device of the web app emits no events.
    with server.client(member.token) as client:
        web = [device for device in body(client.get("/me/devices"))["items"] if device["kind"] == "sibillo-web"]
    assert web
    of_web = try_create(server, member.token, task_request(triggers=[on_device(web[0]["id"])]))
    assert_problem(of_web, 422, "request.validation_failed")
    # Nor can another user read the device's events.
    with server.client(other.token) as client:
        assert client.get(f"/me/devices/{paired.device_id}/events").status_code == 404


@pytest.mark.spec("DEV-015")
def test_a_trigger_on_a_revoked_device_says_so_and_fires_nothing(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    task = create_task(server, member.token, triggers=[on_device(paired.device_id)])
    (trigger,) = task["triggers"]
    assert trigger["kind"] == "device_event"
    assert trigger["device_id"] == paired.device_id
    assert trigger["problem"] is None
    with server.client(member.token) as client:
        assert client.delete(f"/me/devices/{paired.device_id}").status_code == 204
    (revoked,) = get_task(server, member.token, task["id"])["triggers"]
    assert revoked["problem"] == "device_revoked"
    added = try_create(server, member.token, task_request(triggers=[on_device(paired.device_id)]))
    assert_problem(added, 422, "request.validation_failed")


@pytest.mark.spec("DEV-015", "TSK-005")
def test_a_trigger_on_a_devices_events_counts_as_an_event_trigger_in_the_trifecta(
    server: Server, member: Member
) -> None:
    paired = pair(server, member.token)
    problem = assert_problem(
        try_create(server, member.token, task_request(internet_access=True, triggers=[on_device(paired.device_id)])),
        422,
        "task.lethal_trifecta",
    )
    check = problem["grant_check"]
    assert "event_trigger" in check["private_data"]
    assert "event_trigger" in check["untrusted_content"]
    # Without a way out, it is accepted, as with a webhook.
    accepted = try_create(server, member.token, task_request(triggers=[on_device(paired.device_id), webhook()]))
    assert accepted.status_code == 201, accepted.text


# The events kept (DEV-016).


def _arrange_events(database: Database, device_id: str, name: str, count: int, age: datetime.timedelta) -> None:
    """Events of the device, as the instance records them: `<name> 0` the oldest, received about `age` ago."""
    with database.superuser() as conn:
        tenant_id, user_id = conn.execute(
            "SELECT tenant_id, user_id FROM device_sessions WHERE id = %s", (uuid.UUID(device_id),)
        ).fetchone() or (None, None)
        assert tenant_id is not None
        for n in range(count):
            received = age + datetime.timedelta(seconds=count - n)
            conn.execute(
                "INSERT INTO device_events (id, tenant_id, owner_id, session_id, event_id, description, data,"
                " account, emitted_at, received_at, outcomes) VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, '',"
                " 'root', now() - %s, now() - %s, '[]'::jsonb)",
                (tenant_id, user_id, uuid.UUID(device_id), f"0-{name}-{n:04d}", f"{name} {n}", received, received),
            )


@pytest.mark.spec("DEV-016")
def test_the_latest_100_events_of_the_last_30_days_are_kept(database: Database, server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    _arrange_events(database, paired.device_id, "old", 1, datetime.timedelta(days=31))
    _arrange_events(database, paired.device_id, "recent", 104, datetime.timedelta(hours=1))
    with _service(server, member, paired) as device:
        wait_until(lambda: bool(device.received_polls()))
        device.emit(device_event("The newest"))
        wait_until(lambda: device_events(server, member.token, paired.device_id)[0]["description"] == "The newest")
    kept = [event["description"] for event in device_events(server, member.token, paired.device_id)]
    assert len(kept) == 100
    assert kept[0] == "The newest"
    assert kept[-1] == "recent 5"
    assert "old 0" not in kept
    with database.superuser() as conn:
        (count,) = conn.execute(
            "SELECT count(*) FROM device_events WHERE session_id = %s", (uuid.UUID(paired.device_id),)
        ).fetchone() or (0,)
    assert count == 100


@pytest.mark.spec("DEV-010", "DEV-006")
def test_the_device_status_says_how_many_events_wait_and_were_dropped(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    status = dict(SERVICE_STATUS) | {"events_queued": 3, "events_dropped": 12}
    with _service(server, member, paired, status=status):
        wait_until(lambda: _status(server, member, paired).get("events_dropped") == 12)
        reported = device_named(server, member.token, paired.device_id)["status"]
    assert reported["events_queued"] == 3


def _status(server: Server, member: Member, paired: Paired) -> dict[str, Any]:
    status: dict[str, Any] = device_named(server, member.token, paired.device_id)["status"] or {}
    return status


# The agent's instructions (DEV-010).


@pytest.mark.spec("DEV-010")
def test_the_agent_is_told_how_to_write_scripts_that_emit(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    paired = pair(server, member.token, name="Garage NAS")
    conversation_id = create_conversation(server, member.token)["id"]
    with _service(server, member, paired):
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        run_id, _ = start_run(server, member.token, conversation_id, "watch my server")
        wait_for_run(server, member.token, run_id)
    (request,) = default_model.endpoint.requests_with("watch my server")
    instructions = request.system_text()
    assert "sibillo-device emit" in instructions
    assert "changes" in instructions
    assert "propose_task" in instructions
