"""The operator's commands: `init` writes fresh secrets, never defaults (AUTH-007, ADR-0054, ADR-0077), and
`remove-passkeys` lets an admin who lost their passkeys back in (AUTH-010, ADR-0094)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.support.accounts import Account, create_account, create_tenant
from tests.support.database import ROOT, Database, uuid7
from tests.support.passkeys import arrange_passkey

SECRETS = (
    "SIBILLO_POSTGRES_PASSWORD",
    "SIBILLO_OWNER_PASSWORD",
    "SIBILLO_APP_PASSWORD",
    "SIBILLO_SECRET_KEY",
    "SIBILLO_SANDBOXD_TOKEN",
    "SIBILLO_BACKUP_KEY",
)
# An age identity, in Bech32 (ADR-0077).
AGE_IDENTITY = re.compile(r"AGE-SECRET-KEY-1[02-9AC-HJ-NP-Z]{58}")


def _init(output: Path) -> subprocess.CompletedProcess[str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("SIBILLO_")}
    return subprocess.run(  # noqa: S603 - the server's entry point
        [sys.executable, "-m", "sibillo_server", "init", "--output", str(output)],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _values(path: Path) -> dict[str, str]:
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#"))


@pytest.mark.spec("AUTH-007", "OPS-001")
def test_init_writes_random_secrets(tmp_path: Path) -> None:
    first, second = tmp_path / "first.env", tmp_path / "second.env"
    assert _init(first).returncode == 0
    assert _init(second).returncode == 0
    one, two = _values(first), _values(second)
    for name in SECRETS:
        assert len(one[name]) >= 32, name
        assert one[name] != two[name], f"{name} is not random"
    assert len({one[name] for name in SECRETS}) == len(SECRETS)
    assert AGE_IDENTITY.fullmatch(one["SIBILLO_BACKUP_KEY"]), one["SIBILLO_BACKUP_KEY"]
    assert oct(first.stat().st_mode & 0o777) in {"0o600", "0o640"}


@pytest.mark.spec("AUTH-007", "OPS-006")
def test_init_only_adds_the_secrets_a_configuration_lacks(tmp_path: Path) -> None:
    existing = tmp_path / ".env"
    existing.write_text("# mine\nSIBILLO_SECRET_KEY=mine\nSIBILLO_PUBLISH=127.0.0.1:9000\n")
    assert _init(existing).returncode == 0
    text = existing.read_text()
    assert text.startswith("# mine\nSIBILLO_SECRET_KEY=mine\nSIBILLO_PUBLISH=127.0.0.1:9000\n")
    values = _values(existing)
    assert values["SIBILLO_SECRET_KEY"] == "mine"  # noqa: S105 - the test's own value
    assert set(SECRETS) <= set(values)
    assert AGE_IDENTITY.fullmatch(values["SIBILLO_BACKUP_KEY"])
    # A complete configuration is left as it is.
    assert _init(existing).returncode == 0
    assert existing.read_text() == text


def _remove_passkeys(database: Database, username: str) -> subprocess.CompletedProcess[str]:
    environment = {name: value for name, value in os.environ.items() if not name.startswith("SIBILLO_")}
    return subprocess.run(  # noqa: S603 - the server's entry point
        [sys.executable, "-m", "sibillo_server", "remove-passkeys", username],
        cwd=ROOT,
        env=environment | {"SIBILLO_DATABASE_URL": database.owner_url},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _passkeys_of(database: Database, account: Account) -> int:
    with database.superuser() as conn:
        (count,) = conn.execute("SELECT count(*) FROM passkeys WHERE user_id = %s", (account.id,)).fetchone() or (0,)
    return int(count)


@pytest.mark.spec("AUTH-010")
def test_the_operator_removes_the_passkeys_of_the_instance_admin(database: Database) -> None:
    admin = create_account(database, create_tenant(database), "tenant_admin", instance_admin=True)
    other = create_account(database, admin.tenant_id)
    for name in ("Phone", "Laptop"):
        arrange_passkey(database, admin, name)
    arrange_passkey(database, other)
    result = _remove_passkeys(database, admin.username.upper())
    assert result.returncode == 0, result.stderr
    assert "2" in result.stdout
    assert _passkeys_of(database, admin) == 0
    assert _passkeys_of(database, other) == 1


@pytest.mark.spec("AUTH-010")
def test_removing_the_passkeys_of_nobody_fails(database: Database) -> None:
    result = _remove_passkeys(database, f"nobody-{uuid7()}")
    assert result.returncode != 0


# The files `init` writes next to `.env`, from the server image or, run from a checkout, from its deploy/
# (OPS-012, ADR-0149).
DEPLOY = ROOT / "deploy"


@pytest.mark.spec("OPS-012")
def test_init_writes_the_compose_file_and_what_it_mounts_next_to_the_configuration(tmp_path: Path) -> None:
    ran = _init(tmp_path / ".env")
    assert ran.returncode == 0, ran.stderr
    assert (tmp_path / "compose.yaml").read_text() == (DEPLOY / "compose.yaml").read_text()
    assert (tmp_path / "postgres" / "initdb.sh").read_text() == (DEPLOY / "postgres" / "initdb.sh").read_text()
    assert os.access(tmp_path / "postgres" / "initdb.sh", os.X_OK)
    assert (tmp_path / "search" / "settings.yml").read_text() == (DEPLOY / "search" / "settings.yml").read_text()
    for name in ("compose.yaml", "postgres/initdb.sh", "search/settings.yml"):
        assert name in ran.stdout, name
    assert not (tmp_path / "compose.yaml.previous").exists()


@pytest.mark.spec("OPS-012")
def test_init_replaces_an_old_compose_file_keeps_it_beside_and_never_the_search_settings(tmp_path: Path) -> None:
    assert _init(tmp_path / ".env").returncode == 0
    old = "# an older Compose file\nservices: {}\n"
    (tmp_path / "compose.yaml").write_text(old)
    (tmp_path / "postgres" / "initdb.sh").write_text("#!/bin/sh\necho old\n")
    mine = "# the operator's own search settings\nuse_default_settings: true\n"
    (tmp_path / "search" / "settings.yml").write_text(mine)
    secrets_before = (tmp_path / ".env").read_text()

    ran = _init(tmp_path / ".env")
    assert ran.returncode == 0, ran.stderr
    assert (tmp_path / "compose.yaml").read_text() == (DEPLOY / "compose.yaml").read_text()
    assert (tmp_path / "compose.yaml.previous").read_text() == old
    assert (tmp_path / "postgres" / "initdb.sh").read_text() == (DEPLOY / "postgres" / "initdb.sh").read_text()
    assert (tmp_path / "search" / "settings.yml").read_text() == mine
    assert (tmp_path / ".env").read_text() == secrets_before
    assert "compose.yaml" in ran.stdout
    assert "search/settings.yml" not in ran.stdout

    # Up to date, nothing is written again.
    (tmp_path / "compose.yaml.previous").unlink()
    again = _init(tmp_path / ".env")
    assert again.returncode == 0
    assert not (tmp_path / "compose.yaml.previous").exists()
    assert "compose.yaml" not in again.stdout.replace(str(tmp_path / ".env"), "")


def _migrate(environment: dict[str, str]) -> subprocess.CompletedProcess[str]:
    clean = {name: value for name, value in os.environ.items() if not name.startswith("SIBILLO_")}
    return subprocess.run(
        [sys.executable, "-m", "sibillo_server", "migrate"],
        cwd=ROOT,
        env={**clean, **environment},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.mark.spec("OPS-012")
def test_migrate_refuses_an_older_compose_file_before_it_touches_the_database() -> None:
    from sibillo_server.releases import COMPOSE_VERSION

    # A database that does not exist: the refusal must come before any connection.
    unreachable = "postgresql://sibillo_owner:x@127.0.0.1:9/none"
    for stated in ({}, {"SIBILLO_COMPOSE_VERSION": str(COMPOSE_VERSION - 1)}):
        ran = _migrate({"SIBILLO_DATABASE_URL": unreachable, **stated})
        assert ran.returncode == 78, (stated, ran.stdout, ran.stderr)
        assert "docker compose run --rm init" in ran.stderr
        assert "Compose file" in ran.stderr


@pytest.mark.spec("OPS-012")
def test_migrate_with_the_compose_file_it_needs_migrates_the_database(database: Database) -> None:
    from sibillo_server.releases import COMPOSE_VERSION

    ran = _migrate({"SIBILLO_DATABASE_URL": database.owner_url, "SIBILLO_COMPOSE_VERSION": str(COMPOSE_VERSION)})
    assert ran.returncode == 0, ran.stderr
