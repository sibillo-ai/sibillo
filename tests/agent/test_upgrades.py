"""Upgrades of the database from every released database, and what an update leaves to the worker (OPS-005,
ADR-0155, ADR-0156).

See specs/contracts/test-harness.md, "Upgrades". Each released database,
and one dumped from the current schema, is loaded into a database of its
own on the session's server and migrated as `migrate` does; revisions
written here, in a copy of `migrations/`, check what one transaction and
forced row-level security mean for later revisions.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from dbos import EnqueueOptions

from sibillo_server.durable import (
    APPLICATION_VERSION,
    DELEGATION_QUEUE,
    DELEGATION_WORKFLOW,
    RUN_QUEUE,
    RUN_WORKFLOW,
    create_client,
)
from sibillo_server.releases import release_version
from sibillo_server.task_runner import FIRING_WORKFLOW
from tests.support.accounts import Account, create_account, create_tenant, login
from tests.support.database import ROOT, Database, uuid7
from tests.support.fixtures import HarnessModel
from tests.support.runs import create_conversation, get_run
from tests.support.server import Server
from tests.support.upgrades import (
    Scratch,
    create_scratch,
    drop_scratch,
    load,
    make_released_database,
    migrate,
    read_documents,
    released_databases,
    reloaded_schema,
    revision,
    row_counts,
)
from tests.support.world import World

MIGRATIONS = ROOT / "migrations"
# Messages, checkpoint, delegation and interrupts of the corpus, beside the world's own documents (ADR-0156).
CORPUS_DOCUMENTS = 4 + 1 + 1 + 1
# An application version no release has: what the workflows of an earlier release carry.
EARLIER_VERSION = "0.0.0+earlier"
INTERRUPTED_TIMEOUT_SECONDS = 30


def _head() -> str:
    head = ScriptDirectory.from_config(Config(str(MIGRATIONS / "alembic.ini"))).get_current_head()
    assert head is not None
    return head


@pytest.fixture
def scratch(database: Database) -> Iterator[Scratch]:
    made = create_scratch(database, "upgrade")
    try:
        yield made
    finally:
        drop_scratch(database, made)


@pytest.fixture(scope="module")
def fresh_schema(database: Database) -> list[str]:
    """The schema a database gets from the migrations, from empty."""
    fresh = create_scratch(database, "fresh")
    try:
        result = migrate(fresh)
        assert result.returncode == 0, result.stderr
        return reloaded_schema(database, fresh.name)
    finally:
        drop_scratch(database, fresh)


@pytest.fixture(scope="module")
def current_database(database: Database) -> str:
    """A released database as the current schema would make it, before any release kept one."""
    return make_released_database(database, "0.0.0")


SOURCES = [*released_databases(), None]


@pytest.mark.spec("OPS-005")
@pytest.mark.parametrize("source", SOURCES, ids=[path.stem if path else "current" for path in SOURCES])
def test_the_database_upgrades_from_every_released_database(
    database: Database, scratch: Scratch, fresh_schema: list[str], current_database: str, source: Path | None
) -> None:
    load(database, scratch.name, current_database if source is None else source.read_text())
    before = row_counts(scratch.database)
    assert before["conversation_messages"] > 0, "the released database holds no messages"

    result = migrate(scratch)
    assert result.returncode == 0, f"the upgrade failed:\n{result.stderr}"

    assert revision(scratch.database) == _head()
    after = row_counts(scratch.database)
    lost = {table: (rows, after.get(table)) for table, rows in before.items() if after.get(table) != rows}
    assert not lost, f"tables whose rows the upgrade changed (before, after): {lost}"
    # Every stored message, checkpoint, delegation and interrupt is read by the current framework (ADR-0156).
    assert read_documents(scratch.database) >= CORPUS_DOCUMENTS
    upgraded = reloaded_schema(database, scratch.name)
    missing, extra = sorted(set(fresh_schema) - set(upgraded)), sorted(set(upgraded) - set(fresh_schema))
    assert not missing, f"statements of the fresh schema the upgraded one lacks: {missing[:5]}"
    assert not extra, f"statements of the upgraded schema the fresh one lacks: {extra[:5]}"


@pytest.mark.spec("OPS-005")
def test_migrate_refuses_a_database_it_does_not_know(scratch: Scratch) -> None:
    # As a later release, or a pre-release, leaves its database (ADR-0155, ADR-0156).
    with scratch.database.superuser() as conn:
        conn.execute("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)")
        conn.execute("ALTER TABLE alembic_version OWNER TO sibillo_owner")
        conn.execute("INSERT INTO alembic_version VALUES ('not_a_revision')")
    result = migrate(scratch)
    assert result.returncode == 78, result.stderr
    assert "another version of Sibillo" in result.stderr
    assert "SIBILLO_VERSION" in result.stderr
    assert revision(scratch.database) == "not_a_revision"
    assert row_counts(scratch.database) == {}, "migrate changed a database it does not know"
    with scratch.database.superuser() as conn:
        durable = conn.execute("SELECT count(*) FROM pg_namespace WHERE nspname = 'dbos'").fetchone()
    assert durable == (0,), "migrate ran the durable execution engine's migrations on it"


def _migrations_with(folder: Path, name: str, body: str) -> Path:
    """A copy of `migrations/` with one more revision on top of the latest; its alembic.ini."""
    copy = folder / "migrations"
    shutil.copytree(MIGRATIONS, copy, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "versions" / f"{name}.py").write_text(
        f'"""A revision written by the test."""\n\nfrom alembic import op\n\n'
        f'revision = "{name}"\ndown_revision = "{_head()}"\n\n\ndef upgrade() -> None:\n{body}'
    )
    return copy / "alembic.ini"


def _alembic(ini: Path, scratch: Scratch) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - the migrations' own command
        [sys.executable, "-m", "alembic", "-c", str(ini), "upgrade", "head"],
        cwd=ROOT,
        env={**os.environ, "SIBILLO_DATABASE_URL": scratch.database.owner_url},
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


@pytest.mark.spec("OPS-005")
def test_a_failed_upgrade_leaves_the_database_as_it_was(scratch: Scratch, tmp_path: Path) -> None:
    body = '    op.execute("CREATE TABLE left_behind (id integer)")\n    raise RuntimeError("this revision fails")\n'
    result = _alembic(_migrations_with(tmp_path, "9999_fails", body), scratch)
    assert result.returncode != 0
    assert "this revision fails" in result.stderr
    # Every pending revision ran in one transaction: the first one's tables went with the failure (ADR-0155).
    assert revision(scratch.database) is None
    assert row_counts(scratch.database) == {}, "a failed upgrade left tables behind"


@pytest.mark.spec("OPS-005")
def test_a_revision_converts_every_row_of_a_private_table(
    database: Database, scratch: Scratch, current_database: str, tmp_path: Path
) -> None:
    load(database, scratch.name, current_database)
    rows = row_counts(scratch.database)["memory_items"]
    assert rows > 0
    # As the database contract says a converting revision does (ADR-0156).
    body = (
        '    op.execute("ALTER TABLE memory_items NO FORCE ROW LEVEL SECURITY")\n'
        "    op.execute(\"UPDATE memory_items SET text = text || ' (converted)'\")\n"
        '    op.execute("ALTER TABLE memory_items FORCE ROW LEVEL SECURITY")\n'
    )
    result = _alembic(_migrations_with(tmp_path, "9999_converts", body), scratch)
    assert result.returncode == 0, result.stderr
    with scratch.database.superuser() as conn:
        converted = conn.execute("SELECT count(*) FROM memory_items WHERE text LIKE '%(converted)'").fetchone()
        forced = conn.execute("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'memory_items'").fetchone()
    assert converted == (rows,), "the revision did not reach every row"
    assert forced == (True,), "the revision left row-level security lifted"


# --- What an update leaves to the worker (ADR-0155, ADR-0156) ---


@pytest.mark.spec("OPS-005")
def test_the_application_version_follows_the_release() -> None:
    # Every release changes it, so that no release recovers another's workflows (ADR-0156).
    assert APPLICATION_VERSION.startswith(f"{release_version()}+")
    assert len(APPLICATION_VERSION) > len(release_version()) + 1


@pytest.mark.spec("OPS-005")
def test_active_runs_names_only_the_given_runs_still_active(database: Database, world: World) -> None:
    alice, bob = world.alice, world.bob
    with database.superuser() as conn:
        conn.execute("UPDATE runs SET status = 'running', finished_at = NULL WHERE id = %s", (alice.run_id,))
    with database.app() as conn:
        found = conn.execute("SELECT * FROM active_runs(%s)", ([alice.run_id, bob.run_id, uuid.uuid4()],)).fetchall()
    assert found == [(alice.run_id, alice.tenant_id, alice.id)]


@pytest.fixture
def member(database: Database) -> Account:
    return create_account(database, create_tenant(database))


@pytest.mark.spec("OPS-005")
def test_runs_an_update_interrupted_end_as_failed(
    database: Database, server: Server, member: Account, default_model: HarnessModel
) -> None:
    default_model.connect(member.tenant_id)
    token = login(server, member)
    conversation_id = create_conversation(server, token)["id"]
    run_id, delegation_id, task_id, firing_id = uuid7(), uuid7(), uuid7(), uuid7()
    # What an earlier release left: a run answering, its delegated run, and the firing that started it.
    with database.superuser() as conn:
        conn.execute(
            "INSERT INTO runs (id, tenant_id, owner_id, conversation_id, kind, status, created_at, started_at)"
            " VALUES (%s, %s, %s, %s, 'message', 'running', now(), now())",
            (run_id, member.tenant_id, member.id, conversation_id),
        )
        conn.execute("UPDATE conversations SET active_run_id = %s WHERE id = %s", (run_id, conversation_id))
        conn.execute(
            "INSERT INTO delegations (id, tenant_id, owner_id, conversation_id, run_id, tool_call_id, brief, status,"
            " created_at) VALUES (%s, %s, %s, %s, %s, 'call-1', 'A brief', 'running', now())",
            (delegation_id, member.tenant_id, member.id, conversation_id, run_id),
        )
        conn.execute(
            "INSERT INTO tasks (id, tenant_id, owner_id, name, instructions, time_zone, created_at, updated_at)"
            " VALUES (%s, %s, %s, 'Interrupted', 'Say hello.', 'UTC', now(), now())",
            (task_id, member.tenant_id, member.id),
        )
        conn.execute(
            "INSERT INTO task_firings (id, tenant_id, owner_id, task_id, trigger_kind, fire_key, status,"
            " conversation_id, created_at, started_at) VALUES (%s, %s, %s, %s, 'manual', %s, 'running', %s, now(),"
            " now())",
            (firing_id, member.tenant_id, member.id, task_id, f"manual:{uuid.uuid4()}", conversation_id),
        )
    client = create_client(database.app_url)
    firing_workflow = f"firing-{uuid.uuid4()}"
    try:
        for name, queue, workflow_id in (
            (RUN_WORKFLOW, RUN_QUEUE, str(run_id)),
            (DELEGATION_WORKFLOW, DELEGATION_QUEUE, str(delegation_id)),
            (FIRING_WORKFLOW, RUN_QUEUE, firing_workflow),
        ):
            options: EnqueueOptions = {
                "workflow_name": name,
                "queue_name": queue,
                "workflow_id": workflow_id,
                "queue_partition_key": conversation_id,
                "app_version": EARLIER_VERSION,
            }
            client.enqueue(options, "{}")

        deadline = time.monotonic() + INTERRUPTED_TIMEOUT_SECONDS
        while (run := get_run(server, token, str(run_id)))["status"] == "running":
            assert time.monotonic() < deadline, "the run an update interrupted stayed running"
            time.sleep(0.5)
        assert run["status"] == "failed"
        assert run["error_code"] == "run.worker_lost"
        assert client.retrieve_workflow(str(run_id)).get_status().status == "CANCELLED"
        assert client.retrieve_workflow(str(delegation_id)).get_status().status == "CANCELLED"
        # Deleted, so that a waiting firing starts again under the current version.
        assert client.list_workflows(workflow_ids=[firing_workflow]) == []
    finally:
        client.destroy()
    with database.superuser() as conn:
        delegation = conn.execute(
            "SELECT status, error_code FROM delegations WHERE id = %s", (delegation_id,)
        ).fetchone()
        firing = conn.execute("SELECT status FROM task_firings WHERE id = %s", (firing_id,)).fetchone()
    assert delegation == ("failed", "run.worker_lost")
    assert firing == ("done",)
