"""The instance's release, and the Compose file it needs (OPS-012, UX-048, ADR-0149).

See specs/contracts/releases.md. The Compose file states its version in
`SIBILLO_COMPOSE_VERSION`; `migrate` refuses an older one before it changes
anything, since `docker compose pull` brings new images and never a new
Compose file.
"""

from __future__ import annotations

import importlib.metadata
import re
import sys
from collections.abc import Mapping
from pathlib import Path

# The version of the Compose file this server needs: it grows when a release needs a new Compose file.
COMPOSE_VERSION = 1
# What `migrate` exits with when the Compose file is older than this server needs: EX_CONFIG.
OUTDATED_COMPOSE = 78
# The Compose file and the files it mounts, as the server image carries them.
IMAGE_DEPLOY = Path("/opt/sibillo/deploy")
# Run from a checkout, without the image's directory, its deploy/.
CHECKOUT_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
ALPHA = re.compile(r"^(\d+\.\d+\.\d+)a(\d+)$")


def release_version() -> str:
    """The instance's version as a release names it: `0.1.0-alpha.1` for PEP 440's `0.1.0a1`."""
    try:
        version = importlib.metadata.version("sibillo-server")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0"
    return ALPHA.sub(r"\1-alpha.\2", version)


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
    """Refuse an older Compose file, then migrate the database as `alembic upgrade head` does."""
    problem = outdated_compose(environment)
    if problem is not None:
        print(f"sibillo: {problem}", file=sys.stderr)
        return OUTDATED_COMPOSE
    # In this process, as `python -m alembic` would run them.
    from alembic.config import main as alembic

    alembic(argv=["-c", "migrations/alembic.ini", "upgrade", "head"], prog="alembic")
    return 0
