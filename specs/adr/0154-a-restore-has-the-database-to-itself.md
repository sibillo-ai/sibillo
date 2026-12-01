# ADR-0154: A restore has the database to itself

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** @tapionx
- **Related:** ADR-0054, ADR-0077, ADR-0130, OPS-006

## Context

A restore loads the archive's database with `pg_restore --clean --if-exists
--single-transaction` (ADR-0077): in one transaction it drops every object
of the database, the `dbos` schema of the durable workflows included, and
creates it again. The README restores into an installation that `up` has
started, so the API and the worker are connected, and the worker's DBOS
reads its tables all the time. Each `DROP` waits for an exclusive lock
while those processes hold shared ones and ask for more, and PostgreSQL can
end the restore with `deadlock detected`: CI saw it once, on
`dbos.uq_application_versions_unclaimed_version` (2026-11-30). A household
following the README can meet the same failure.

The restore runs as PostgreSQL's superuser; the API and the worker connect
as `sibillo_app`, migrations and `setup` as `sibillo_owner`. Only the sandbox
driver may talk to the container runtime (SBX-009), so the restore cannot
stop the other services itself. PostgreSQL's per-database connection limit
does not apply to superusers.

## Decision

We will make a restore hold the database alone while it loads it:

1. Before `pg_restore`, the restore sets the database's connection limit
   to 0, which refuses every new connection but those of superusers, then
   closes every other client connection to the database and waits until
   none is left.
2. Once the database is loaded, or the restore fails, it sets the
   connection limit back to none (-1), the value the installation creates
   the database with. A restore stopped in between leaves the limit at 0,
   and running it again sets it back.
3. The API and the worker lose their connections during the restore and
   connect again after it; the README's `up` after the restore restarts
   them with the restored secret key, as before.

Amends decision 5 of ADR-0077.

## Consequences

- The restore cannot deadlock with the installation's own processes,
  whatever the order the household starts things in, and the README keeps
  its steps.
- While a restore loads the database, the API answers with errors and the
  worker restarts until it can connect: the installation is new and has
  no users yet, so nobody notices.
- A superuser's connection, such as a backup's, is not kept out; the
  installation makes none while it is new, unless a backup comes due during
  the restore.

## Alternatives considered

- **Stopping `api` and `worker` in the README before restoring:** a step a
  household can skip, and the failure stays possible.
- **Refusing to restore while other connections exist:** safe, but a
  household that followed the installation steps would be refused, and
  would have to learn which services to stop.
- **Revoking `CONNECT` from the application's roles:** the same effect, but
  the restore would have to know every role and grant back exactly what
  was there.
- **`ALTER DATABASE … ALLOW_CONNECTIONS false`:** it keeps out superusers
  too, and with them `pg_restore` itself.
- **Leaving the `dbos` schema out of the dump or the restore:** durable
  workflows that were waiting at backup time would be lost, and every other
  table can deadlock the same way.
