"""Database under test, set up as the test harness contract prescribes.

See specs/contracts/test-harness.md: PostgreSQL 17 in a container, the
initialization of the database contract run as superuser, migrations run as
`sibillo_owner`, assertions made as `sibillo_app`.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import psycopg
import pytest
from psycopg import sql

ROOT = Path(__file__).resolve().parents[2]
POSTGRES_IMAGE = "postgres:17.12"
DATABASE_NAME = "sibillo"
MIGRATION_TIMEOUT_SECONDS = 300
# The database's options in the initialization of the database contract: a locale that never changes (ADR-0156).
DATABASE_OPTIONS: Final = (
    "TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8' LOCALE 'C.UTF-8'"
)

# Tables of the database contract, by kind.
PRIVATE_TABLES = (
    "device_sessions",
    "passkey_challenges",
    "folders",
    "user_settings",
    "memory_items",
    "skills",
    "skill_files",
    "conversations",
    "conversation_plans",
    "conversation_messages",
    "compaction_checkpoints",
    "delegations",
    "runs",
    "usage_ledger",
    "audit_events",
    # Each user's own remote MCP servers, their tools and event types (AGT-019, AGT-028, TSK-008, ADR-0157).
    "mcp_servers",
    "mcp_server_tools",
    "mcp_server_events",
    # Each user's own credential for a remote MCP server, and their sign-ins (AGT-030, AGT-031, ADR-0099).
    "mcp_credentials",
    "mcp_sign_ins",
    # A device session's notification subscription, and the open event streams of runs (UX-004, ADR-0101).
    "notification_subscriptions",
    "run_followers",
    # A user's tasks, their grants, triggers and firings (TSK-001, ADR-0106).
    "tasks",
    "task_grants",
    "task_triggers",
    "task_firings",
    # The connections of a user's connected devices, and their device calls (DEV-002, DEV-005, ADR-0147).
    "device_connections",
    "device_calls",
    # The device events a paired device delivered (DEV-016, ADR-0150).
    "device_events",
)
# Configuration of the instance, without a tenant.
INSTANCE_TABLES = ("tenants",)
# Tables of a tenant that are not private to one user (ADR-0069).
TENANT_TABLES = (
    "users",
    "connections",
    "connection_models",
    "served_context_windows",
    # Whether each connection works, which any user's run records (MOD-024, ADR-0159).
    "connection_statuses",
    "tool_permissions",
    "egress_policies",
    # A tenant admin's limits on a user's model requests (MOD-004, ADR-0145).
    "budgets",
    "passkeys",
    # The identity each user linked, which a tenant admin's new initial password removes (AUTH-015, ADR-0152).
    "linked_identities",
    # Whether a tenant's users may use remote MCP servers, and its internal origins (AGT-029, AGT-041).
    "tenant_mcp_settings",
    # How a tenant's tool calls are approved, and its reviewing model (AGT-042, ADR-0164).
    "tenant_approval_settings",
)
# Tables without policies for sibillo_app, reached only through functions; the pairings of device services have
# no user until confirmed (DEV-001, ADR-0148), nor sign-ins through the identity provider until completed
# (AUTH-003, ADR-0152).
FUNCTION_TABLES = ("login_attempts", "device_pairings", "pairing_attempts", "identity_sign_ins")
CONTRACT_TABLES = ("tenants", *FUNCTION_TABLES, *TENANT_TABLES, *PRIVATE_TABLES)
# Column holding the owning user of each private table.
OWNER_COLUMN = {
    table: "user_id" if table in ("device_sessions", "device_connections", "passkey_challenges") else "owner_id"
    for table in PRIVATE_TABLES
}
# Schemas that are not part of the application schema.
SYSTEM_SCHEMAS = ("pg_catalog", "information_schema", "pg_toast")
DURABLE_EXECUTION_SCHEMA = "dbos"

SECURITY_DEFINER_FUNCTIONS = (
    "auth_find_login",
    "auth_find_session",
    # A device credential, on the device connection only, and the pairing of a device service (DEV-001, ADR-0148).
    "auth_find_device",
    "device_pairing_start",
    "device_pairing_find",
    "device_pairing_confirm",
    "device_pairing_claim",
    "auth_touch_session",
    "auth_record_login_attempt",
    # Read-only, before a password is checked (ADR-0118).
    "auth_check_login_attempt",
    # Runs a crash left active (ADR-0130).
    "abandoned_runs",
    # Runs whose workflows an update interrupted (OPS-005, ADR-0155).
    "active_runs",
    "auth_take_sign_in",
    # Sign-ins through the identity provider, before any request context (AUTH-003, ADR-0152).
    "auth_start_identity_sign_in",
    "auth_take_identity_sign_in",
    "auth_find_identity",
    "bootstrap_instance",
    "remove_passkeys",
    # Disabling an account and giving it a new initial password end its sessions (AUTH-009, AUTH-013, ADR-0144).
    "revoke_sessions_of_user",
    # What a tenant admin does with another user's private rows (ADR-0144, ADR-0145).
    "usage_of_user",
    "account_storage",
    "delete_account",
    "retention_expired_runs",
    "expired_temporary_conversations",
    "expired_approvals",
    "default_model_configured",
    # The work of tasks, found before any request context (ADR-0106).
    "due_task_triggers",
    "waiting_task_firings",
    "find_webhook_trigger",
    "find_event_subscription",
)


@dataclass(frozen=True)
class Database:
    host: str
    port: int
    superuser_url: str
    app_url: str
    # Only for operator commands that tests run, such as `remove-passkeys` (test-harness.md).
    owner_url: str = ""
    # The PostgreSQL container and its superuser, for `pg_dump` and `psql` run inside it (OPS-005).
    container_id: str = ""
    superuser_name: str = ""

    def superuser(self) -> psycopg.Connection:
        """Connection for catalog inspection and arranging data, never for assertions on `sibillo_app`."""
        return psycopg.connect(self.superuser_url, autocommit=True)

    def app(self) -> psycopg.Connection:
        """Connection as the application role, in a transaction."""
        return psycopg.connect(self.app_url)


def uuid7() -> uuid.UUID:
    """A version 7 UUID, as the database contract prescribes for identifiers."""
    value = (time.time_ns() // 1_000_000) << 80 | secrets.randbits(80)
    value = (value & ~(0xF << 76)) | (0x7 << 76)
    value = (value & ~(0x3 << 62)) | (0x2 << 62)
    return uuid.UUID(int=value)


def _initialize(superuser_url: str, owner_password: str, app_password: str) -> None:
    # The initialization of specs/contracts/database.md, with test passwords.
    with psycopg.connect(superuser_url, autocommit=True) as conn:
        conn.execute(
            sql.SQL(
                "CREATE ROLE sibillo_owner LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
            ).format(sql.Literal(owner_password))
        )
        conn.execute(
            sql.SQL(
                "CREATE ROLE sibillo_app LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT"
            ).format(sql.Literal(app_password))
        )
        create_database(conn, DATABASE_NAME)


def create_database(conn: psycopg.Connection, name: str) -> None:
    """Create a database as the initialization of the database contract does, as the image's superuser."""
    identifier = sql.Identifier(name)
    conn.execute(sql.SQL("CREATE DATABASE {} OWNER sibillo_owner " + DATABASE_OPTIONS).format(identifier))
    conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(identifier))
    conn.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO sibillo_app").format(identifier))


def in_database(database: Database, name: str) -> Database:
    """The same server and roles, connected to another of its databases."""

    def url(value: str) -> str:
        return f"{value.rsplit('/', 1)[0]}/{name}" if value else value

    return Database(
        host=database.host,
        port=database.port,
        superuser_url=url(database.superuser_url),
        app_url=url(database.app_url),
        owner_url=url(database.owner_url),
        container_id=database.container_id,
        superuser_name=database.superuser_name,
    )


def _migrate(owner_url: str) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "migrations/alembic.ini", "upgrade", "head"],
        cwd=ROOT,
        env={**os.environ, "SIBILLO_DATABASE_URL": owner_url},
        capture_output=True,
        text=True,
        timeout=MIGRATION_TIMEOUT_SECONDS,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"migrations failed (exit {result.returncode}):\n{result.stdout}\n{result.stderr}")


_DATABASE = pytest.StashKey[Database | BaseException]()


def start_database(config: pytest.Config) -> Database:
    """Start the database once per test session; later calls return the same one."""
    cached = config.stash.get(_DATABASE, None)
    if isinstance(cached, BaseException):
        raise cached
    if cached is not None:
        return cached
    try:
        database, stop = start_postgres()
        config.add_cleanup(stop)
    except BaseException as exc:
        config.stash[_DATABASE] = exc
        raise
    config.stash[_DATABASE] = database
    return database


def start_postgres() -> tuple[Database, Callable[[], None]]:
    """Start PostgreSQL, initialize and migrate its database: the database, and what stops the container."""
    from testcontainers.community.postgres import PostgresContainer

    container = PostgresContainer(POSTGRES_IMAGE, password=secrets.token_hex(16), driver=None)
    container.start()
    try:
        host = container.get_container_host_ip()
        port = int(container.get_exposed_port(5432))
        superuser_url = container.get_connection_url()
        owner_password, app_password = secrets.token_hex(16), secrets.token_hex(16)
        _initialize(superuser_url, owner_password, app_password)
        _migrate(f"postgresql://sibillo_owner:{owner_password}@{host}:{port}/{DATABASE_NAME}")
    except BaseException:
        container.stop()
        raise
    database = Database(
        host=host,
        port=port,
        superuser_url=f"postgresql://{container.username}:{container.password}@{host}:{port}/{DATABASE_NAME}",
        app_url=f"postgresql://sibillo_app:{app_password}@{host}:{port}/{DATABASE_NAME}",
        owner_url=f"postgresql://sibillo_owner:{owner_password}@{host}:{port}/{DATABASE_NAME}",
        container_id=str(container.get_wrapped_container().id),
        superuser_name=container.username,
    )

    def stop() -> None:
        container.stop()

    return database, stop


@dataclass(frozen=True)
class Context:
    """The request context of the database contract."""

    tenant_id: uuid.UUID
    user_id: uuid.UUID
    role: str = "member"
    instance_admin: bool = False


@contextmanager
def app_transaction(database: Database, context: Context | None) -> Generator[psycopg.Connection]:
    """A transaction as `sibillo_app` with the given request context, rolled back at the end."""
    with database.app() as conn:
        if context is not None:
            conn.execute(
                "SELECT set_config('app.tenant_id', %s, true), set_config('app.user_id', %s, true),"
                " set_config('app.role', %s, true), set_config('app.instance_admin', %s, true)",
                (str(context.tenant_id), str(context.user_id), context.role, str(context.instance_admin).lower()),
            )
        try:
            yield conn
        finally:
            conn.rollback()
