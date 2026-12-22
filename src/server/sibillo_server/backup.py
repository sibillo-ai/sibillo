"""Backups of an instance, and their restore (OPS-006, OPS-010, ADR-0077).

An archive is a tar file encrypted with age to the backup key's recipient:
a manifest, the database as `pg_dump` writes it, the secret key, and every
conversation's workspace as the sandbox driver exports it (SBX-020, ADR-0078). The external
programs, `pg_dump`, `pg_restore` and `age`, run on files of the backup's
own, never on anything a user chose.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any, cast
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import httpx
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from sibillo_server.config import BackupConfiguration
from sibillo_server.database import create_engine
from sibillo_server.releases import (
    alembic_ini,
    database_revisions,
    is_release,
    migration_revisions,
    release_version,
    version_key,
)

logger = logging.getLogger(__name__)

ARCHIVE_PREFIX = "sibillo-"
ARCHIVE_SUFFIX = ".tar.age"
STATUS_FILE = "status.json"
MANIFEST = "manifest.json"
DATABASE = "database.dump"
SECRET_KEY = "secret-key"  # noqa: S105 - the name of an archive entry
# How long a backup waits for runs to end, and how often it looks (ADR-0077).
QUIET_TIMEOUT_SECONDS = 600
QUIET_POLL_SECONDS = 5
DRIVER_TIMEOUT_SECONDS = 600
CHUNK_BYTES = 1024 * 1024
BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"


class BackupError(Exception):
    """A backup or a restore that cannot go on, with the reason the operator reads."""


# --- the backup key: an age X25519 identity, in Bech32 (age's format) ---


def _polymod(values: Sequence[int]) -> int:
    generator = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = (checksum & 0x1FFFFFF) << 5 ^ value
        for index, constant in enumerate(generator):
            checksum ^= constant if (top >> index) & 1 else 0
    return checksum


def _bech32(hrp: str, data: bytes) -> str:
    groups: list[int] = []
    accumulator, bits = 0, 0
    for byte in data:
        accumulator, bits = (accumulator << 8) | byte, bits + 8
        while bits >= 5:
            bits -= 5
            groups.append((accumulator >> bits) & 31)
    if bits:
        groups.append((accumulator << (5 - bits)) & 31)
    expanded = [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]
    polymod = _polymod([*expanded, *groups, 0, 0, 0, 0, 0, 0]) ^ 1
    checksum = [(polymod >> 5 * (5 - index)) & 31 for index in range(6)]
    return hrp + "1" + "".join(BECH32[value] for value in [*groups, *checksum])


def _unbech32(value: str, hrp: str) -> bytes:
    lowered = value.strip().lower()
    if not lowered.startswith(f"{hrp}1"):
        raise BackupError("SIBILLO_BACKUP_KEY is not an age identity")
    groups = [BECH32.index(char) for char in lowered[len(hrp) + 1 :] if char in BECH32]
    accumulator, bits, data = 0, 0, bytearray()
    for group in groups[:-6]:
        accumulator, bits = (accumulator << 5) | group, bits + 5
        if bits >= 8:
            bits -= 8
            data.append((accumulator >> bits) & 255)
    if _bech32(hrp, bytes(data)) != lowered:
        raise BackupError("SIBILLO_BACKUP_KEY is not a valid age identity")
    return bytes(data)


def new_backup_key() -> str:
    """A new age identity, `AGE-SECRET-KEY-1…`."""
    private = X25519PrivateKey.generate().private_bytes_raw()
    return _bech32("age-secret-key-", private).upper()


def recipient(key: str) -> str:
    """The age recipient, `age1…`, that encrypts archives for the backup key."""
    private = X25519PrivateKey.from_private_bytes(_unbech32(key, "age-secret-key-"))
    return _bech32("age", private.public_key().public_bytes_raw())


# --- the schedule ---


def next_backup(now: datetime, at: str) -> datetime:
    """When the daily backup at `at`, `HH:MM` in UTC, runs next after `now` (OPS-010)."""
    hours, minutes = (int(part) for part in at.split(":"))
    candidate = datetime.combine(now.date(), time(hours, minutes), tzinfo=UTC)
    return candidate if candidate > now else candidate + timedelta(days=1)


def prune_archives(folder: Path, keep: int) -> None:
    """Delete all but the newest `keep` archives of the folder, and nothing else in it."""
    archives = sorted(
        path for path in folder.iterdir() if path.name.startswith(ARCHIVE_PREFIX) and path.name.endswith(ARCHIVE_SUFFIX)
    )
    for path in archives[: max(0, len(archives) - keep)]:
        path.unlink(missing_ok=True)


def _temporary_folder(prefix: str, parent: Path | None) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix, dir=parent))


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _read_status(folder: Path) -> dict[str, Any]:
    try:
        status: object = json.loads((folder / STATUS_FILE).read_text())
    except (OSError, ValueError):
        return {}
    return cast(dict[str, Any], status) if isinstance(status, dict) else {}


def _write_status(folder: Path, **changes: Any) -> None:
    """Update `status.json` atomically, keeping what the change does not name (OPS-011)."""
    keys = ("started", "last_attempt", "last_success", "outcome", "archive", "error")
    status = dict.fromkeys(keys) | {key: value for key, value in _read_status(folder).items() if key in keys}
    status |= changes
    partial = folder / f".{STATUS_FILE}.partial"
    partial.write_text(json.dumps(status, indent=2) + "\n")
    partial.chmod(0o644)
    partial.replace(folder / STATUS_FILE)


# --- external programs ---


def _tool(argv: Sequence[str], *, environment: dict[str, str] | None = None) -> None:
    """Run `pg_dump`, `pg_restore` or `age` on the backup's own files; fail with what it said."""
    result = subprocess.run(  # noqa: S603 - fixed programs, arguments of the backup's own
        list(argv),
        env={**os.environ, **(environment or {})},
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise BackupError(f"{argv[0]} failed: {result.stderr.strip()[-500:]}")


def _libpq(url: str) -> tuple[str, dict[str, str]]:
    """The database URL as libpq reads it, without its password, and the environment that gives the password:
    never on a command line, which other processes read (ADR-0130)."""
    scheme, separator, rest = url.partition("://")
    if not separator or not scheme.startswith("postgres"):
        return url, {}
    parts = urlsplit(f"postgresql://{rest}")
    environment = {} if parts.password is None else {"PGPASSWORD": unquote(parts.password)}
    host = parts.hostname or ""
    netloc = f"{quote(unquote(parts.username or ''), safe='')}@{host}" if parts.username else host
    if parts.port is not None:
        netloc += f":{parts.port}"
    return urlunsplit(("postgresql", netloc, parts.path, parts.query, "")), environment


# --- What a backup keeps, and what a restore trusts (ADR-0130) ---

MAC = "manifest.mac"
WORKSPACE_ENTRY = re.compile(
    r"^workspaces/" + "/".join([r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"] * 3) + r"\.tar$"
)
STAGING_PREFIXES = (".backup-", ".restore-")
# An archive being written into the backup folder: encrypted, and named so only once whole.
PARTIAL_PREFIX = ".partial-"


def staging_parent() -> Path:
    """Where contents are staged: the container's own temporary folder, never the backup folder (ADR-0130)."""
    return Path(tempfile.gettempdir())


def remove_leftovers(folder: Path) -> None:
    """Remove the staging folders an interrupted backup or restore left in `folder`."""
    if not folder.is_dir():
        return
    for path in folder.iterdir():
        if path.is_dir() and path.name.startswith(STAGING_PREFIXES):
            shutil.rmtree(path, ignore_errors=True)
        elif path.is_file() and path.name.startswith(PARTIAL_PREFIX):
            path.unlink(missing_ok=True)


def manifest_mac(document: bytes, backup_key: str) -> str:
    """The HMAC-SHA-256 of a manifest, under a key only the holder of the backup key derives (ADR-0130)."""
    key = hashlib.sha256(b"sibillo-backup-manifest\0" + backup_key.strip().upper().encode()).digest()
    return hmac.new(key, document, hashlib.sha256).hexdigest()


def check_plain_archive(plain: Path, backup_key: str, destination: Path) -> Path:
    """Unpack a decrypted archive into `destination` once its manifest is authenticated, and only what the
    manifest lists, checked against its checksums; the contents (ADR-0077, ADR-0130)."""
    with tarfile.open(plain, "r") as tar:
        members = {member.name: member for member in tar.getmembers()}
        document_member, mac_member = members.get(MANIFEST), members.get(MAC)
        document = tar.extractfile(document_member) if document_member is not None else None
        mac = tar.extractfile(mac_member) if mac_member is not None else None
        if document is None or mac is None:
            raise BackupError("the archive has no manifest, or no MAC of it: it cannot be authenticated")
        manifest_bytes = document.read()
        if not hmac.compare_digest(
            mac.read().decode(errors="replace").strip(), manifest_mac(manifest_bytes, backup_key)
        ):
            raise BackupError("the archive's manifest cannot be authenticated with this backup key")
        try:
            manifest = json.loads(manifest_bytes)
        except ValueError as error:
            raise BackupError("the archive's manifest is not JSON") from error
        refused = _refused_version(manifest.get("version"), manifest.get("revision"))
        if refused is not None:
            raise BackupError(refused)
        listed: dict[str, Any] = manifest.get("entries", {})
        for name, member in members.items():
            if name in (MANIFEST, MAC):
                continue
            if name not in listed or not member.isfile():
                raise BackupError(f"the archive holds {name}, which its manifest does not list")
            if name.startswith("workspaces/") and not WORKSPACE_ENTRY.match(name):
                raise BackupError(f"the archive holds {name}, which is not a conversation's workspace")
            if not name.startswith("workspaces/") and name not in (DATABASE, SECRET_KEY):
                raise BackupError(f"the archive holds {name}, which a backup does not make")
        destination.mkdir(parents=True, exist_ok=True)
        for member in members.values():
            tar.extract(member, destination, filter="data")
    for name, entry in listed.items():
        path = destination / name
        if not path.is_file() or path.stat().st_size != entry["size"] or _sha256(path) != entry["sha256"]:
            raise BackupError(f"the archive's {name} does not match its manifest")
    return destination


def _refused_version(version: object, revision: object) -> str | None:
    """Why a restore refuses an archive of this version and database revision, or None when it upgrades it: its own
    version's, or an earlier release's whose revision is one of its migrations (OPS-005, ADR-0155)."""
    own = release_version()
    if version == own:
        return None
    made = f"the archive was made by Sibillo {version}, and this is {own}"
    if not isinstance(version, str) or not is_release(version):
        return f"{made}: only the archives of releases, not pre-releases, are restored into another version"
    made_key, own_key = version_key(version), version_key(own)
    if made_key is None or own_key is None or made_key > own_key:
        return f"{made}: restore it with that version or a later one"
    if not isinstance(revision, str) or revision not in migration_revisions():
        return f"{made}, whose database revision {revision} this version does not know"
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


# --- backup ---


async def active_conversations(engine: AsyncEngine, seconds: float = QUIET_TIMEOUT_SECONDS) -> list[str]:
    """Wait up to `seconds` until no run is queued or running, so that the database and the workspaces match;
    the conversations still answering then, which a backup names and goes on without (ADR-0077, ADR-0130)."""
    deadline = asyncio.get_running_loop().time() + seconds
    while True:
        async with engine.connect() as connection:
            active = [
                str(row[0])
                for row in await connection.execute(
                    text("SELECT DISTINCT conversation_id FROM runs WHERE status IN ('queued', 'running')")
                )
            ]
        if not active or asyncio.get_running_loop().time() > deadline:
            return sorted(active)
        await asyncio.sleep(min(QUIET_POLL_SECONDS, max(0.1, seconds / 4)))


async def _conversations(engine: AsyncEngine) -> list[tuple[str, str, str]]:
    """Every conversation, with its tenant and owner: each has a workspace (ADR-0078)."""
    async with engine.connect() as connection:
        rows = (
            await connection.execute(text("SELECT tenant_id, owner_id, id FROM conversations ORDER BY tenant_id, id"))
        ).all()
    return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]


async def _export_workspace(configuration: BackupConfiguration, sandbox: str, destination: Path) -> None:
    headers = {"Authorization": f"Bearer {configuration.sandboxd_token}"}
    url = f"{configuration.sandboxd_url}/sandboxes/{sandbox}/workspace"
    async with (
        httpx.AsyncClient(timeout=DRIVER_TIMEOUT_SECONDS) as client,
        client.stream("GET", url, headers=headers) as response,
    ):
        if response.status_code != 200:
            raise BackupError(f"the sandbox driver did not export a workspace ({response.status_code})")
        with destination.open("wb") as file:
            async for chunk in response.aiter_bytes(CHUNK_BYTES):
                await asyncio.to_thread(file.write, chunk)


async def make_backup(configuration: BackupConfiguration) -> Path:
    """Write one encrypted archive of the instance into the backup folder; its path (OPS-006)."""
    folder = configuration.backup_dir
    target = recipient(configuration.backup_key)
    engine = create_engine(configuration.database_url)
    # Nothing unencrypted in the backup folder, not even what an interrupted backup left (ADR-0130).
    await asyncio.to_thread(remove_leftovers, folder)
    await asyncio.to_thread(remove_leftovers, staging_parent())
    staging = await asyncio.to_thread(_temporary_folder, ".backup-", staging_parent())
    try:
        answering = await active_conversations(engine)
        created = datetime.now(UTC)
        contents = staging / "contents"
        (contents / "workspaces").mkdir(parents=True)
        database, password = _libpq(configuration.database_url)
        await asyncio.to_thread(
            _tool, ["pg_dump", "--format=custom", f"--file={contents / DATABASE}", database], environment=password
        )
        database_taken = _now()
        (contents / SECRET_KEY).write_text(configuration.secret_key)
        for tenant, user, conversation in await _conversations(engine):
            folder_of_user = contents / "workspaces" / tenant / user
            folder_of_user.mkdir(parents=True, exist_ok=True)
            await _export_workspace(
                configuration, f"{tenant}/{user}/{conversation}", folder_of_user / f"{conversation}.tar"
            )
        entries = sorted(path for path in contents.rglob("*") if path.is_file())
        checksums = {path: await asyncio.to_thread(_sha256, path) for path in entries}
        revisions = await database_revisions(configuration.database_url)
        manifest = {
            "version": release_version(),
            # The database's revision, which tells a later version whether it can upgrade it (ADR-0155).
            "revision": min(revisions) if revisions else None,
            "created": created.isoformat(timespec="seconds"),
            "database_taken": database_taken,
            "workspaces_taken": _now(),
            # Their workspaces may be newer than the database (ADR-0130).
            "active_conversations": answering,
            "entries": {
                path.relative_to(contents).as_posix(): {"size": path.stat().st_size, "sha256": checksum}
                for path, checksum in checksums.items()
            },
        }
        document = (json.dumps(manifest, indent=2) + "\n").encode()
        (contents / MANIFEST).write_bytes(document)
        # Only the holder of the backup key can make an archive a restore accepts (ADR-0130).
        (contents / MAC).write_text(manifest_mac(document, configuration.backup_key))
        plain = staging / "archive.tar"

        def pack() -> None:
            with tarfile.open(plain, "w") as archive:
                for path in [contents / MANIFEST, contents / MAC, *entries]:
                    archive.add(path, arcname=path.relative_to(contents).as_posix(), recursive=False)

        await asyncio.to_thread(pack)
        name = f"{ARCHIVE_PREFIX}{created.strftime('%Y%m%dT%H%M%SZ')}{ARCHIVE_SUFFIX}"
        # Encrypted straight into the backup folder, under a name of its own until it is whole: a rename within
        # the folder, which the staging folder, on another file system, could not give (ADR-0130).
        encrypted = folder / f"{PARTIAL_PREFIX}{name}"
        encrypt = ["age", "--encrypt", "--recipient", target, "--output", str(encrypted), str(plain)]
        try:
            await asyncio.to_thread(_tool, encrypt)
            encrypted.chmod(0o600)
            final = folder / name
            encrypted.replace(final)
        finally:
            encrypted.unlink(missing_ok=True)
        return final
    finally:
        await engine.dispose()
        await asyncio.to_thread(shutil.rmtree, staging, True)


async def backup_once(configuration: BackupConfiguration) -> Path:
    """Make an archive, record the outcome in `status.json`, and keep only the newest archives (OPS-010)."""
    attempt = _now()
    try:
        archive = await make_backup(configuration)
    except Exception as error:
        _write_status(configuration.backup_dir, last_attempt=attempt, outcome="failed", error=str(error)[:500])
        raise
    _write_status(
        configuration.backup_dir,
        last_attempt=attempt,
        last_success=_now(),
        outcome="succeeded",
        archive=archive.name,
        error=None,
    )
    prune_archives(configuration.backup_dir, configuration.keep)
    return archive


async def schedule(configuration: BackupConfiguration) -> None:
    """Back up every day at the chosen time, until stopped (OPS-010)."""
    _write_status(configuration.backup_dir, started=_now())
    while True:
        when = next_backup(datetime.now(UTC), configuration.backup_time)
        await asyncio.sleep(max(0.0, (when - datetime.now(UTC)).total_seconds()))
        try:
            archive = await backup_once(configuration)
            logger.info("backup written: %s", archive.name)
        except Exception:
            logger.exception("the backup failed")


# --- restore ---


def _unpack(configuration: BackupConfiguration, archive: Path, folder: Path) -> Path:
    """Decrypt and unpack `archive` into `folder`, checking every entry against the manifest; the contents."""
    if not archive.is_file():
        raise BackupError(
            f"there is no archive at {archive}: put it into the backup folder, `backups/` unless SIBILLO_BACKUP_DIR "
            "says otherwise, and name it as /backups/sibillo-DATE.tar.age"
        )
    identity = folder / "identity"
    identity.write_text(configuration.backup_key.strip() + "\n")
    identity.chmod(0o600)
    plain = folder / "archive.tar"
    try:
        _tool(["age", "--decrypt", "--identity", str(identity), "--output", str(plain), str(archive)])
    except BackupError as error:
        if "no identity matched" in str(error):
            raise BackupError(
                "the archive was made with another backup key: set SIBILLO_BACKUP_KEY in .env to the key of the "
                "installation that made it"
            ) from error
        raise
    identity.unlink()
    try:
        return check_plain_archive(plain, configuration.backup_key, folder / "contents")
    finally:
        plain.unlink(missing_ok=True)


async def _import_workspace(configuration: BackupConfiguration, sandbox: str, source: Path) -> None:
    headers = {"Authorization": f"Bearer {configuration.sandboxd_token}", "Content-Type": "application/x-tar"}
    async with httpx.AsyncClient(timeout=DRIVER_TIMEOUT_SECONDS) as client:
        response = await client.put(
            f"{configuration.sandboxd_url}/sandboxes/{sandbox}/workspace",
            content=await asyncio.to_thread(source.read_bytes),
            headers=headers,
        )
    if response.status_code != 204:
        raise BackupError(f"the sandbox driver refused a workspace ({response.status_code}): {response.text[:300]}")


def _set_secret_key(env_file: Path, secret_key: str) -> None:
    """Write the archive's secret key into the deployment's `.env`, changing nothing else."""
    lines = env_file.read_text().splitlines()
    replaced = [
        f"SIBILLO_SECRET_KEY={secret_key}" if line.startswith("SIBILLO_SECRET_KEY=") else line for line in lines
    ]
    if replaced == lines and not any(line.startswith("SIBILLO_SECRET_KEY=") for line in lines):
        replaced.append(f"SIBILLO_SECRET_KEY={secret_key}")
    env_file.write_text("\n".join(replaced) + "\n")


# How long a restore waits for the connections it closed to end (ADR-0154).
CLOSE_CONNECTIONS_SECONDS = 30


async def _set_connection_limit(engine: AsyncEngine, limit: int) -> None:
    async with engine.connect() as connection:
        name = (await connection.execute(text("SELECT current_database()"))).scalar_one()
        quoted = (await connection.execute(text("SELECT quote_ident(:name)"), {"name": name})).scalar_one()
        await connection.execute(text(f"ALTER DATABASE {quoted} CONNECTION LIMIT {int(limit)}"))
        await connection.commit()


async def _close_other_connections(engine: AsyncEngine) -> None:
    """Close every other client connection to the database, and wait until none is left."""
    deadline = asyncio.get_running_loop().time() + CLOSE_CONNECTIONS_SECONDS
    async with engine.connect() as connection:
        while True:
            left = (
                await connection.execute(
                    text(
                        "SELECT count(pg_terminate_backend(pid, 5000)) FROM pg_stat_activity"
                        " WHERE datname = current_database() AND pid <> pg_backend_pid()"
                        " AND backend_type = 'client backend'"
                    )
                )
            ).scalar_one()
            await connection.commit()
            if not left:
                return
            if asyncio.get_running_loop().time() > deadline:
                raise BackupError("other connections to the database did not end: stop the API and the worker")
            await asyncio.sleep(0.2)


@asynccontextmanager
async def database_to_itself(engine: AsyncEngine) -> AsyncGenerator[None]:
    """Keep every connection but a superuser's out of the database while the block runs (ADR-0154).

    The API and the worker of the new installation would otherwise hold locks
    that `pg_restore --clean` waits for, and deadlock it.
    """
    # A connection limit binds everyone but superusers, and with them the restore's pg_restore.
    await _set_connection_limit(engine, 0)
    try:
        await _close_other_connections(engine)
        yield
    finally:
        # No limit, as the installation creates the database (deploy/postgres/initdb.sh).
        await _set_connection_limit(engine, -1)


async def restore(configuration: BackupConfiguration, archive: Path, env_file: Path | None) -> None:
    """Restore a whole instance into a fresh installation (OPS-006)."""
    # Staged outside the backup folder, where an interrupted one left nothing readable (ADR-0130).
    await asyncio.to_thread(remove_leftovers, configuration.backup_dir)
    folder = await asyncio.to_thread(_temporary_folder, ".restore-", staging_parent())
    engine = create_engine(configuration.database_url)
    try:
        contents = await asyncio.to_thread(_unpack, configuration, archive, folder)
        async with engine.connect() as connection:
            users = (await connection.execute(text("SELECT count(*) FROM users"))).scalar_one()
        if users:
            raise BackupError("the database has users: restore only into a fresh installation")
        database, password = _libpq(configuration.database_url)
        async with database_to_itself(engine):
            # Everything of the installation's schema goes first: an earlier release's archive does not hold the
            # objects a later schema added, which `pg_restore --clean` would leave beside it (ADR-0155).
            async with engine.begin() as connection:
                await connection.execute(text("DROP OWNED BY sibillo_owner"))
            await asyncio.to_thread(
                _tool,
                ["pg_restore", "--single-transaction", f"--dbname={database}", str(contents / DATABASE)],
                environment=password,
            )
        if env_file is not None:
            # An earlier release's database, upgraded as `migrate` does, as the owner (OPS-005, ADR-0155).
            await asyncio.to_thread(_upgrade, configuration.database_url, env_file)
        for path in sorted((contents / "workspaces").glob("*/*/*.tar")):
            await _import_workspace(configuration, f"{path.parent.parent.name}/{path.parent.name}/{path.stem}", path)
        if env_file is not None:
            await asyncio.to_thread(_set_secret_key, env_file, (contents / SECRET_KEY).read_text().strip())
    finally:
        await engine.dispose()
        await asyncio.to_thread(shutil.rmtree, folder, True)


def _upgrade(superuser_url: str, env_file: Path) -> None:
    """Migrate the restored database as `sibillo_owner`, whose password the installation's `.env` holds."""
    values = dict(
        line.split("=", 1) for line in env_file.read_text().splitlines() if "=" in line and not line.startswith("#")
    )
    password = values.get("SIBILLO_OWNER_PASSWORD", "").strip()
    if not password:
        raise BackupError(f"{env_file} has no SIBILLO_OWNER_PASSWORD to migrate the restored database with")
    parts = urlsplit(superuser_url.replace("postgres://", "postgresql://", 1))
    host = parts.hostname or ""
    netloc = f"sibillo_owner:{quote(password, safe='')}@{host}" + (f":{parts.port}" if parts.port else "")
    owner_url = urlunsplit(("postgresql", netloc, parts.path, "", ""))
    # The migrations' own command, in a process of its own: the URL is in its environment, never on a command line.
    _tool(
        [sys.executable, "-m", "alembic", "-c", str(alembic_ini()), "upgrade", "head"],
        environment={"SIBILLO_DATABASE_URL": owner_url},
    )


async def restore_workspace(configuration: BackupConfiguration, archive: Path, username: str) -> None:
    """Replace the workspaces of one user's conversations with those in an archive, in a running instance.

    Only conversations that still exist are restored (OPS-006, T-33, ADR-0078).
    """
    # Staged outside the backup folder, where an interrupted one left nothing readable (ADR-0130).
    await asyncio.to_thread(remove_leftovers, configuration.backup_dir)
    folder = await asyncio.to_thread(_temporary_folder, ".restore-", staging_parent())
    engine = create_engine(configuration.database_url)
    try:
        contents = await asyncio.to_thread(_unpack, configuration, archive, folder)
        async with engine.connect() as connection:
            row = (
                await connection.execute(
                    text("SELECT tenant_id, id FROM users WHERE lower(username) = lower(:username)"),
                    {"username": username},
                )
            ).one_or_none()
            if row is None:
                raise BackupError(f"there is no user {username}")
            existing = {
                str(found[0])
                for found in await connection.execute(
                    text("SELECT id FROM conversations WHERE owner_id = :user"), {"user": row[1]}
                )
            }
        folder_of_user = contents / "workspaces" / str(row[0]) / str(row[1])
        sources = [path for path in sorted(folder_of_user.glob("*.tar")) if path.stem in existing]
        if not sources:
            raise BackupError(f"the archive has no workspace of {username}'s conversations")
        for source in sources:
            await _import_workspace(configuration, f"{row[0]}/{row[1]}/{source.stem}", source)
    finally:
        await engine.dispose()
        with contextlib.suppress(OSError):
            await asyncio.to_thread(shutil.rmtree, folder, True)
