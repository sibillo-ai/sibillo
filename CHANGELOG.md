# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Until 1.0.0, minor versions may contain breaking changes; each one will come
with migration notes. The public API is the exception: from 0.1.0 on, it
stays compatible within its major version (API-005).

## [Unreleased]

## [0.1.0] - 2026-12-22

The first release. From here on, any release updates to any later one with
`docker compose pull` and `docker compose up --detach --wait`, keeping its
data (OPS-005).

An installation of an alpha pre-release does not update to it: set it up
again, as [the guide](docs/how-to/maintenance.md#updating) says. The
migration notes below that speak of recreating the database or of migration
0001 are for those installations only.

### Security

- A security audit's findings, fixed in ADR-0116 to ADR-0132: untrusted
  skills, connection keys and MCP client secrets sent to new addresses,
  sign-in rate limits checked before passwords, bounded request bodies and
  outbound responses, the egress table kept while sandboxes run, gates of
  the repository run from the base branch, OAuth mix-up, what a rewind
  leaves behind, web pages and links, memory in untrusted runs, the sandbox
  driver's bounds, backups, accounts and the HTTP surface, and durable runs.
- Migration notes: the database must be recreated (migration 0001 changed);
  everyone signs in again once (the session cookie is now
  `__Host-sibillo_session`); archives made before ADR-0130 cannot be
  restored; an MCP service with a client given by hand needs its new
  callback registered at the service, shown in its settings (ADR-0122).

- Fewer dependencies (ADR-0166): the web app keeps its own files for use
  without a network with code of its own instead of Workbox, `.mmd` diagrams
  are drawn by Pele instead of Mermaid, and `to-markdown` replaces
  `markitdown` in the sandbox (UX-001, ART-002, ART-003, SBX-021). The web
  app's lock file goes from 813 packages to 366, and the sandbox's Python
  from 44 to 21. A PDF is now read as text rather than as Markdown.
- The dependencies with known vulnerabilities are updated, and PostgreSQL
  goes from 17.6 to 17.12. Migration notes: PostgreSQL 17.12 fixes bugs that
  could leave the indexes of the text search incomplete; to rebuild them in
  an existing database, once after the update:
  `docker compose exec postgres psql -U postgres sibillo -c 'REINDEX INDEX conversations_title_search_idx' -c 'REINDEX INDEX conversation_messages_search_idx'`.

- The images start from the current Debian 13.8 and Python 3.13.18, with a year
  of fixes to OpenSSL and the C library (REPO-012, ADR-0171).

### Fixed

- Importing a skill whose download never ends says that the import failed,
  instead of an internal error (AGT-017).
- The first start and the first message on hardware of your own (ADR-0168),
  found by installing Sibillo on a clean and slow machine:
  - a connection to a server of your own starts with a window of 32768 tokens
    instead of 8192, in which no message fitted any more; Ollama's real
    window is known, and warned about, as soon as you connect it; and the
    error says what to do when a new conversation fails too (MOD-017,
    MOD-018, MOD-019). A connection made before keeps its window: raise it in
    **Settings**, then **Models**;
  - the answer of a local model no longer waits for the conversation's title,
    which is asked for after it, without reasoning (CNV-006);
  - a slow first start is no longer taken for a failure (OPS-001).
- What a power cut, a restore and a proxy need (ADR-0169), found by restoring,
  updating and publishing Sibillo on clean machines:
  - after a power cut, the sandbox driver checks again by itself what failed
    as it started, instead of keeping Sibillo down until it is restarted
    (SBX-015);
  - the stream of an answer is never silent for more than 15 seconds, so that
    a proxy does not cut an answer whose model is slow to start (API-004);
  - a restore with the wrong backup key or path says what to correct
    (OPS-006).
- The guide gives nginx's whole configuration: with the one before, everyone
  shared one limit of sign-in attempts and no machine of yours could connect.
  It also gives a range for `SIBILLO_TRUSTED_PROXIES`, since the address it
  gave can change after `docker compose down`.
- The guides name the files of an installation made with `init`, such as
  `backups/`, and the network whose gateway a reverse proxy connects from;
  the README says how much memory Sibillo needs.

### Changed

- The API and the database before they freeze (API-005, OPS-005, ADR-0167).
  Settings changed on one device no longer undo what another one changed
  meanwhile. Migration notes for clients: `/me/settings`,
  `/tenant/approvals`, `/tenant/mcp-settings` and `/tenant/speech` are
  changed with `PATCH` instead of `PUT`, sending only what changes; a
  workspace says `used_bytes` and `limit_bytes`, its entries `size_bytes`
  and `modified_at`, and a message's attachments `size_bytes`; starting the
  sign-in to an MCP server answers `201`. Migration notes for the database:
  migration 0001 changed again: the database no longer checks the names of
  tools, two indexes went and four came.
- A folder of the workspace that holds something other than files, folders
  and links, such as a named pipe, is listed instead of failing (UX-019).
- Smoother conversations (UX-009, UX-022, UX-053, CNV-021, ADR-0160): the
  conversation is wider on a computer; the message box stays in view on a
  phone too, while the task list, questions and approval requests scroll
  with the thread; a message can always be written, and sending one while
  requests wait denies them. An approval request shows first what the call
  does, the device by its name and the command in full, wrapped, with the
  tool's name and arguments one press away under **Details**.
- Messages written while the assistant works wait in a queue and go
  together when it ends; **Send now** stops the answer and sends them at
  once (UX-054, ADR-0161).
- Hands-free and dictation (UX-005, ADR-0162, ADR-0163, ADR-0165): an answer is read
  while it is written, in growing pieces played without gaps; what you say
  shows before each pause as you speak; and while it reads, the screen says
  how long the reading of the whole answer still lasts, with a bar.
- A model's name shows in full wherever it is chosen, since its version
  usually ends it (UX-015); on a phone, the conversation's top bar gives a
  long name its own line, and settings rows put their state and buttons
  under the name (UX-039).
- A command run on one of your devices is labelled as one, never as a
  sandbox command (UX-003), and approval requests say what Sibillo's own
  tools do in the interface language (I18N-001).
- Every language has this release's new texts (I18N-002).
- The app names no household, so that it reads the same for a family and
  for a small company (ADR-0158): the settings that apply to everyone are
  under **Everyone**, a tenant admin is an **Admin**, and local models run
  on your own server instead of at home.
- Migration notes: the public API's `EgressPolicies` names the tenant's
  policy `tenant` instead of `household`, and `PUT /tenant/egress-policy`
  is the operation `setTenantEgressPolicy`.

### Added

- The licenses of the packages the web app is built from, at
  `/third-party-licenses.txt`, and of the programs in the images
  (REPO-015, ADR-0171).
- Installations follow the channel `stable`, which every release moves, so
  that updating reaches every later version; `SIBILLO_VERSION` in `.env`
  stays on one (OPS-012, ADR-0170).
- A reviewing model for approvals (AGT-042, ADR-0164): in **Settings**,
  **Everyone**, then **Tool permissions**, an admin may choose **Auto-approve
  read-only calls** instead of **Always ask**, the default. A reviewing
  model, the default model unless the admin picks another, then checks each
  call that would need approval: a call that only reads runs at once, and
  the others wait for their user with the model's verdict, and a warning
  for any that could cause harm. Internet access, proposed tasks, calls a
  phone answers and calls that cannot be undone are never reviewed; each
  review counts in the usage and spend limits as `review`. Migration notes:
  the database gains the table `tenant_approval_settings` (migration 0001
  changed): recreate it, or apply the table and its policies by hand after
  a backup.

- Remote MCP servers of each user, the connectors of phase 4: every member
  adds the servers they use, such as their mail, calendar or Home
  Assistant, in **Settings**, then **Services**, for themselves alone:
  nobody else sees or uses them, the household's admins included. One
  dialog adds the server, finds out whether it needs a token or a
  sign-in, connects the member's account and shows its tools for review,
  every usable tool chosen. A run that finds an accepted tool changed says
  so, and the server is marked as needing review. A tenant admin decides,
  in **Settings**, then **MCP servers**, whether the household's members
  may use servers; the instance admin lists the household's internal
  origins, such as `http://homeassistant.local:8123`, at which any member
  may add a server on the household's network (AGT-019, AGT-028 to
  AGT-031, AGT-041, TSK-008, UX-029, ADR-0157).
- Migration notes: the household's servers of an alpha installation are
  not converted, and the API's `/tenant/mcp-servers` and the servers of
  tool permissions are gone, as alpha releases promise nothing (ADR-0153,
  ADR-0156). Each member adds again the servers they use.
- Upgrades from every release, from the first one on: any release updates
  to any later one with `docker compose pull` and `up`, skipping the
  releases between them; `migrate` applies every pending revision in one
  transaction and refuses a database that another version migrated; the
  answers an update interrupted end as failed instead of answering
  forever; and a backup of an earlier release restores into a later one.
  Each release keeps a released database in `tests/upgrades/`, which CI
  upgrades and compares with a fresh one, and CI upgrades the latest
  release's installation (OPS-005, ADR-0155).
- A schema ready to freeze at the first release (ADR-0156): the database
  uses PostgreSQL's builtin `C.UTF-8` locale, which an update of its image
  never changes, and lists of names sort as people read them; stored
  secrets start with the byte of their format; the application version of
  durable runs follows the release. Migration notes: set the installation
  up again (`docker compose down --volumes`): the new locale is chosen only
  when the database is created, and the keys of connections and MCP
  services stored before lack their format byte.
- A promise to the API's clients from the first release on: the API
  changes within `/v1` only by additions, what is replaced stays as
  deprecated until a new major version, and each release keeps its
  contract in `specs/contracts/released/`, which CI compares every change
  with (API-005, ADR-0153). The release check refuses a release without
  it.
- Signing in through the household's identity provider: the instance
  administrator sets an OpenID Connect provider, such as Authelia or
  Keycloak, with `SIBILLO_OIDC_ISSUER`, `SIBILLO_OIDC_CLIENT_ID`,
  `SIBILLO_OIDC_CLIENT_SECRET` and `SIBILLO_OIDC_NAME`; each person links
  their account to their identity there in **Settings**, then **Security**,
  and then signs in with it, without the password (AUTH-003, AUTH-015,
  UX-050, ADR-0152). No account is created at a sign-in, and a new initial
  password removes the link. Migration notes: the database must be
  recreated (migration 0001 changed).
- Device events: scripts on a device run `sibillo-device emit` with a
  description and optional data; the device queues them while offline,
  the instance records them, fires the tasks with a trigger on that
  device's events, and shows each device's latest events in its settings
  (DEV-010, DEV-015, DEV-016, UX-049, ADR-0150). The device service
  0.2.0 brings `emit`; installing it creates the group `sibillo-emit`,
  whose members may emit. Migration notes: the database must be recreated
  (migration 0001 changed).
- Members in the settings: a household's admins add members, change their
  role, disable them, give a new initial password and delete a disabled
  account with everything of its user (AUTH-013, AUTH-014, UX-044,
  ADR-0144).
- Budgets per member: a cost limit on remote models and a token limit on
  local ones, per day, week or month, checked before each model request,
  with each member's usage over time for them and their admins (MOD-004,
  MOD-021, UX-045, ADR-0145). Migration notes: the database must be
  recreated (migration 0001 changed).
- Project foundation: vision, governance, contribution rules, security policy.
- Specifications: glossary, threat model, architecture decision records
  ADR-0001 to ADR-0020, draft requirements for phases 0–3.
- Repository governance checks: spec linting, pull request path policy, DCO
  sign-off verification.
