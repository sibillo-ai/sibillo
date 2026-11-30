"""Signing in through the household's identity provider, and linking an identity to an account.

AUTH-003 and AUTH-015, as ADR-0152 decides; responses as in
specs/contracts/openapi.yaml. The identity provider is the test suite's
(tests/support/identity.py): the API is given its issuer `household`, and
twin APIs its other issuers.
"""

from __future__ import annotations

import hashlib
import ipaddress
import uuid
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest

from tests.support.accounts import (
    Account,
    assert_problem,
    body,
    create_account,
    create_tenant,
    disable_account,
    login,
)
from tests.support.database import Database, uuid7
from tests.support.identity import (
    CLIENT_ID,
    NAME,
    PUBLIC_CLIENT_ID,
    REDIRECT_PATH,
    IdentityProvider,
    b64url_sha256,
    follow,
)
from tests.support.passkeys import arrange_passkey
from tests.support.server import Process, Server, fresh_source

# The cookie that binds a sign-in to the browser that started it (ADR-0152, point 5).
IDENTITY_COOKIE = "__Host-sibillo_identity"
SESSION_COOKIE = "__Host-sibillo_session"
REQUEST_HEADER = "X-Sibillo-Request"


@pytest.fixture
def account(database: Database) -> Account:
    return create_account(database, create_tenant(database))


def _person() -> str:
    """A subject of the identity provider that no other test signs in as."""
    return f"person-{uuid7()}"


class Browser:
    """A browser, with the API's address, that keeps the sign-in cookie as a browser does on the loopback.

    The test server is plain HTTP, so the `Secure` cookie is sent back by hand,
    as browsers do for loopback addresses.
    """

    def __init__(self, server: Server, token: str | None = None, source: str | None = None) -> None:
        self.source = source or fresh_source()
        self.client = server.client(token, source=self.source)
        self.cookie: str | None = None

    def __enter__(self) -> Browser:
        return self

    def __exit__(self, *_: object) -> None:
        self.client.close()

    def keep(self, response: httpx.Response) -> None:
        cookie = response.cookies.get(IDENTITY_COOKIE)
        assert cookie, response.headers.get("set-cookie")
        self.cookie = cookie
        self.client.cookies.delete(IDENTITY_COOKIE)
        self.client.cookies.set(IDENTITY_COOKIE, cookie)

    def start(self) -> dict[str, Any]:
        response = self.client.post("/auth/identity-provider/sign-in")
        assert response.status_code == 201, response.text
        self.keep(response)
        return body(response)

    def start_link(self, password: str) -> dict[str, Any]:
        response = self.client.post("/me/identity/link", json={"password": password})
        assert response.status_code == 201, response.text
        self.keep(response)
        return body(response)

    def complete(self, query: dict[str, str], **extra: Any) -> httpx.Response:
        return self.client.post("/auth/identity-provider/complete", json={**query, "device_name": "browser", **extra})


def _link(server: Server, account: Account, person: str, **follow_options: Any) -> httpx.Response:
    """Link the provider's identity `person` to `account`, as its user does in their settings."""
    with Browser(server, login(server, account)) as browser:
        started = browser.start_link(account.password)
        return browser.complete(follow(started["authorization_url"], person, **follow_options))


def _linked(server: Server, account: Account, person: str, **follow_options: Any) -> dict[str, Any]:
    response = _link(server, account, person, **follow_options)
    assert response.status_code == 200, response.text
    return body(response)


def _sign_in(server: Server, person: str, **follow_options: Any) -> httpx.Response:
    """Sign in through the provider as `person`, from a new browser."""
    with Browser(server) as browser:
        started = browser.start()
        return browser.complete(follow(started["authorization_url"], person, **follow_options))


def _identity(server: Server, token: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.get("/me/identity")
    assert response.status_code == 200, response.text
    return body(response)


def _links(database: Database, account: Account) -> list[tuple[Any, ...]]:
    with database.superuser() as conn:
        return conn.execute(
            "SELECT issuer, subject, label FROM linked_identities WHERE user_id = %s", (account.id,)
        ).fetchall()


def _arrange_link(database: Database, account: Account, issuer: str, subject: str) -> None:
    with database.superuser() as conn:
        conn.execute(
            "INSERT INTO linked_identities (id, tenant_id, user_id, issuer, subject, label, created_at)"
            " VALUES (%s, %s, %s, %s, %s, 'arranged', now())",
            (uuid7(), account.tenant_id, account.id, issuer, subject),
        )


def _counted(source: str) -> str:
    """The address an IPv6 source is counted as: its /64 (ADR-0131)."""
    return str(ipaddress.IPv6Network(f"{source}/64", strict=False).network_address)


def _failed_attempts(database: Database, source: str) -> int:
    with database.superuser() as conn:
        row = conn.execute(
            "SELECT count(*) FROM login_attempts WHERE source = %s::inet AND NOT success", (_counted(source),)
        ).fetchone()
    assert row is not None
    return int(row[0])


def _twin(server: Server, api: Process, origin: str) -> Server:
    return Server(
        base_url=f"{origin}/v1",
        api=api,
        worker=server.worker,
        api_environment=server.api_environment,
        public_origin=server.public_origin,
    )


WITHOUT_PROVIDER = ("SIBILLO_OIDC_ISSUER", "SIBILLO_OIDC_CLIENT_ID", "SIBILLO_OIDC_CLIENT_SECRET", "SIBILLO_OIDC_NAME")


@contextmanager
def _with_twin(
    server: Server, overrides: dict[str, str] | None = None, *, without: tuple[str, ...] = ()
) -> Generator[Server]:
    variables: dict[str, Any] = dict(overrides or {})
    api, origin = server.start_twin_api(without=without, **variables)
    try:
        yield _twin(server, api, origin)
    finally:
        api.close()


# --- The identity provider of the instance (AUTH-003) ---


@pytest.fixture(scope="module")
def without_provider(server: Server) -> Iterator[Server]:
    """An API of the same instance without an identity provider."""
    with _with_twin(server, without=WITHOUT_PROVIDER) as twin:
        yield twin


@pytest.mark.spec("AUTH-003", "UX-050")
def test_the_instance_names_its_identity_provider(server: Server) -> None:
    with server.client() as client:
        response = client.get("/auth/identity-provider")
    assert response.status_code == 200, response.text
    assert body(response) == {"name": NAME}


@pytest.mark.spec("AUTH-003", "UX-050")
def test_without_a_name_the_provider_is_named_by_its_issuers_host(server: Server) -> None:
    with _with_twin(server, without=("SIBILLO_OIDC_NAME",)) as twin, twin.client() as client:
        assert body(client.get("/auth/identity-provider")) == {"name": "127.0.0.1"}


@pytest.mark.spec("AUTH-003", "AUTH-015", "UX-050")
def test_without_an_identity_provider_nothing_signs_in_through_one(without_provider: Server, account: Account) -> None:
    token = login(without_provider, account)
    with without_provider.client(token) as client:
        assert body(client.get("/auth/identity-provider")) == {"name": None}
        assert_problem(client.post("/auth/identity-provider/sign-in"), 503, "auth.identity_provider_unavailable")
        linking = client.post("/me/identity/link", json={"password": account.password})
        assert_problem(linking, 503, "auth.identity_provider_unavailable")
        assert body(client.get("/me/identity")) == {"provider": None, "identity": None}


@pytest.mark.spec("AUTH-003")
@pytest.mark.parametrize(
    "overrides",
    [
        {"SIBILLO_OIDC_ISSUER": "http://idp.example"},
        {"SIBILLO_OIDC_ISSUER": "idp.example"},
        {"SIBILLO_OIDC_ISSUER": "https://idp.example/?tenant=1"},
        {"SIBILLO_OIDC_ISSUER": "ftp://localhost"},
        {"SIBILLO_OIDC_NAME": "n" * 41},
    ],
    ids=["insecure", "no-scheme", "query", "other-scheme", "long-name"],
)
def test_an_invalid_identity_provider_stops_the_api(server: Server, overrides: dict[str, Any]) -> None:
    with pytest.raises(RuntimeError, match="SIBILLO_OIDC_"):
        server.start_twin_api(**overrides)


@pytest.mark.spec("AUTH-003")
def test_an_issuer_without_a_client_stops_the_api(server: Server) -> None:
    with pytest.raises(RuntimeError, match="SIBILLO_OIDC_CLIENT_ID"):
        server.start_twin_api(without=("SIBILLO_OIDC_CLIENT_ID",))


@pytest.mark.spec("AUTH-003")
def test_an_issuer_without_a_public_origin_stops_the_api(server: Server, identity_provider: IdentityProvider) -> None:
    variables: dict[str, Any] = identity_provider.environment()
    with pytest.raises(RuntimeError, match="SIBILLO_PUBLIC_ORIGIN"):
        server.start_twin_api(without=("SIBILLO_PUBLIC_ORIGIN",), **variables)


@pytest.fixture(scope="module")
def variable(server: Server, identity_provider: IdentityProvider) -> Iterator[Server]:
    """An API whose provider answers as `identity_provider.variable` names."""
    with _with_twin(server, identity_provider.environment("variable")) as twin:
        yield twin


@pytest.mark.spec("AUTH-003")
@pytest.mark.parametrize("variant", ["down", "wrong-issuer", "no-pkce", "no-code", "insecure-endpoints"])
def test_a_provider_that_cannot_be_read_or_does_not_match_is_unavailable(
    variable: Server, identity_provider: IdentityProvider, variant: str
) -> None:
    identity_provider.variable = variant
    try:
        with variable.client() as client:
            response = client.post("/auth/identity-provider/sign-in")
    finally:
        identity_provider.variable = "down"
    assert_problem(response, 503, "auth.identity_provider_unavailable")
    assert IDENTITY_COOKIE not in response.headers.get("set-cookie", "")


# --- Signing in (AUTH-003) ---


@pytest.mark.spec("AUTH-003")
def test_a_sign_in_starts_with_the_code_flow_pkce_a_nonce_and_a_state(
    server: Server, identity_provider: IdentityProvider
) -> None:
    with Browser(server) as browser:
        response = browser.client.post("/auth/identity-provider/sign-in")
    assert response.status_code == 201, response.text
    started = body(response)
    authorization = httpx.URL(started["authorization_url"])
    assert str(authorization).startswith(f"{identity_provider.issuer()}/authorize?")
    query = dict(authorization.params)
    assert query["response_type"] == "code"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == f"{server.public_origin}{REDIRECT_PATH}"
    assert set(query["scope"].split()) == {"openid", "profile", "email"}
    assert query["code_challenge_method"] == "S256"
    assert len(query["state"]) >= 32
    assert len(query["nonce"]) >= 16
    assert len(query["code_challenge"]) == 43
    # The sign-in is bound to this browser by a protected cookie, for 10 minutes.
    header = response.headers["set-cookie"]
    assert header.startswith(f"{IDENTITY_COOKIE}=")
    attributes = {part.strip().split("=", 1)[0].lower(): part.strip() for part in header.split(";")}
    assert {"httponly", "secure", "samesite", "path"} <= set(attributes)
    assert attributes["samesite"].lower() == "samesite=lax"
    assert attributes["path"] == "Path=/"
    assert "max-age=600" in header.lower()
    assert started["expires_at"]


@pytest.mark.spec("AUTH-003", "AUTH-010")
def test_a_linked_user_signs_in_through_the_provider_without_password_or_passkeys(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    arrange_passkey(database, account)
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    response = _sign_in(server, person)
    assert response.status_code == 201, response.text
    signed_in = body(response)
    assert signed_in["user"]["id"] == str(account.id)
    assert signed_in["session"]["device_name"] == "browser"
    with server.client(signed_in["token"]) as client:
        assert body(client.get("/me"))["username"] == account.username
    # The code was exchanged with the secret in the Authorization header, the code verifier and the redirect address.
    exchange = identity_provider.requests_for()[-1]
    assert exchange.client_authentication == "client_secret_basic"
    assert exchange.form["grant_type"] == "authorization_code"
    assert exchange.form["redirect_uri"] == f"{server.public_origin}{REDIRECT_PATH}"
    assert len(exchange.form["code_verifier"]) >= 43
    # The sign-in is recorded on the link.
    assert _identity(server, signed_in["token"])["identity"]["last_used_at"] is not None


@pytest.mark.spec("AUTH-003", "AUTH-005")
def test_a_sign_in_through_the_provider_delivers_a_cookie_session_and_clears_its_own_cookie(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    with Browser(server) as browser:
        started = browser.start()
        response = browser.complete(follow(started["authorization_url"], person), session_delivery="cookie")
    assert response.status_code == 201, response.text
    assert "token" not in body(response)
    assert response.cookies.get(SESSION_COOKIE)
    cleared = [header for header in response.headers.get_list("set-cookie") if header.startswith(IDENTITY_COOKIE)]
    assert cleared, response.headers.get_list("set-cookie")
    assert "max-age=0" in cleared[0].lower()


@pytest.mark.spec("AUTH-003", "AUTH-001", "AUTH-010")
def test_the_password_keeps_working_once_an_identity_is_linked(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    _arrange_link(database, account, identity_provider.issuer(), _person())
    login(server, account)


@pytest.mark.spec("AUTH-003", "AUTH-002")
def test_an_identity_linked_to_no_account_does_not_sign_in_nor_creates_one(server: Server, database: Database) -> None:
    person = _person()
    with database.superuser() as conn:
        before = conn.execute("SELECT count(*) FROM users").fetchone()
    assert_problem(_sign_in(server, person), 401, "auth.invalid_credentials")
    with database.superuser() as conn:
        assert conn.execute("SELECT count(*) FROM users").fetchone() == before
        assert conn.execute("SELECT 1 FROM users WHERE username = %s", (person,)).fetchall() == []


@pytest.mark.spec("AUTH-003", "AUTH-009")
def test_an_identity_linked_to_a_disabled_account_does_not_sign_in(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    disable_account(database, account)
    assert_problem(_sign_in(server, person), 401, "auth.invalid_credentials")


@pytest.mark.spec("AUTH-003")
def test_the_account_is_chosen_by_issuer_and_subject_only(
    server: Server, database: Database, identity_provider: IdentityProvider
) -> None:
    tenant_id = create_tenant(database)
    owner, other = create_account(database, tenant_id), create_account(database, tenant_id)
    person = _person()
    # The same subject at another issuer is not this provider's person.
    _arrange_link(database, owner, "https://idp.elsewhere.example", person)
    assert_problem(_sign_in(server, person), 401, "auth.invalid_credentials")
    # Claims that name another account choose nothing: only the subject does.
    stranger = _person()
    claims = {"preferred_username": other.username, "email": f"{other.username}@example.org", "email_verified": "true"}
    assert_problem(_sign_in(server, stranger, claims=claims), 401, "auth.invalid_credentials")
    _arrange_link(database, other, identity_provider.issuer(), person)
    signed_in = _sign_in(server, person, claims={"preferred_username": owner.username})
    assert signed_in.status_code == 201, signed_in.text
    assert body(signed_in)["user"]["id"] == str(other.id)


@pytest.mark.spec("AUTH-003")
def test_a_sign_in_completes_only_in_the_browser_that_started_it(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    # Another browser, with its own sign-in's cookie or with none, cannot complete it.
    for own_sign_in in (True, False):
        with Browser(server) as attacker, Browser(server) as victim:
            query = follow(attacker.start()["authorization_url"], person)
            if own_sign_in:
                victim.start()
            assert_problem(victim.complete(query), 422, "auth.identity_sign_in_expired")
            # The sign-in was used up by the attempt.
            assert_problem(attacker.complete(query), 422, "auth.identity_sign_in_expired")


@pytest.mark.spec("AUTH-003")
def test_a_sign_in_is_used_once_and_expires(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    with Browser(server) as browser:
        query = follow(browser.start()["authorization_url"], person)
        assert browser.complete(query).status_code == 201
        assert_problem(browser.complete(query), 422, "auth.identity_sign_in_expired")
    with Browser(server) as browser:
        query = follow(browser.start()["authorization_url"], person)
        with database.superuser() as conn:
            conn.execute(
                "UPDATE identity_sign_ins SET expires_at = now() - interval '1 second' WHERE state_hash = %s",
                (_sha256(query["state"]),),
            )
        assert_problem(browser.complete(query), 422, "auth.identity_sign_in_expired")
    # A state that was never given out.
    with Browser(server) as browser:
        browser.start()
        assert_problem(browser.complete({"state": "unknown", "code": "x"}), 422, "auth.identity_sign_in_expired")


def _sha256(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()


@pytest.mark.spec("AUTH-003")
@pytest.mark.parametrize(
    "quirk",
    [
        "denied",
        "redirect_iss",
        "no_redirect_iss",
        "token_error",
        "no_id_token",
        "issuer",
        "audience",
        "nonce",
        "other_audiences",
        "azp",
        "expired",
        "future",
        "no_subject",
        "long_subject",
    ],
)
def test_what_the_provider_must_not_return_signs_nobody_in(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account, quirk: str
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    with Browser(server) as browser:
        before = _failed_attempts(database, browser.source)
        query = follow(browser.start()["authorization_url"], None if quirk == "denied" else person, quirk=quirk)
        response = browser.complete(query)
        assert_problem(response, 422, "auth.identity_sign_in_failed")
        assert "token" not in body(response)
        # A failure counts toward the limits of the source address (AUTH-006).
        assert _failed_attempts(database, browser.source) == before + 1


@pytest.mark.spec("AUTH-003")
def test_the_issuer_need_not_come_with_the_code_when_the_provider_never_said_it_would(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer("no-iss"), person)
    with _with_twin(server, identity_provider.environment("no-iss")) as twin, Browser(twin) as browser:
        query = follow(browser.start()["authorization_url"], person)
        assert "iss" not in query
        assert browser.complete(query).status_code == 201


@pytest.mark.spec("AUTH-003")
def test_a_code_of_another_sign_in_is_useless_without_its_verifier(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    with Browser(server) as victim, Browser(server) as attacker:
        stolen = follow(victim.start()["authorization_url"], person)
        own = follow(attacker.start()["authorization_url"], _person())
        response = attacker.complete({**own, "code": stolen["code"]})
    assert_problem(response, 422, "auth.identity_sign_in_failed")


@pytest.mark.spec("AUTH-003")
def test_a_provider_that_offers_only_client_secret_post_gets_it(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer("post-only"), person)
    with _with_twin(server, identity_provider.environment("post-only")) as twin:
        assert _sign_in(twin, person).status_code == 201
    exchange = identity_provider.requests_for("post-only")[-1]
    assert exchange.client_authentication == "client_secret_post"
    assert exchange.form["client_id"] == CLIENT_ID


@pytest.mark.spec("AUTH-003")
def test_without_a_secret_sibillo_is_a_public_client(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    person = _person()
    _arrange_link(database, account, identity_provider.issuer(), person)
    before = len(identity_provider.requests_for())
    with _with_twin(
        server, {"SIBILLO_OIDC_CLIENT_ID": PUBLIC_CLIENT_ID}, without=("SIBILLO_OIDC_CLIENT_SECRET",)
    ) as twin:
        assert _sign_in(twin, person).status_code == 201
    exchange = identity_provider.requests_for()[before:][-1]
    assert exchange.client_authentication == "none"
    assert exchange.form["client_id"] == PUBLIC_CLIENT_ID
    # PKCE protects it: the verifier is the one the challenge was made of.
    authorization = identity_provider.authorizations[-1]
    assert b64url_sha256(exchange.form["code_verifier"]) == authorization["code_challenge"]


# --- Limits (AUTH-006) ---


@pytest.mark.spec("AUTH-003", "AUTH-006")
def test_a_source_over_the_limits_cannot_start_a_sign_in(server: Server, database: Database) -> None:
    source = fresh_source()
    with database.superuser() as conn:
        for _ in range(20):
            conn.execute(
                "INSERT INTO login_attempts (username, source, success, created_at)"
                " VALUES ('', %s::inet, false, now())",
                (_counted(source),),
            )
    with Browser(server, source=source) as browser:
        response = browser.client.post("/auth/identity-provider/sign-in")
    assert_problem(response, 429, "auth.rate_limited")
    assert int(response.headers["Retry-After"]) >= 1


@pytest.mark.spec("AUTH-003", "AUTH-006")
def test_a_source_starts_at_most_twenty_sign_ins_in_ten_minutes(server: Server) -> None:
    with Browser(server) as browser:
        for _ in range(20):
            assert browser.client.post("/auth/identity-provider/sign-in").status_code == 201
        assert_problem(browser.client.post("/auth/identity-provider/sign-in"), 429, "auth.rate_limited")


@pytest.mark.spec("AUTH-003", "AUTH-006")
def test_a_sign_in_of_an_unlinked_identity_counts_as_a_failed_attempt(server: Server, database: Database) -> None:
    with Browser(server) as browser:
        query = follow(browser.start()["authorization_url"], _person())
        assert_problem(browser.complete(query), 401, "auth.invalid_credentials")
        assert _failed_attempts(database, browser.source) == 1


# --- Linking an identity (AUTH-015) ---


@pytest.mark.spec("AUTH-015", "UX-050")
def test_a_user_links_an_identity_and_sees_its_label(
    server: Server, database: Database, identity_provider: IdentityProvider, account: Account
) -> None:
    token = login(server, account)
    assert _identity(server, token) == {"provider": NAME, "identity": None}
    person = _person()
    linked = _linked(server, account, person, claims={"preferred_username": "alice"})
    assert linked["provider"] == NAME
    assert linked["identity"]["label"] == "alice"
    assert linked["identity"]["usable"] is True
    assert linked["identity"]["last_used_at"] is None
    assert _identity(server, token) == linked
    assert _links(database, account) == [(identity_provider.issuer(), person, "alice")]
    # The identity now signs in to the account.
    signed_in = _sign_in(server, person)
    assert signed_in.status_code == 201, signed_in.text
    assert body(signed_in)["user"]["id"] == str(account.id)


@pytest.mark.spec("AUTH-015")
@pytest.mark.parametrize(
    ("claims", "userinfo", "quirk", "label"),
    [
        ({"preferred_username": "", "email": "alice@example.org"}, {}, None, "alice@example.org"),
        ({"preferred_username": ""}, {"preferred_username": "alice.info"}, None, "alice.info"),
        ({"preferred_username": ""}, {"email": "alice@info.example"}, None, "alice@info.example"),
        ({"preferred_username": ""}, {"preferred_username": "mallory"}, "userinfo_subject", "SUBJECT"),
        ({"preferred_username": ""}, {}, None, "SUBJECT"),
    ],
    ids=["email", "userinfo-username", "userinfo-email", "userinfo-of-another", "subject"],
)
def test_the_label_comes_from_the_id_token_or_else_the_userinfo_or_else_the_subject(
    server: Server,
    account: Account,
    claims: dict[str, str],
    userinfo: dict[str, str],
    quirk: str | None,
    label: str,
) -> None:
    person = _person()
    linked = _linked(server, account, person, claims=claims, userinfo=userinfo, quirk=quirk)
    assert linked["identity"]["label"] == (person if label == "SUBJECT" else label)


@pytest.mark.spec("AUTH-015", "AUTH-006")
def test_linking_needs_the_users_password(server: Server, database: Database, account: Account) -> None:
    with Browser(server, login(server, account)) as browser:
        response = browser.client.post("/me/identity/link", json={"password": "wrong"})
        assert_problem(response, 403, "auth.invalid_credentials")
        assert IDENTITY_COOKIE not in response.headers.get("set-cookie", "")
    with database.superuser() as conn:
        failed = conn.execute(
            "SELECT count(*) FROM login_attempts WHERE lower(username) = lower(%s) AND NOT success",
            (account.username,),
        ).fetchone()
    assert failed == (1,)


@pytest.mark.spec("AUTH-015")
def test_a_link_completes_only_in_a_session_of_the_user_who_started_it(
    server: Server, database: Database, account: Account
) -> None:
    other = create_account(database, account.tenant_id, "tenant_admin")
    for token in (login(server, other), None):
        with Browser(server, login(server, account)) as browser:
            query = follow(browser.start_link(account.password)["authorization_url"], _person())
            cookie = browser.cookie
        with Browser(server, token) as elsewhere:
            assert cookie is not None
            elsewhere.client.cookies.set(IDENTITY_COOKIE, cookie)
            assert_problem(elsewhere.complete(query), 403, "permission.denied")
    assert _links(database, account) == []
    assert _links(database, other) == []


@pytest.mark.spec("AUTH-015")
def test_an_account_has_one_linked_identity(server: Server, account: Account) -> None:
    _linked(server, account, _person())
    with server.client(login(server, account)) as client:
        response = client.post("/me/identity/link", json={"password": account.password})
    assert_problem(response, 409, "resource.conflict")


@pytest.mark.spec("AUTH-015")
def test_an_identity_is_linked_to_one_account_of_the_instance(
    server: Server, database: Database, account: Account
) -> None:
    person = _person()
    _linked(server, account, person)
    elsewhere = create_account(database, create_tenant(database))
    assert_problem(_link(server, elsewhere, person), 409, "auth.identity_taken")
    assert _links(database, elsewhere) == []


@pytest.mark.spec("AUTH-015", "AUTH-012")
def test_an_initial_password_must_be_replaced_before_linking(server: Server, database: Database) -> None:
    newcomer = create_account(database, create_tenant(database))
    admin = create_account(database, newcomer.tenant_id, "tenant_admin")
    initial = f"an initial password {uuid7()}"
    with server.client(login(server, admin)) as client:
        assert client.post(f"/tenant/users/{newcomer.id}/password", json={"password": initial}).status_code == 200
    with server.client() as client:
        signed_in = client.post(
            "/auth/login", json={"username": newcomer.username, "password": initial, "device_name": "x"}
        )
    assert signed_in.status_code == 201, signed_in.text
    with server.client(body(signed_in)["token"]) as client:
        assert_problem(
            client.post("/me/identity/link", json={"password": initial}),
            403,
            "auth.password_change_required",
        )
        assert_problem(client.get("/me/identity"), 403, "auth.password_change_required")


@pytest.mark.spec("AUTH-015")
def test_a_user_removes_their_link_with_their_password(server: Server, database: Database, account: Account) -> None:
    person = _person()
    _linked(server, account, person)
    token = login(server, account)
    with server.client(token) as client:
        assert_problem(client.post("/me/identity/remove", json={"password": "wrong"}), 403, "auth.invalid_credentials")
        assert client.post("/me/identity/remove", json={"password": account.password}).status_code == 204
        assert_problem(
            client.post("/me/identity/remove", json={"password": account.password}), 404, "resource.not_found"
        )
    assert _identity(server, token)["identity"] is None
    assert _links(database, account) == []
    assert_problem(_sign_in(server, person), 401, "auth.invalid_credentials")


@pytest.mark.spec("AUTH-015")
def test_a_link_of_another_issuer_is_kept_unusable_and_can_be_removed_without_a_provider(
    server: Server, without_provider: Server, database: Database, account: Account
) -> None:
    _arrange_link(database, account, "https://idp.before.example", _person())
    token = login(server, account)
    identity = _identity(server, token)["identity"]
    assert identity["label"] == "arranged"
    assert identity["usable"] is False
    with without_provider.client(token) as client:
        assert body(client.get("/me/identity"))["identity"]["usable"] is False
        assert client.post("/me/identity/remove", json={"password": account.password}).status_code == 204
    assert _links(database, account) == []


@pytest.mark.spec("AUTH-015", "AUTH-013")
def test_a_new_initial_password_removes_the_linked_identity(
    server: Server, database: Database, account: Account
) -> None:
    admin = create_account(database, account.tenant_id, "tenant_admin")
    person = _person()
    _linked(server, account, person)
    with server.client(login(server, admin)) as client:
        response = client.post(f"/tenant/users/{account.id}/password", json={"password": f"a new password {uuid7()}"})
    assert response.status_code == 200, response.text
    assert _links(database, account) == []
    assert_problem(_sign_in(server, person), 401, "auth.invalid_credentials")


@pytest.mark.spec("AUTH-015", "AUTH-014")
def test_deleting_an_account_deletes_its_linked_identity(server: Server, database: Database, account: Account) -> None:
    admin = create_account(database, account.tenant_id, "tenant_admin")
    person = _person()
    _linked(server, account, person)
    disable_account(database, account)
    with server.client(login(server, admin)) as client:
        assert client.delete(f"/tenant/users/{account.id}").status_code == 204
    with database.superuser() as conn:
        assert conn.execute("SELECT 1 FROM linked_identities WHERE subject = %s", (person,)).fetchall() == []
    # The identity can be linked again, to another account.
    other = create_account(database, create_tenant(database))
    assert _link(server, other, person).status_code == 200


@pytest.mark.spec("AUTH-015")
def test_changing_ones_password_keeps_the_link(server: Server, database: Database, account: Account) -> None:
    _linked(server, account, _person())
    with server.client(login(server, account)) as client:
        response = client.post(
            "/me/password",
            json={"current_password": account.password, "new_password": f"another password {uuid.uuid4()}"},
        )
    assert response.status_code in (200, 204), response.text
    assert len(_links(database, account)) == 1
