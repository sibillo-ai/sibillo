"""Configuration of the API process, read only from the environment.

specs/contracts/configuration.md lists the variables (ADR-0050). Anything
missing, invalid or unknown stops the process before it listens.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

PREFIX = "SIBILLO_"
# Where the server image puts the built web app (ADR-0067).
DEFAULT_WEB_ROOT = Path("/opt/sibillo/web")
API_VARIABLES = frozenset(
    {
        "SIBILLO_DATABASE_URL",
        "SIBILLO_HTTP_HOST",
        "SIBILLO_HTTP_PORT",
        "SIBILLO_TRUSTED_PROXIES",
        "SIBILLO_SECRET_KEY",
        "SIBILLO_SANDBOXD_URL",
        "SIBILLO_SANDBOXD_TOKEN",
        "SIBILLO_WEB_ROOT",
        "SIBILLO_BACKUP_STATUS",
        "SIBILLO_UPLOAD_MAX_MB",
        "SIBILLO_PUBLIC_ORIGIN",
        "SIBILLO_OIDC_ISSUER",
        "SIBILLO_OIDC_CLIENT_ID",
        "SIBILLO_OIDC_CLIENT_SECRET",
        "SIBILLO_OIDC_NAME",
    }
)
BACKUP_VARIABLES = frozenset(
    {
        "SIBILLO_DATABASE_URL",
        "SIBILLO_SECRET_KEY",
        "SIBILLO_BACKUP_KEY",
        "SIBILLO_SANDBOXD_URL",
        "SIBILLO_SANDBOXD_TOKEN",
        "SIBILLO_BACKUP_DIR",
        "SIBILLO_BACKUP_TIME",
        "SIBILLO_BACKUP_KEEP",
    }
)
BACKUP_TIME = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
WORKER_VARIABLES = frozenset(
    {
        "SIBILLO_DATABASE_URL",
        "SIBILLO_SECRET_KEY",
        "SIBILLO_RUN_RETENTION_DAYS",
        "SIBILLO_SANDBOXD_URL",
        "SIBILLO_SANDBOXD_TOKEN",
        "SIBILLO_SEARCH_URL",
        "SIBILLO_TEMPORARY_SWEEP_SECONDS",
        "SIBILLO_APPROVAL_SWEEP_SECONDS",
        "SIBILLO_TASK_SWEEP_SECONDS",
        "SIBILLO_RUN_REQUEST_LIMIT",
        "SIBILLO_MCP_CALL_SECONDS",
        "SIBILLO_PUBLIC_ORIGIN",
    }
)
MINIMUM_DRIVER_TOKEN_LENGTH = 32
SECRET_KEY_BYTES = 32

type Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class ConfigurationError(Exception):
    """A configuration variable is missing, invalid or unknown; the message names it."""


@dataclass(frozen=True)
class IdentityProviderConfiguration:
    """The household's OpenID Connect provider (AUTH-003, ADR-0152)."""

    issuer: str
    client_id: str
    # Without one, Sibillo is a public client, protected by PKCE alone.
    client_secret: str | None
    # What the app shows: "Sign in with NAME".
    name: str


@dataclass(frozen=True)
class ApiConfiguration:
    database_url: str
    http_host: str
    http_port: int
    trusted_proxies: tuple[Network, ...]
    secret_key: bytes
    sandboxd_url: str
    sandboxd_token: str
    # The built web app, served at `/` when the directory exists (ADR-0067).
    web_root: Path = DEFAULT_WEB_ROOT
    # The backup service's status file, when backups are checked (OPS-011).
    backup_status: Path | None = None
    # The largest upload into a workspace, in MiB (CNV-017, ADR-0079).
    upload_max_mb: int = 1024
    # The origin users open; passkeys are bound to its host, and unavailable without it (ADR-0094).
    public_origin: str | None = None
    # The identity provider users with a linked identity sign in through (AUTH-003, ADR-0152).
    identity_provider: IdentityProviderConfiguration | None = None

    @property
    def relying_party_id(self) -> str | None:
        """The WebAuthn relying party ID: the host of the public origin."""
        return None if self.public_origin is None else urlsplit(self.public_origin).hostname


@dataclass(frozen=True)
class WorkerConfiguration:
    database_url: str
    secret_key: bytes
    run_retention_days: int
    sandboxd_url: str
    sandboxd_token: str
    # Empty when the instance has no search service (AGT-020).
    search_url: str = ""
    # Between two sweeps for temporary conversations to delete (CNV-011, ADR-0082).
    temporary_sweep_seconds: int = 600
    # Between two sweeps for expired approval requests to deny (AGT-007, ADR-0090).
    approval_sweep_seconds: int = 60
    # Between two sweeps for triggers with work due and firings waiting their turn (TSK-003, ADR-0106).
    task_sweep_seconds: int = 30
    # The most model requests one run makes (AGT-027, ADR-0097).
    run_request_limit: int = 200
    # How long a call to a remote MCP server's tool may take (AGT-019, ADR-0099).
    mcp_call_seconds: int = 120
    # The origin users open: the contact of notifications, which are not sent without it (ADR-0101).
    public_origin: str | None = None


def _database_url(environment: Mapping[str, str]) -> str:
    url = environment.get("SIBILLO_DATABASE_URL", "")
    if not url:
        raise ConfigurationError("SIBILLO_DATABASE_URL is required")
    scheme, separator, rest = url.partition("://")
    if not separator or scheme not in ("postgresql", "postgres") or not rest:
        raise ConfigurationError("SIBILLO_DATABASE_URL must be a postgresql://USER:PASSWORD@HOST:PORT/DATABASE URL")
    return url


def _port(environment: Mapping[str, str]) -> int:
    value = environment.get("SIBILLO_HTTP_PORT", "8000")
    if not value.isdigit() or not 1 <= int(value) <= 65535:
        raise ConfigurationError("SIBILLO_HTTP_PORT must be a port number from 1 to 65535")
    return int(value)


def _trusted_proxies(environment: Mapping[str, str]) -> tuple[Network, ...]:
    networks: list[Network] = []
    for item in environment.get("SIBILLO_TRUSTED_PROXIES", "").split(","):
        if not item.strip():
            continue
        try:
            networks.append(ipaddress.ip_network(item.strip()))
        except ValueError:
            raise ConfigurationError(
                f"SIBILLO_TRUSTED_PROXIES: {item.strip()!r} is not an IP address or CIDR network"
            ) from None
    return tuple(networks)


def _secret_key(environment: Mapping[str, str]) -> bytes:
    value = environment.get("SIBILLO_SECRET_KEY", "")
    if not value:
        raise ConfigurationError("SIBILLO_SECRET_KEY is required")
    try:
        key = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != SECRET_KEY_BYTES:
        raise ConfigurationError("SIBILLO_SECRET_KEY must be 32 random bytes, base64url-encoded")
    return key


def _refuse_unknown(environment: Mapping[str, str], known: frozenset[str]) -> None:
    unknown = sorted(name for name in environment if name.startswith(PREFIX) and name not in known)
    if unknown:
        raise ConfigurationError(f"unknown configuration variable {unknown[0]}")


def _sandbox_driver(environment: Mapping[str, str]) -> tuple[str, str]:
    url = environment.get("SIBILLO_SANDBOXD_URL", "")
    if not url:
        raise ConfigurationError("SIBILLO_SANDBOXD_URL is required")
    if not url.startswith(("http://", "https://")):
        raise ConfigurationError("SIBILLO_SANDBOXD_URL must be an http:// or https:// URL")
    token = environment.get("SIBILLO_SANDBOXD_TOKEN", "")
    if len(token) < MINIMUM_DRIVER_TOKEN_LENGTH:
        raise ConfigurationError(f"SIBILLO_SANDBOXD_TOKEN must be at least {MINIMUM_DRIVER_TOKEN_LENGTH} characters")
    return url.rstrip("/"), token


def load_worker_configuration(environment: Mapping[str, str]) -> WorkerConfiguration:
    _refuse_unknown(environment, WORKER_VARIABLES)
    days = environment.get("SIBILLO_RUN_RETENTION_DAYS", "30")
    if not days.isdigit() or not 1 <= int(days) <= 3650:
        raise ConfigurationError("SIBILLO_RUN_RETENTION_DAYS must be a number of days from 1 to 3650")
    sweep = environment.get("SIBILLO_TEMPORARY_SWEEP_SECONDS", "600")
    if not sweep.isdigit() or not 1 <= int(sweep) <= 86400:
        raise ConfigurationError("SIBILLO_TEMPORARY_SWEEP_SECONDS must be a number of seconds from 1 to 86400")
    approvals = environment.get("SIBILLO_APPROVAL_SWEEP_SECONDS", "60")
    if not approvals.isdigit() or not 1 <= int(approvals) <= 3600:
        raise ConfigurationError("SIBILLO_APPROVAL_SWEEP_SECONDS must be a number of seconds from 1 to 3600")
    tasks = environment.get("SIBILLO_TASK_SWEEP_SECONDS", "30")
    if not tasks.isdigit() or not 1 <= int(tasks) <= 3600:
        raise ConfigurationError("SIBILLO_TASK_SWEEP_SECONDS must be a number of seconds from 1 to 3600")
    limit = environment.get("SIBILLO_RUN_REQUEST_LIMIT", "200")
    if not limit.isdigit() or not 10 <= int(limit) <= 10000:
        raise ConfigurationError("SIBILLO_RUN_REQUEST_LIMIT must be a number of model requests from 10 to 10000")
    mcp_seconds = environment.get("SIBILLO_MCP_CALL_SECONDS", "120")
    if not mcp_seconds.isdigit() or not 1 <= int(mcp_seconds) <= 3600:
        raise ConfigurationError("SIBILLO_MCP_CALL_SECONDS must be a number of seconds from 1 to 3600")
    url, token = _sandbox_driver(environment)
    search_url = environment.get("SIBILLO_SEARCH_URL", "")
    if search_url and not search_url.startswith(("http://", "https://")):
        raise ConfigurationError("SIBILLO_SEARCH_URL must be an http:// or https:// URL")
    return WorkerConfiguration(
        database_url=_database_url(environment),
        secret_key=_secret_key(environment),
        run_retention_days=int(days),
        sandboxd_url=url,
        sandboxd_token=token,
        search_url=search_url.rstrip("/"),
        temporary_sweep_seconds=int(sweep),
        approval_sweep_seconds=int(approvals),
        task_sweep_seconds=int(tasks),
        run_request_limit=int(limit),
        mcp_call_seconds=int(mcp_seconds),
        public_origin=_public_origin(environment),
    )


def load_api_configuration(environment: Mapping[str, str]) -> ApiConfiguration:
    _refuse_unknown(environment, API_VARIABLES)
    driver_url, driver_token = _sandbox_driver(environment)
    host = environment.get("SIBILLO_HTTP_HOST", "0.0.0.0")  # noqa: S104 - the container's published entry point
    if not host:
        raise ConfigurationError("SIBILLO_HTTP_HOST must not be empty")
    return ApiConfiguration(
        database_url=_database_url(environment),
        http_host=host,
        http_port=_port(environment),
        trusted_proxies=_trusted_proxies(environment),
        secret_key=_secret_key(environment),
        sandboxd_url=driver_url,
        sandboxd_token=driver_token,
        web_root=Path(environment.get("SIBILLO_WEB_ROOT") or DEFAULT_WEB_ROOT),
        backup_status=Path(status) if (status := environment.get("SIBILLO_BACKUP_STATUS")) else None,
        upload_max_mb=_upload_max_mb(environment),
        public_origin=_public_origin(environment),
        identity_provider=_identity_provider(environment),
    )


NAME_CHARACTERS = 40


def secure_address(value: str) -> bool:
    """`https`, or `http` to `localhost` or a loopback address, as an identity provider's addresses must be."""
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 - an invalid port raises
    except ValueError:
        return False
    host = parts.hostname or ""
    if parts.scheme == "https":
        return bool(host)
    if parts.scheme != "http":
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _identity_provider(environment: Mapping[str, str]) -> IdentityProviderConfiguration | None:
    """The identity provider, when an issuer is set (ADR-0152, point 1)."""
    issuer = environment.get("SIBILLO_OIDC_ISSUER", "")
    if not issuer:
        return None
    parts = urlsplit(issuer)
    if not secure_address(issuer) or parts.query or parts.fragment or "@" in parts.netloc:
        raise ConfigurationError(
            "SIBILLO_OIDC_ISSUER must be https://HOST[:PORT][/PATH], or http:// to localhost or a loopback address,"
            " with no query"
        )
    client_id = environment.get("SIBILLO_OIDC_CLIENT_ID", "")
    if not client_id:
        raise ConfigurationError("SIBILLO_OIDC_CLIENT_ID is required with SIBILLO_OIDC_ISSUER")
    if not environment.get("SIBILLO_PUBLIC_ORIGIN"):
        raise ConfigurationError("SIBILLO_PUBLIC_ORIGIN is required with SIBILLO_OIDC_ISSUER, for the redirect")
    name = environment.get("SIBILLO_OIDC_NAME", "").strip() or (parts.hostname or issuer)
    if len(name) > NAME_CHARACTERS:
        raise ConfigurationError(f"SIBILLO_OIDC_NAME must be 1 to {NAME_CHARACTERS} characters")
    return IdentityProviderConfiguration(
        issuer=issuer,
        client_id=client_id,
        client_secret=environment.get("SIBILLO_OIDC_CLIENT_SECRET") or None,
        name=name,
    )


def _public_origin(environment: Mapping[str, str]) -> str | None:
    """`https://HOST[:PORT]`, or `http://localhost[:PORT]`, as browsers write it (ADR-0094)."""
    value = environment.get("SIBILLO_PUBLIC_ORIGIN", "")
    if not value:
        return None
    problem = "SIBILLO_PUBLIC_ORIGIN must be an origin, https://HOST[:PORT] or http://localhost[:PORT], with no path"
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ConfigurationError(problem) from None
    host = parts.hostname
    secure = parts.scheme == "https" or (parts.scheme == "http" and host == "localhost")
    if not host or not secure or parts.path or parts.query or parts.fragment or "@" in parts.netloc:
        raise ConfigurationError(problem)
    # A host, not an address: passkeys refuse an IP address as their relying party (ADR-0131).
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ConfigurationError("SIBILLO_PUBLIC_ORIGIN must name a host, not an IP address: passkeys need one")
    default = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" + ("" if port in (None, default) else f":{port}")


def _upload_max_mb(environment: Mapping[str, str]) -> int:
    value = environment.get("SIBILLO_UPLOAD_MAX_MB", "1024")
    if not value.isdigit() or not 1 <= int(value) <= 1048576:
        raise ConfigurationError("SIBILLO_UPLOAD_MAX_MB must be a number of MiB from 1 to 1048576")
    return int(value)


@dataclass(frozen=True)
class BackupConfiguration:
    """What backups and restores need (ADR-0077)."""

    # PostgreSQL's superuser, so that row-level security hides nothing.
    database_url: str
    # The instance's secret key, as written in `.env`.
    secret_key: str
    backup_key: str
    sandboxd_url: str
    sandboxd_token: str
    backup_dir: Path
    backup_time: str
    keep: int


def load_backup_configuration(environment: Mapping[str, str]) -> BackupConfiguration:
    _refuse_unknown(environment, BACKUP_VARIABLES)
    _secret_key(environment)
    key = environment.get("SIBILLO_BACKUP_KEY", "").strip()
    if not key.upper().startswith("AGE-SECRET-KEY-1"):
        raise ConfigurationError("SIBILLO_BACKUP_KEY must be an age identity, AGE-SECRET-KEY-1…")
    at = environment.get("SIBILLO_BACKUP_TIME", "03:00")
    if not BACKUP_TIME.match(at):
        raise ConfigurationError("SIBILLO_BACKUP_TIME must be HH:MM, in UTC")
    keep = environment.get("SIBILLO_BACKUP_KEEP", "14")
    if not keep.isdigit() or not 1 <= int(keep) <= 365:
        raise ConfigurationError("SIBILLO_BACKUP_KEEP must be a number from 1 to 365")
    url, token = _sandbox_driver(environment)
    return BackupConfiguration(
        database_url=_database_url(environment),
        secret_key=environment["SIBILLO_SECRET_KEY"],
        backup_key=key,
        sandboxd_url=url,
        sandboxd_token=token,
        backup_dir=Path(environment.get("SIBILLO_BACKUP_DIR") or "/backups"),
        backup_time=at,
        keep=int(keep),
    )
