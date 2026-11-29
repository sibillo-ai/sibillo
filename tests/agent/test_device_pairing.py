"""Pairing a device service to one user with a code it shows, and revoking it (DEV-001, DEV-011, DEV-014,
UX-047, ADR-0148).

The test plays the device service over HTTP (tests/support/pairing.py) and
its device connection with the device credential it receives
(tests/support/devices.py). A pairing code is valid for ten minutes; the
user sees what the device said of itself before confirming it; the device
receives its credential once; the credential is never a sign-in of the API.
"""

from __future__ import annotations

import datetime
import ipaddress
import json
import re
from typing import Any

import pytest
from websockets.exceptions import ConnectionClosed

from tests.support.accounts import assert_problem, body, create_account, create_tenant, disable_account, login
from tests.support.database import Database, uuid7
from tests.support.devices import (
    ARRIVAL_SECONDS,
    SERVICE_STATUS,
    SERVICE_TOOLS,
    FakeDevice,
    connect,
    device_named,
    devices,
    refusal,
)
from tests.support.fixtures import HarnessModel
from tests.support.households import Member, new_member
from tests.support.pairing import CODE_ALPHABET, INSTANCE_PROTOCOLS, claim, confirm, look_up, pair, start
from tests.support.server import Server

CODE = re.compile(r"^[23456789BCDFGHJKLMNPQRSTVWXZ]{4}-[23456789BCDFGHJKLMNPQRSTVWXZ]{4}$")
CREDENTIAL = re.compile(r"^sbd_[A-Za-z0-9_-]{43}$")
START_LIMIT = 10
LOOKUP_LIMIT = 10


@pytest.fixture
def member(database: Database, server: Server, default_model: HarnessModel) -> Member:
    return new_member(database, server, default_model)


def _source() -> str:
    """A fresh address in the shared address space (RFC 6598)."""
    return str(ipaddress.IPv4Address(int(ipaddress.IPv4Address("100.64.0.0")) + uuid7().int % (1 << 22)))


def _parsed(value: str) -> datetime.datetime:
    return datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _close_code(websocket: Any) -> int | None:
    """Read until the instance closes the connection: the code it closed with."""
    try:
        while True:
            websocket.recv(timeout=ARRIVAL_SECONDS)
    except ConnectionClosed as closed:
        return closed.rcvd.code if closed.rcvd is not None else None


def _service(server: Server, member: Member, credential: str, device_id: str) -> FakeDevice:
    return FakeDevice(
        server,
        member.token,
        credential=credential,
        device_id=device_id,
        kind="sibillo-device",
        tools=[dict(tool) for tool in SERVICE_TOOLS],
        status=dict(SERVICE_STATUS),
        protocols="1-1",
    )


# Starting a pairing, as the device.


@pytest.mark.spec("DEV-001", "DEV-014")
def test_a_device_service_gets_a_code_valid_for_ten_minutes(server: Server) -> None:
    response = start(server)
    assert response.status_code == 201, response.text
    pairing = body(response)
    assert CODE.match(pairing["code"])
    assert set(pairing["code"].replace("-", "")) <= CODE_ALPHABET
    assert pairing["poll_token"]
    assert pairing["interval_s"] >= 1
    assert pairing["protocol"] == 1
    assert pairing["instance_protocols"] == INSTANCE_PROTOCOLS
    assert isinstance(pairing["instance_version"], str)
    lasts = _parsed(pairing["expires_at"]) - datetime.datetime.now(datetime.UTC)
    assert datetime.timedelta(minutes=9) < lasts <= datetime.timedelta(minutes=10, seconds=5)
    # Two pairings never share a code or a poll token.
    other = body(start(server))
    assert other["code"] != pairing["code"]
    assert other["poll_token"] != pairing["poll_token"]


@pytest.mark.spec("DEV-001")
def test_a_poll_before_the_code_is_confirmed_waits(server: Server) -> None:
    pairing = body(start(server))
    response = claim(server, pairing["poll_token"])
    assert response.status_code == 202, response.text
    assert body(response) == {"status": "pending"}
    assert_problem(claim(server, "not-a-poll-token"), 404, "resource.not_found")


@pytest.mark.spec("DEV-014")
def test_a_device_whose_protocol_versions_do_not_meet_the_instances_is_refused(server: Server) -> None:
    problem = assert_problem(start(server, protocols={"min": 7, "max": 9}), 409, "device.protocol_unsupported")
    assert problem["instance_protocols"] == INSTANCE_PROTOCOLS
    assert isinstance(problem["instance_version"], str)


@pytest.mark.spec("DEV-001")
def test_pairings_are_limited_per_source_address(server: Server) -> None:
    source = _source()
    for _ in range(START_LIMIT):
        assert start(server, source=source).status_code == 201
    refused = start(server, source=source)
    assert_problem(refused, 429, "auth.rate_limited")
    assert int(refused.headers["Retry-After"]) >= 1
    # Another address is not limited by it.
    assert start(server, source=_source()).status_code == 201


# Confirming the code, as the user.


@pytest.mark.spec("DEV-001", "UX-047")
def test_the_user_sees_what_the_device_said_of_itself_before_confirming(server: Server, member: Member) -> None:
    source = _source()
    pairing = body(start(server, source=source, hostname="kitchen-pi", os="Raspbian GNU/Linux 12"))
    # Typed in lower case and without its dash.
    response = look_up(server, member.token, pairing["code"].replace("-", "").lower())
    assert response.status_code == 200, response.text
    request = body(response)
    assert request["hostname"] == "kitchen-pi"
    assert request["os"] == "Raspbian GNU/Linux 12"
    assert request["version"] == "0.1.0"
    assert request["source_address"] == source
    assert _parsed(request["expires_at"]) == _parsed(pairing["expires_at"])
    assert _parsed(request["requested_at"]) <= datetime.datetime.now(datetime.UTC)
    # Looking it up confirms nothing.
    assert claim(server, pairing["poll_token"]).status_code == 202


@pytest.mark.spec("DEV-001")
def test_a_confirmed_code_gives_the_device_its_credential_once(server: Server, member: Member) -> None:
    pairing = body(start(server))
    response = confirm(server, member.token, pairing["code"], "Home server")
    assert response.status_code == 201, response.text
    device = body(response)
    assert device["name"] == "Home server"
    assert device["kind"] == "sibillo-device"
    assert device["online"] is False
    assert device["needs_update"] is None
    claimed = claim(server, pairing["poll_token"])
    assert claimed.status_code == 200, claimed.text
    paired = body(claimed)
    assert paired["device_id"] == device["id"]
    assert paired["name"] == "Home server"
    assert CREDENTIAL.match(paired["credential"])
    # Once only.
    assert_problem(claim(server, pairing["poll_token"]), 404, "resource.not_found")
    # A code is confirmed once.
    assert_problem(confirm(server, member.token, pairing["code"]), 404, "resource.not_found")
    assert_problem(look_up(server, member.token, pairing["code"]), 404, "resource.not_found")


@pytest.mark.spec("DEV-001")
def test_an_expired_code_can_be_neither_confirmed_nor_claimed(
    server: Server, database: Database, member: Member
) -> None:
    hostname = f"expiring-{uuid7()}"
    pairing = body(start(server, hostname=hostname))
    # Arranged as superuser: the pairing started eleven minutes ago.
    with database.superuser() as conn:
        conn.execute(
            "UPDATE device_pairings SET requested_at = requested_at - interval '11 minutes',"
            " expires_at = expires_at - interval '11 minutes' WHERE hostname = %s",
            (hostname,),
        )
    assert_problem(look_up(server, member.token, pairing["code"]), 404, "resource.not_found")
    assert_problem(confirm(server, member.token, pairing["code"]), 404, "resource.not_found")
    assert_problem(claim(server, pairing["poll_token"]), 404, "resource.not_found")


@pytest.mark.spec("DEV-001")
def test_looking_codes_up_is_limited_per_user(server: Server, database: Database, member: Member) -> None:
    for _ in range(LOOKUP_LIMIT):
        assert_problem(look_up(server, member.token, "BBBB-BBBB"), 404, "resource.not_found")
    pairing = body(start(server))
    # Even the right code is refused once the user has failed too often.
    with server.client(member.token) as client:
        response = client.post("/me/devices/pairings/lookup", json={"code": pairing["code"]})
    assert_problem(response, 429, "auth.rate_limited")
    assert int(response.headers["Retry-After"]) >= 1
    assert_problem(confirm(server, member.token, pairing["code"]), 429, "auth.rate_limited")
    # Another user is not limited by it.
    other = login(server, create_account(database, create_tenant(database)))
    assert look_up(server, other, pairing["code"]).status_code == 200


@pytest.mark.spec("DEV-001", "TEN-006")
def test_a_paired_device_belongs_to_the_user_who_confirmed_it(
    server: Server, database: Database, member: Member
) -> None:
    paired = pair(server, member.token)
    other = login(server, create_account(database, create_tenant(database)))
    assert paired.device_id in {device["id"] for device in devices(server, member.token)}
    assert paired.device_id not in {device["id"] for device in devices(server, other)}
    with server.client(other) as client:
        assert_problem(client.delete(f"/me/devices/{paired.device_id}"), 404, "resource.not_found")
        renamed = client.patch(f"/me/devices/{paired.device_id}", json={"name": "Mine now"})
        assert_problem(renamed, 404, "resource.not_found")


@pytest.mark.spec("DEV-001", "AUTH-004")
def test_a_paired_device_is_not_listed_among_the_users_sign_ins(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    with server.client(member.token) as client:
        sessions = body(client.get("/me/sessions"))["items"]
    assert paired.device_id not in {session["id"] for session in sessions}
    assert device_named(server, member.token, paired.device_id)["kind"] == "sibillo-device"


# The device credential.


@pytest.mark.spec("DEV-001", "DEV-011")
def test_a_device_credential_is_never_a_sign_in(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    with server.client(paired.credential) as client:
        assert_problem(client.get("/me"), 401, "auth.unauthenticated")
        assert_problem(client.get("/me/devices"), 401, "auth.unauthenticated")
    # A session cookie is not a device credential either.
    status, problem = refusal(server, None, credential=member.token, no_origin=True)
    assert status == 401
    assert problem["code"] == "auth.unauthenticated"


@pytest.mark.spec("DEV-001", "DEV-011")
def test_a_paired_device_connects_with_its_credential_from_no_origin(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    with _service(server, member, paired.credential, paired.device_id) as device:
        assert device.initialized.is_set()
        device_ = device_named(server, member.token, paired.device_id)
        assert device_["online"] is True
        assert device_["status"]["hostname"] == "nas"
        assert device_["status"]["account"] == "sibillo-device"
        assert device_["status"]["sudo"] is False
    status, problem = refusal(server, None, credential="sbd_" + "A" * 43, no_origin=True)
    assert status == 401
    assert problem["code"] == "auth.unauthenticated"


@pytest.mark.spec("DEV-001", "DEV-011")
def test_revoking_a_paired_device_closes_its_connection_and_it_cannot_reconnect(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    with _service(server, member, paired.credential, paired.device_id) as device:
        with server.client(member.token) as client:
            assert client.delete(f"/me/devices/{paired.device_id}").status_code == 204
        assert device.wait_closed() == 4401
    assert paired.device_id not in {device["id"] for device in devices(server, member.token)}
    status, _ = refusal(server, None, credential=paired.credential, no_origin=True)
    assert status == 401


@pytest.mark.spec("DEV-001")
def test_a_device_credential_does_not_expire_with_time(server: Server, database: Database, member: Member) -> None:
    paired = pair(server, member.token)
    with database.superuser() as conn:
        conn.execute(
            "UPDATE device_sessions SET created_at = created_at - interval '400 days',"
            " last_used_at = last_used_at - interval '400 days' WHERE id = %s",
            (paired.device_id,),
        )
    with _service(server, member, paired.credential, paired.device_id) as device:
        assert device.initialized.is_set()


@pytest.mark.spec("DEV-001", "DEV-011")
def test_a_paired_device_must_say_it_is_the_device_service(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    websocket = connect(server, None, credential=paired.credential, no_origin=True)
    try:
        message = json.loads(websocket.recv(timeout=ARRIVAL_SECONDS))
        assert message["method"] == "initialize"
        websocket.send(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": message["id"],
                    "result": {
                        "protocolVersion": message["params"]["protocolVersion"],
                        # The web app's kind, with a device credential.
                        "serverInfo": {"name": "sibillo-web", "version": "0"},
                        "capabilities": {"tools": {}},
                    },
                }
            )
        )
        assert _close_code(websocket) == 4400
    finally:
        websocket.close()
    assert device_named(server, member.token, paired.device_id)["online"] is False
    assert device_named(server, member.token, paired.device_id)["last_seen_at"] is None


@pytest.mark.spec("DEV-001")
def test_a_disabled_account_is_refused_pairing_and_its_devices(server: Server, database: Database) -> None:
    account = create_account(database, create_tenant(database))
    token = login(server, account)
    paired = pair(server, token)
    disable_account(database, account)
    status, _ = refusal(server, None, credential=paired.credential, no_origin=True)
    assert status == 401
