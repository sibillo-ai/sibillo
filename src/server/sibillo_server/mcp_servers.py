"""Remote MCP servers of each user, their reviewed tools, and the user's credential (AGT-019, AGT-028 to AGT-031).

A server is its owner's own, as a conversation is (ADR-0157): the owner adds,
changes and removes it, gives their token or signs in with OAuth (ADR-0100),
and accepts its tools (ADR-0099); row-level security keeps every row of it
private. A tenant decides whether its users may use servers, and its
instance admin lists the tenant's internal origins, at which any user's
server may reach the local network (AGT-029, AGT-041). A new address,
authentication or OAuth client starts a new generation of a server, and a
credential of an older one is not used.
"""

from __future__ import annotations

import collections
import datetime
import hashlib
import json
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from sibillo_server import errors, schemas
from sibillo_server.auth import Authenticated, Engine
from sibillo_server.connections import SecretKey
from sibillo_server.credentials import uuid7
from sibillo_server.database import UNIQUE_VIOLATION, Identity, sqlstate, transaction
from sibillo_server.encryption import decrypt, decrypt_labelled, encrypt, encrypt_labelled
from sibillo_server.mcp_client import MAX_TOOLS, Listing, ServerError, Target, digest, list_tools, problems, reviewed
from sibillo_server.mcp_events import EventType, list_event_types
from sibillo_server.mcp_events import digest as event_digest
from sibillo_server.mcp_events import problems as event_problems
from sibillo_server.mcp_events import reviewed as event_reviewed
from sibillo_server.mcp_http import origin_of
from sibillo_server.mcp_oauth import (
    OAuthError,
    OAuthSettings,
    authorization_url,
    client_metadata,
    client_metadata_url,
    exchange,
    new_verifier,
    redirect_uri,
    renew,
    same_address,
    settings_for,
)
from sibillo_server.permissions import permissions_of

router = APIRouter()

MAX_SERVERS = 20
CONNECTIONS_PER_MINUTE = 20
SIGN_IN_MINUTES = 10
MAX_PENDING_SIGN_INS = 10
# An access token expiring this soon is renewed before it is used (ADR-0100, point 7).
RENEW_BEFORE_SECONDS = 60
SERVER_COLUMNS = (
    "s.id, s.name, s.prefix, s.url, s.auth, s.generation, s.oauth, s.oauth_client_secret_ciphertext,"
    " s.private_network, s.server_name, s.server_version, s.listed_at, s.created_at, s.updated_at,"
    " coalesce(m.servers_allowed, true) AS allowed, coalesce(m.internal_origins, '{}') AS internal_origins"
)
# A server with what its tenant decided: whether servers are allowed, and the internal origins (ADR-0157).
SERVER_FROM = "mcp_servers s LEFT JOIN tenant_mcp_settings m ON m.tenant_id = s.tenant_id"


class _ConnectionLimit:
    """At most `CONNECTIONS_PER_MINUTE` connections to servers per tenant and minute, per API process (T-31)."""

    def __init__(self) -> None:
        self._times: dict[uuid.UUID, collections.deque[float]] = collections.defaultdict(collections.deque)

    def take(self, tenant_id: uuid.UUID) -> None:
        now = time.monotonic()
        times = self._times[tenant_id]
        while times and times[0] <= now - 60:
            times.popleft()
        if len(times) >= CONNECTIONS_PER_MINUTE:
            raise errors.rate_limited(max(1, int(times[0] + 60 - now) + 1))
        times.append(now)


_LIMIT = _ConnectionLimit()


@dataclass(frozen=True)
class Server:
    """A row of `mcp_servers`, with what its tenant decided of servers."""

    id: uuid.UUID
    name: str
    prefix: str
    url: str
    auth: str
    generation: uuid.UUID
    oauth: OAuthSettings | None
    client_secret_ciphertext: bytes | None
    private_network: bool
    server_name: str | None
    server_version: str | None
    listed_at: datetime.datetime | None
    created_at: datetime.datetime
    updated_at: datetime.datetime
    # Whether the tenant allows its users servers (AGT-029).
    allowed: bool = True
    # The tenant's internal origins, read at each connection (AGT-041).
    internal_origins: tuple[str, ...] = ()

    @property
    def open_origin(self) -> bool:
        """Whether its address's origin may be private: the instance admin set it, or it is internal (AGT-041)."""
        return self.private_network or origin_of(self.url) in self.internal_origins

    @property
    def target(self) -> Target:
        return Target(self.url, self.open_origin)

    @property
    def host(self) -> str:
        return self.target.host

    def client_secret(self, key: bytes) -> str | None:
        if self.client_secret_ciphertext is None:
            return None
        return decrypt(key, self.id, self.client_secret_ciphertext)


def _server(row: Any) -> Server:
    return Server(
        id=row.id,
        name=row.name,
        prefix=row.prefix,
        url=row.url,
        auth=row.auth,
        generation=row.generation,
        oauth=None if row.oauth is None else OAuthSettings.from_json(row.oauth),
        client_secret_ciphertext=None
        if row.oauth_client_secret_ciphertext is None
        else bytes(row.oauth_client_secret_ciphertext),
        private_network=row.private_network,
        server_name=row.server_name,
        server_version=row.server_version,
        listed_at=row.listed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
        allowed=row.allowed,
        internal_origins=tuple(row.internal_origins),
    )


async def servers_of(connection: AsyncConnection) -> list[Server]:
    """The user's servers, by name; row-level security keeps them to their owner (ADR-0157)."""
    rows = (
        await connection.execute(
            # Names sort as people read them, at query time; the database orders by code point (ADR-0156).
            text(f'SELECT {SERVER_COLUMNS} FROM {SERVER_FROM} ORDER BY s.name COLLATE "und-x-icu", s.id')  # noqa: S608
        )
    ).all()
    return [_server(row) for row in rows]


async def find_server(connection: AsyncConnection, server_id: uuid.UUID, *, lock: bool = False) -> Server:
    row = (
        await connection.execute(
            text(
                f"SELECT {SERVER_COLUMNS} FROM {SERVER_FROM} WHERE s.id = :id"  # noqa: S608
                + (" FOR UPDATE OF s" if lock else "")
            ),
            {"id": server_id},
        )
    ).one_or_none()
    if row is None:
        raise errors.not_found()
    return _server(row)


@dataclass(frozen=True)
class TenantSettings:
    """Whether a tenant's users may use servers, and its internal origins (AGT-029, AGT-041)."""

    servers_allowed: bool = True
    internal_origins: tuple[str, ...] = ()


async def tenant_settings(connection: AsyncConnection) -> TenantSettings:
    row = (
        await connection.execute(text("SELECT servers_allowed, internal_origins FROM tenant_mcp_settings"))
    ).one_or_none()
    return TenantSettings() if row is None else TenantSettings(row.servers_allowed, tuple(row.internal_origins))


# --- Credentials (AGT-030, ADR-0099 point 3) ---


@dataclass(frozen=True)
class Credential:
    id: uuid.UUID
    kind: str
    status: str
    expires_at: datetime.datetime | None


async def credential_of(connection: AsyncConnection, server: Server) -> Credential | None:
    """The user's credential for the server, of its current generation; an older one is deleted.

    Older is judged by the generation the database has now, not by `server`, which a run read when it started:
    a run that started before a change must not delete the credential given since (ADR-0128).
    """
    row = (
        await connection.execute(
            text(
                "SELECT c.id, c.kind, c.status, c.expires_at, c.server_generation,"
                " c.server_generation = s.generation AS current"
                " FROM mcp_credentials c JOIN mcp_servers s ON s.id = c.server_id WHERE c.server_id = :id"
            ),
            {"id": server.id},
        )
    ).one_or_none()
    if row is None:
        return None
    if not row.current:
        await connection.execute(text("DELETE FROM mcp_credentials WHERE id = :id"), {"id": row.id})
        return None
    if row.server_generation != server.generation:
        # Given for the server as it is now, which this caller does not know yet.
        return None
    return Credential(row.id, row.kind, row.status, row.expires_at)


async def credential_state(connection: AsyncConnection, server: Server) -> schemas.McpCredentialState:
    if server.auth == "none":
        return "not_needed"
    credential = await credential_of(connection, server)
    if credential is None:
        return "missing"
    return "expired" if credential.status == "expired" else "valid"


async def _store_credential(
    connection: AsyncConnection,
    identity: Identity,
    server: Server,
    key: bytes,
    kind: str,
    access: str,
    refresh: str | None,
    expires_in: int | None,
) -> None:
    await connection.execute(text("DELETE FROM mcp_credentials WHERE server_id = :id"), {"id": server.id})
    credential_id = uuid7()
    await connection.execute(
        text(
            "INSERT INTO mcp_credentials (id, tenant_id, owner_id, server_id, server_generation, kind,"
            " access_token_ciphertext, refresh_token_ciphertext, expires_at, status, created_at, updated_at)"
            " VALUES (:id, :tenant, :owner, :server, :generation, :kind, :access, :refresh,"
            " CASE WHEN CAST(:expires_in AS integer) IS NULL THEN NULL"
            " ELSE now() + make_interval(secs => CAST(:expires_in AS integer)) END, 'valid', now(), now())"
        ),
        {
            "id": credential_id,
            "tenant": identity.tenant_id,
            "owner": identity.user_id,
            "server": server.id,
            "generation": server.generation,
            "kind": kind,
            "access": encrypt_labelled(key, credential_id, "access", access),
            "refresh": None if refresh is None else encrypt_labelled(key, credential_id, "refresh", refresh),
            "expires_in": expires_in,
        },
    )


async def token_for(
    engine: AsyncEngine, identity: Identity, server: Server, key: bytes, *, refused: bool = False
) -> str | None:
    """The user's token for the server, renewed first when it expires soon, or when the server `refused` it.

    The renewal holds a lock on the credential's row, so that two runs of the
    user renew it once; a renewal that fails, or a refused token that cannot
    be renewed, leaves the credential expired (ADR-0100, point 7).
    """
    if server.auth == "none":
        return None
    async with transaction(engine, identity) as connection:
        if await credential_of(connection, server) is None:
            return None
        row = (
            await connection.execute(
                text(
                    "SELECT id, kind, status, access_token_ciphertext, refresh_token_ciphertext,"
                    " expires_at <= now() + make_interval(secs => :before) AS expiring FROM mcp_credentials"
                    " WHERE server_id = :id FOR UPDATE"
                ),
                {"id": server.id, "before": RENEW_BEFORE_SECONDS},
            )
        ).one()
        if row.status == "expired":
            return None
        access = decrypt_labelled(key, row.id, "access", bytes(row.access_token_ciphertext))
        if not refused and not row.expiring:
            return access
        expired = text("UPDATE mcp_credentials SET status = 'expired', updated_at = now() WHERE id = :id")
        if row.kind != "oauth" or server.oauth is None or row.refresh_token_ciphertext is None:
            if refused:
                await connection.execute(expired, {"id": row.id})
                return None
            return access
        refresh = decrypt_labelled(key, row.id, "refresh", bytes(row.refresh_token_ciphertext))
        try:
            tokens = await renew(server.oauth, server.client_secret(key), server.url, server.open_origin, refresh)
        except OAuthError:
            await connection.execute(expired, {"id": row.id})
            return None
        await connection.execute(
            text(
                "UPDATE mcp_credentials SET access_token_ciphertext = :access,"
                " refresh_token_ciphertext = coalesce(CAST(:refresh AS bytea), refresh_token_ciphertext),"
                " expires_at = CASE WHEN CAST(:expires_in AS integer) IS NULL THEN NULL"
                " ELSE now() + make_interval(secs => CAST(:expires_in AS integer)) END,"
                " status = 'valid', updated_at = now() WHERE id = :id"
            ),
            {
                "id": row.id,
                "access": encrypt_labelled(key, row.id, "access", tokens.access_token),
                "refresh": None
                if tokens.refresh_token is None
                else encrypt_labelled(key, row.id, "refresh", tokens.refresh_token),
                "expires_in": tokens.expires_in,
            },
        )
        return tokens.access_token


# --- What the API answers ---


def _definition(listed: dict[str, Any], *, annotations: bool) -> schemas.McpToolDefinition:
    return schemas.McpToolDefinition(
        title=listed.get("title"),
        description=listed.get("description"),
        input_schema=cast(dict[str, Any], listed.get("inputSchema") or {}),
        annotations=cast(dict[str, Any] | None, listed.get("annotations")) if annotations else None,
    )


def tool_status(listed: dict[str, Any] | None, accepted: dict[str, Any] | None, problem: str | None) -> str:
    """Whether a tool is offered, and if not, why (AGT-028)."""
    if accepted is not None:
        if listed is None:
            return "gone"
        return "accepted" if problem is None and reviewed(listed) == accepted else "changed"
    return "unusable" if problem is not None else "not_accepted"


async def _tools(connection: AsyncConnection, server: Server) -> list[schemas.McpServerTool]:
    rows = (
        await connection.execute(
            text(
                "SELECT name, listed, accepted, problem, accepted_at FROM mcp_server_tools WHERE server_id = :id"
                " ORDER BY name"
            ),
            {"id": server.id},
        )
    ).all()
    return [
        schemas.McpServerTool(
            name=row.name,
            model_name=f"{server.prefix}__{row.name}",
            status=cast(Any, tool_status(row.listed, row.accepted, row.problem)),
            listed=None if row.listed is None else _definition(row.listed, annotations=True),
            accepted=None if row.accepted is None else _definition(row.accepted, annotations=False),
            digest=None if row.listed is None else digest(row.listed),
            problem=row.problem,
            accepted_at=row.accepted_at,
        )
        for row in rows
    ]


def event_status(listed: dict[str, Any] | None, accepted: dict[str, Any] | None, problem: str | None) -> str:
    """Whether an event type may trigger tasks, and if not, why (TSK-008)."""
    if accepted is not None:
        if listed is None:
            return "gone"
        return "accepted" if problem is None and event_reviewed(listed) == accepted else "changed"
    return "unusable" if problem is not None else "not_accepted"


def _event_definition(listed: dict[str, Any]) -> schemas.McpEventTypeDefinition:
    payload = listed.get("payloadSchema")
    return schemas.McpEventTypeDefinition(
        description=listed.get("description"),
        input_schema=cast(dict[str, Any], listed.get("inputSchema") or {}),
        payload_schema=cast(dict[str, Any], payload) if isinstance(payload, dict) else None,
        delivery=[str(mode) for mode in cast(list[Any], listed.get("delivery") or [])],
    )


async def _event_types(connection: AsyncConnection, server: Server) -> list[schemas.McpServerEventType]:
    rows = (
        await connection.execute(
            text(
                "SELECT name, listed, accepted, problem, accepted_at FROM mcp_server_events WHERE server_id = :id"
                " ORDER BY name"
            ),
            {"id": server.id},
        )
    ).all()
    return [
        schemas.McpServerEventType(
            name=row.name,
            status=cast(Any, event_status(row.listed, row.accepted, row.problem)),
            listed=None if row.listed is None else _event_definition(row.listed),
            accepted=None if row.accepted is None else _event_definition(row.accepted),
            digest=None if row.listed is None else event_digest(row.listed),
            problem=row.problem,
            accepted_at=row.accepted_at,
        )
        for row in rows
    ]


async def store_event_types(
    connection: AsyncConnection, server: Server, owner: Identity, types: list[EventType]
) -> None:
    """Keep the event types as just listed, as tools are kept (TSK-008, ADR-0106)."""
    found = event_problems(types)
    for item in types:
        await connection.execute(
            text(
                "INSERT INTO mcp_server_events (tenant_id, owner_id, server_id, name, listed, problem)"
                " VALUES (:tenant, :owner, :server, :name, CAST(:listed AS jsonb), :problem)"
                " ON CONFLICT (server_id, name) DO UPDATE SET listed = EXCLUDED.listed, problem = EXCLUDED.problem"
            ),
            {
                "tenant": owner.tenant_id,
                "owner": owner.user_id,
                "server": server.id,
                "name": item.name[:200],
                "listed": json.dumps(item.listed()),
                "problem": found[item.name],
            },
        )
    await connection.execute(
        text(
            "UPDATE mcp_server_events SET listed = NULL, problem = NULL WHERE server_id = :server"
            " AND NOT (name = ANY(:names))"
        ),
        {"server": server.id, "names": [item.name[:200] for item in types]},
    )
    await connection.execute(
        text("DELETE FROM mcp_server_events WHERE server_id = :server AND listed IS NULL AND accepted IS NULL"),
        {"server": server.id},
    )


async def _list_events(target: Target, token: str | None) -> list[EventType] | None:
    """The server's event types, or `None` when they could not be listed: what was kept stays."""
    try:
        return await list_event_types(target, token)
    except ServerError:
        return None


async def _view(connection: AsyncConnection, server: Server, origin: str | None) -> schemas.McpServer:
    oauth = server.oauth
    return schemas.McpServer(
        id=server.id,
        name=server.name,
        prefix=server.prefix,
        url=server.url,
        auth=cast(Any, server.auth),
        oauth=None
        if oauth is None
        else schemas.McpOAuth(
            issuer=oauth.issuer,
            client_id=oauth.client_id,
            client_registration=cast(Any, oauth.client_registration),
            has_client_secret=server.client_secret_ciphertext is not None,
            scope=oauth.scope,
            # To register with the service for a given client (ADR-0122).
            redirect_uri=redirect_uri(origin or "", server.id),
        ),
        credential=await credential_state(connection, server),
        private_network=server.private_network,
        server=None
        if server.server_name is None
        else schemas.McpServerInfo(name=server.server_name, version=server.server_version or ""),
        tools=await _tools(connection, server),
        event_types=await _event_types(connection, server),
        listed_at=server.listed_at,
        created_at=server.created_at,
        updated_at=server.updated_at,
    )


async def store_listing(connection: AsyncConnection, server: Server, owner: Identity, listing: Listing) -> None:
    """Keep the tools as just listed: `listed` and `problem` for every tool (ADR-0099, point 6)."""
    found = problems(server.prefix, listing.tools)
    # No more are kept than a server may offer; a longer listing is unusable anyway (ADR-0128).
    kept = listing.tools[:MAX_TOOLS]
    for listed in kept:
        await connection.execute(
            text(
                "INSERT INTO mcp_server_tools (tenant_id, owner_id, server_id, name, listed, problem)"
                " VALUES (:tenant, :owner, :server, :name, CAST(:listed AS jsonb), :problem)"
                " ON CONFLICT (server_id, name) DO UPDATE SET listed = EXCLUDED.listed, problem = EXCLUDED.problem"
            ),
            {
                "tenant": owner.tenant_id,
                "owner": owner.user_id,
                "server": server.id,
                "name": listed.name,
                "listed": json.dumps(listed.listed()),
                "problem": found[listed.name],
            },
        )
    names = [listed.name for listed in kept]
    await connection.execute(
        text(
            "UPDATE mcp_server_tools SET listed = NULL, problem = NULL WHERE server_id = :server"
            " AND NOT (name = ANY(:names))"
        ),
        {"server": server.id, "names": names},
    )
    await connection.execute(
        text("DELETE FROM mcp_server_tools WHERE server_id = :server AND listed IS NULL AND accepted IS NULL"),
        {"server": server.id},
    )
    await connection.execute(
        text("UPDATE mcp_servers SET server_name = :name, server_version = :version, listed_at = now() WHERE id = :id"),
        {"id": server.id, "name": listing.server_name, "version": listing.server_version},
    )


# --- Errors ---


def _refused(code: str, title: str, detail: str) -> errors.ApiError:
    return errors.ApiError(422, code, title, detail=detail)


def _unreachable(error: ServerError) -> errors.ApiError:
    if error.unauthorized:
        return _refused("mcp_server.unauthorized", "Credential refused", str(error))
    return _refused("mcp_server.unreachable", "Server unreachable", str(error))


def _oauth_unsupported(detail: str) -> errors.ApiError:
    return _refused("mcp_server.oauth_unsupported", "Sign-in unsupported", detail)


def _sign_in_failed(detail: str) -> errors.ApiError:
    return _refused("mcp_server.sign_in_failed", "Sign-in failed", detail)


def _public_origin(request: Request) -> str | None:
    origin = request.app.state.configuration.public_origin
    return origin if isinstance(origin, str) and origin else None


def _open(url: str, identity: Identity, settings: TenantSettings) -> bool:
    """Whether an address the user sets may reach private networks: the instance admin's, or at an internal
    origin of the tenant (ADR-0099, point 4, AGT-041)."""
    return identity.instance_admin or origin_of(url) in settings.internal_origins


def _check_address(url: str, identity: Identity, settings: TenantSettings) -> None:
    """Any other address is `https` (ADR-0099, point 4)."""
    if not _open(url, identity, settings) and urlsplit(url).scheme != "https":
        raise errors.invalid("/url", "https_required")


async def servers_usable(connection: AsyncConnection, identity: Identity) -> bool:
    """Whether the tenant allows servers and no tool permission takes them away from the user (AGT-029)."""
    settings = await tenant_settings(connection)
    return settings.servers_allowed and not (await permissions_of(connection, identity.user_id)).denies_servers()


async def _may_connect(connection: AsyncConnection, identity: Identity) -> TenantSettings:
    """The tenant's settings, when the user may connect to their servers: the tenant allows servers, and no
    tool permission takes them away from the user (AGT-029)."""
    settings = await tenant_settings(connection)
    if not settings.servers_allowed or (await permissions_of(connection, identity.user_id)).denies_servers():
        raise errors.permission_denied()
    return settings


async def _list(target: Target, token: str | None) -> Listing:
    try:
        return await list_tools(target, token)
    except ServerError as error:
        raise _unreachable(error) from None


async def _oauth_settings(
    request: Request,
    server_id: uuid.UUID,
    url: str,
    private_network: bool,
    client_id: str | None,
    client_secret: str | None,
) -> tuple[OAuthSettings, str | None]:
    origin = _public_origin(request)
    if origin is None:
        raise _oauth_unsupported("SIBILLO_PUBLIC_ORIGIN is not set, so sign-ins cannot come back")
    try:
        return await settings_for(url, private_network, origin, server_id, client_id, client_secret)
    except OAuthError as error:
        raise _oauth_unsupported(str(error)) from None


def _unique(error: DBAPIError) -> errors.ApiError | None:
    return errors.conflict() if sqlstate(error) == UNIQUE_VIOLATION else None


@dataclass
class _Found:
    """What adding a server found: its authentication, and its tools and event types when it needs no credential."""

    auth: str
    listing: Listing | None = None
    events: list[EventType] | None = None
    oauth: OAuthSettings | None = None
    client_secret: str | None = None


async def _find_out(
    request: Request, body: schemas.CreateMcpServerRequest, server_id: uuid.UUID, target: Target
) -> _Found:
    """Connect to a new server: with the authentication given, or else one found out (ADR-0157, point 3).

    A server that lists its tools without a credential is `none`; one that refuses and whose authorization server
    is found is `oauth`; one that refuses otherwise is `token`.
    """
    url = target.url
    if body.auth == "token":
        return _Found("token")
    if body.auth == "oauth":
        oauth, secret = await _oauth_settings(
            request, server_id, url, target.private_network, body.oauth_client_id, body.oauth_client_secret
        )
        return _Found("oauth", oauth=oauth, client_secret=secret)
    try:
        listing = await list_tools(target, None)
    except ServerError as error:
        if body.auth == "none" or not error.unauthorized:
            raise _unreachable(error) from None
        origin = _public_origin(request)
        if origin is None:
            return _Found("token")
        try:
            oauth, secret = await settings_for(
                url, target.private_network, origin, server_id, body.oauth_client_id, body.oauth_client_secret
            )
        except OAuthError:
            if body.oauth_client_id is not None:
                raise _oauth_unsupported("the server's authorization server could not be found") from None
            return _Found("token")
        return _Found("oauth", oauth=oauth, client_secret=secret)
    return _Found("none", listing=listing, events=await _list_events(target, None))


# --- The user's own servers (AGT-019, AGT-028 to AGT-031, ADR-0157) ---


@router.post("/mcp-servers", status_code=status.HTTP_201_CREATED, response_model=schemas.McpServer)
async def create_mcp_server(
    body: schemas.CreateMcpServerRequest, request: Request, identity: Authenticated, engine: Engine, key: SecretKey
) -> schemas.McpServer:
    url = str(body.url)
    if body.auth not in (None, "oauth") and (body.oauth_client_id is not None or body.oauth_client_secret is not None):
        raise errors.invalid("/oauth_client_id", "only_for_oauth")
    if body.oauth_client_secret is not None and body.oauth_client_id is None:
        raise errors.invalid("/oauth_client_secret", "without_client_id")
    async with transaction(engine, identity) as connection:
        settings = await _may_connect(connection, identity)
        count = (await connection.execute(text("SELECT count(*) FROM mcp_servers"))).scalar_one()
        taken = (
            await connection.execute(
                text("SELECT 1 FROM mcp_servers WHERE prefix = :prefix OR name = :name"),
                {"prefix": body.prefix, "name": body.name},
            )
        ).first()
    _check_address(url, identity, settings)
    if count >= MAX_SERVERS or taken is not None:
        raise errors.conflict()
    target = Target(url, _open(url, identity, settings))
    # Known before discovery: the server's redirect address and client document name it (ADR-0122).
    server_id = uuid7()
    if body.auth != "token":
        _LIMIT.take(identity.tenant_id)
    found = await _find_out(request, body, server_id, target)
    try:
        async with transaction(engine, identity) as connection:
            await connection.execute(
                text(
                    "INSERT INTO mcp_servers (id, tenant_id, owner_id, name, prefix, url, auth, generation, oauth,"
                    " oauth_client_secret_ciphertext, private_network, created_at, updated_at) VALUES (:id,"
                    " :tenant, :owner, :name, :prefix, :url, :auth, :generation, CAST(:oauth AS jsonb), :secret,"
                    " :private_network, now(), now())"
                ),
                {
                    "id": server_id,
                    "tenant": identity.tenant_id,
                    "owner": identity.user_id,
                    "name": body.name,
                    "prefix": body.prefix,
                    "url": url,
                    "auth": found.auth,
                    "generation": uuid.uuid4(),
                    "oauth": None if found.oauth is None else json.dumps(found.oauth.to_json()),
                    "secret": None if found.client_secret is None else encrypt(key, server_id, found.client_secret),
                    # Only the instance admin's address is private by itself; an internal origin is read at each
                    # connection (AGT-041).
                    "private_network": identity.instance_admin,
                },
            )
            server = await find_server(connection, server_id)
            if found.listing is not None:
                await store_listing(connection, server, identity, found.listing)
                server = await find_server(connection, server_id)
            if found.events is not None:
                await store_event_types(connection, server, identity, found.events)
            return await _view(connection, server, _public_origin(request))
    except DBAPIError as error:
        if (refusal := _unique(error)) is not None:
            raise refusal from None
        raise


@router.get("/mcp-servers", response_model=schemas.McpServerList)
async def list_mcp_servers(request: Request, identity: Authenticated, engine: Engine) -> schemas.McpServerList:
    origin = _public_origin(request)
    async with transaction(engine, identity) as connection:
        settings = await tenant_settings(connection)
        permissions = await permissions_of(connection, identity.user_id)
        return schemas.McpServerList(
            items=[await _view(connection, server, origin) for server in await servers_of(connection)],
            allowed=settings.servers_allowed,
            denied=permissions.denies_servers(),
        )


@router.get("/mcp-servers/{server_id}", response_model=schemas.McpServer)
async def get_mcp_server(
    server_id: uuid.UUID, request: Request, identity: Authenticated, engine: Engine
) -> schemas.McpServer:
    async with transaction(engine, identity) as connection:
        return await _view(connection, await find_server(connection, server_id), _public_origin(request))


@router.patch("/mcp-servers/{server_id}", response_model=schemas.McpServer)
async def update_mcp_server(
    server_id: uuid.UUID,
    body: schemas.UpdateMcpServerRequest,
    request: Request,
    identity: Authenticated,
    engine: Engine,
    key: SecretKey,
) -> schemas.McpServer:
    present = body.model_fields_set
    if not present:
        raise errors.invalid("/", "empty")
    for name in ("name", "url", "auth"):
        if name in present and getattr(body, name) is None:
            raise errors.invalid(f"/{name}", "null")
    async with transaction(engine, identity) as connection:
        server = await find_server(connection, server_id)
    url = str(body.url) if "url" in present else server.url
    auth = body.auth if "auth" in present and body.auth is not None else server.auth
    moved = "url" in present and not same_address(url, server.url)
    client_changed = bool(present & {"oauth_client_id", "oauth_client_secret"})
    if client_changed and auth != "oauth":
        raise errors.invalid("/oauth_client_id", "only_for_oauth")
    # A client secret goes only to the address it was given for: a new address needs it again, or another client
    # (AGT-030, ADR-0128).
    if (
        moved
        and auth == "oauth"
        and server.client_secret_ciphertext is not None
        and not present & {"oauth_client_id", "oauth_client_secret"}
    ):
        raise errors.invalid("/oauth_client_secret", "required_with_new_address")
    new_generation = moved or auth != server.auth or client_changed
    private_network = server.private_network
    target = server.target
    if new_generation:
        # Connecting to the server again needs the tenant to allow servers (AGT-029).
        async with transaction(engine, identity) as connection:
            settings = await _may_connect(connection, identity)
        if moved:
            _check_address(url, identity, settings)
            # A new address is private only when the instance admin sets it (ADR-0099, point 4).
            private_network = identity.instance_admin
        target = Target(url, _open(url, identity, settings) if moved else server.open_origin)
    listing: Listing | None = None
    events: list[EventType] | None = None
    oauth, client_secret_ciphertext = server.oauth, server.client_secret_ciphertext
    if new_generation and auth == "none":
        _LIMIT.take(identity.tenant_id)
        listing = await _list(target, None)
        events = await _list_events(target, None)
    if new_generation and auth == "oauth":
        client_id = (
            body.oauth_client_id
            if "oauth_client_id" in present
            else (oauth.client_id if oauth is not None and oauth.client_registration == "given" else None)
        )
        secret = body.oauth_client_secret if "oauth_client_secret" in present else server.client_secret(key)
        if client_id is None:
            secret = None
        _LIMIT.take(identity.tenant_id)
        oauth, plain = await _oauth_settings(request, server_id, url, target.private_network, client_id, secret)
        client_secret_ciphertext = None if plain is None else encrypt(key, server_id, plain)
    if auth != "oauth":
        oauth, client_secret_ciphertext = None, None
    try:
        async with transaction(engine, identity) as connection:
            await connection.execute(
                text(
                    "UPDATE mcp_servers SET name = :name, url = :url, auth = :auth,"
                    " private_network = :private_network, oauth = CAST(:oauth AS jsonb),"
                    " oauth_client_secret_ciphertext = :secret,"
                    " generation = CASE WHEN :new_generation THEN gen_random_uuid() ELSE generation END,"
                    " updated_at = now() WHERE id = :id"
                ),
                {
                    "id": server_id,
                    "name": body.name if "name" in present else server.name,
                    "url": url,
                    "auth": auth,
                    "private_network": private_network,
                    "oauth": None if oauth is None else json.dumps(oauth.to_json()),
                    "secret": client_secret_ciphertext,
                    "new_generation": new_generation,
                },
            )
            if moved:
                # It may be another server: nothing of the old one is accepted (ADR-0099, point 6).
                await connection.execute(
                    text("UPDATE mcp_server_tools SET accepted = NULL, accepted_at = NULL WHERE server_id = :id"),
                    {"id": server_id},
                )
                # Nor any of its event types (TSK-008).
                await connection.execute(
                    text("UPDATE mcp_server_events SET accepted = NULL, accepted_at = NULL WHERE server_id = :id"),
                    {"id": server_id},
                )
                if events is None:
                    await connection.execute(
                        text("DELETE FROM mcp_server_events WHERE server_id = :id"), {"id": server_id}
                    )
                await connection.execute(
                    text("UPDATE mcp_servers SET listed_at = NULL WHERE id = :id"), {"id": server_id}
                )
                if listing is None:
                    await connection.execute(
                        text("DELETE FROM mcp_server_tools WHERE server_id = :id"), {"id": server_id}
                    )
            if new_generation:
                await connection.execute(text("DELETE FROM mcp_sign_ins WHERE server_id = :id"), {"id": server_id})
            server = await find_server(connection, server_id)
            if listing is not None:
                await store_listing(connection, server, identity, listing)
                server = await find_server(connection, server_id)
            if events is not None:
                await store_event_types(connection, server, identity, events)
            return await _view(connection, server, _public_origin(request))
    except DBAPIError as error:
        if (refusal := _unique(error)) is not None:
            raise refusal from None
        raise


@router.delete("/mcp-servers/{server_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_mcp_server(server_id: uuid.UUID, identity: Authenticated, engine: Engine) -> Response:
    async with transaction(engine, identity) as connection:
        await find_server(connection, server_id)
        # Its tools, event types, credential, sign-ins, and the grants and triggers that name it go with it.
        await connection.execute(text("DELETE FROM mcp_servers WHERE id = :id"), {"id": server_id})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def _listed_with_credential(
    engine: AsyncEngine, identity: Identity, server: Server, key: bytes
) -> tuple[Listing, list[EventType] | None]:
    """The server's tools and event types, listed with the user's credential, renewed once if refused."""
    token = await token_for(engine, identity, server, key)
    if server.auth != "none" and token is None:
        raise _refused(
            "mcp_server.credential_missing",
            "No credential",
            "connect your account to the server to list its tools",
        )
    try:
        listing = await list_tools(server.target, token)
    except ServerError as error:
        if not error.unauthorized or server.auth != "oauth":
            raise _unreachable(error) from None
        token = await token_for(engine, identity, server, key, refused=True)
        if token is None:
            raise _unreachable(error) from None
        listing = await _list(server.target, token)
    return listing, await _list_events(server.target, token)


@router.post("/mcp-servers/{server_id}/refresh", response_model=schemas.McpServer)
async def refresh_mcp_server(
    server_id: uuid.UUID, request: Request, identity: Authenticated, engine: Engine, key: SecretKey
) -> schemas.McpServer:
    async with transaction(engine, identity) as connection:
        server = await find_server(connection, server_id)
        await _may_connect(connection, identity)
    _LIMIT.take(identity.tenant_id)
    listing, events = await _listed_with_credential(engine, identity, server, key)
    async with transaction(engine, identity) as connection:
        await store_listing(connection, server, identity, listing)
        if events is not None:
            await store_event_types(connection, server, identity, events)
        return await _view(connection, await find_server(connection, server_id), _public_origin(request))


@router.put("/mcp-servers/{server_id}/accepted-tools", response_model=schemas.McpServer)
async def set_accepted_mcp_tools(
    server_id: uuid.UUID,
    body: schemas.AcceptedMcpToolsRequest,
    request: Request,
    identity: Authenticated,
    engine: Engine,
) -> schemas.McpServer:
    names = [item.name for item in body.tools]
    if len(set(names)) != len(names):
        raise errors.invalid("/tools", "an item is listed twice")
    async with transaction(engine, identity) as connection:
        server = await find_server(connection, server_id, lock=True)
        rows = {
            row.name: row
            for row in await connection.execute(
                text("SELECT name, listed, problem FROM mcp_server_tools WHERE server_id = :id"), {"id": server_id}
            )
        }
        for item in body.tools:
            row = rows.get(item.name)
            # Refused when the listing changed since the user saw it, or the tool cannot be accepted (AGT-028).
            if row is None or row.listed is None or row.problem is not None or digest(row.listed) != item.digest:
                raise errors.conflict()
        await connection.execute(
            text(
                "UPDATE mcp_server_tools SET accepted = NULL, accepted_at = NULL"
                " WHERE server_id = :id AND NOT (name = ANY(:names))"
            ),
            {"id": server_id, "names": names},
        )
        for item in body.tools:
            await connection.execute(
                text(
                    "UPDATE mcp_server_tools SET accepted = CAST(:accepted AS jsonb), accepted_at = now()"
                    " WHERE server_id = :id AND name = :name"
                ),
                {"id": server_id, "name": item.name, "accepted": json.dumps(reviewed(rows[item.name].listed))},
            )
        await connection.execute(
            text("DELETE FROM mcp_server_tools WHERE server_id = :id AND listed IS NULL AND accepted IS NULL"),
            {"id": server_id},
        )
        return await _view(connection, server, _public_origin(request))


@router.put("/mcp-servers/{server_id}/accepted-event-types", response_model=schemas.McpServer)
async def set_accepted_mcp_event_types(
    server_id: uuid.UUID,
    body: schemas.AcceptedMcpEventTypesRequest,
    request: Request,
    identity: Authenticated,
    engine: Engine,
) -> schemas.McpServer:
    names = [item.name for item in body.event_types]
    if len(set(names)) != len(names):
        raise errors.invalid("/event_types", "an item is listed twice")
    async with transaction(engine, identity) as connection:
        server = await find_server(connection, server_id, lock=True)
        rows = {
            row.name: row
            for row in await connection.execute(
                text("SELECT name, listed, problem FROM mcp_server_events WHERE server_id = :id"), {"id": server_id}
            )
        }
        for item in body.event_types:
            row = rows.get(item.name)
            # Refused when the listing changed since the user saw it, or the type cannot be accepted (TSK-008).
            if row is None or row.listed is None or row.problem is not None or event_digest(row.listed) != item.digest:
                raise errors.conflict()
        await connection.execute(
            text(
                "UPDATE mcp_server_events SET accepted = NULL, accepted_at = NULL"
                " WHERE server_id = :id AND NOT (name = ANY(:names))"
            ),
            {"id": server_id, "names": names},
        )
        for item in body.event_types:
            await connection.execute(
                text(
                    "UPDATE mcp_server_events SET accepted = CAST(:accepted AS jsonb), accepted_at = now()"
                    " WHERE server_id = :id AND name = :name"
                ),
                {"id": server_id, "name": item.name, "accepted": json.dumps(event_reviewed(rows[item.name].listed))},
            )
        await connection.execute(
            text("DELETE FROM mcp_server_events WHERE server_id = :id AND listed IS NULL AND accepted IS NULL"),
            {"id": server_id},
        )
        return await _view(connection, server, _public_origin(request))


# --- The user's credential (AGT-030, AGT-031) ---


async def _usable(connection: AsyncConnection, identity: Identity, server_id: uuid.UUID, auth: str) -> Server:
    """A server of the user's they may connect to: the tenant allows servers, a tool permission does not take
    them away, and it has that authentication."""
    server = await find_server(connection, server_id)
    await _may_connect(connection, identity)
    if server.auth != auth:
        raise errors.conflict()
    return server


@router.put("/mcp-servers/{server_id}/credential", response_model=schemas.McpServer)
async def set_mcp_credential(
    server_id: uuid.UUID,
    body: schemas.McpCredentialRequest,
    request: Request,
    identity: Authenticated,
    engine: Engine,
    key: SecretKey,
) -> schemas.McpServer:
    async with transaction(engine, identity) as connection:
        server = await _usable(connection, identity, server_id, "token")
    _LIMIT.take(identity.tenant_id)
    # Tried first; the listing is kept for the owner's review (AGT-030, ADR-0157).
    listing = await _list(server.target, body.token)
    events = await _list_events(server.target, body.token)
    async with transaction(engine, identity) as connection:
        await _store_credential(connection, identity, server, key, "token", body.token, None, None)
        await store_listing(connection, server, identity, listing)
        if events is not None:
            await store_event_types(connection, server, identity, events)
        return await _view(connection, await find_server(connection, server_id), _public_origin(request))


@router.delete("/mcp-servers/{server_id}/credential", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def delete_mcp_credential(server_id: uuid.UUID, identity: Authenticated, engine: Engine) -> Response:
    async with transaction(engine, identity) as connection:
        await find_server(connection, server_id)
        # The tokens are forgotten, not revoked at the service (ADR-0100, point 8).
        await connection.execute(text("DELETE FROM mcp_credentials WHERE server_id = :id"), {"id": server_id})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/mcp-client/{server_id}", response_model=schemas.McpClientMetadata)
async def get_mcp_client_metadata(server_id: uuid.UUID, request: Request) -> schemas.McpClientMetadata:
    """Sibillo's Client ID Metadata Document for one server, without authentication and without looking the
    server up: it holds nothing secret, and names that server's redirect address alone (ADR-0100, ADR-0122)."""
    origin = _public_origin(request)
    if origin is None or client_metadata_url(origin, server_id) is None:
        raise errors.not_found()
    return schemas.McpClientMetadata.model_validate(client_metadata(origin, server_id))


def _state_hash(state: str) -> bytes:
    return hashlib.sha256(state.encode()).digest()


@router.post(
    "/mcp-servers/{server_id}/sign-in", status_code=status.HTTP_201_CREATED, response_model=schemas.McpSignInStarted
)
async def start_mcp_sign_in(
    server_id: uuid.UUID, request: Request, identity: Authenticated, engine: Engine
) -> schemas.McpSignInStarted:
    origin = _public_origin(request)
    async with transaction(engine, identity) as connection:
        server = await _usable(connection, identity, server_id, "oauth")
        if origin is None or server.oauth is None:
            raise errors.conflict()
        await connection.execute(text("DELETE FROM mcp_sign_ins WHERE expires_at < now()"))
        # At most ten pending sign-ins of a user: a new one takes the place of the oldest (ADR-0128).
        await connection.execute(
            text(
                "DELETE FROM mcp_sign_ins WHERE id IN (SELECT id FROM mcp_sign_ins WHERE owner_id = :owner"
                " ORDER BY created_at DESC OFFSET :keep)"
            ),
            {"owner": identity.user_id, "keep": MAX_PENDING_SIGN_INS - 1},
        )
        state, verifier = secrets.token_urlsafe(32), new_verifier()
        expires_at = (
            await connection.execute(
                text(
                    "INSERT INTO mcp_sign_ins (id, tenant_id, owner_id, server_id, server_generation, state_hash,"
                    " code_verifier, created_at, expires_at) VALUES (:id, :tenant, :owner, :server, :generation,"
                    " :hash, :verifier, now(), now() + make_interval(mins => :minutes)) RETURNING expires_at"
                ),
                {
                    "id": uuid7(),
                    "tenant": identity.tenant_id,
                    "owner": identity.user_id,
                    "server": server.id,
                    "generation": server.generation,
                    "hash": _state_hash(state),
                    "verifier": verifier,
                    "minutes": SIGN_IN_MINUTES,
                },
            )
        ).scalar_one()
    return schemas.McpSignInStarted(
        authorization_url=authorization_url(server.oauth, server.url, origin, server.id, state, verifier),
        expires_at=expires_at,
    )


@router.post("/mcp-sign-in", response_model=schemas.McpServer)
async def complete_mcp_sign_in(
    body: schemas.CompleteMcpSignInRequest, request: Request, identity: Authenticated, engine: Engine, key: SecretKey
) -> schemas.McpServer:
    origin = _public_origin(request)
    async with transaction(engine, identity) as connection:
        # Only a pending sign-in of the same user, used up at once (ADR-0100, point 5).
        found = (
            await connection.execute(
                text(
                    "DELETE FROM mcp_sign_ins WHERE state_hash = :hash"
                    " RETURNING server_id, server_generation, code_verifier, expires_at > now() AS pending"
                ),
                {"hash": _state_hash(body.state)},
            )
        ).one_or_none()
        server = None if found is None else await find_server(connection, found.server_id)
    if found is None or server is None or not found.pending:
        raise _sign_in_failed("no pending sign-in of yours has this state")
    # The redirect came back at the address of the server the sign-in was for, or it is a mix-up (ADR-0122).
    if found.server_id != body.server_id:
        raise _sign_in_failed("the redirect came back at another server's address")
    if server.generation != found.server_generation or server.oauth is None or origin is None:
        raise _sign_in_failed("the server changed since the sign-in started")
    if not server.allowed:
        raise _sign_in_failed("an admin turned remote MCP servers off")
    if body.error is not None or body.code is None:
        raise _sign_in_failed(f"the service answered {body.error or 'without a code'}")
    if (body.iss is not None or server.oauth.iss_parameter_supported) and not same_address(
        body.iss or "", server.oauth.issuer
    ):
        raise _sign_in_failed("the redirect came from another issuer")
    _LIMIT.take(identity.tenant_id)
    try:
        tokens = await exchange(
            server.oauth,
            server.client_secret(key),
            server.url,
            server.open_origin,
            origin,
            server.id,
            body.code,
            found.code_verifier,
        )
    except OAuthError as error:
        raise _sign_in_failed(str(error)) from None
    try:
        # Tried, and the listing kept for the owner's review (ADR-0157).
        listing = await list_tools(server.target, tokens.access_token)
    except ServerError as error:
        raise _sign_in_failed(str(error)) from None
    events = await _list_events(server.target, tokens.access_token)
    async with transaction(engine, identity) as connection:
        await _store_credential(
            connection, identity, server, key, "oauth", tokens.access_token, tokens.refresh_token, tokens.expires_in
        )
        await store_listing(connection, server, identity, listing)
        if events is not None:
            await store_event_types(connection, server, identity, events)
        return await _view(connection, await find_server(connection, server.id), origin)


# --- The tenant's settings of servers, for tenant admins (AGT-029, AGT-041) ---


def _settings_out(settings: TenantSettings) -> schemas.McpSettingsOut:
    return schemas.McpSettingsOut(
        servers_allowed=settings.servers_allowed, internal_origins=list(settings.internal_origins)
    )


@router.get("/tenant/mcp-settings", response_model=schemas.McpSettingsOut)
async def get_mcp_settings(identity: Authenticated, engine: Engine) -> schemas.McpSettingsOut:
    if not identity.tenant_admin:
        raise errors.permission_denied()
    async with transaction(engine, identity) as connection:
        return _settings_out(await tenant_settings(connection))


def _normalized_origin(origin: str, index: int) -> str:
    """An origin as the tenant keeps it: lowercase, with a port Sibillo can reach (AGT-041)."""
    parts = urlsplit(origin.lower())
    try:
        port = parts.port
    except ValueError:
        port = None
    if port is None or not 0 < port < 65536 or parts.hostname is None:
        raise errors.invalid(f"/internal_origins/{index}", "not_an_origin")
    return origin.lower()


@router.patch("/tenant/mcp-settings", response_model=schemas.McpSettingsOut)
async def update_mcp_settings(
    body: schemas.UpdateMcpSettingsRequest, identity: Authenticated, engine: Engine
) -> schemas.McpSettingsOut:
    if not identity.tenant_admin:
        raise errors.permission_denied()
    errors.present(body, required=("servers_allowed", "internal_origins"))
    origins = [_normalized_origin(origin, index) for index, origin in enumerate(body.internal_origins or ())]
    if len(set(origins)) != len(origins):
        raise errors.invalid("/internal_origins", "an item is listed twice")
    async with transaction(engine, identity) as connection:
        current = await tenant_settings(connection)
        # Only the instance admin opens the local network to every user's servers (AGT-041).
        if body.internal_origins is None:
            origins = list(current.internal_origins)
        elif tuple(origins) != current.internal_origins and not identity.instance_admin:
            raise errors.permission_denied()
        await connection.execute(
            text(
                "INSERT INTO tenant_mcp_settings (tenant_id, servers_allowed, internal_origins, updated_at)"
                " VALUES (:tenant, :allowed, :origins, now()) ON CONFLICT (tenant_id) DO UPDATE"
                " SET servers_allowed = EXCLUDED.servers_allowed, internal_origins = EXCLUDED.internal_origins,"
                " updated_at = now()"
            ),
            {
                "tenant": identity.tenant_id,
                # What the request leaves out stays (API-005, ADR-0167).
                "allowed": current.servers_allowed if body.servers_allowed is None else body.servers_allowed,
                "origins": origins,
            },
        )
        return _settings_out(await tenant_settings(connection))
