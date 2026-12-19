"""Privileges and policies on the live schema, exactly as specs/contracts/database.md lists them."""

from __future__ import annotations

from dataclasses import dataclass

import psycopg
import pytest

from tests.support.database import CONTRACT_TABLES, DURABLE_EXECUTION_SCHEMA, SYSTEM_SCHEMAS, Database

EXCLUDED_SCHEMAS = (*SYSTEM_SCHEMAS, DURABLE_EXECUTION_SCHEMA)
COLUMN_PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "REFERENCES")
TABLE_PRIVILEGES = ("DELETE", "TRUNCATE", "TRIGGER", "MAINTAIN")
SEQUENCE_PRIVILEGES = ("USAGE", "SELECT", "UPDATE")


@dataclass(frozen=True)
class Columns:
    """The columns a privilege covers: every column, only some, or every column but some."""

    only: tuple[str, ...] = ()
    excluding: tuple[str, ...] = ()

    def of(self, table_columns: set[str]) -> set[str]:
        return set(self.only) if self.only else table_columns - set(self.excluding)


EVERY = Columns()

# "Privileges of sibillo_app" in the database contract. Table privileges such as
# DELETE cover the whole table and are listed with EVERY.
GRANTS: dict[str, dict[str, Columns]] = {
    "tenants": {"SELECT": EVERY, "INSERT": EVERY},
    "users": {
        "SELECT": Columns(excluding=("password_hash",)),
        "INSERT": EVERY,
        "UPDATE": Columns(only=("display_name", "password_hash", "password_change_required", "role", "disabled_at")),
    },
    # A web app's device session is a connected device: its name, status and tools change (DEV-008, ADR-0147).
    "device_sessions": {
        "SELECT": EVERY,
        "INSERT": EVERY,
        "DELETE": EVERY,
        # Which side needs an update, after a handshake refused for its protocol version (DEV-014, ADR-0148).
        # The cursor of the device events recorded (DEV-010, ADR-0150).
        "UPDATE": Columns(
            only=(
                "revoked_at",
                "device_name",
                "device_status",
                "status_at",
                "device_tools",
                "needs_update",
                "event_cursor",
            )
        ),
    },
    # The connections of a user's devices, and the calls that wait for them (DEV-002, DEV-005, ADR-0147).
    "device_connections": {
        "SELECT": EVERY,
        "INSERT": EVERY,
        "DELETE": EVERY,
        "UPDATE": Columns(only=("seen_at", "closed_at")),
    },
    "device_calls": {
        "SELECT": EVERY,
        "INSERT": EVERY,
        "UPDATE": Columns(only=("status", "sent_connection_id", "result", "answered_at")),
    },
    # The device events a paired device delivered, kept 30 days (DEV-016, ADR-0150).
    "device_events": {"SELECT": EVERY, "INSERT": EVERY, "DELETE": EVERY},
    # A device session's notification subscription (UX-004, ADR-0101).
    "notification_subscriptions": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "login_attempts": {},
    # The pairings of device services, reached only through functions (DEV-001, ADR-0148).
    "device_pairings": {},
    "pairing_attempts": {},
    "passkeys": {
        "SELECT": EVERY,
        "INSERT": EVERY,
        "DELETE": EVERY,
        "UPDATE": Columns(only=("sign_count", "last_used_at")),
    },
    "passkey_challenges": {"SELECT": EVERY, "INSERT": EVERY, "DELETE": EVERY},
    # The identity each user linked, and the sign-ins through the identity provider (AUTH-003, AUTH-015, ADR-0152).
    "linked_identities": {
        "SELECT": EVERY,
        "INSERT": EVERY,
        "DELETE": EVERY,
        "UPDATE": Columns(only=("last_used_at",)),
    },
    "identity_sign_ins": {},
    "folders": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "user_settings": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY},
    "memory_items": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "skills": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "skill_files": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "conversation_plans": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY},
    "conversations": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "compaction_checkpoints": {"SELECT": EVERY, "INSERT": EVERY},
    "conversation_messages": {"SELECT": EVERY, "INSERT": EVERY},
    # Each delegation of a run, its status and report written as its delegated run ends (ADR-0136).
    "delegations": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY},
    "runs": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    # The open event streams of runs (UX-004, ADR-0101).
    "run_followers": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "usage_ledger": {"SELECT": EVERY, "INSERT": EVERY},
    "connections": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "connection_models": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    # Whether a tenant's users may use remote MCP servers, and its internal origins (AGT-029, AGT-041).
    "tenant_mcp_settings": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY},
    # How a tenant's tool calls are approved (AGT-042, ADR-0164).
    "tenant_approval_settings": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY},
    # Each user's remote MCP servers, credentials and sign-ins (ADR-0099, ADR-0100, ADR-0157).
    "mcp_servers": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "mcp_server_tools": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "mcp_credentials": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "mcp_sign_ins": {"SELECT": EVERY, "INSERT": EVERY, "DELETE": EVERY},
    # Any user of a tenant records the window its Ollama server runs a model with (MOD-019, ADR-0093).
    "served_context_windows": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY},
    "connection_statuses": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY},
    # The event types of each user's remote MCP servers, and their tasks (TSK-001, TSK-008, ADR-0106).
    "mcp_server_events": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "tasks": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "task_grants": {"SELECT": EVERY, "INSERT": EVERY, "DELETE": EVERY},
    "task_triggers": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "task_firings": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "tool_permissions": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "egress_policies": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    # A tenant admin's limits on a user's model requests (MOD-004, ADR-0145).
    "budgets": {"SELECT": EVERY, "INSERT": EVERY, "UPDATE": EVERY, "DELETE": EVERY},
    "audit_events": {
        "SELECT": EVERY,
        "INSERT": EVERY,
        "UPDATE": Columns(only=("outcome", "scope", "reason", "attempts")),
    },
}
EXECUTABLE_FUNCTIONS = {
    "app_tenant_id()",
    "app_user_id()",
    "app_is_tenant_admin()",
    "app_is_instance_admin()",
    "auth_find_login(text)",
    "auth_find_session(bytea)",
    "auth_find_device(bytea)",
    "device_pairing_start(bytea, bytea, text, text, text, inet, integer)",
    "device_pairing_find(bytea)",
    "device_pairing_confirm(bytea, uuid)",
    "device_pairing_claim(bytea, bytea)",
    "auth_touch_session(uuid)",
    "auth_record_login_attempt(text, inet, boolean)",
    # Read-only, before a password is checked (ADR-0118).
    "auth_check_login_attempt(text, inet)",
    "auth_take_sign_in(bytea)",
    # Sign-ins through the identity provider (AUTH-003, ADR-0152).
    "auth_start_identity_sign_in(text, bytea, bytea, text, text, inet)",
    "auth_take_identity_sign_in(bytea)",
    "auth_find_identity(text, text)",
    "abandoned_runs(integer)",
    "active_runs(uuid[])",
    "retention_expired_runs(integer)",
    "expired_temporary_conversations(integer)",
    "expired_approvals()",
    "default_model_configured()",
    "due_task_triggers()",
    "waiting_task_firings()",
    "find_webhook_trigger(bytea)",
    "find_event_subscription(uuid)",
    # Administration functions (ADR-0144, ADR-0145).
    "usage_of_user(uuid, text)",
    "account_storage(uuid)",
    "delete_account(uuid)",
}

# Owner policies of the pre-authentication functions: table -> operations.
OWNER_POLICIES = {
    "tenants": {"SELECT", "INSERT"},
    # Deleting an account deletes its row, and every row of its user by cascade (AUTH-014, ADR-0144).
    "users": {"SELECT", "INSERT", "DELETE"},
    "device_sessions": {"SELECT", "UPDATE"},
    # A new initial password forgets the account's notification subscriptions (AUTH-013, ADR-0144).
    "notification_subscriptions": {"SELECT", "DELETE"},
    # Usage over time, as sums per day (MOD-021, ADR-0145).
    "usage_ledger": {"SELECT"},
    "login_attempts": {"SELECT", "INSERT", "DELETE"},
    # The pairings of device services, and the failed lookups of their codes (DEV-001, ADR-0148).
    "device_pairings": {"SELECT", "INSERT", "UPDATE", "DELETE"},
    "pairing_attempts": {"SELECT", "INSERT", "DELETE"},
    "passkey_challenges": {"SELECT", "DELETE"},
    "passkeys": {"SELECT", "DELETE"},
    # Sign-ins through the identity provider, and the account a linked identity signs in to (ADR-0152).
    "identity_sign_ins": {"SELECT", "INSERT", "DELETE"},
    "linked_identities": {"SELECT"},
    "runs": {"SELECT"},
    "connections": {"SELECT"},
    "conversations": {"SELECT"},
    # The functions that find the work of tasks (ADR-0106).
    "tasks": {"SELECT"},
    "task_triggers": {"SELECT"},
    "task_firings": {"SELECT"},
    # Whether a tenant allows remote MCP servers, for the functions of tasks (AGT-029, ADR-0157).
    "tenant_mcp_settings": {"SELECT"},
}


def _columns(conn: psycopg.Connection) -> dict[str, set[str]]:
    rows = conn.execute(
        """
        SELECT c.relname, a.attname FROM pg_class c
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
        WHERE c.relnamespace = 'public'::regnamespace AND c.relname = ANY(%s)
        """,
        (list(CONTRACT_TABLES),),
    ).fetchall()
    columns: dict[str, set[str]] = {}
    for table, column in rows:
        columns.setdefault(table, set()).add(column)
    missing = set(CONTRACT_TABLES) - set(columns)
    assert not missing, f"tables of the database contract are missing: {sorted(missing)}"
    return columns


def _expected_privileges(columns: dict[str, set[str]]) -> set[str]:
    expected: set[str] = set()
    for table, grants in GRANTS.items():
        for privilege, covered in grants.items():
            if privilege in TABLE_PRIVILEGES:
                assert covered == EVERY
                expected.add(f"{table}: {privilege}")
            else:
                expected |= {f"{table}.{column}: {privilege}" for column in covered.of(columns[table])}
    return expected | {f"function {signature}: EXECUTE" for signature in EXECUTABLE_FUNCTIONS}


def _effective_privileges(conn: psycopg.Connection) -> set[str]:
    """Every privilege sibillo_app holds in the application schema, granted to it or to PUBLIC."""
    granted: set[str] = set()
    excluded = list(EXCLUDED_SCHEMAS)
    for privilege in COLUMN_PRIVILEGES:
        rows = conn.execute(
            """
            SELECT n.nspname, c.relname, a.attname FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
            WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname <> ALL(%s)
              AND n.nspname NOT LIKE 'pg\\_temp\\_%%' AND n.nspname NOT LIKE 'pg\\_toast%%'
              AND has_column_privilege('sibillo_app', c.oid, a.attnum, %s)
            """,
            (excluded, privilege),
        ).fetchall()
        granted |= {f"{_name(schema, table)}.{column}: {privilege}" for schema, table, column in rows}
    for privilege in TABLE_PRIVILEGES:
        rows = conn.execute(
            """
            SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') AND n.nspname <> ALL(%s)
              AND n.nspname NOT LIKE 'pg\\_temp\\_%%' AND n.nspname NOT LIKE 'pg\\_toast%%'
              AND has_table_privilege('sibillo_app', c.oid, %s)
            """,
            (excluded, privilege),
        ).fetchall()
        granted |= {f"{_name(schema, table)}: {privilege}" for schema, table in rows}
    for privilege in SEQUENCE_PRIVILEGES:
        rows = conn.execute(
            """
            SELECT n.nspname, c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind = 'S' AND n.nspname <> ALL(%s)
              AND CASE WHEN c.relkind = 'S' THEN has_sequence_privilege('sibillo_app', c.oid, %s) END
            """,
            (excluded, privilege),
        ).fetchall()
        granted |= {f"sequence {_name(schema, sequence)}: {privilege}" for schema, sequence in rows}
    rows = conn.execute(
        """
        SELECT n.nspname, p.proname || '(' || oidvectortypes(p.proargtypes) || ')' FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE n.nspname <> ALL(%s) AND has_function_privilege('sibillo_app', p.oid, 'EXECUTE')
        """,
        (excluded,),
    ).fetchall()
    granted |= {f"function {_name(schema, signature)}: EXECUTE" for schema, signature in rows}
    rows = conn.execute(
        "SELECT nspname FROM pg_namespace WHERE has_schema_privilege('sibillo_app', oid, 'CREATE')"
    ).fetchall()
    granted |= {f"schema {schema}: CREATE" for (schema,) in rows}
    return granted


def _name(schema: str, name: str) -> str:
    return name if schema == "public" else f"{schema}.{name}"


@pytest.mark.spec("TEN-004")
def test_application_role_holds_exactly_the_listed_privileges(database: Database) -> None:
    with database.superuser() as conn:
        expected = _expected_privileges(_columns(conn))
        granted = _effective_privileges(conn)
    missing, extra = sorted(expected - granted), sorted(granted - expected)
    assert not extra, f"sibillo_app holds privileges the database contract does not list: {extra}"
    assert not missing, f"sibillo_app lacks privileges the database contract lists: {missing}"


@pytest.mark.spec("TEN-003", "TEN-004")
def test_policies_are_for_the_application_except_the_owner_policies(database: Database) -> None:
    with database.superuser() as conn:
        _columns(conn)
        rows = conn.execute(
            "SELECT schemaname, tablename, policyname, cmd, roles::text[], qual, with_check FROM pg_policies"
            " WHERE schemaname <> ALL(%s)",
            (list(EXCLUDED_SCHEMAS),),
        ).fetchall()
    owner_policies: dict[str, set[str]] = {}
    for schema, table, policy, command, roles, qual, with_check in rows:
        name = f"{_name(schema, table)}.{policy}"
        assert roles in (["sibillo_app"], ["sibillo_owner"]), (
            f"{name} applies to {roles}, not to sibillo_app or sibillo_owner alone"
        )
        if roles == ["sibillo_owner"]:
            owner_policies.setdefault(_name(schema, table), set()).add(command)
            assert qual in (None, "true"), f"{name} has a condition"
            assert with_check in (None, "true"), f"{name} has a condition"
    assert owner_policies == OWNER_POLICIES
