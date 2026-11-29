"""Pairing a device service to one user with a code it shows (DEV-001, DEV-014, UX-047, ADR-0148).

A device service asks for a pairing without an account and receives a code
of eight letters and digits, valid for ten minutes, and a poll token. A
signed-in user looks the code up, sees what the device said of itself and
where it asked from, and confirms it under a name: the API makes a device
session of kind `sibillo-device` for them, with a token nobody knows. The
device's next poll gives it its device credential, once, whose hash becomes
the session's token hash. The device credential is accepted only by the
device connection (DEV-011).

The rate limits and the single use of a code are kept by the database's
`device_pairing_*` functions (specs/contracts/database.md); a failed lookup
is recorded in a transaction of its own, so that refusing it does not undo
the record.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from sibillo_server import errors, schemas
from sibillo_server.auth import Authenticated, Engine, request_source
from sibillo_server.changes import announce, event
from sibillo_server.credentials import token_hash, uuid7
from sibillo_server.database import transaction
from sibillo_server.devices import PROTOCOLS, common_protocol, device_of, instance_version, protocol_problem

router = APIRouter()

# Letters and digits that are not easily mistaken for one another, nor make words.
ALPHABET = "23456789BCDFGHJKLMNPQRSTVWXZ"
CODE_LENGTH = 8
POLL_SECONDS = 5
CREDENTIAL_PREFIX = "sbd_"
SERVICE_KIND = "sibillo-device"
# A code is drawn again when it happens to be taken.
CODE_DRAWS = 5


def _code() -> str:
    letters = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
    return f"{letters[:4]}-{letters[4:]}"


def _code_hash(code: str) -> bytes:
    """The hash of a code as the user typed it: in either case, with or without its dash and spaces."""
    cleaned = "".join(code.split()).replace("-", "").upper()
    return hashlib.sha256(cleaned.encode()).digest()


def _secret_hash(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()


@router.post("/devices/pairings", status_code=201, response_model=schemas.Pairing)
async def start_device_pairing(body: schemas.PairingStart, request: Request, engine: Engine) -> schemas.Pairing:
    if body.protocols.min > body.protocols.max:
        raise errors.invalid("/protocols", "range")
    protocol = common_protocol(body.protocols.min, body.protocols.max)
    if protocol is None:
        raise errors.ApiError(409, "device.protocol_unsupported", "Unsupported device protocol", **protocol_problem())
    source = request_source(request)
    poll_token = secrets.token_urlsafe(32)
    for _ in range(CODE_DRAWS):
        code = _code()
        try:
            async with transaction(engine, None) as connection:
                row = (
                    await connection.execute(
                        text(
                            "SELECT allowed, retry_after_seconds, expires_at FROM device_pairing_start(:code, :poll,"
                            " :hostname, :os, :version, :source, :protocol)"
                        ),
                        {
                            "code": _code_hash(code),
                            "poll": _secret_hash(poll_token),
                            "hostname": body.hostname,
                            "os": body.os,
                            "version": body.version,
                            "source": source,
                            "protocol": protocol,
                        },
                    )
                ).one()
        except IntegrityError:
            continue
        if not row.allowed:
            raise errors.rate_limited(row.retry_after_seconds)
        return schemas.Pairing(
            code=code,
            poll_token=poll_token,
            expires_at=row.expires_at,
            interval_s=POLL_SECONDS,
            protocol=protocol,
            instance_protocols={"min": PROTOCOLS[0], "max": PROTOCOLS[1]},
            instance_version=instance_version(),
        )
    raise errors.ApiError(500, "internal.error", "No pairing code could be drawn")


@router.post("/devices/pairings/claim", response_model=schemas.PairedDevice)
async def claim_device_pairing(body: schemas.PairingClaim, engine: Engine) -> Any:
    credential = CREDENTIAL_PREFIX + secrets.token_urlsafe(32)
    async with transaction(engine, None) as connection:
        row = (
            await connection.execute(
                text("SELECT status, session_id, device_name FROM device_pairing_claim(:poll, :token_hash)"),
                {"poll": _secret_hash(body.poll_token.strip()), "token_hash": token_hash(credential)},
            )
        ).one_or_none()
    if row is None:
        raise errors.not_found()
    if row.status == "pending":
        return JSONResponse({"status": "pending"}, status_code=202)
    return schemas.PairedDevice(device_id=row.session_id, name=row.device_name, credential=credential)


@router.post("/me/devices/pairings/lookup", response_model=schemas.PairingRequest)
async def look_up_device_pairing(
    body: schemas.PairingCode, identity: Authenticated, engine: Engine
) -> schemas.PairingRequest:
    async with transaction(engine, identity) as connection:
        row = (
            await connection.execute(
                text(
                    "SELECT allowed, retry_after_seconds, found, hostname, os, version, host(source) AS source,"
                    " requested_at, expires_at FROM device_pairing_find(:code)"
                ),
                {"code": _code_hash(body.code)},
            )
        ).one()
    # Raised once the failure is recorded (ADR-0148).
    if not row.allowed:
        raise errors.rate_limited(row.retry_after_seconds)
    if not row.found:
        raise errors.not_found()
    return schemas.PairingRequest(
        hostname=row.hostname,
        os=row.os,
        version=row.version,
        source_address=row.source,
        requested_at=row.requested_at,
        expires_at=row.expires_at,
    )


@router.post("/me/devices/pairings/confirm", status_code=201, response_model=schemas.Device)
async def confirm_device_pairing(
    body: schemas.PairingConfirmation, identity: Authenticated, engine: Engine
) -> schemas.Device:
    name = body.name.strip()
    if not name:
        raise errors.invalid("/name", "blank")
    device_id = uuid7()
    async with transaction(engine, identity) as connection:
        # A paired device, with a token nobody knows until the device claims its credential.
        await connection.execute(
            text(
                "INSERT INTO device_sessions (id, tenant_id, user_id, token_hash, device_name, created_at,"
                " last_used_at, expires_at, kind) VALUES (:id, :tenant, :user, :token_hash, :name, now(), now(),"
                " 'infinity', :kind)"
            ),
            {
                "id": device_id,
                "tenant": identity.tenant_id,
                "user": identity.user_id,
                "token_hash": token_hash(secrets.token_urlsafe(32)),
                "name": name,
                "kind": SERVICE_KIND,
            },
        )
        row = (
            await connection.execute(
                text("SELECT allowed, retry_after_seconds, confirmed FROM device_pairing_confirm(:code, :device)"),
                {"code": _code_hash(body.code), "device": device_id},
            )
        ).one()
        if row.confirmed:
            await announce(connection, identity, event("device_changed", device_id=device_id))
            return await device_of(connection, identity, device_id)
        # Nothing was paired: the device session goes, the failure stays recorded.
        await connection.execute(text("DELETE FROM device_sessions WHERE id = :id"), {"id": device_id})
    if not row.allowed:
        raise errors.rate_limited(row.retry_after_seconds)
    raise errors.not_found()
