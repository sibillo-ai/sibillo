# ADR-0156: A schema ready to freeze

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** @tapionx
- **Related:** OPS-005, MOD-002, TEN-004, REPO-010, ADR-0031, ADR-0034, ADR-0051, ADR-0071, ADR-0099, ADR-0149, ADR-0155

## Context

The first release freezes migration 0001, and from then on every release
upgrades every earlier one (OPS-005, ADR-0071, ADR-0155). Until then the
migration may be rewritten freely; afterwards, every change costs a
revision with its conversion, and some changes cannot be made by a
revision at all. A review of the database contract before the freeze
found five such places:

- **Collation.** The database is created with the collation of the
  `postgres` image's operating system (`en_US.utf8` of glibc). Unique
  indexes on text, such as the one on `lower(username)` and those on names
  and paths, are ordered by it. When a new image of PostgreSQL 17 comes with
  a newer glibc whose collation changed, those indexes can silently miss
  rows or let duplicates in until they are rebuilt; PostgreSQL only warns.
  PostgreSQL 17 has a `builtin` provider whose `C.UTF-8` locale orders by
  code point, has Unicode case mapping, and never changes; but a database's
  provider is chosen only when the database is created.
- **Secrets.** Secrets stored in the database are a nonce followed by the
  AES-256-GCM ciphertext (ADR-0051, ADR-0099), with nothing that names the
  format or the key. `migrate` does not have `SIBILLO_SECRET_KEY`, so no
  revision can re-encrypt them, and the application could not tell an old
  format from a new one.
- **The initial revision.** Migration 0001 keeps the revision `0001` while
  it is rewritten. After the first release, the database of an alpha
  pre-release would look migrated to the release's revision, with another
  schema, and fail later in ways nobody would trace back.
- **The application version of durable workflows** is a constant changed by
  hand (ADR-0034). Workflow inputs and step outputs are pickled, Pydantic
  AI's classes included, so a release that updates the framework without
  changing it would recover workflows it cannot read.
- **Stored names and documents.** Tables keep names that the code
  defines: tool names (`ToolName`) in the disabled tools of conversations,
  settings and tasks, in task grants, tool permissions and audit events;
  capability classes, error codes, and the values of every `kind`,
  `status`, `origin` and `outcome`; and the keys of the JSON documents
  Sibillo writes. Four columns hold documents that Pydantic AI writes and
  reads: `conversation_messages.message`, `compaction_checkpoints.messages`,
  `delegations.messages` and `conversations.pending_interrupts`. A revision
  written in SQL cannot convert those: it would need the framework's old and
  new versions at once. A fifth, `conversations.usage`, is never written
  nor read.

Roles are another limit: migrations run as `sibillo_owner`, which cannot
create roles, so a release cannot add one. And row-level security is
forced on every table, the owner's included (TEN-003): a revision that
converts rows, running as `sibillo_owner`, sees only what the few owner
policies open, and no row of most tables.

## Decision

We will:

1. **Create the database with the `builtin` provider's `C.UTF-8`
   locale** (`TEMPLATE template0`, encoding `UTF8`), in the deployment's
   initialization and in the test harness. Lists that people read in order
   of name sort at query time with `COLLATE "und-x-icu"`, the ICU root
   collation; no index or constraint uses a collation but the database's.
   Existing installations keep their collation: alphas are set up again
   (ADR-0149).
2. **Version the format of stored secrets.** A stored secret is the byte
   `0x01`, a 12-byte nonce and the AES-256-GCM ciphertext with its tag; the
   associated data does not change. Decryption refuses another first byte.
   A new key or algorithm comes with a new first byte, and the application
   reads both and writes the new one; revisions never decrypt.
3. **Give the released initial migration a revision of its own.** While
   the server's version is a pre-release, the initial migration's revision
   is `0001`; from the first release it is `0001_first_release`, so that
   `migrate` refuses an alpha's database as one it does not know
   (ADR-0155). A design test checks the pair.
4. **Derive the application version from the release.** The application
   version of durable workflows is the release version, `+`, and a
   workflow revision that is still changed by hand when workflows change
   between releases: `0.1.0-alpha.1+2026.10.1`. Every release therefore
   changes it, and an update ends the runs it interrupted (ADR-0155).
5. **Never rename a stored name.** Tool names, capability classes, error
   codes, the values of enumerated columns and the keys of Sibillo's own
   JSON documents are added, never renamed nor given another meaning. A
   name that must go keeps being read, or a revision converts every column
   that holds it; the database contract lists those columns.
6. **Keep Pydantic AI's documents readable.** Every stored message,
   checkpoint, delegation and interrupt must be read by every later
   release, and `conversations.usage`, which nothing uses, is dropped. The
   released database of each release holds one of each part that Sibillo
   writes, which the upgrade test reads with the current
   framework (ADR-0155); a framework upgrade that cannot read them fails
   CI, and its summary of release notes (REPO-010) says what changed in
   their serialization. If one ever must change, the application converts
   on read, from the shape of the document, without a column naming its
   format.
7. **Convert rows with forced row-level security lifted.** A revision
   that converts the rows of a table runs `ALTER TABLE … NO FORCE ROW LEVEL
   SECURITY` on it, converts, and forces it again, in the transaction of
   every pending revision (ADR-0155), so that no other connection ever sees
   it lifted. The owner policies stay those of the pre-authentication
   functions.
8. **Keep the two roles.** `sibillo_owner` and `sibillo_app`, and the
   database's settings, are those of the first release. A change that needs
   a superuser after it comes with an ADR that keeps upgrades automatic.

## Consequences

- An update of the `postgres` image never corrupts an index on text;
  lists of names sort as people expect, and sorting may change with ICU's
  versions without harm, since nothing stored depends on it.
- Patterns and `lower()` work on Unicode as before; text search splits
  words the same way. Comparisons and `ORDER BY` without a collation order
  by code point.
- Every stored secret grows by one byte; a key rotation becomes possible
  later without a migration.
- The maintainer's own installation must be set up again, or its database
  dumped and loaded into one created with the new locale, and its secrets
  given their first byte; at the first release, its revision is stamped
  `0001_first_release` by hand.
- Each release changes the application version, so an update interrupts
  the runs that were answering; there are seldom any, since updating is a
  choice made while the household is not waiting.
- Renaming a tool or a status becomes expensive on purpose, as it is for
  the public API (ADR-0153).

## Alternatives considered

- **ICU as the database's provider:** natural ordering everywhere, but
  ICU's collation versions change too, and indexes would need rebuilding
  after an update of the image.
- **`C` locale:** never changes, but `lower()` and patterns would ignore
  every letter outside ASCII, which usernames and names of the household
  use.
- **A column naming the format of each stored message:** explicit, but the
  format belongs to the framework, which does not version it; the shape of
  the document already tells what a converter needs.
- **A key identifier in every secret:** needed only with several keys at
  once; the version byte can name one when that day comes.
- **A random initial revision for each rewrite of migration 0001:** would
  also tell alphas apart, at the cost of a new ID for every schema change
  before the release.
