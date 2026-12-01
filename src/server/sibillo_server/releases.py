"""The instance's release, the Compose file it needs, and the database it migrates (OPS-005, OPS-012, UX-048,
ADR-0149, ADR-0155).

See specs/contracts/releases.md. The Compose file states its version in
`SIBILLO_COMPOSE_VERSION`; `migrate` refuses an older one before it changes
anything, since `docker compose pull` brings new images and never a new
Compose file. It also refuses a database whose revision none of its
migrations has: another version of Sibillo migrated it.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import re
import sys
from collections.abc import Mapping
from pathlib import Path

from sqlalchemy import text

from sibillo_server.database import create_engine

# The version of the Compose file this server needs: it grows when a release needs a new Compose file.
COMPOSE_VERSION = 1
# What `migrate` exits with when the Compose file is older than this server needs: EX_CONFIG.
OUTDATED_COMPOSE = 78
# The Compose file and the files it mounts, as the server image carries them.
IMAGE_DEPLOY = Path("/opt/sibillo/deploy")
# Run from a checkout, without the image's directory, its deploy/.
CHECKOUT_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
ALPHA = re.compile(r"^(\d+\.\d+\.\d+)a(\d+)$")
# A release's version, `X.Y.Z`, or a pre-release's, `X.Y.Z-alpha.N`, as a release names it.
VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-alpha\.(\d+))?$")
# What `migrate` exits with when another version of Sibillo migrated the database: EX_CONFIG too.
UNKNOWN_DATABASE = 78
# The migrations, from the working directory as the image and the tests run them, or from the checkout.
ALEMBIC_INI = Path("migrations/alembic.ini")


def release_version() -> str:
    """The instance's version as a release names it: `0.1.0-alpha.1` for PEP 440's `0.1.0a1`."""
    try:
        version = importlib.metadata.version("sibillo-server")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0"
    return ALPHA.sub(r"\1-alpha.\2", version)


def version_key(version: str) -> tuple[int, int, int, float] | None:
    """A release version as something to order by, a pre-release before its release; None for anything else."""
    found = VERSION.match(version)
    if found is None:
        return None
    major, minor, patch, alpha = found.groups()
    return int(major), int(minor), int(patch), float("inf") if alpha is None else int(alpha)


def is_release(version: str) -> bool:
    """Whether a version is a release's, not a pre-release's."""
    found = VERSION.match(version)
    return found is not None and found.group(4) is None


def alembic_ini() -> Path:
    """The migrations' configuration."""
    return ALEMBIC_INI if ALEMBIC_INI.is_file() else Path(__file__).resolve().parents[3] / ALEMBIC_INI


def migration_revisions() -> frozenset[str]:
    """Every revision of this version's migrations."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    scripts = ScriptDirectory.from_config(Config(str(alembic_ini())))
    return frozenset(script.revision for script in scripts.walk_revisions())


def head_revision() -> str:
    """The revision this version migrates a database to."""
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    head = ScriptDirectory.from_config(Config(str(alembic_ini()))).get_current_head()
    if head is None:
        raise RuntimeError("the migrations have no head revision")
    return head


async def database_revisions(database_url: str) -> frozenset[str]:
    """The revisions a database was migrated to: none for an empty database."""
    engine = create_engine(database_url)
    try:
        async with engine.connect() as connection:
            if not (
                await connection.execute(text("SELECT to_regclass('public.alembic_version') IS NOT NULL"))
            ).scalar_one():
                return frozenset()
            return frozenset(
                str(row[0]) for row in await connection.execute(text("SELECT version_num FROM alembic_version"))
            )
    finally:
        await engine.dispose()


def unknown_database(revisions: frozenset[str]) -> str | None:
    """Why this version cannot migrate a database at these revisions, or None when it can (ADR-0155)."""
    unknown = sorted(revisions - migration_revisions())
    if not unknown:
        return None
    return (
        f"another version of Sibillo migrated the database (revision {', '.join(unknown)}), which Sibillo "
        f"{release_version()} does not know: nothing was changed. Set SIBILLO_VERSION in .env to the version that "
        "migrated it, or restore a backup made before, then run `docker compose up --detach --wait` again"
    )


def deploy_files() -> Path:
    """Where the Compose file and the files it mounts are: the image's, or the checkout's."""
    return IMAGE_DEPLOY if IMAGE_DEPLOY.is_dir() else CHECKOUT_DEPLOY


def outdated_compose(environment: Mapping[str, str]) -> str | None:
    """Why the Compose file is too old for this server, or None when it is not."""
    stated = environment.get("SIBILLO_COMPOSE_VERSION", "").strip()
    if stated.isdecimal() and int(stated) >= COMPOSE_VERSION:
        return None
    found = f"version {stated}" if stated else "no version"
    return (
        f"the Compose file states {found}, older than Sibillo {release_version()} needs ({COMPOSE_VERSION}): "
        "nothing was changed. Write the new Compose file with `docker compose run --rm init`, "
        "which keeps your .env and the previous file as compose.yaml.previous, then run "
        "`docker compose up --detach --wait` again"
    )


def migrate(environment: Mapping[str, str]) -> int:
    """Refuse an older Compose file and a database another version migrated, then migrate the database as
    `alembic upgrade head` does: every pending revision in one transaction (ADR-0155)."""
    problem = outdated_compose(environment)
    if problem is not None:
        print(f"sibillo: {problem}", file=sys.stderr)
        return OUTDATED_COMPOSE
    unknown = unknown_database(asyncio.run(database_revisions(environment.get("SIBILLO_DATABASE_URL", ""))))
    if unknown is not None:
        print(f"sibillo: {unknown}", file=sys.stderr)
        return UNKNOWN_DATABASE
    return upgrade_database()


def upgrade_database() -> int:
    """Apply every pending revision, then the durable execution engine's migrations, as `alembic upgrade head`
    does, with `SIBILLO_DATABASE_URL` the owner's (ADR-0155)."""
    # In this process, as `python -m alembic` would run them.
    from alembic.config import main as alembic

    alembic(argv=["-c", str(alembic_ini()), "upgrade", "head"], prog="alembic")
    return 0
