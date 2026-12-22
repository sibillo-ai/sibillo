"""Design tests on the live schema (specs/contracts/database.md)."""

from __future__ import annotations

from dataclasses import dataclass

import psycopg
import pytest

from tests.support.database import (
    CONTRACT_TABLES,
    DURABLE_EXECUTION_SCHEMA,
    INSTANCE_TABLES,
    OWNER_COLUMN,
    PRIVATE_TABLES,
    SYSTEM_SCHEMAS,
    Database,
)

EXCLUDED_SCHEMAS = (*SYSTEM_SCHEMAS, DURABLE_EXECUTION_SCHEMA)
# Foreign keys between tenant-scoped tables in the contract: users, device
# sessions, conversations, messages, runs and ledger entries reference each
# other through ten of them.
CONTRACT_TENANT_FOREIGN_KEYS = 10
# Of those, seven are between private tables: an active run, a message's run
# and conversation, a run's conversation and parent, and a ledger entry's
# conversation and run.
CONTRACT_PRIVATE_FOREIGN_KEYS = 7
# Three of them set null on delete: the active run and a ledger entry's
# conversation and run.
CONTRACT_SET_NULL_FOREIGN_KEYS = 3


@dataclass(frozen=True)
class Table:
    schema: str
    name: str
    row_security: bool
    forced_row_security: bool
    reachable_by_app: bool
    # Column name -> NOT NULL.
    columns: dict[str, bool]


def _tables(conn: psycopg.Connection) -> dict[str, Table]:
    rows = conn.execute(
        """
        SELECT n.nspname, c.relname, c.relrowsecurity, c.relforcerowsecurity,
               has_table_privilege(
                   'sibillo_app', c.oid, 'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER'
               )
               OR has_any_column_privilege('sibillo_app', c.oid, 'SELECT, INSERT, UPDATE, REFERENCES'),
               coalesce(
                 (SELECT jsonb_object_agg(a.attname, a.attnotnull) FROM pg_attribute a
                  WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped),
                 '{}'::jsonb)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relkind IN ('r', 'p')
          AND n.nspname <> ALL(%s) AND n.nspname NOT LIKE 'pg\\_temp\\_%%' AND n.nspname NOT LIKE 'pg\\_toast%%'
        """,
        (list(EXCLUDED_SCHEMAS),),
    ).fetchall()
    tables = [
        Table(schema, name, rls, forced, reachable, dict(columns))
        for schema, name, rls, forced, reachable, columns in rows
    ]
    return {table.name if table.schema == "public" else f"{table.schema}.{table.name}": table for table in tables}


@pytest.fixture
def tables(database: Database) -> dict[str, Table]:
    with database.superuser() as conn:
        tables = _tables(conn)
    missing = set(CONTRACT_TABLES) - set(tables)
    assert not missing, f"tables of the database contract are missing: {sorted(missing)}"
    return tables


@pytest.mark.spec("TEN-001")
def test_every_user_belongs_to_exactly_one_tenant(database: Database, tables: dict[str, Table]) -> None:
    assert tables["users"].columns.get("tenant_id") is True
    with database.superuser() as conn:
        references = conn.execute(
            """
            SELECT 1 FROM pg_constraint con
            JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
            WHERE con.contype = 'f' AND con.conrelid = 'public.users'::regclass
              AND con.confrelid = 'public.tenants'::regclass AND cardinality(con.conkey) = 1
              AND a.attname = 'tenant_id'
            """
        ).fetchall()
    assert references, "users.tenant_id must reference tenants"


@pytest.mark.spec("TEN-002")
def test_contract_tables_carry_ownership_columns(tables: dict[str, Table]) -> None:
    for name in ("users", *PRIVATE_TABLES):
        assert tables[name].columns.get("tenant_id") is True, f"{name}.tenant_id must be NOT NULL"
    for name in PRIVATE_TABLES:
        owner = OWNER_COLUMN[name]
        assert tables[name].columns.get(owner) is True, f"{name}.{owner} must be NOT NULL"


@pytest.mark.spec("TEN-002")
def test_every_table_the_application_reaches_carries_its_tenant(tables: dict[str, Table]) -> None:
    # `tenants` and the instance's configuration have no tenant; every other
    # reachable table is tenant-scoped.
    reachable = {
        name: table for name, table in tables.items() if table.reachable_by_app and name not in INSTANCE_TABLES
    }
    assert set(PRIVATE_TABLES) <= set(reachable)
    offenders = sorted(name for name, table in reachable.items() if table.columns.get("tenant_id") is not True)
    assert not offenders, f"tables reachable by sibillo_app without a NOT NULL tenant_id: {offenders}"


@dataclass(frozen=True)
class ForeignKey:
    name: str
    source: str
    target: str
    # Referencing and referenced columns, pairwise.
    columns: tuple[tuple[str, str], ...]
    # Referencing columns set to null (or default) on delete; empty when the
    # delete action does not set columns.
    set_on_delete: tuple[str, ...]


def _tenant_foreign_keys(database: Database) -> list[ForeignKey]:
    """Foreign keys of the application schema between tables that both carry tenant_id."""
    with database.superuser() as conn:
        rows = conn.execute(
            """
            SELECT con.conname, src.relname, dst.relname,
                   array_agg(sa.attname ORDER BY k.ord), array_agg(da.attname ORDER BY k.ord),
                   CASE WHEN con.confdeltype IN ('n', 'd') THEN
                     coalesce(
                       (SELECT array_agg(a.attname ORDER BY a.attnum) FROM pg_attribute a
                        WHERE a.attrelid = con.conrelid AND a.attnum = ANY(con.confdelsetcols)),
                       (SELECT array_agg(a.attname ORDER BY a.attnum) FROM pg_attribute a
                        WHERE a.attrelid = con.conrelid AND a.attnum = ANY(con.conkey)))
                   ELSE '{}'::name[] END
            FROM pg_constraint con
            JOIN pg_class src ON src.oid = con.conrelid
            JOIN pg_class dst ON dst.oid = con.confrelid
            JOIN pg_namespace n ON n.oid = src.relnamespace
            CROSS JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS k(src_col, dst_col, ord)
            JOIN pg_attribute sa ON sa.attrelid = con.conrelid AND sa.attnum = k.src_col
            JOIN pg_attribute da ON da.attrelid = con.confrelid AND da.attnum = k.dst_col
            WHERE con.contype = 'f' AND n.nspname = 'public'
              AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = con.conrelid AND attname = 'tenant_id')
              AND EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = con.confrelid AND attname = 'tenant_id')
            GROUP BY con.oid, con.conname, src.relname, dst.relname
            """
        ).fetchall()
    return [
        ForeignKey(name, source, target, tuple(zip(source_columns, target_columns, strict=True)), tuple(set_columns))
        for name, source, target, source_columns, target_columns, set_columns in rows
    ]


@pytest.mark.spec("TEN-002")
def test_foreign_keys_between_tenant_scoped_tables_include_the_tenant(database: Database) -> None:
    foreign_keys = _tenant_foreign_keys(database)
    assert len(foreign_keys) >= CONTRACT_TENANT_FOREIGN_KEYS
    offenders = sorted(
        f"{key.source}.{key.name} -> {key.target}"
        for key in foreign_keys
        if ("tenant_id", "tenant_id") not in key.columns
    )
    assert not offenders, f"foreign keys that do not pair tenant_id with tenant_id: {offenders}"


@pytest.mark.spec("TEN-002", "TEN-006")
def test_foreign_keys_between_private_tables_include_the_owner(database: Database) -> None:
    private = [key for key in _tenant_foreign_keys(database) if {key.source, key.target} <= set(PRIVATE_TABLES)]
    assert len(private) >= CONTRACT_PRIVATE_FOREIGN_KEYS
    offenders = sorted(
        f"{key.source}.{key.name} -> {key.target}"
        for key in private
        if (OWNER_COLUMN[key.source], OWNER_COLUMN[key.target]) not in key.columns
    )
    assert not offenders, f"foreign keys between private tables that do not pair the owners: {offenders}"


@pytest.mark.spec("TEN-002")
def test_foreign_keys_never_clear_the_tenant_or_the_owner(database: Database) -> None:
    clearing = [key for key in _tenant_foreign_keys(database) if key.set_on_delete]
    assert len(clearing) >= CONTRACT_SET_NULL_FOREIGN_KEYS
    offenders = sorted(
        f"{key.source}.{key.name} sets {list(key.set_on_delete)}"
        for key in clearing
        if {"tenant_id", OWNER_COLUMN.get(key.source, "tenant_id")} & set(key.set_on_delete)
    )
    assert not offenders, f"foreign keys that clear tenant or owner columns on delete: {offenders}"


@pytest.mark.spec("AUTH-014")
def test_every_foreign_key_to_users_deletes_on_cascade(database: Database) -> None:
    """Deleting an account's row deletes every row of its user (ADR-0144)."""
    with database.superuser() as conn:
        rows = conn.execute(
            """
            SELECT src.relname, con.conname, con.confdeltype FROM pg_constraint con
            JOIN pg_class src ON src.oid = con.conrelid
            WHERE con.contype = 'f' AND con.confrelid = 'public.users'::regclass
            """
        ).fetchall()
    # Sessions, settings, conversations, runs and the ledger among them.
    assert len(rows) >= 10
    offenders = sorted(f"{table}.{name}" for table, name, action in rows if action != "c")
    assert not offenders, f"foreign keys to users that do not cascade: {offenders}"


@pytest.mark.spec("TEN-003")
def test_contract_tables_have_forced_row_level_security(tables: dict[str, Table]) -> None:
    for name in CONTRACT_TABLES:
        assert tables[name].row_security, f"{name}: row-level security is not enabled"
        assert tables[name].forced_row_security, f"{name}: row-level security is not forced"


@pytest.mark.spec("TEN-003")
def test_every_tenant_scoped_table_has_forced_row_level_security(tables: dict[str, Table]) -> None:
    scoped = {name: table for name, table in tables.items() if "tenant_id" in table.columns}
    assert set(PRIVATE_TABLES) <= set(scoped)
    offenders = sorted(name for name, table in scoped.items() if not (table.row_security and table.forced_row_security))
    assert not offenders, f"tenant-scoped tables without enabled and forced row-level security: {offenders}"


@pytest.mark.spec("TEN-003")
def test_every_table_the_application_reaches_has_forced_row_level_security(tables: dict[str, Table]) -> None:
    reachable = {name: table for name, table in tables.items() if table.reachable_by_app}
    assert set(PRIVATE_TABLES) <= set(reachable)
    offenders = sorted(
        name for name, table in reachable.items() if not (table.row_security and table.forced_row_security)
    )
    assert not offenders, f"tables reachable by sibillo_app without enabled and forced row-level security: {offenders}"


# --- A schema ready to freeze (OPS-005, ADR-0156) ---


@pytest.mark.spec("OPS-005")
def test_the_database_orders_text_with_a_locale_that_never_changes(database: Database) -> None:
    with database.superuser() as conn:
        row = conn.execute(
            "SELECT datlocprovider, datlocale FROM pg_database WHERE datname = current_database()"
        ).fetchone()
    assert row == ("b", "C.UTF-8"), f"the database's locale is {row}, not the builtin provider's C.UTF-8"


@pytest.mark.spec("OPS-005")
def test_no_index_orders_text_with_a_collation_of_its_own(database: Database) -> None:
    # Only the database's collation, which never changes, orders an index (ADR-0156).
    with database.superuser() as conn:
        offenders = conn.execute(
            "SELECT DISTINCT i.indexrelid::regclass::text FROM pg_index i"
            " JOIN pg_class c ON c.oid = i.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace,"
            " unnest(i.indcollation) AS ordered (collation_oid)"
            " WHERE n.nspname = 'public' AND ordered.collation_oid NOT IN (0, 100)"
        ).fetchall()
    assert not offenders, f"indexes with a collation other than the database's: {offenders}"


@pytest.mark.spec("OPS-005")
def test_conversations_keep_no_usage_of_their_own(database: Database) -> None:
    # Never written nor read, dropped before the schema froze (ADR-0156).
    with database.superuser() as conn:
        found = conn.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name = 'conversations' AND column_name = 'usage'"
        ).fetchone()
    assert found is None


@pytest.mark.spec("OPS-005")
def test_deleting_a_conversation_or_a_run_reads_no_whole_table(database: Database) -> None:
    # Each reference to them has an index that finds its rows: one that starts with its columns, and among them one
    # that not every row of a user shares (ADR-0167).
    with database.superuser() as conn:
        offenders = conn.execute(
            "SELECT k.conrelid::regclass::text, k.conname FROM pg_constraint k"
            " WHERE k.contype = 'f' AND k.confrelid IN ('conversations'::regclass, 'runs'::regclass)"
            " AND NOT EXISTS ("
            "   SELECT 1 FROM pg_index i, generate_series(0, i.indnkeyatts - 1) AS place"
            "   JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attname NOT IN ('tenant_id', 'owner_id')"
            "   WHERE i.indrelid = k.conrelid AND a.attnum = i.indkey[place] AND a.attnum = ANY(k.conkey)"
            "   AND (i.indkey::int2[])[0:place] <@ k.conkey)"
        ).fetchall()
    assert not offenders, f"references without an index: {offenders}"


@pytest.mark.spec("OPS-005")
def test_no_index_repeats_the_first_columns_of_another(database: Database) -> None:
    with database.superuser() as conn:
        offenders = conn.execute(
            "SELECT a.indexrelid::regclass::text, b.indexrelid::regclass::text FROM pg_index a"
            " JOIN pg_index b ON b.indrelid = a.indrelid AND b.indexrelid <> a.indexrelid"
            " JOIN pg_class c ON c.oid = a.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname = 'public' AND NOT a.indisunique AND a.indexprs IS NULL AND b.indexprs IS NULL"
            " AND a.indpred IS NULL AND b.indpred IS NULL AND b.indkey::text LIKE a.indkey::text || ' %'"
        ).fetchall()
    assert not offenders, f"indexes that repeat another's first columns: {offenders}"
