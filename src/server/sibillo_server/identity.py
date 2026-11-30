"""Signing in through the household's identity provider, and linking an identity to an account (AUTH-003, AUTH-015).

As ADR-0152 decides: one OpenID Connect provider per instance, set by the
instance admin; the authorization code flow with PKCE (`S256`), a nonce and a
state, bound to the browser by a cookie; the ID token taken only from the
token endpoint, over TLS, and checked but for its signature; the account
chosen only by the issuer and the subject of a link its user made.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from urllib.parse import quote, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from sibillo_server import errors, schemas
from sibillo_server.auth import (
    Authenticated,
    Engine,
    authenticate,
    check_attempt,
    confirm_password,
    open_session,
    record_attempt,
    request_source,
)
from sibillo_server.config import ApiConfiguration, IdentityProviderConfiguration, secure_address
from sibillo_server.credentials import token_hash, uuid7
from sibillo_server.database import UNIQUE_VIOLATION, Identity, sqlstate, transaction
from sibillo_server.endpoints import bounded_client

router = APIRouter()

# The cookie that binds a sign-in to the browser that started it (ADR-0152, point 5; T-58).
IDENTITY_COOKIE = "__Host-sibillo_identity"
# The page of the web app the provider redirects to, which sends what it received to the API.
REDIRECT_PATH = "/identity-sign-in"
SIGN_IN_SECONDS = 10 * 60
METADATA_SECONDS = 10 * 60
# How far the clocks of Sibillo and the provider may disagree.
SKEW_SECONDS = 60
SCOPE = "openid profile email"
SUBJECT_CHARACTERS = 255
LABEL_CHARACTERS = 255
TIMEOUT = httpx.Timeout(15, connect=10)
BASIC, POST = "client_secret_basic", "client_secret_post"


@dataclass(frozen=True)
class Metadata:
    """What Sibillo keeps of the provider's metadata (ADR-0152, point 7)."""

    authorization_endpoint: str
    token_endpoint: str
    userinfo_endpoint: str | None
    # Whether the provider returns its issuer with the code (RFC 9207).
    returns_issuer: bool
    authentication_methods: tuple[str, ...]


# The metadata read last of each issuer, and when.
_metadata: dict[str, tuple[float, Metadata]] = {}


class _StepError(Exception):
    """A step of a sign-in that failed; the message names it, for `detail`."""


def _configuration(request: Request) -> ApiConfiguration:
    configuration = request.app.state.configuration
    if not isinstance(configuration, ApiConfiguration):
        raise RuntimeError("the configuration is not loaded")
    return configuration


def _provider(request: Request) -> IdentityProviderConfiguration | None:
    return _configuration(request).identity_provider


def _required_provider(request: Request) -> IdentityProviderConfiguration:
    provider = _provider(request)
    if provider is None:
        raise errors.identity_provider_unavailable()
    return provider


def _redirect_uri(request: Request) -> str:
    return f"{_configuration(request).public_origin}{REDIRECT_PATH}"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))  # pyright: ignore[reportUnknownVariableType]


async def _json(response: httpx.Response) -> dict[str, Any]:
    try:
        document = json.loads(await response.aread())
    except (ValueError, UnicodeDecodeError):
        raise _StepError("not JSON") from None
    if not isinstance(document, dict):
        raise _StepError("not a JSON object")
    return document  # pyright: ignore[reportUnknownVariableType]


async def read_metadata(provider: IdentityProviderConfiguration) -> Metadata:
    """The provider's metadata, read again after 10 minutes; anything that does not match is unavailable."""
    cached = _metadata.get(provider.issuer)
    if cached is not None and time.monotonic() - cached[0] < METADATA_SECONDS:
        return cached[1]
    address = f"{provider.issuer.rstrip('/')}/.well-known/openid-configuration"
    try:
        async with bounded_client(private_network=True, timeout=TIMEOUT) as client:
            response = await client.get(address, headers={"Accept": "application/json"})
            if response.status_code != status.HTTP_200_OK:
                raise _StepError(f"status {response.status_code}")
            document = await _json(response)
    except (httpx.HTTPError, _StepError):
        raise errors.identity_provider_unavailable() from None
    authorization, token, userinfo = (
        document.get(name) for name in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint")
    )
    if (
        document.get("issuer") != provider.issuer
        or not isinstance(authorization, str)
        or not isinstance(token, str)
        or not secure_address(authorization)
        or not secure_address(token)
        or "code" not in _strings(document.get("response_types_supported"))
        or "S256" not in _strings(document.get("code_challenge_methods_supported"))
    ):
        raise errors.identity_provider_unavailable()
    methods = _strings(document.get("token_endpoint_auth_methods_supported")) or (BASIC,)
    metadata = Metadata(
        authorization_endpoint=authorization,
        token_endpoint=token,
        userinfo_endpoint=userinfo if isinstance(userinfo, str) and secure_address(userinfo) else None,
        returns_issuer=document.get("authorization_response_iss_parameter_supported") is True,
        authentication_methods=methods,
    )
    _metadata[provider.issuer] = (time.monotonic(), metadata)
    return metadata


def _clear_cookie() -> dict[str, str]:
    """The header that forgets the sign-in's cookie, also on a refusal."""
    return {"Set-Cookie": f"{IDENTITY_COOKIE}=; Max-Age=0; Path=/; Secure; HttpOnly; SameSite=lax"}


async def _start(
    request: Request,
    response: Response,
    engine: Engine,
    provider: IdentityProviderConfiguration,
    purpose: Literal["sign_in", "link"],
    identity: Identity | None,
) -> schemas.IdentitySignInStarted:
    """A pending sign-in, bound to this browser by a cookie, and the provider's address to open (ADR-0152, point 5)."""
    metadata = await read_metadata(provider)
    state, browser, verifier, nonce = (
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(32),
        secrets.token_urlsafe(48),
        secrets.token_urlsafe(24),
    )
    async with transaction(engine, identity) as connection:
        started = (
            await connection.execute(
                text(
                    "SELECT allowed, retry_after_seconds, expires_at FROM auth_start_identity_sign_in(:purpose,"
                    " :state_hash, :browser_hash, :verifier, :nonce, :source)"
                ),
                {
                    "purpose": purpose,
                    "state_hash": token_hash(state),
                    "browser_hash": token_hash(browser),
                    "verifier": verifier,
                    "nonce": nonce,
                    "source": request_source(request),
                },
            )
        ).one()
    if not started.allowed:
        raise errors.rate_limited(started.retry_after_seconds)
    query = urlencode(
        {
            "response_type": "code",
            "client_id": provider.client_id,
            "redirect_uri": _redirect_uri(request),
            "scope": SCOPE,
            "state": state,
            "nonce": nonce,
            "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
        }
    )
    separator = "&" if urlsplit(metadata.authorization_endpoint).query else "?"
    response.set_cookie(
        IDENTITY_COOKIE, browser, max_age=SIGN_IN_SECONDS, path="/", secure=True, httponly=True, samesite="lax"
    )
    response.status_code = status.HTTP_201_CREATED
    return schemas.IdentitySignInStarted(
        authorization_url=f"{metadata.authorization_endpoint}{separator}{query}", expires_at=started.expires_at
    )


@router.get("/auth/identity-provider", response_model=schemas.IdentityProvider)
async def get_identity_provider(request: Request) -> schemas.IdentityProvider:
    provider = _provider(request)
    return schemas.IdentityProvider(name=None if provider is None else provider.name)


@router.post(
    "/auth/identity-provider/sign-in", status_code=status.HTTP_201_CREATED, response_model=schemas.IdentitySignInStarted
)
async def start_identity_sign_in(request: Request, response: Response, engine: Engine) -> schemas.IdentitySignInStarted:
    """Start signing in through the identity provider (AUTH-003)."""
    provider = _required_provider(request)
    # A source over the limits starts nothing (AUTH-006).
    await check_attempt(engine, "", request_source(request))
    return await _start(request, response, engine, provider, "sign_in", None)


@router.post("/me/identity/link", status_code=status.HTTP_201_CREATED, response_model=schemas.IdentitySignInStarted)
async def start_identity_link(
    body: schemas.PasswordConfirmation, request: Request, response: Response, identity: Authenticated, engine: Engine
) -> schemas.IdentitySignInStarted:
    """Start linking an identity of the identity provider, with the user's password (AUTH-015)."""
    provider = _required_provider(request)
    await confirm_password(request, engine, identity, body.password)
    async with transaction(engine, identity) as connection:
        linked = (
            await connection.execute(
                text("SELECT 1 FROM linked_identities WHERE user_id = :id"), {"id": identity.user_id}
            )
        ).first()
    if linked is not None:
        raise errors.conflict()
    return await _start(request, response, engine, provider, "link", identity)


async def _optional_identity(request: Request, engine: Engine) -> Identity | None:
    """The request's session, if it has one: a link completes only in its user's (AUTH-015)."""
    try:
        return await authenticate(request, engine)
    except errors.ApiError:
        return None


type MaybeAuthenticated = Annotated[Identity | None, Depends(_optional_identity)]


@dataclass(frozen=True)
class _Verified:
    subject: str
    claims: dict[str, Any]
    access_token: str | None


async def _exchange(
    request: Request, provider: IdentityProviderConfiguration, metadata: Metadata, code: str, verifier: str
) -> _Verified:
    """The code exchanged at the token endpoint, and its ID token checked (ADR-0152, point 6)."""
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": _redirect_uri(request),
        "code_verifier": verifier,
    }
    headers = {"Accept": "application/json"}
    if provider.client_secret is None:
        form["client_id"] = provider.client_id
    elif BASIC not in metadata.authentication_methods and POST in metadata.authentication_methods:
        form |= {"client_id": provider.client_id, "client_secret": provider.client_secret}
    else:
        # RFC 6749, 2.3.1: each part form-encoded before Basic.
        pair = f"{quote(provider.client_id, safe='')}:{quote(provider.client_secret, safe='')}"
        headers["Authorization"] = f"Basic {base64.b64encode(pair.encode()).decode()}"
    try:
        async with bounded_client(private_network=True, timeout=TIMEOUT) as client:
            response = await client.post(metadata.token_endpoint, data=form, headers=headers)
            if response.status_code != status.HTTP_200_OK:
                raise _StepError(f"token: status {response.status_code}")
            answer = await _json(response)
    except httpx.HTTPError:
        raise _StepError("token: unreachable") from None
    id_token = answer.get("id_token")
    if not isinstance(id_token, str):
        raise _StepError("token: no id_token")
    claims = _id_token_claims(id_token)
    _check(claims, provider)
    access_token = answer.get("access_token")
    return _Verified(claims["sub"], claims, access_token if isinstance(access_token, str) else None)


def _id_token_claims(id_token: str) -> dict[str, Any]:
    """The claims of a compact JWS; its signature is not checked, since it came over TLS from the token endpoint."""
    parts = id_token.split(".")
    if len(parts) != 3:
        raise _StepError("id_token: form")
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise _StepError("id_token: form") from None
    if not isinstance(claims, dict):
        raise _StepError("id_token: form")
    return claims  # pyright: ignore[reportUnknownVariableType]


def _check(claims: dict[str, Any], provider: IdentityProviderConfiguration) -> None:
    """The claims of ADR-0152, point 6, but the nonce, which the caller checks against its sign-in."""
    now = time.time()
    audience = claims.get("aud")
    audiences = (audience,) if isinstance(audience, str) else _strings(audience)
    authorized = claims.get("azp")
    expires, issued, subject = claims.get("exp"), claims.get("iat"), claims.get("sub")
    for step, failed in (
        ("iss", claims.get("iss") != provider.issuer),
        ("aud", provider.client_id not in audiences),
        ("azp", (len(audiences) > 1 or authorized is not None) and authorized != provider.client_id),
        ("exp", not isinstance(expires, int | float) or isinstance(expires, bool) or expires <= now - SKEW_SECONDS),
        ("iat", not isinstance(issued, int | float) or isinstance(issued, bool) or issued > now + SKEW_SECONDS),
        ("sub", not isinstance(subject, str) or not 1 <= len(subject) <= SUBJECT_CHARACTERS),
    ):
        if failed:
            raise _StepError(f"id_token: {step}")


def _claim(claims: dict[str, Any], *names: str) -> str | None:
    for name in names:
        value = claims.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()[:LABEL_CHARACTERS]
    return None


async def _label(metadata: Metadata, verified: _Verified) -> str:
    """Which identity it is, for the user to recognize; never compared (ADR-0152, point 8)."""
    found = _claim(verified.claims, "preferred_username", "email")
    if found is not None:
        return found
    if metadata.userinfo_endpoint is not None and verified.access_token is not None:
        try:
            async with bounded_client(private_network=True, timeout=TIMEOUT) as client:
                response = await client.get(
                    metadata.userinfo_endpoint,
                    headers={"Authorization": f"Bearer {verified.access_token}", "Accept": "application/json"},
                )
                info = await _json(response) if response.status_code == status.HTTP_200_OK else {}
        except (httpx.HTTPError, _StepError):
            info = {}
        if info.get("sub") == verified.subject:
            found = _claim(info, "preferred_username", "email")
            if found is not None:
                return found
    return verified.subject[:LABEL_CHARACTERS]


@router.post(
    "/auth/identity-provider/complete",
    status_code=status.HTTP_201_CREATED,
    response_model=schemas.LoginResponse | schemas.LinkedIdentityStatus,
)
async def complete_identity_sign_in(
    body: schemas.CompleteIdentitySignInRequest,
    request: Request,
    response: Response,
    engine: Engine,
    identity: MaybeAuthenticated,
) -> schemas.LoginResponse | schemas.LinkedIdentityStatus:
    """Complete a sign-in, or a link, with what the redirect carried (AUTH-003, AUTH-015, ADR-0152)."""
    provider = _required_provider(request)
    source = request_source(request)
    await check_attempt(engine, "", source)
    clear = _clear_cookie()

    async def refuse(error: errors.ApiError) -> errors.ApiError:
        # Every failure counts toward the limits of the source (AUTH-006).
        await record_attempt(engine, "", source, False)
        return error

    async with transaction(engine, None) as connection:
        taken = (
            await connection.execute(
                text(
                    "SELECT purpose, tenant_id, user_id, browser_hash, code_verifier, nonce,"
                    " expires_at > now() AS valid FROM auth_take_identity_sign_in(:state_hash)"
                ),
                {"state_hash": token_hash(body.state)},
            )
        ).one_or_none()
    browser = request.cookies.get(IDENTITY_COOKIE)
    if (
        taken is None
        or not taken.valid
        or not browser
        or not hmac.compare_digest(token_hash(browser), bytes(taken.browser_hash))
    ):
        raise await refuse(errors.identity_sign_in_expired(clear))
    if taken.purpose == "link" and (identity is None or identity.user_id != taken.user_id):
        raise await refuse(errors.permission_denied())
    try:
        metadata = await read_metadata(provider)
    except errors.ApiError as unavailable:
        raise await refuse(unavailable) from None
    try:
        if body.error is not None:
            raise _StepError(f"authorization: {body.error}")
        if (body.iss is not None or metadata.returns_issuer) and body.iss != provider.issuer:
            raise _StepError("authorization: iss")
        if body.code is None:
            raise _StepError("authorization: no code")
        verified = await _exchange(request, provider, metadata, body.code, taken.code_verifier)
        if verified.claims.get("nonce") != taken.nonce:
            raise _StepError("id_token: nonce")
    except _StepError as failure:
        raise await refuse(errors.identity_sign_in_failed(str(failure), clear)) from None
    response.headers.append("Set-Cookie", clear["Set-Cookie"])
    if taken.purpose == "link" and identity is not None:
        response.status_code = status.HTTP_200_OK
        return await _link(engine, identity, provider, verified, await _label(metadata, verified))
    return await _sign_in(engine, provider, verified, body, source, response)


async def _sign_in(
    engine: Engine,
    provider: IdentityProviderConfiguration,
    verified: _Verified,
    body: schemas.CompleteIdentitySignInRequest,
    source: Any,
    response: Response,
) -> schemas.LoginResponse:
    """A session of the account the identity is linked to, without the password or passkeys (AUTH-003)."""
    async with transaction(engine, None) as connection:
        account = (
            await connection.execute(
                text(
                    "SELECT user_id, tenant_id, username, role, instance_admin, disabled"
                    " FROM auth_find_identity(:issuer, :subject)"
                ),
                {"issuer": provider.issuer, "subject": verified.subject},
            )
        ).one_or_none()
    if account is None or account.disabled:
        # No account is created at a sign-in (AUTH-002).
        await record_attempt(engine, "", source, False)
        raise errors.invalid_credentials()
    await record_attempt(engine, account.username, source, True)
    user = Identity(uuid7(), account.user_id, account.tenant_id, account.role, account.instance_admin)
    async with transaction(engine, user) as connection:
        await connection.execute(
            text("UPDATE linked_identities SET last_used_at = now() WHERE user_id = :id"), {"id": user.user_id}
        )
    return await open_session(engine, user, body.device_name, body.session_delivery, response)


async def _link(
    engine: Engine, identity: Identity, provider: IdentityProviderConfiguration, verified: _Verified, label: str
) -> schemas.LinkedIdentityStatus:
    """The identity linked to the user's own account: one per account, one account per identity (AUTH-015)."""
    try:
        async with transaction(engine, identity) as connection:
            await connection.execute(
                text(
                    "INSERT INTO linked_identities (id, tenant_id, user_id, issuer, subject, label, created_at)"
                    " VALUES (:id, :tenant_id, :user_id, :issuer, :subject, :label, now())"
                ),
                {
                    "id": uuid7(),
                    "tenant_id": identity.tenant_id,
                    "user_id": identity.user_id,
                    "issuer": provider.issuer,
                    "subject": verified.subject,
                    "label": label,
                },
            )
    except DBAPIError as error:
        if sqlstate(error) != UNIQUE_VIOLATION:
            raise
        # The account has one already, linked meanwhile; or the identity is another account's.
        async with transaction(engine, identity) as connection:
            own = (
                await connection.execute(
                    text("SELECT 1 FROM linked_identities WHERE user_id = :id"), {"id": identity.user_id}
                )
            ).first()
        raise (errors.conflict() if own is not None else errors.identity_taken()) from None
    return await _status(engine, identity, provider)


async def _status(
    engine: Engine, identity: Identity, provider: IdentityProviderConfiguration | None
) -> schemas.LinkedIdentityStatus:
    async with transaction(engine, identity) as connection:
        row = (
            await connection.execute(
                text("SELECT issuer, label, created_at, last_used_at FROM linked_identities WHERE user_id = :id"),
                {"id": identity.user_id},
            )
        ).one_or_none()
    return schemas.LinkedIdentityStatus(
        provider=None if provider is None else provider.name,
        identity=None
        if row is None
        else schemas.LinkedIdentity(
            label=row.label,
            usable=provider is not None and row.issuer == provider.issuer,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
        ),
    )


@router.get("/me/identity", response_model=schemas.LinkedIdentityStatus)
async def get_my_identity(request: Request, identity: Authenticated, engine: Engine) -> schemas.LinkedIdentityStatus:
    """The identity provider, and the identity linked to the user's account (AUTH-015, UX-050)."""
    return await _status(engine, identity, _provider(request))


@router.post("/me/identity/remove", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def remove_my_identity(
    body: schemas.PasswordConfirmation, request: Request, identity: Authenticated, engine: Engine
) -> Response:
    """Remove the identity linked to the user's account, with their password; also without a provider (AUTH-015)."""
    await confirm_password(request, engine, identity, body.password)
    async with transaction(engine, identity) as connection:
        removed = await connection.execute(
            text("DELETE FROM linked_identities WHERE user_id = :id"), {"id": identity.user_id}
        )
    if removed.rowcount == 0:
        raise errors.not_found()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
