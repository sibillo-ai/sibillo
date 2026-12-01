"""Released databases, and the upgrade of a database from them (OPS-005, ADR-0155, ADR-0156).

See specs/contracts/test-harness.md, "Upgrades". A released database is the
plain dump of the application's schema, the world of rows and a corpus of
the Pydantic AI documents Sibillo stores, kept for each release in
`tests/upgrades/X.Y.Z.sql` and written by

    uv run python -m tests.support.upgrades dump X.Y.Z
"""

from __future__ import annotations

import base64
import datetime
import os
import re
import secrets
import subprocess
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic_ai.messages import (
    BinaryContent,
    FilePart,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    RetryInfo,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.usage import RequestUsage

from sibillo_server.questions import REQUESTS
from sibillo_server.releases import COMPOSE_VERSION
from tests.support.database import ROOT, Database, create_database, in_database, start_postgres, uuid7
from tests.support.world import create_world

RELEASED = ROOT / "tests" / "upgrades"
RELEASE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
TOOL_TIMEOUT_SECONDS = 120
MIGRATE_TIMEOUT_SECONDS = 300
# A 1x1 transparent PNG.
PIXEL = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
AT = datetime.datetime(2026, 12, 1, 9, 30, tzinfo=datetime.UTC)


def released_databases() -> list[Path]:
    """The released databases kept in the repository, oldest release first."""
    found = [path for path in RELEASED.glob("*.sql") if RELEASE.match(path.stem)]
    return sorted(found, key=lambda path: tuple(int(part) for part in path.stem.split(".")))


# --- The corpus of stored documents (ADR-0156) ---


def corpus_messages() -> list[ModelMessage]:
    """One of each message part Sibillo stores, as a run's messages: requests without their instructions."""
    return [
        ModelRequest(
            parts=[
                SystemPromptPart(content="You are Sibillo.", timestamp=AT),
                UserPromptPart(
                    content=["What is in this picture?", BinaryContent(data=PIXEL, media_type="image/png")],
                    timestamp=AT,
                ),
            ],
            timestamp=AT,
        ),
        ModelResponse(
            parts=[
                ThinkingPart(content="The user sent a picture.", signature="signature"),
                TextPart(content="Let me look at it."),
                ToolCallPart(tool_name="run_command", args={"command": "file picture.png"}, tool_call_id="call-1"),
            ],
            usage=RequestUsage(input_tokens=120, cache_read_tokens=20, output_tokens=40),
            model_name="test-model",
            provider_name="openai",
            timestamp=AT,
            finish_reason="tool_call",
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(tool_name="run_command", content="PNG image data, 1 x 1", tool_call_id="call-1"),
                ToolReturnPart(
                    tool_name="read_file",
                    content="Arguments were not valid.",
                    tool_call_id="call-2",
                    outcome="retried",
                    retry=RetryInfo(cause="validation_error"),
                ),
                RetryFeedbackPart(content="Answer in one sentence.", retry=RetryInfo(cause="validation_error")),
            ],
            timestamp=AT,
        ),
        ModelResponse(
            parts=[
                TextPart(content="A single transparent pixel."),
                FilePart(content=BinaryContent(data=PIXEL, media_type="image/png")),
            ],
            usage=RequestUsage(input_tokens=200, output_tokens=12),
            model_name="test-model",
            timestamp=AT,
            finish_reason="stop",
        ),
    ]


def corpus_interrupts() -> DeferredToolRequests:
    """Questions to the user and an approval request, with what the server showed for it (ADR-0083, ADR-0090)."""
    question = ToolCallPart(
        tool_name="ask_user_question",
        args={"questions": [{"question": "Which one?", "options": [{"label": "A"}, {"label": "B"}]}]},
        tool_call_id="call-3",
    )
    approval = ToolCallPart(tool_name="run_command", args={"command": "rm notes.txt"}, tool_call_id="call-4")
    metadata = {"call-4": {"reason": "consequential", "scopes": ["once", "conversation"]}}
    return DeferredToolRequests(calls=[question], approvals=[approval], metadata=metadata)


def add_corpus(conn: psycopg.Connection, tenant_id: uuid.UUID, owner_id: uuid.UUID) -> uuid.UUID:
    """A conversation of the user whose stored documents hold the corpus; its ID."""
    conversation_id, run_id, delegation_id = uuid7(), uuid7(), uuid7()
    messages = ModelMessagesTypeAdapter.dump_python(corpus_messages(), mode="json")
    conn.execute(
        "INSERT INTO conversations (id, tenant_id, owner_id, title, pending_interrupts, last_message_at,"
        " created_at, updated_at) VALUES (%s, %s, %s, 'Stored documents', %s, now(), now(), now())",
        (conversation_id, tenant_id, owner_id, Jsonb(REQUESTS.dump_python(corpus_interrupts(), mode="json"))),
    )
    conn.execute(
        "INSERT INTO runs (id, tenant_id, owner_id, conversation_id, parent_run_id, kind, status, created_at)"
        " VALUES (%s, %s, %s, %s, NULL, 'message', 'interrupted', now())",
        (run_id, tenant_id, owner_id, conversation_id),
    )
    conn.execute("UPDATE conversations SET active_run_id = %s WHERE id = %s", (run_id, conversation_id))
    for seq, message in enumerate(messages, start=1):
        conn.execute(
            "INSERT INTO conversation_messages (run_id, seq, tenant_id, owner_id, conversation_id, message, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, now())",
            (run_id, seq, tenant_id, owner_id, conversation_id, Jsonb(message)),
        )
    conn.execute(
        "INSERT INTO compaction_checkpoints (run_id, tenant_id, owner_id, conversation_id, messages, created_at)"
        " VALUES (%s, %s, %s, %s, %s, now())",
        (run_id, tenant_id, owner_id, conversation_id, Jsonb(messages)),
    )
    conn.execute(
        "INSERT INTO delegations (id, tenant_id, owner_id, conversation_id, run_id, tool_call_id, brief, status,"
        " report, messages, created_at) VALUES (%s, %s, %s, %s, %s, 'call-5', 'Describe the picture.',"
        " 'completed', 'A pixel.', %s, now())",
        (delegation_id, tenant_id, owner_id, conversation_id, run_id, Jsonb(messages)),
    )
    return conversation_id


def read_documents(database: Database) -> int:
    """Read every stored Pydantic AI document with the server's own type adapters; how many were read."""
    read = 0
    with database.superuser() as conn:
        for (message,) in conn.execute("SELECT message FROM conversation_messages"):
            ModelMessagesTypeAdapter.validate_python([message])
            read += 1
        for (messages,) in conn.execute(
            "SELECT messages FROM compaction_checkpoints UNION ALL SELECT messages FROM delegations"
        ):
            ModelMessagesTypeAdapter.validate_python(messages)
            read += 1
        for (interrupts,) in conn.execute(
            "SELECT pending_interrupts FROM conversations WHERE pending_interrupts IS NOT NULL"
        ):
            REQUESTS.validate_python(interrupts)
            read += 1
    return read


# --- Databases of the session's server ---


@dataclass(frozen=True)
class Scratch:
    """A database of its own on the session's server, created as the initialization creates one."""

    name: str
    database: Database


def create_scratch(database: Database, prefix: str) -> Scratch:
    name = f"{prefix}_{secrets.token_hex(4)}"
    with database.superuser() as conn:
        create_database(conn, name)
    return Scratch(name, in_database(database, name))


def drop_scratch(database: Database, scratch: Scratch) -> None:
    with database.superuser() as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(scratch.name)))


def _in_container(database: Database, argv: Sequence[str], stdin: str | None = None) -> str:
    """Run a PostgreSQL program in the database's container, as its superuser."""
    result = subprocess.run(  # noqa: S603 - Docker with arguments from the test
        ["docker", "exec", "--interactive", database.container_id, *argv, "--username", database.superuser_name],  # noqa: S607
        input=stdin,
        capture_output=True,
        text=True,
        timeout=TOOL_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"{argv[0]} failed (exit {result.returncode}):\n{result.stderr}")
    return result.stdout


def dump(database: Database, name: str, *, schema_only: bool = False) -> str:
    """`pg_dump --format=plain` of a database, without the durable execution engine's schema."""
    options = ["--schema-only"] if schema_only else []
    return _in_container(database, ["pg_dump", "--format=plain", "--exclude-schema=dbos", *options, f"--dbname={name}"])


def load(database: Database, name: str, text: str) -> None:
    """Load a plain dump into a database with `psql`, stopping at the first error."""
    _in_container(database, ["psql", "--quiet", "--set=ON_ERROR_STOP=1", f"--dbname={name}"], stdin=text)


def migrate(scratch: Scratch) -> subprocess.CompletedProcess[str]:
    """`python -m sibillo_server migrate` as `sibillo_owner`, as the deployment's `migrate` runs it."""
    return subprocess.run(
        [sys.executable, "-m", "sibillo_server", "migrate"],
        cwd=ROOT,
        env={
            **os.environ,
            "SIBILLO_DATABASE_URL": scratch.database.owner_url,
            "SIBILLO_COMPOSE_VERSION": str(COMPOSE_VERSION),
        },
        capture_output=True,
        text=True,
        timeout=MIGRATE_TIMEOUT_SECONDS,
        check=False,
    )


def schema(database: Database, name: str) -> list[str]:
    """The schema's statements as `pg_dump --schema-only` prints them, without comments or settings, sorted."""
    statements: list[str] = []
    for statement in dump(database, name, schema_only=True).split(";\n"):
        lines = [line for line in statement.splitlines() if line.strip() and not line.startswith("--")]
        text = "\n".join(lines).strip()
        if text and not text.startswith(("SET ", "SELECT pg_catalog.set_config", "\\")):
            statements.append(text)
    return sorted(statements)


def reloaded_schema(database: Database, name: str) -> list[str]:
    """The schema of a database once dumped and loaded into an empty one, as PostgreSQL prints what it read back.

    PostgreSQL prints a constraint as it parsed it: `(a AND b) AND c` as created, `a AND b AND c` once reloaded.
    """
    copy = create_scratch(database, "reloaded")
    try:
        load(database, copy.name, dump(database, name, schema_only=True))
        return schema(database, copy.name)
    finally:
        drop_scratch(database, copy)


def row_counts(database: Database) -> dict[str, int]:
    """The rows of every table of the application's schema."""
    with database.superuser() as conn:
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
            )
        ]
        counts: dict[str, int] = {}
        for table in tables:
            row = conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()
            assert row is not None
            counts[table] = int(row[0])
    return counts


def revision(database: Database) -> str | None:
    """The database's migration revision, or None without one."""
    with database.superuser() as conn:
        exists = conn.execute("SELECT to_regclass('public.alembic_version') IS NOT NULL").fetchone()
        if exists is None or not exists[0]:
            return None
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    return None if row is None else str(row[0])


def make_released_database(database: Database, version: str) -> str:
    """What `tests/upgrades/<version>.sql` holds: a migrated database with the world and the corpus, dumped."""
    scratch = create_scratch(database, "released")
    try:
        result = migrate(scratch)
        if result.returncode != 0:
            raise RuntimeError(f"migrate failed (exit {result.returncode}):\n{result.stderr}")
        world = create_world(scratch.database)
        with scratch.database.superuser() as conn:
            add_corpus(conn, world.alice.tenant_id, world.alice.id)
        return f"-- Sibillo {version}\n" + dump(database, scratch.name)
    finally:
        drop_scratch(database, scratch)


def main(argv: Sequence[str]) -> int:
    if len(argv) != 2 or argv[0] != "dump" or not RELEASE.match(argv[1]):
        print("usage: python -m tests.support.upgrades dump X.Y.Z", file=sys.stderr)
        return 2
    version = argv[1]
    database, stop = start_postgres()
    try:
        text = make_released_database(database, version)
    finally:
        stop()
    RELEASED.mkdir(exist_ok=True)
    target = RELEASED / f"{version}.sql"
    target.write_text(text)
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
