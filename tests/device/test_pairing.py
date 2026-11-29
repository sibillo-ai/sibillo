"""`sibillo-device pair` against the test server, all the way to a connected device (DEV-001, DEV-002, DEV-006,
DEV-011, ADR-0148).

The device service runs in a Debian container with host networking and pairs
with the test server, whose API listens on the loopback, as `http` allows
there; the test confirms the code as the user, through the API.
"""

from __future__ import annotations

import json
import re

import pytest

from tests.support.accounts import body
from tests.support.database import Database
from tests.support.device_service import ServiceContainer
from tests.support.devices import device_named, devices, wait_until
from tests.support.fixtures import HarnessModel
from tests.support.households import Member, new_member
from tests.support.pairing import confirm, look_up
from tests.support.server import Server

CODE = re.compile(r"^Pairing code: ([23456789BCDFGHJKLMNPQRSTVWXZ]{4}-[23456789BCDFGHJKLMNPQRSTVWXZ]{4})$")


@pytest.fixture
def member(database: Database, server: Server, default_model: HarnessModel) -> Member:
    return new_member(database, server, default_model)


def _instance(server: Server) -> str:
    return server.base_url.removesuffix("/v1")


@pytest.mark.spec("DEV-001", "DEV-002", "DEV-006", "UX-047")
def test_a_device_service_pairs_with_a_code_and_connects_as_its_users_device(
    server: Server, member: Member, box: ServiceContainer
) -> None:
    instance = _instance(server)
    with box.background(f"sibillo-device pair {instance}") as pairing:
        line = pairing.wait_for_line(lambda text: CODE.match(text) is not None)
        code = CODE.match(line)
        assert code
        pairing.wait_for_line(lambda text: text == f"Confirm it at {instance}/settings?section=devices")
        request = body(look_up(server, member.token, code.group(1)))
        assert request["hostname"] == "devicebox"
        assert request["os"].startswith("Debian GNU/Linux")
        assert body(confirm(server, member.token, code.group(1), "Basement box"))["name"] == "Basement box"
        assert pairing.wait(20) == 0
        assert 'Paired as "Basement box".' in pairing.output()
    configuration = json.loads(box.read("/etc/sibillo-device/config.json"))
    assert configuration["instance"] == instance
    assert configuration["name"] == "Basement box"
    assert box.mode("/etc/sibillo-device/credential") == "600 root"
    assert box.read("/etc/sibillo-device/credential").startswith("sbd_")
    device_id = configuration["device_id"]
    assert device_named(server, member.token, device_id)["kind"] == "sibillo-device"
    with box.background("sibillo-device run") as running:
        wait_until(lambda: device_named(server, member.token, device_id)["online"], timeout=15)
        status = device_named(server, member.token, device_id)["status"]
        assert status["hostname"] == "devicebox"
        assert status["account"] == "root"
        # Revoked: the service stops, and does not come back.
        with server.client(member.token) as client:
            assert client.delete(f"/me/devices/{device_id}").status_code == 204
        assert running.wait(20) == 4
    assert device_id not in {device["id"] for device in devices(server, member.token)}


@pytest.mark.spec("DEV-001")
def test_an_expired_code_ends_the_pairing_with_an_error(
    server: Server, database: Database, box: ServiceContainer
) -> None:
    instance = _instance(server)
    with box.background(f"sibillo-device pair {instance}") as pairing:
        pairing.wait_for_line(lambda text: CODE.match(text) is not None)
        with database.superuser() as conn:
            conn.execute(
                "UPDATE device_pairings SET expires_at = now() - interval '1 second'"
                " WHERE hostname = 'devicebox' AND confirmed_at IS NULL"
            )
        assert pairing.wait(30) == 1
    assert not box.exists("/etc/sibillo-device/credential")
