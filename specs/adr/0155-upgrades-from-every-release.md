# ADR-0155: Upgrades from every release

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** @tapionx
- **Related:** OPS-005, OPS-006, OPS-012, API-005, DEV-014, ADR-0018, ADR-0034, ADR-0071, ADR-0077, ADR-0130, ADR-0148, ADR-0149, ADR-0153, ADR-0154, ADR-0156

## Context

OPS-005 asks that every earlier release upgrade to the current one without
manual data migration, tested in CI from every supported version. ADR-0018
promised it, ADR-0071 postponed it to the first release, and ADR-0149 made
`v0.1.0` the release that freezes migration 0001. Until then, alpha
pre-releases promise nothing and installations are set up again.

Self-hosters update irregularly and skip versions (ADR-0018). An update is
`docker compose pull` and `docker compose up` (ADR-0149), and the
following outlive it:

- the database: the application's schema, which Alembic migrates before
  the API and the worker start, and the durable execution engine's own
  schema, which DBOS migrates when the worker launches;
- the runs in progress: DBOS recovers a workflow only with the application
  version that started it, which is changed deliberately (ADR-0034), so a
  run left `running` by an earlier version would stay so forever;
- the workspaces' volumes, the secret key and the other values of `.env`;
- the Compose file, which OPS-012 already guards;
- PostgreSQL's data folder, which a new major version of PostgreSQL cannot
  read;
- the backup archives, which a restore refuses when another version made
  them (ADR-0077, ADR-0130);
- installed web apps and other clients, which API-005 covers, and devices,
  whose protocol versions ADR-0148 covers.

Nothing yet tests an upgrade: the end-to-end tests install the current
version only.

## Decision

We will:

1. **Upgrade from any release to any later one, in one step.** From
   `v0.1.0` on, an installation of any release, not a pre-release, updates
   to any later release with the two commands of an update, skipping the
   releases between them; the only step besides them is the one OPS-012
   asks for when the Compose file grows. Downgrades are not supported: a
   backup made before the upgrade is the way back.
2. **Only add migrations, each with its conversion.** From `v0.1.0` on,
   a released migration is never changed. A change of the schema adds a
   revision that converts the data it touches in the same revision,
   without a downgrade. `migrate` applies all pending revisions in one
   transaction, instead of one transaction per revision: an upgrade that
   fails leaves the database as the earlier release left it, and its images
   still run on it.
3. **Refuse a database it does not know.** When the database's revision
   is not one of its migrations, that of a later release or of a
   pre-release (ADR-0156), `migrate` changes nothing, says that another
   version of Sibillo migrated the database and that `SIBILLO_VERSION`
   should name that version or a backup be restored, and exits `78`.
4. **End the runs that an update interrupted.** Every release changes the
   application version of durable workflows (ADR-0156). When the worker
   starts, and then with its sweep of expired approvals, which also catches
   a run that the earlier API queued as it stopped, the workflows of runs and delegations that another application
   version left pending are cancelled, and their runs end as `failed` with
   `run.worker_lost`, which the app already shows as an answer interrupted
   by a restart, so that no conversation stays answering; a task firing
   waiting on such a run is done. Runs of the current application version
   recover as before.
5. **Keep `.env` valid.** A release never stops reading a variable that
   an earlier release's `init` wrote, and never needs a new one without a
   default, unless its `init` writes it, which a new Compose file version
   then asks the operator to run (OPS-012). The secret key is never
   changed by an upgrade, so that the secrets it encrypts stay readable.
6. **Keep PostgreSQL's major version** (17) within the releases that
   upgrade to each other. Minor versions follow as before. A new major
   version comes only with an ADR that keeps upgrades automatic, such as
   one that dumps and loads the database during the update.
7. **Restore archives of earlier releases.** The archive's manifest
   records the release that made it and its database's revision. A restore
   accepts an archive of its own version, or of an earlier release whose
   revision is one of its migrations, and refuses one of a later release,
   and one of a pre-release other than its own. It empties the database of
   every object its owner owns before loading the archive's, since
   `pg_restore --clean` would leave the newer schema's objects beside it,
   and then migrates it as `sibillo_owner`, whose password `.env` holds,
   before the instance starts again.
8. **Keep a released database for every release.** An instance release
   `vX.Y.Z` keeps `tests/upgrades/X.Y.Z.sql`, a plain `pg_dump` of the
   application's schema and of the test suite's world of rows, two tenants
   with one row of each user in every private table, made at the release
   by `python -m tests.support.upgrades dump X.Y.Z`. Its stored Pydantic AI
   documents hold one of each message part and interrupt that Sibillo
   writes, as the framework of the release serialized them
   (ADR-0156). A `test:` change adds
   it before the tag, and the release check refuses an instance release
   without it, as it does for the released contract (ADR-0153). Alpha
   pre-releases keep none.
9. **Test the database's upgrade from every release.** An integration test
   loads each released database into an empty database with the roles of
   the deployment, runs `migrate`, and checks that every row of the world
   is still there, that every stored Pydantic AI document is read by the
   current framework, and that the schema is the one a fresh database gets
   from the migrations, compared as `pg_dump --schema-only` prints them, the
   durable execution engine's schema left out. A
   released migration that was changed, or a revision that a fresh database
   and an upgraded one end up applying differently, fails it. Until the
   first release, it checks the same with a database dumped from the
   current schema. Other tests check which archives a restore accepts,
   and the end-to-end restore (OPS-006) loads an archive into the emptied
   database and migrates it.
10. **Test the whole upgrade from the latest release.** An end-to-end test,
    in a CI part of its own, installs the latest release that kept a
    database with its published images and the README's commands, holds a
    conversation that leaves a file in its workspace through a connection
    with an API key, then updates to the images of the commit under test
    with the README's update commands, running `init` when the Compose file
    version grew. The conversation, its file and the connection's key are
    there, and a new message is answered. Until the first release it
    skips, saying so.

## Consequences

- A household updates when it wants, from whichever release it runs, and a
  failed migration leaves its installation as it was.
- Every schema change after `v0.1.0` costs a revision with its conversion,
  and changing a released migration fails CI; ADR-0071 ends with the first
  release.
- An update interrupts the runs in progress: they end as failed, and the
  user sends the message again.
- The release gains a step, the released database, which the release check
  enforces. The repository gains one SQL file a release, of a few hundred
  kilobytes.
- The database is tested from every release, cheaply; the whole
  installation, images and Compose file included, only from the latest,
  because each installation of a release pulls its images and takes
  minutes. A change that breaks an older release's installation in a way
  the database does not show may slip through.
- PostgreSQL stays at 17, supported upstream until November 2029, until an
  ADR moves it.
- The end-to-end upgrade test needs a CI part and a time budget of its own,
  which a `rules/` change adds.

## Alternatives considered

- **Upgrade only from the previous release, as some projects ask
  (stepping stones):** fewer paths to test, but a household that skipped a
  release must install each one in turn, which is the manual step OPS-005
  rules out.
- **Install every release end to end in CI:** the most faithful test, but
  each release adds minutes of pulls and installations to every run,
  beyond the time budget within a few releases (ADR-0059).
- **Keep only the data of each release, and build its schema from the
  migrations:** smaller files, but a changed released migration would then
  build the old schema wrongly without anyone noticing.
- **Recover the runs of earlier versions:** no run lost, but every
  workflow's steps, inputs and their pickled classes would have to stay
  compatible across releases, which ADR-0034 chose not to promise.
- **Back up automatically before migrating:** a safety net for a migration
  that succeeds but loses data, but `migrate` would need the backup key,
  the workspaces and the backup folder; the nightly backup and the README's
  advice to back up before updating cover it.
- **Downgrade migrations:** a way back without a backup, but code that is
  never run in practice and rarely right for conversions that drop data.
