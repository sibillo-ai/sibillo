"""Device events: `sibillo-device emit`, the queue on the device and its delivery over the device connection
(DEV-010, DEV-015, DEV-016, ADR-0150).

See specs/contracts/device-service.md and device-protocol.md. The service is
set up with `sibillo-device install` in a Debian container, so that the group
`sibillo-emit` and the spool exist, and runs as root against `FakeInstance`,
which declares the MCP Events extension and polls as the instance does; the
last test runs it against the test server, all the way to a task.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests.support.database import Database
from tests.support.device_service import (
    EVENTS_EXTENSION,
    Connection,
    FakeInstance,
    ServiceContainer,
    paired_configuration,
)
from tests.support.devices import device_events, wait_until
from tests.support.fixtures import HarnessModel
from tests.support.households import Member, new_member
from tests.support.pairing import pair
from tests.support.server import Server
from tests.support.tasks import create_task, on_device, wait_for_conversations

SPOOL = "/var/spool/sibillo-device/events"
DROPPED = "/var/spool/sibillo-device/dropped"
CREDENTIAL = "sbd_" + "e" * 43
EVENT_ID = re.compile(r"^[0-9]{20}-[0-9a-f]{8}$")
QUEUE = 1000


@pytest.fixture
def installed(box: ServiceContainer) -> ServiceContainer:
    """The box with the service set up as the packages do: its user, the group `sibillo-emit` and the spool."""
    box.run("sibillo-device install", timeout=60)
    return box


@pytest.fixture
def events_instance() -> Iterator[FakeInstance]:
    with FakeInstance(events=True) as played:
        yield played


@pytest.fixture
def device(installed: ServiceContainer, events_instance: FakeInstance) -> Iterator[Connection]:
    paired_configuration(installed, events_instance.url, CREDENTIAL)
    with installed.background("sibillo-device run"):
        connection = events_instance.wait_for_connection()
        yield connection


def _queued(box: ServiceContainer) -> list[dict[str, Any]]:
    """The events in the spool, oldest first, each with its ID, read with one command."""
    each = "printf '%s\\t' \"$name\"; tr -d '\\n' < \"$name\"; echo"
    listing = box.run(f"cd {SPOOL} && for name in $(ls | grep '[.]json$' | sort); do {each}; done").stdout
    events: list[dict[str, Any]] = []
    for line in listing.splitlines():
        name, _, content = line.partition("\t")
        events.append(json.loads(content) | {"id": name.removesuffix(".json")})
    return events


def _emit(box: ServiceContainer, command: str, *, user: str | None = None) -> None:
    box.run(command, user=user, timeout=30)


# emit and the queue (DEV-010).


@pytest.mark.spec("DEV-010")
def test_install_makes_the_group_and_the_spool_that_emit_writes_to(installed: ServiceContainer) -> None:
    members = installed.run("getent group sibillo-emit").stdout.strip().split(":")
    assert "sibillo-device" in members[3].split(",")
    assert installed.run(f"stat -c '%a %U %G' {SPOOL}").stdout.strip() == "2770 root sibillo-emit"


@pytest.mark.spec("DEV-010")
def test_an_event_is_queued_with_its_description_data_account_and_time_without_the_service(
    installed: ServiceContainer,
) -> None:
    before = time.time()
    _emit(installed, "sibillo-device emit 'Nightly backup failed' --data 'tar: /srv: Cannot open'")
    _emit(installed, "printf 'line one\\nline two\\n' | sibillo-device emit 'Disk almost full' --data -")
    first, second = _queued(installed)
    assert EVENT_ID.match(first["id"]), first["id"]
    assert first["id"] < second["id"]
    assert first["description"] == "Nightly backup failed"
    assert first["data"] == "tar: /srv: Cannot open"
    assert first["account"] == "root"
    emitted = first["emitted_at"]
    assert abs(time.mktime(time.strptime(emitted[:19], "%Y-%m-%dT%H:%M:%S")) - before) < 24 * 3600
    assert second["data"] == "line one\nline two\n"
    assert installed.mode(f"{SPOOL}/{first['id']}.json").startswith("660")
    # Without data, an empty one.
    _emit(installed, "sibillo-device emit 'Update finished'")
    assert _queued(installed)[-1]["data"] == ""


@pytest.mark.spec("DEV-010")
def test_only_root_and_the_members_of_sibillo_emit_may_emit(installed: ServiceContainer) -> None:
    installed.run("useradd --create-home alice && useradd --create-home bob && usermod -aG sibillo-emit bob")
    refused = installed.run("sibillo-device emit 'From alice'", user="alice", check=False)
    assert refused.code == 5
    assert refused.stderr.strip()
    _emit(installed, "sibillo-device emit 'From bob'", user="bob")
    (event,) = _queued(installed)
    assert event["description"] == "From bob"
    assert event["account"] == "bob"


@pytest.mark.spec("DEV-010")
@pytest.mark.parametrize(
    "description",
    ["''", "\"$(printf 'two\\nlines')\"", "\"$(printf 'x%.0s' $(seq 201))\""],
    ids=["empty", "two lines", "too long"],
)
def test_a_description_must_be_one_line_of_at_most_200_characters(
    installed: ServiceContainer, description: str
) -> None:
    ran = installed.run(f"sibillo-device emit {description}", check=False)
    assert ran.code == 6
    assert _queued(installed) == []


@pytest.mark.spec("DEV-010", "AGT-014")
def test_data_over_64_kib_is_cut_to_its_beginning_and_end(installed: ServiceContainer) -> None:
    installed.run("{ printf 'HEAD'; head -c 200000 /dev/zero | tr '\\0' 'a'; printf 'TAIL'; } > /srv/big")
    _emit(installed, "sibillo-device emit 'Big log' --data - < /srv/big")
    (event,) = _queued(installed)
    data: str = event["data"]
    assert len(data.encode()) <= 64 * 1024
    assert data.startswith("HEAD")
    assert data.endswith("TAIL")


@pytest.mark.spec("DEV-010")
def test_the_queue_keeps_the_latest_1000_events_and_counts_those_dropped(installed: ServiceContainer) -> None:
    installed.run(f'for n in $(seq 1 {QUEUE + 3}); do sibillo-device emit "event $n" || exit 1; done', timeout=120)
    queued = _queued(installed)
    assert len(queued) == QUEUE
    assert queued[0]["description"] == "event 4"
    assert queued[-1]["description"] == f"event {QUEUE + 3}"
    assert installed.read(DROPPED).strip() == "3"
    status = installed.run("sibillo-device status", check=False).stdout.lower()
    assert "1000" in status
    assert "dropped" in status


# Delivery over the device connection (DEV-010).


@pytest.mark.spec("DEV-010")
def test_the_service_declares_the_events_extension(device: Connection) -> None:
    assert device.initialize["capabilities"]["extensions"] == {EVENTS_EXTENSION: {}}


@pytest.mark.spec("DEV-010")
def test_a_new_event_is_announced_and_polled_oldest_first_with_a_cursor(
    installed: ServiceContainer, device: Connection
) -> None:
    assert device.poll(None)["events"] == []
    _emit(installed, "sibillo-device emit 'Nginx failed' --data 'exit code 1'")
    _emit(installed, "sibillo-device emit 'Nginx back'")
    device.wait_for_notification("notifications/sibillo/events", timeout=8)
    answer = device.poll(None)
    first, second = answer["events"]
    assert first["name"] == "device_event"
    assert EVENT_ID.match(first["eventId"])
    assert first["data"] == {"description": "Nginx failed", "data": "exit code 1", "account": "root"}
    assert first["timestamp"]
    assert second["data"]["description"] == "Nginx back"
    assert answer["cursor"] == second["eventId"]
    # Nothing new after the cursor; and the cursor acknowledged both, which leave the spool.
    again = device.poll(answer["cursor"])
    assert again == {"events": [], "cursor": answer["cursor"]}
    assert _queued(installed) == []


@pytest.mark.spec("DEV-010")
def test_a_poll_answers_at_most_max_events_and_the_rest_wait(installed: ServiceContainer, device: Connection) -> None:
    installed.run('for n in 1 2 3 4 5; do sibillo-device emit "event $n"; done')
    first = device.poll(None, max_events=2)
    assert [event["data"]["description"] for event in first["events"]] == ["event 1", "event 2"]
    second = device.poll(first["cursor"], max_events=2)
    assert [event["data"]["description"] for event in second["events"]] == ["event 3", "event 4"]
    assert len(_queued(installed)) == 3


@pytest.mark.spec("DEV-010", "DEV-006")
def test_the_status_says_how_many_events_wait_and_were_dropped(
    installed: ServiceContainer, events_instance: FakeInstance
) -> None:
    installed.write(DROPPED, "7\n", mode="0660")
    installed.run("sibillo-device emit 'one' && sibillo-device emit 'two'")
    paired_configuration(installed, events_instance.url, CREDENTIAL)
    with installed.background("sibillo-device run"):
        connection = events_instance.wait_for_connection()
        status = connection.wait_for_notification("notifications/sibillo/status")["params"]
    assert status["events_queued"] == 2
    assert status["events_dropped"] == 7


@pytest.mark.spec("DEV-010")
def test_events_emitted_while_offline_arrive_once_the_device_connects(
    installed: ServiceContainer, events_instance: FakeInstance
) -> None:
    installed.run("sibillo-device emit 'Emitted while offline'")
    paired_configuration(installed, events_instance.url, CREDENTIAL)
    with installed.background("sibillo-device run"):
        connection = events_instance.wait_for_connection()
        (event,) = connection.poll(None)["events"]
        assert event["data"]["description"] == "Emitted while offline"
        # Not acknowledged before the connection drops: it is answered again on the next one.
        connection.close(1001)
        again = events_instance.wait_for_connection(2, timeout=20)
        (repeated,) = again.poll(None)["events"]
        assert repeated["eventId"] == event["eventId"]


@pytest.mark.spec("DEV-010")
def test_an_instance_without_the_extension_receives_no_events_and_they_stay_queued(
    installed: ServiceContainer, instance: FakeInstance
) -> None:
    paired_configuration(installed, instance.url, CREDENTIAL)
    with installed.background("sibillo-device run"):
        connection = instance.wait_for_connection()
        installed.run("sibillo-device emit 'Nobody reads this'")
        time.sleep(6)
        assert connection.notifications("notifications/sibillo/events") == []
    assert [event["description"] for event in _queued(installed)] == ["Nobody reads this"]


# All the way to a task (DEV-010, DEV-015, DEV-016).


@pytest.fixture
def member(database: Database, server: Server, default_model: HarnessModel) -> Member:
    return new_member(database, server, default_model)


@pytest.mark.spec("DEV-010", "DEV-015", "DEV-016")
def test_an_event_a_script_emits_fires_the_task_of_the_devices_owner(
    server: Server, member: Member, installed: ServiceContainer, default_model: HarnessModel
) -> None:
    paired = pair(server, member.token, name="Garage NAS")
    task = create_task(
        server, member.token, "Tell me what went wrong on the server.", triggers=[on_device(paired.device_id)]
    )
    paired_configuration(installed, server.base_url.removesuffix("/v1"), paired.credential)
    installed.run("sibillo-device emit 'Nightly backup failed' --data 'No space left on device'")
    with installed.background("sibillo-device run"):
        (fired,) = wait_for_conversations(server, member.token, task["id"], timeout=30)
        assert fired["trigger_kind"] == "device_event"
        wait_until(lambda: _queued(installed) == [], timeout=15)
    (event,) = device_events(server, member.token, paired.device_id)
    assert event["description"] == "Nightly backup failed"
    assert event["data"] == "No space left on device"
    assert event["account"] == "root"
    assert event["outcomes"] == [{"task_id": task["id"], "task_name": task["name"], "outcome": "fired"}]
    assert any("No space left on device" in "".join(r.user_texts()) for r in default_model.endpoint.requests)
