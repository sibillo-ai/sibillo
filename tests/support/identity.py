"""The identity provider the tests serve, and what a browser does with it (AUTH-003, AUTH-015, ADR-0152).

One provider per test session serves several issuers, `{base}/i/{name}`, each
an OpenID Connect provider whose metadata is that of `VARIANTS[name]`. The
API is given the issuer `household` (specs/contracts/test-harness.md); tests
start a twin API to try the others.

Signing in at the provider is a page with a form, as a person would see it;
tests skip the form by adding its fields to the authorization address:
`login`, the subject to sign in as; `quirk`, one of `QUIRKS`, for a provider
that answers what Sibillo must not accept; `claim_NAME` and `userinfo_NAME`,
claims of the ID token and of the userinfo endpoint, an empty value removing
the claim. The ID token's `preferred_username` is the login unless a claim
says otherwise. The ID tokens are signed with a key nobody else has: Sibillo
does not check their signature (ADR-0152, point 6).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import pytest

# The client the harness's API is registered as, and a public client for the twin APIs that have no secret.
CLIENT_ID = "sibillo-test"
PUBLIC_CLIENT_ID = "sibillo-public"
# The name the harness gives the provider (specs/contracts/test-harness.md).
NAME = "Household ID"
# The issuer the harness's API is given.
HOUSEHOLD = "household"
# The page of the web app the provider redirects to (ADR-0152, point 5).
REDIRECT_PATH = "/identity-sign-in"

# How each issuer's metadata differs from a provider that does everything as it should.
VARIANTS: dict[str, dict[str, Any]] = {
    HOUSEHOLD: {},
    # Offers only `client_secret_post` to authenticate the client.
    "post-only": {"token_endpoint_auth_methods_supported": ["client_secret_post"]},
    # Does not say that it returns its issuer with the code, and does not.
    "no-iss": {"authorization_response_iss_parameter_supported": False},
    # Metadata that names another issuer.
    "wrong-issuer": {"issuer": "OTHER"},
    # Offers only the `plain` code challenge.
    "no-pkce": {"code_challenge_methods_supported": ["plain"]},
    # Offers only the implicit flow.
    "no-code": {"response_types_supported": ["id_token"]},
    # A token endpoint over plain HTTP off the loopback.
    "insecure-endpoints": {"token_endpoint": "http://idp.example/token"},
    # Metadata that cannot be read.
    "down": {"down": True},
    # Metadata as `IdentityProvider.variable` names, so that one API tries several providers that it cannot
    # use: it keeps no metadata that failed (ADR-0152, point 7).
    "variable": {},
}

# What a provider may answer that Sibillo must refuse (ADR-0152, points 5 and 6).
QUIRKS = (
    # The person refuses, or the provider fails: the redirect carries `error`.
    "denied",
    # The redirect carries another issuer, or none though the metadata said it would.
    "redirect_iss",
    "no_redirect_iss",
    # The token endpoint refuses the code.
    "token_error",
    # The token endpoint answers no ID token.
    "no_id_token",
    # The ID token names another issuer, another audience, another nonce.
    "issuer",
    "audience",
    "nonce",
    # The ID token has audiences besides the client, and no `azp`, or an `azp` that is not the client.
    "other_audiences",
    "azp",
    # The ID token expired, or was issued in the future.
    "expired",
    "future",
    # The ID token has no subject, or one too long.
    "no_subject",
    "long_subject",
    # The userinfo endpoint names another subject.
    "userinfo_subject",
)

SECONDS = 15


@dataclass
class _Code:
    issuer: str
    client_id: str
    redirect_uri: str
    challenge: str
    nonce: str
    login: str
    quirk: str
    claims: dict[str, str]
    userinfo: dict[str, str]
    used: bool = False


@dataclass
class TokenRequest:
    """A request to a token endpoint, as the provider received it."""

    issuer: str
    form: dict[str, str]
    authorization: str | None

    @property
    def client_authentication(self) -> str:
        """`client_secret_basic`, `client_secret_post` or `none`."""
        if self.authorization is not None:
            return "client_secret_basic"
        return "client_secret_post" if "client_secret" in self.form else "none"


@dataclass
class IdentityProvider:
    base: str
    secret: str
    clients: dict[str, str | None] = field(default_factory=dict[str, "str | None"])
    codes: dict[str, _Code] = field(default_factory=dict[str, _Code])
    tokens: dict[str, _Code] = field(default_factory=dict[str, _Code])
    authorizations: list[dict[str, str]] = field(default_factory=list[dict[str, str]])
    token_requests: list[TokenRequest] = field(default_factory=list[TokenRequest])
    metadata_reads: list[str] = field(default_factory=list[str])
    # The variant the issuer `variable` answers as.
    variable: str = "down"
    # The ID tokens are signed with this key, which Sibillo does not have.
    signing_key: bytes = field(default_factory=lambda: secrets.token_bytes(32))
    lock: threading.Lock = field(default_factory=threading.Lock)

    def issuer(self, name: str = HOUSEHOLD) -> str:
        return f"{self.base}/i/{name}"

    def environment(self, name: str = HOUSEHOLD) -> dict[str, str]:
        """The variables an API is given for the issuer `name` (specs/contracts/test-harness.md)."""
        return {
            "SIBILLO_OIDC_ISSUER": self.issuer(name),
            "SIBILLO_OIDC_CLIENT_ID": CLIENT_ID,
            "SIBILLO_OIDC_CLIENT_SECRET": self.secret,
            "SIBILLO_OIDC_NAME": NAME,
        }

    def requests_for(self, name: str = HOUSEHOLD) -> list[TokenRequest]:
        with self.lock:
            return [request for request in self.token_requests if request.issuer == name]

    def metadata(self, name: str) -> dict[str, Any]:
        issuer = self.issuer(name)
        document: dict[str, Any] = {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/authorize",
            "token_endpoint": f"{issuer}/token",
            "userinfo_endpoint": f"{issuer}/userinfo",
            "jwks_uri": f"{issuer}/jwks",
            "response_types_supported": ["code"],
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["HS256"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post", "none"],
            "scopes_supported": ["openid", "profile", "email"],
            "authorization_response_iss_parameter_supported": True,
        }
        changes = dict(VARIANTS[self.variable if name == "variable" else name])
        if changes.pop("issuer", None) == "OTHER":
            document["issuer"] = self.issuer("someone-else")
        document.update(changes)
        return document

    def id_token(self, claims: dict[str, Any]) -> str:
        def part(value: dict[str, Any]) -> str:
            return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

        signed = f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part(claims)}"
        signature = hmac.new(self.signing_key, signed.encode(), hashlib.sha256).digest()
        return f"{signed}.{base64.urlsafe_b64encode(signature).rstrip(b'=').decode()}"


def follow(
    authorization_url: str,
    login: str | None,
    *,
    quirk: str | None = None,
    claims: dict[str, str] | None = None,
    userinfo: dict[str, str] | None = None,
) -> dict[str, str]:
    """Sign in at the provider as `login`, as a person would with its form, and return the query of the
    redirect the web app's page `/identity-sign-in` receives. With neither a login nor a quirk, the page with
    the form is asserted instead, and nothing is returned."""
    fields: dict[str, str] = {}
    if login is not None:
        fields["login"] = login
    if quirk is not None:
        assert quirk in QUIRKS, quirk
        fields["quirk"] = quirk
    fields |= {f"claim_{name}": value for name, value in (claims or {}).items()}
    fields |= {f"userinfo_{name}": value for name, value in (userinfo or {}).items()}
    separator = "&" if urlsplit(authorization_url).query else "?"
    response = httpx.get(authorization_url + separator + urlencode(fields), follow_redirects=False, timeout=SECONDS)
    if login is None and quirk is None:
        assert response.status_code == 200, response.text
        return {}
    assert response.status_code == 302, response.text
    location = urlsplit(response.headers["location"])
    assert location.path == REDIRECT_PATH, location.path
    return {name: values[0] for name, values in parse_qs(location.query).items()}


def b64url_sha256(value: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest()).rstrip(b"=").decode()


def _handler(provider: IdentityProvider) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: object) -> None:
            pass

        def _send(self, status: int, payload: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(payload)

        def _json(self, status: int, value: dict[str, Any], headers: dict[str, str] | None = None) -> None:
            self._send(status, json.dumps(value).encode(), "application/json", headers)

        def _route(self, method: str) -> None:
            parts = urlsplit(self.path).path.strip("/").split("/")
            if len(parts) < 3 or parts[0] != "i" or parts[1] not in VARIANTS:
                self._json(404, {"error": "not_found"})
                return
            name, rest = parts[1], "/".join(parts[2:])
            routes: dict[tuple[str, str], Callable[[str], None]] = {
                ("GET", ".well-known/openid-configuration"): self._metadata,
                ("GET", "authorize"): self._authorize,
                ("POST", "token"): self._token,
                ("GET", "userinfo"): self._userinfo,
            }
            route = routes.get((method, rest))
            if route is None:
                self._json(404, {"error": "not_found"})
                return
            route(name)

        def do_GET(self) -> None:
            self._route("GET")

        def do_POST(self) -> None:
            self._route("POST")

        def _metadata(self, name: str) -> None:
            with provider.lock:
                provider.metadata_reads.append(name)
            document = provider.metadata(name)
            if document.pop("down", False):
                self._json(500, {"error": "server_error"})
                return
            self._json(200, document)

        def _authorize(self, name: str) -> None:
            query = {
                key: values[0] for key, values in parse_qs(urlsplit(self.path).query, keep_blank_values=True).items()
            }
            with provider.lock:
                provider.authorizations.append(dict(query))
                known = query.get("client_id") in provider.clients
            problems = [
                problem
                for problem, failed in (
                    ("response_type", query.get("response_type") != "code"),
                    ("client_id", not known),
                    ("redirect_uri", not query.get("redirect_uri")),
                    ("scope", "openid" not in query.get("scope", "").split()),
                    ("state", not query.get("state")),
                    ("nonce", not query.get("nonce")),
                    ("code_challenge", not query.get("code_challenge")),
                    ("code_challenge_method", query.get("code_challenge_method") != "S256"),
                )
                if failed
            ]
            if problems:
                self._json(400, {"error": "invalid_request", "error_description": ", ".join(problems)})
                return
            login = query.get("login")
            if not login and query.get("quirk") != "denied":
                self._form(query)
                return
            quirk = query.get("quirk", "")
            redirect: dict[str, str] = {"state": query["state"]}
            if quirk == "denied":
                redirect |= {"error": "access_denied", "error_description": "The person refused."}
            else:
                code = secrets.token_urlsafe(24)
                claims = {"preferred_username": login or ""}
                claims |= {
                    key.removeprefix("claim_"): value for key, value in query.items() if key.startswith("claim_")
                }
                userinfo = {
                    key.removeprefix("userinfo_"): value for key, value in query.items() if key.startswith("userinfo_")
                }
                with provider.lock:
                    provider.codes[code] = _Code(
                        issuer=name,
                        client_id=query["client_id"],
                        redirect_uri=query["redirect_uri"],
                        challenge=query["code_challenge"],
                        nonce=query["nonce"],
                        login=login or "",
                        quirk=quirk,
                        claims={key: value for key, value in claims.items() if value},
                        userinfo={key: value for key, value in userinfo.items() if value},
                    )
                redirect["code"] = code
            returns_issuer = provider.metadata(name).get("authorization_response_iss_parameter_supported")
            if quirk == "redirect_iss":
                redirect["iss"] = provider.issuer("someone-else")
            elif returns_issuer and quirk != "no_redirect_iss":
                redirect["iss"] = provider.issuer(name)
            self._send(302, b"", "text/plain", {"Location": f"{query['redirect_uri']}?{urlencode(redirect)}"})

        def _form(self, query: dict[str, str]) -> None:
            hidden = "".join(
                f'<input type="hidden" name="{html.escape(key)}" value="{html.escape(value)}">'
                for key, value in query.items()
                if key not in ("login", "quirk")
            )
            page = (
                "<!doctype html><html lang=en><title>Household ID</title><main><h1>Sign in to Household ID</h1>"
                f'<form method="get">{hidden}<label>Login <input name="login" autocomplete="off"></label>'
                '<button type="submit">Continue</button>'
                '<button type="submit" name="quirk" value="denied">Refuse</button></form></main></html>'
            )
            self._send(200, page.encode(), "text/html; charset=utf-8")

        def _token(self, name: str) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            form = {key: values[0] for key, values in parse_qs(self.rfile.read(length).decode()).items()}
            authorization = self.headers.get("Authorization")
            with provider.lock:
                provider.token_requests.append(TokenRequest(name, form, authorization))
                code = provider.codes.get(form.get("code", ""))
                client_id, secret = self._client(form, authorization)
                expected = provider.clients.get(client_id or "", "unknown")
                refusal = None
                if code is None or code.used or code.issuer != name:
                    refusal = "invalid_grant"
                elif expected == "unknown" or client_id != code.client_id or secret != expected:
                    refusal = "invalid_client"
                elif (
                    form.get("grant_type") != "authorization_code"
                    or form.get("redirect_uri") != code.redirect_uri
                    # PKCE: the verifier the challenge was made of.
                    or b64url_sha256(form.get("code_verifier", "")) != code.challenge
                    or code.quirk == "token_error"
                ):
                    refusal = "invalid_grant"
                if code is not None:
                    code.used = True
            if refusal is not None or code is None:
                self._json(400, {"error": refusal or "invalid_grant"})
                return
            access_token = secrets.token_urlsafe(24)
            with provider.lock:
                provider.tokens[access_token] = code
            answer: dict[str, Any] = {"access_token": access_token, "token_type": "Bearer", "expires_in": 300}
            if code.quirk != "no_id_token":
                answer["id_token"] = provider.id_token(self._id_claims(name, code))
            self._json(200, answer, {"Cache-Control": "no-store"})

        def _client(self, form: dict[str, str], authorization: str | None) -> tuple[str | None, str | None]:
            if authorization is not None and authorization.startswith("Basic "):
                decoded = base64.b64decode(authorization.removeprefix("Basic ")).decode()
                client_id, _, secret = decoded.partition(":")
                return client_id, secret
            return form.get("client_id"), form.get("client_secret")

        def _id_claims(self, name: str, code: _Code) -> dict[str, Any]:
            now = int(time.time())
            claims: dict[str, Any] = {
                "iss": provider.issuer(name),
                "sub": code.login,
                "aud": code.client_id,
                "exp": now + 300,
                "iat": now,
                "nonce": code.nonce,
                **code.claims,
            }
            match code.quirk:
                case "issuer":
                    claims["iss"] = provider.issuer("someone-else")
                case "audience":
                    claims["aud"] = "another-client"
                case "nonce":
                    claims["nonce"] = secrets.token_urlsafe(16)
                case "other_audiences":
                    claims["aud"] = [code.client_id, "another-client"]
                case "azp":
                    claims["aud"] = [code.client_id, "another-client"]
                    claims["azp"] = "another-client"
                case "expired":
                    claims["exp"], claims["iat"] = now - 600, now - 900
                case "future":
                    claims["iat"] = now + 600
                case "no_subject":
                    del claims["sub"]
                case "long_subject":
                    claims["sub"] = "s" * 256
                case _:
                    pass
            return claims

        def _userinfo(self, name: str) -> None:
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            with provider.lock:
                code = provider.tokens.get(token)
            if code is None or code.issuer != name:
                self._json(401, {"error": "invalid_token"}, {"WWW-Authenticate": 'Bearer error="invalid_token"'})
                return
            subject = "someone-else" if code.quirk == "userinfo_subject" else code.login
            self._json(200, {"sub": subject, **code.userinfo})

    return Handler


_PROVIDER = pytest.StashKey[IdentityProvider]()


def start_identity_provider(config: pytest.Config) -> IdentityProvider:
    """The session's identity provider, started once, whichever test directory asks first."""
    provider = config.stash.get(_PROVIDER, None)
    if provider is not None:
        return provider
    http = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    provider = IdentityProvider(base=f"http://127.0.0.1:{http.server_address[1]}", secret=secrets.token_urlsafe(24))
    provider.clients |= {CLIENT_ID: provider.secret, PUBLIC_CLIENT_ID: None}
    http.RequestHandlerClass = _handler(provider)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    config.add_cleanup(http.shutdown)
    config.stash[_PROVIDER] = provider
    return provider
