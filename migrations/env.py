"""Alembic environment: migrations run as `sibillo_owner`, never as the application role (TEN-004).

After the Alembic revisions, the DBOS system migrations run in the `dbos`
schema (ADR-0052).

The database URL comes only from `SIBILLO_DATABASE_URL`, in the form
`postgresql://USER:PASSWORD@HOST:PORT/DATABASE`; the driver is chosen here
(specs/contracts/test-harness.md).
"""

from __future__ import annotations

import asyncio
import os

from alembic import context
from dbos import DBOS
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

URL_VARIABLE = "SIBILLO_DATABASE_URL"
APPLICATION_ROLE = "sibillo_app"
DURABLE_EXECUTION_SCHEMA = "dbos"


def _url() -> str:
    url = os.environ.get(URL_VARIABLE)
    if not url:
        raise RuntimeError(f"{URL_VARIABLE} is not set")
    scheme, separator, rest = url.partition("://")
    if not separator or scheme not in ("postgresql", "postgres"):
        raise RuntimeError(f"{URL_VARIABLE} must be a postgresql:// URL")
    return f"postgresql+asyncpg://{rest}"


def _run_migrations(connection: Connection) -> None:
    # Every pending revision in one transaction: an upgrade that fails leaves the
    # database at the revision it had, which the earlier release still runs on (ADR-0155).
    context.configure(connection=connection, transaction_per_migration=False)
    with context.begin_transaction():
        context.run_migrations()


async def _main() -> None:
    engine = create_async_engine(_url(), poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run_migrations)
            await connection.commit()
    finally:
        await engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported: run them against the database")
asyncio.run(_main())
# The durable execution engine's tables follow the installed DBOS version and
# are created here, as the owner, never by processes running as sibillo_app
# (ADR-0052). DBOS grants sibillo_app the access it needs.
DBOS.migrate(os.environ[URL_VARIABLE], schema=DURABLE_EXECUTION_SCHEMA, application_role=APPLICATION_ROLE)
