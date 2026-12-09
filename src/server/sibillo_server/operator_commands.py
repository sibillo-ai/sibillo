"""The operator's commands: `init`, `setup`, `remove-passkeys`, `backup` and `restore` (AUTH-007, AUTH-010,
OPS-006, ADR-0054, ADR-0077, ADR-0094).

Nothing is shipped with a default: `init` generates every secret of a
deployment, and `setup` creates the first administrator with the password
the operator types.
"""

from __future__ import annotations

import asyncio
import getpass
import os
import re
import secrets
import signal
import sys
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from sibillo_server import backup
from sibillo_server.config import PREFIX, BackupConfiguration, ConfigurationError, load_backup_configuration
from sibillo_server.credentials import hash_password
from sibillo_server.database import create_engine, sqlstate
from sibillo_server.releases import deploy_files

SECRETS = (
    "SIBILLO_POSTGRES_PASSWORD",
    "SIBILLO_OWNER_PASSWORD",
    "SIBILLO_APP_PASSWORD",
    "SIBILLO_SECRET_KEY",
    "SIBILLO_SANDBOXD_TOKEN",
)
SECRET_BYTES = 32
USERNAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")
MINIMUM_PASSWORD_LENGTH = 12
# Raised by bootstrap_instance when users exist.
ALREADY_SET_UP = "55000"
# Raised by remove_passkeys when no user has the username.
NO_SUCH_USER = "P0002"


def _fresh_secrets() -> dict[str, str]:
    values = {name: secrets.token_urlsafe(SECRET_BYTES) for name in SECRETS}
    # The backup key is an age identity; keep a copy away from the server (ADR-0077).
    values["SIBILLO_BACKUP_KEY"] = backup.new_backup_key()
    return values


# The files `init` writes next to `.env`, from the image or the checkout, and whether it replaces them: the search
# settings are the operator's to change (OPS-012, ADR-0149).
COMPOSE = "./compose.yaml"
DEPLOYMENT_FILES = ((COMPOSE, True), ("./postgres/initdb.sh", True), ("./search/settings.yml", False))
PREVIOUS_COMPOSE = "compose.yaml.previous"


def init(output: Path) -> int:
    """Write a deployment's `.env` with fresh secrets, or add the secrets an existing one lacks, then the Compose
    file and the files it mounts next to it."""
    written = _write_secrets(output)
    if written != 0:
        return written
    _write_deployment_files(output.parent)
    return 0


def _write_deployment_files(directory: Path) -> None:
    source = deploy_files()
    for name, replaced in DEPLOYMENT_FILES:
        wanted = (source / name).read_bytes()
        target = directory / name
        if target.exists() and (not replaced or target.read_bytes() == wanted):
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == COMPOSE and target.exists():
            target.replace(directory / PREVIOUS_COMPOSE)
            _own(directory / PREVIOUS_COMPOSE, directory)
        temporary = target.with_name(f".{target.name}.new")
        temporary.write_bytes(wanted)
        temporary.chmod((source / name).stat().st_mode & 0o777 | 0o444)
        temporary.replace(target)
        _own(target, directory)
        _own(target.parent, directory)
        kept = (
            f", the previous one kept as {PREVIOUS_COMPOSE}"
            if name == COMPOSE and (directory / PREVIOUS_COMPOSE).exists()
            else ""
        )
        print(f"sibillo: wrote {target}{kept}")


def _own(path: Path, directory: Path) -> None:
    """Run in a container as root: what `init` writes belongs to whoever owns the directory."""
    if os.geteuid() == 0:
        owner = directory.stat()
        os.chown(path, owner.st_uid, owner.st_gid)


def _write_secrets(output: Path) -> int:
    values = _fresh_secrets()
    if output.exists():
        existing = output.read_text()
        named = {line.split("=", 1)[0] for line in existing.splitlines() if "=" in line and not line.startswith("#")}
        missing = [f"{name}={value}" for name, value in values.items() if name not in named]
        if missing:
            with output.open("a") as file:
                file.write(("" if existing.endswith("\n") or not existing else "\n") + "\n".join(missing) + "\n")
            print(f"sibillo: added {', '.join(line.split('=')[0] for line in missing)} to {output}")
        else:
            print(f"sibillo: {output} has every secret; it was not changed")
        return 0
    lines = [
        "# Sibillo deployment settings, written by `init` (ADR-0054).",
        "# Keep this file private: it holds the instance's secrets.",
        "# Keep a copy of SIBILLO_BACKUP_KEY away from the server: without it, no backup can be restored.",
        *(f"{name}={value}" for name, value in values.items()),
        "",
    ]
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as file:
        file.write("\n".join(lines))
    _own(output, output.parent)
    print(f"sibillo: wrote {output}")
    return 0


def _answers() -> tuple[str, str, str, str]:
    """The tenant's name, the username, the display name and the password."""
    if sys.stdin.isatty():
        tenant = input("Name of the tenant, such as your family or your company: ").strip()
        username = input("Username of the first administrator: ").strip()
        display_name = input("Their display name: ").strip()
        password = getpass.getpass("Password: ")
        if getpass.getpass("Password again: ") != password:
            raise ValueError("the passwords differ")
        return tenant, username, display_name, password
    lines = [line.rstrip("\n") for line in sys.stdin.readlines()]
    if len(lines) < 4:
        raise ValueError("expected four lines: tenant name, username, display name, password")
    return lines[0].strip(), lines[1].strip(), lines[2].strip(), lines[3]


async def _bootstrap(database_url: str, answers: tuple[str, str, str, str]) -> None:
    tenant, username, display_name, password = answers
    engine = create_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("SELECT * FROM bootstrap_instance(:tenant, :username, :display_name, :password_hash)"),
                {
                    "tenant": tenant,
                    "username": username,
                    "display_name": display_name,
                    "password_hash": await hash_password(password),
                },
            )
    finally:
        await engine.dispose()


def _owner_database_url(environment: Mapping[str, str]) -> str:
    """The database URL of the commands that run as `sibillo_owner`, the only variable they read."""
    unknown = sorted(name for name in environment if name.startswith(PREFIX) and name != "SIBILLO_DATABASE_URL")
    if unknown:
        raise ConfigurationError(f"unknown configuration variable {unknown[0]}")
    database_url = environment.get("SIBILLO_DATABASE_URL", "")
    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ConfigurationError("SIBILLO_DATABASE_URL must be a postgresql:// URL, for sibillo_owner")
    return database_url


async def _remove_passkeys(database_url: str, username: str) -> int:
    engine = create_engine(database_url)
    try:
        async with engine.begin() as connection:
            removed = (
                await connection.execute(text("SELECT remove_passkeys(:username)"), {"username": username})
            ).scalar_one()
    finally:
        await engine.dispose()
    return int(removed)


def remove_passkeys(environment: Mapping[str, str], username: str) -> int:
    """Remove every passkey of a user, so that a lost one never locks them out (AUTH-010, ADR-0094)."""
    try:
        database_url = _owner_database_url(environment)
    except ConfigurationError as error:
        print(f"sibillo: remove-passkeys: {error}", file=sys.stderr)
        return 2
    try:
        removed = asyncio.run(_remove_passkeys(database_url, username))
    except DBAPIError as error:
        if sqlstate(error) == NO_SUCH_USER:
            print(f"sibillo: remove-passkeys: no user is named {username!r}; nothing was changed", file=sys.stderr)
            return 1
        raise
    print(f"sibillo: removed {removed} passkey{'' if removed == 1 else 's'} of {username!r}")
    return 0


def setup(environment: Mapping[str, str]) -> int:
    """Create the first tenant and its first administrator, once."""
    try:
        database_url = _owner_database_url(environment)
        answers = _answers()
    except (ConfigurationError, ValueError, EOFError) as error:
        print(f"sibillo: setup: {error}", file=sys.stderr)
        return 2
    tenant, username, display_name, password = answers
    problems = [
        message
        for failed, message in (
            (not tenant, "the tenant's name is empty"),
            (not USERNAME.match(username), "the username must be 2 to 64 lowercase letters, digits, '.', '_' or '-'"),
            (not display_name, "the display name is empty"),
            (len(password) < MINIMUM_PASSWORD_LENGTH, f"the password needs {MINIMUM_PASSWORD_LENGTH} characters"),
        )
        if failed
    ]
    if problems:
        print(f"sibillo: setup: {'; '.join(problems)}", file=sys.stderr)
        return 2
    try:
        asyncio.run(_bootstrap(database_url, answers))
    except DBAPIError as error:
        if sqlstate(error) == ALREADY_SET_UP:
            print("sibillo: setup: the instance already has users; nothing was changed", file=sys.stderr)
            return 1
        raise
    print(f"sibillo: created the tenant {tenant!r} and its administrator {username!r}")
    return 0


def _backup_configuration(environment: Mapping[str, str]) -> BackupConfiguration | None:
    try:
        return load_backup_configuration(environment)
    except ConfigurationError as error:
        print(f"sibillo: configuration error: {error}", file=sys.stderr)
        return None


def _stop_cleanly() -> None:
    """Stopping the container interrupts a backup or a restore as Ctrl-C does, so that it removes what it staged
    (ADR-0130)."""
    signal.signal(signal.SIGTERM, signal.default_int_handler)


def run_backup(environment: Mapping[str, str], *, scheduled: bool) -> int:
    """Back the instance up once, or every day (OPS-006, OPS-010)."""
    _stop_cleanly()
    configuration = _backup_configuration(environment)
    if configuration is None:
        return 2
    if scheduled:
        asyncio.run(backup.schedule(configuration))
        return 0
    try:
        archive = asyncio.run(backup.backup_once(configuration))
    except (backup.BackupError, OSError) as error:
        print(f"sibillo: the backup failed: {error}", file=sys.stderr)
        return 1
    print(f"sibillo: wrote {archive}")
    return 0


def run_restore(environment: Mapping[str, str], archive: Path, env_file: Path | None, username: str | None) -> int:
    """Restore an instance into a fresh installation, or one user's workspace (OPS-006)."""
    _stop_cleanly()
    configuration = _backup_configuration(environment)
    if configuration is None:
        return 2
    try:
        if username is not None:
            asyncio.run(backup.restore_workspace(configuration, archive, username))
            print(f"sibillo: restored the workspace of {username}")
            return 0
        asyncio.run(backup.restore(configuration, archive, env_file))
    except (backup.BackupError, OSError) as error:
        print(f"sibillo: the restore failed: {error}", file=sys.stderr)
        return 1
    print("sibillo: restored; run `docker compose up --detach --wait` to restart with the restored secret key")
    return 0
