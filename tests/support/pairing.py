"""Pairing a device service to a user, as the device and as its user (DEV-001, ADR-0148).

See the operations tagged `devices` of specs/contracts/openapi.yaml and the
pairing of specs/contracts/device-protocol.md. The test plays the device
service's side over HTTP, without an account, and the user's side with their
session.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from tests.support.accounts import body
from tests.support.server import Server

# The device protocol versions the instance supports (device-protocol.md).
INSTANCE_PROTOCOLS = {"min": 1, "max": 1}
CODE_ALPHABET = set("23456789BCDFGHJKLMNPQRSTVWXZ")


def pairing_request(
    hostname: str = "nas", os: str = "Debian GNU/Linux 13 (trixie)", protocols: dict[str, int] | None = None
) -> dict[str, Any]:
    return {
        "hostname": hostname,
        "os": os,
        "version": "0.1.0",
        "protocols": protocols if protocols is not None else dict(INSTANCE_PROTOCOLS),
    }


def start(server: Server, *, source: str | None = None, **request: Any) -> httpx.Response:
    """Ask for a pairing code, as a device service, from `source` when given."""
    with server.client(source=source) as client:
        return client.post("/devices/pairings", json=pairing_request(**request))


def claim(server: Server, poll_token: str) -> httpx.Response:
    with server.client() as client:
        return client.post("/devices/pairings/claim", json={"poll_token": poll_token})


def look_up(server: Server, token: str, code: str) -> httpx.Response:
    with server.client(token) as client:
        return client.post("/me/devices/pairings/lookup", json={"code": code})


def confirm(server: Server, token: str, code: str, name: str = "Home server") -> httpx.Response:
    with server.client(token) as client:
        return client.post("/me/devices/pairings/confirm", json={"code": code, "name": name})


@dataclass(frozen=True)
class Paired:
    """A device service paired to the user of `token`."""

    device_id: str
    name: str
    credential: str


def pair(server: Server, token: str, name: str = "Home server", hostname: str = "nas") -> Paired:
    """Pair a device service to the user of `token`, all the way to its device credential."""
    started = start(server, hostname=hostname)
    assert started.status_code == 201, started.text
    pairing = body(started)
    confirmed = confirm(server, token, pairing["code"], name)
    assert confirmed.status_code == 201, confirmed.text
    claimed = claim(server, pairing["poll_token"])
    assert claimed.status_code == 200, claimed.text
    paired = body(claimed)
    assert paired["device_id"] == body(confirmed)["id"]
    return Paired(paired["device_id"], paired["name"], paired["credential"])
