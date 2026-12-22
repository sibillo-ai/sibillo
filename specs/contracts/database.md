# Database contract

The PostgreSQL schema for phase 0. The schema is a contract (ADR-0003): it
changes only through `spec/*` pull requests, and migrations in `migrations/`
implement it. Background: ADR-0009, ADR-0025, ADR-0031, ADR-0033, ADR-0034,
ADR-0037, ADR-0042, ADR-0046, ADR-0047, ADR-0048, ADR-0049, ADR-0051,
ADR-0052, ADR-0068, ADR-0069, ADR-0071, ADR-0073, ADR-0094, ADR-0099, ADR-0100,
ADR-0106, ADR-0152, ADR-0155, ADR-0156.

## Roles

| Role | Used by | Properties |
|---|---|---|
| `sibillo_owner` | Migrations, and the pre-authentication functions it owns | Owns every table and function. Never used by running services to connect. |
| `sibillo_app` | API and worker | `NOSUPERUSER`, `NOBYPASSRLS`, `NOCREATEDB`, `NOCREATEROLE`; owns nothing; granted only the privileges listed below (TEN-004). |

Every table below has row-level security **enabled and forced** (TEN-003),
including tables that are not tenant-scoped, so that no table is readable by
`sibillo_app` without an explicit policy. Forced row-level security applies to the
table owner too: `sibillo_owner` reaches rows only through the owner policies of
the pre-authentication functions. The policies of each table below are
created `TO sibillo_app`.

## Initialization

The schema targets PostgreSQL 17. Roles and the database are created once per
instance, before any migration, by a superuser: by the deployment's database
initialization and by the test harness ([test-harness.md](test-harness.md)).
Migrations never create roles, and the superuser is not used afterwards.

```sql
CREATE ROLE sibillo_owner LOGIN PASSWORD '...'
  NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
CREATE ROLE sibillo_app LOGIN PASSWORD '...'
  NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE DATABASE sibillo OWNER sibillo_owner TEMPLATE template0 ENCODING 'UTF8'
  LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8' LOCALE 'C.UTF-8';
REVOKE ALL ON DATABASE sibillo FROM PUBLIC;
GRANT CONNECT ON DATABASE sibillo TO sibillo_app;
```

Migrations, run as `sibillo_owner`, create every schema object and grant
`sibillo_app` exactly the privileges this contract lists.

The database's collation is the `builtin` provider's `C.UTF-8`, which never
changes with the image's operating system, so that no index on text needs
rebuilding after an update (ADR-0156). It compares and orders by code
point, with Unicode case mapping for `lower()` and patterns. Lists that
people read in order of name sort at query time with `COLLATE "und-x-icu"`;
no index or constraint uses a collation other than the database's. The two
roles and the database's settings are those of the first release: a change
that needs a superuser after it comes with an ADR that keeps upgrades
automatic.

## Request context

At the start of every transaction, after authentication, the server sets
transaction-local settings derived only from the authenticated identity
(TEN-005):

| Setting | Value |
|---|---|
| `app.tenant_id` | Tenant of the authenticated user (UUID) |
| `app.user_id` | Authenticated user (UUID) |
| `app.role` | `member` or `tenant_admin` |
| `app.instance_admin` | `true` or `false` |

They are set with `set_config(name, value, true)`, so they vanish at the end
of the transaction. Policies read them with `current_setting(name, true)`;
when a setting is missing, the comparison is `NULL` and the policy denies
access.

Helper functions used in the policies below, all `STABLE`:

```sql
app_tenant_id()      -> current_setting('app.tenant_id', true)::uuid
app_user_id()        -> current_setting('app.user_id', true)::uuid
app_is_tenant_admin() -> current_setting('app.role', true) = 'tenant_admin'
app_is_instance_admin() -> current_setting('app.instance_admin', true) = 'true'
```

## Pre-authentication functions

Login and token verification happen before any context exists. Instead of
weakening policies, `sibillo_app` may call exactly these `SECURITY DEFINER`
functions, owned by `sibillo_owner`, with a fixed `search_path`. They return the
minimum needed and nothing else.

| Function | Returns | Purpose |
|---|---|---|
| `auth_find_login(username text)` | `user_id, tenant_id, password_hash, role, instance_admin, disabled` | Password verification (AUTH-001); matches the username ignoring case |
| `auth_find_session(token_hash bytea)` | `session_id, user_id, tenant_id, role, instance_admin, password_change_required, expires_at, revoked` | Token verification on every request (AUTH-004); no row for a session of a disabled account (AUTH-009, ADR-0105), nor for a paired device (DEV-001, ADR-0148) |
| `auth_find_device(token_hash bytea)` | `session_id, user_id, tenant_id, role, instance_admin, revoked` | A device credential on the device connection (DEV-001, DEV-011, ADR-0148): only a device session of kind `sibillo-device`, of an account that is not disabled |
| `device_pairing_start(code_hash bytea, poll_hash bytea, hostname text, os text, version text, source inet, protocol integer)` | `allowed boolean, retry_after_seconds integer, expires_at timestamptz` | A device service asks for a pairing code (DEV-001): refused when 10 pairings were started from `source` in the hour before; else records the pairing, valid for ten minutes. Deletes pairings that expired more than a day earlier |
| `device_pairing_find(code_hash bytea)` | `allowed boolean, retry_after_seconds integer, found boolean, hostname, os, version, source, requested_at, expires_at` | A signed-in user looks a code up (DEV-001, UX-047): refused when the request context's user had 10 failed lookups or confirmations in the 10 minutes before; a code that is unknown, expired or confirmed is a failure, and recorded |
| `device_pairing_confirm(code_hash bytea, session_id uuid)` | `allowed boolean, retry_after_seconds integer, confirmed boolean` | Ties the pending pairing with that code to the device session `session_id`, of kind `sibillo-device`, of the request context's user; limited and recorded like `device_pairing_find` |
| `device_pairing_claim(poll_hash bytea, token_hash bytea)` | `status text, session_id uuid, device_name text`, or no row | A device service polls (DEV-001): `pending` while the pairing waits; once confirmed, and within ten minutes of the confirmation, sets the device session's `token_hash`, marks the pairing claimed and answers `claimed`, once; no row otherwise |
| `auth_touch_session(session_id uuid)` | — | Sets `last_used_at` to now and `expires_at` to 90 days later, for a session that is neither revoked nor expired (ADR-0049) |
| `auth_record_login_attempt(username text, source inet, success boolean)` | `allowed boolean, retry_after_seconds integer` | Rate limiting (AUTH-006), by the rules below |
| `auth_check_login_attempt(username text, source inet)` | `allowed boolean, retry_after_seconds integer` | Whether an attempt would be refused now, by the same rules, recording and deleting nothing; called before a password is checked (AUTH-006, ADR-0118) |
| `default_model_configured()` | `boolean` | Whether any tenant has a default model, for `/health` before any sign-in (OPS-002, ADR-0054, ADR-0069) |
| `expired_temporary_conversations(hours integer)` | `conversation_id, tenant_id, owner_id` for every temporary conversation whose `updated_at` is more than `hours` hours ago and that has no `queued` or `running` run | Deletion of temporary conversations (CNV-011, ADR-0082): only identifiers, so the worker can delete each one under its owner's request context |
| `expired_approvals()` | `conversation_id, tenant_id, owner_id` for every conversation whose `approvals_expire_at` has passed and that has no `queued` or `running` run | Expiry of approval requests (AGT-007, ADR-0090): only identifiers, so the worker can deny them under the owner's request context |
| `abandoned_runs(hours integer)` | `run_id, tenant_id, owner_id` for every run `queued` or `running` created more than `hours` hours ago, or cancelled without `finished_at` that long ago | Failing runs a crash left active, so that backups and the conversation go on (OPS-006, ADR-0130): only identifiers, so the worker fails each under its owner's request context |
| `active_runs(run_ids uuid[])` | `run_id, tenant_id, owner_id` for every run among `run_ids` that is `queued` or `running`, or cancelled without `finished_at` | Ending the runs whose workflows an update interrupted (OPS-005, ADR-0155): only identifiers, so the worker ends each under its owner's request context |
| `retention_expired_runs(days integer)` | `run_id` for every run whose `finished_at` is more than `days` days ago | Retention of durable workflows (TEN-009, ADR-0052): only identifiers, so the worker can delete their workflows across tenants |
| `auth_take_sign_in(token_hash bytea)` | `user_id, tenant_id, username, role, instance_admin, disabled, challenge, expires_at`, or no row | The passkey step of a sign-in (AUTH-010, ADR-0094): deletes the `sign_in` challenge with that token hash and returns it with its user, so that a token is used once whatever the outcome; also deletes every expired challenge |
| `auth_start_identity_sign_in(purpose text, state_hash bytea, browser_hash bytea, code_verifier text, nonce text, source inet)` | `allowed boolean, retry_after_seconds integer, expires_at timestamptz` | Starts a sign-in through the identity provider (AUTH-003, AUTH-015, ADR-0152): refused when 20 sign-ins were started from `source` in the 10 minutes before; else records it, valid for 10 minutes. A `link` is recorded for the request context's user, and raises `insufficient_privilege` without one; a `sign_in` for no user. Deletes every expired sign-in |
| `auth_take_identity_sign_in(state_hash bytea)` | `purpose, tenant_id, user_id, browser_hash, code_verifier, nonce, expires_at`, or no row | Completes one: deletes the sign-in with that state hash and returns it, so that a state is used once whatever the outcome; also deletes every expired sign-in |
| `auth_find_identity(issuer text, subject text)` | `user_id, tenant_id, username, role, instance_admin, disabled`, or no row | The account a linked identity signs in to (AUTH-003): exact matches of both |
| `due_task_triggers()` | `trigger_id, task_id, tenant_id, owner_id, work` for every trigger with work due, of a task that is not paused and whose owner's account is not disabled: `fire` for a schedule whose `next_fire_at` has passed, `poll` for an `mcp_event` trigger polled whose `next_poll_at` has passed, `renew` for an `mcp_event` trigger delivered by webhook whose `refresh_before` is less than 10 minutes away; `mcp_event` triggers only in a tenant that allows remote MCP servers (`tenant_mcp_settings`, AGT-029) | Firing schedules and following event subscriptions (TSK-003, TSK-008, ADR-0106): only identifiers, so the worker does the work under the owner's request context |
| `waiting_task_firings()` | `firing_id, task_id, tenant_id, owner_id` for the oldest `waiting` firing of every task that has no `running` firing and whose owner's account is not disabled | Starting firings that wait their turn (TSK-009), as a sweep behind the worker's own start of the next firing when one ends |
| `find_webhook_trigger(token_hash bytea)` | `trigger_id, task_id, tenant_id, owner_id, paused`, or no row | A request to a webhook trigger (TSK-007): the trigger whose `token_hash` it is, of a user whose account is not disabled |
| `find_event_subscription(trigger_id uuid)` | `task_id, tenant_id, owner_id, paused, secret_ciphertext`, or no row | A delivery of MCP events by webhook (TSK-008): the `mcp_event` trigger delivered by webhook with that ID, of a user whose account is not disabled, in a tenant that allows remote MCP servers (AGT-029), with its encrypted secret to check the signature |
| `bootstrap_instance(tenant_name text, username text, display_name text, password_hash text)` | `tenant_id, user_id` | Creates the first tenant and its first user, who is instance admin and tenant admin; fails if any user exists (AUTH-007). Executable only by `sibillo_owner`, run by the setup command |
| `remove_passkeys(username text)` | `integer`, the number removed | Deletes every passkey of the user with that username, ignoring case, and fails when there is none such user (AUTH-010, ADR-0094). Executable only by `sibillo_owner`, run by the `remove-passkeys` command |

Rate limiting (ADR-0047): `auth_record_login_attempt` is called once per
login attempt, after the password is verified, with its outcome. It counts
the failed attempts recorded in the 15 minutes before the call. The attempt
is refused when 5 of them are for the same username, ignoring case, or 20 are
from the same source address. A refused attempt is not recorded, and the
server answers it the same whether or not the password was right; an allowed
attempt is recorded with its outcome. When refused, `retry_after_seconds` is
the time, rounded up to whole seconds, until the oldest failure counted toward
a reached limit leaves the window (the longer, when both are reached); when
allowed, it is 0. Each call deletes attempts older than the window.

Before verifying a password, the server calls `auth_check_login_attempt`
with the same username and source. It answers as `auth_record_login_attempt`
would for that attempt, but records and deletes nothing. When it refuses,
the password is not verified and the attempt is answered as refused
(ADR-0118).

The passkey step of a sign-in calls `auth_record_login_attempt` too, after
`auth_take_sign_in` and the check of the assertion, with the sign-in's
username, or an empty username when the token is unknown, so that it counts
only for the source address. Checking the password to register or remove a
passkey calls it with the user's own username (ADR-0094).

A sign-in through the identity provider calls `auth_check_login_attempt`
with an empty username before it starts, and `auth_record_login_attempt`
with an empty username when its completion fails, or finds no account or a
disabled one, and with the account's username when it succeeds. Checking
the password to link or unlink an identity calls them with the user's own
username, as for passkeys (ADR-0152).

These functions run as `sibillo_owner`, which forced row-level security does not
exempt. They work through **owner policies**, created `TO sibillo_owner`, and
these are the only policies for that role:

| Table | Operations for `sibillo_owner` | Used by |
|---|---|---|
| `tenants` | `SELECT`, `INSERT` | `bootstrap_instance` |
| `users` | `SELECT`, `INSERT`, `DELETE` | `auth_find_login`, `auth_find_session`, `auth_take_sign_in`, `auth_find_identity`, `bootstrap_instance`, `remove_passkeys`, the task functions, for the account's state, and the administration functions; `DELETE` only by `delete_account` |
| `device_sessions` | `SELECT`, `UPDATE` | `auth_find_session`, `auth_find_device`, `auth_touch_session`, `revoke_sessions_of_user`, `device_pairing_confirm`, `device_pairing_claim` |
| `device_pairings` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` | the `device_pairing_*` functions |
| `pairing_attempts` | `SELECT`, `INSERT`, `DELETE` | `device_pairing_find`, `device_pairing_confirm`, which also delete rows older than the window |
| `notification_subscriptions` | `SELECT`, `DELETE` | `revoke_sessions_of_user`, as a password is reset (AUTH-013) |
| `usage_ledger` | `SELECT` | `usage_of_user` |
| `login_attempts` | `SELECT`, `INSERT`, `DELETE` | `auth_record_login_attempt`, which also deletes rows older than the rate-limit window, and `auth_check_login_attempt`, which only reads |
| `passkey_challenges` | `SELECT`, `DELETE` | `auth_take_sign_in` |
| `passkeys` | `SELECT`, `DELETE` | `remove_passkeys` |
| `identity_sign_ins` | `SELECT`, `INSERT`, `DELETE` | `auth_start_identity_sign_in`, `auth_take_identity_sign_in` |
| `linked_identities` | `SELECT` | `auth_find_identity` |
| `runs` | `SELECT` | `active_runs`, `retention_expired_runs`, `expired_temporary_conversations`, `expired_approvals`, `account_storage` |
| `conversations` | `SELECT` | `expired_temporary_conversations`, `expired_approvals`, `account_storage` |
| `connections` | `SELECT` | `default_model_configured` |
| `tasks` | `SELECT` | `due_task_triggers`, `waiting_task_firings`, `find_webhook_trigger`, `find_event_subscription` |
| `task_triggers` | `SELECT` | `due_task_triggers`, `find_webhook_trigger`, `find_event_subscription` |
| `task_firings` | `SELECT` | `waiting_task_firings`, `account_storage` |
| `tenant_mcp_settings` | `SELECT` | `due_task_triggers`, `find_event_subscription`, whether the tenant allows remote MCP servers (AGT-029) |

A webhook trigger's token, and a delivery's signature with its
subscription's secret, authenticate a request as that trigger: once
`find_webhook_trigger` or `find_event_subscription` found it, the API sets the
request context of the task's owner, with the role `member`, to record the
firing (or count it as skipped), and does nothing else under it (ADR-0106).

Owner policies have no condition (`USING (true)`): `sibillo_owner` is never used
by running services, so they open these tables only to the code of the
`SECURITY DEFINER` functions of this contract and to migrations.

## Administration functions

What a tenant admin does with another user's private rows goes through
these `SECURITY DEFINER` functions, owned by `sibillo_owner`, with a fixed
`search_path`, which `sibillo_app` may call. Each checks the request context
itself, and raises `insufficient_privilege` when it does not allow the
call, or `no_data_found` when the tenant has no such user (ADR-0144,
ADR-0145). They work through the owner policies above.

| Function | Returns | Allowed when | Purpose |
|---|---|---|---|
| `usage_of_user(user_id uuid, time_zone text)` | `day date, provider text, model text, price_source text, currency text, cost numeric, input_tokens bigint, output_tokens bigint, requests bigint`: the user's ledger entries summed per day in `time_zone`, provider, model, price source and currency; `cost` and `currency` null for entries whose price is unknown | the caller is the user, or a tenant admin of their tenant | Usage over time (MOD-021): only sums per day, never an entry, a conversation or a run |
| `account_storage(user_id uuid)` | `kind text, id uuid`: a row of kind `conversation` for each of the user's conversations, `run` for each of their runs and `firing` for each of their task firings | the caller is a tenant admin of the user's tenant, the account is disabled, not the caller's and not an instance admin's; raises `object_in_use` while a run of the user is `queued` or `running` | Account deletion (AUTH-014): the identifiers of the workspaces and the durable workflows to delete before the rows |
| `delete_account(user_id uuid)` | — | as `account_storage` | Account deletion (AUTH-014): deletes the user's row; every foreign key to `users` cascades, and foreign key actions are not subject to row-level security, so every row of the user goes with it in the same statement |

## Tables

Conventions: identifiers are `uuid` (version 7); timestamps are
`timestamptz`; every foreign key to a tenant-scoped row also includes
`tenant_id`, so that a row can never reference another tenant's data; every
foreign key from a private table to another private table also includes the
owner column, so that a row can never be attached to another user's data. A
foreign key that sets null on delete lists the column it sets
(`ON DELETE SET NULL (column)`), so that the tenant and owner columns keep
their values.

**Stored secrets** (MOD-002, ADR-0051, ADR-0099, ADR-0156) are the byte
`0x01`, a 12-byte random nonce, and the AES-256-GCM ciphertext with its
tag, under the key of `SIBILLO_SECRET_KEY`, with the associated data each
column names. Decryption refuses another first byte. A new key or algorithm
takes a new first byte, which the application reads beside the earlier
ones; migrations never decrypt.

**Stored names** outlive releases (ADR-0156): the names of `ToolName`
(`conversations.disabled_tools` and `allowed_tools`,
`user_settings.disabled_tools`, `tasks.disabled_tools`, `task_grants.tool`,
`tool_permissions.subject`, `audit_events.tool`), the capability classes
(`tool_permissions.subject`), the error codes (`error_code` columns), the
values of every column whose notes list them, and the keys of the JSON
documents Sibillo writes (`conversation_plans.items`, `device_calls`,
`device_events.outcomes`, `device_sessions.device_status`, `mcp_servers.oauth`,
the `listed` and `accepted` documents of `mcp_server_tools` and
`mcp_server_events`, `task_grants.arguments`, `task_triggers.event_arguments`,
`task_firings.event`). They are added, never renamed nor given another
meaning: a name that must go keeps being read, or a revision converts every
column that holds it.

**Pydantic AI's documents** (ADR-0031, ADR-0156):
`conversation_messages.message`, `compaction_checkpoints.messages`,
`delegations.messages` and `conversations.pending_interrupts` are written
by the framework's serialization and read
by every later release. If their serialization must change, the
application converts on read, from the document's shape.

### `tenants`

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `name` | text | not null, unique |
| `created_at` | timestamptz | not null |

Policies: `SELECT` where `id = app_tenant_id()` or `app_is_instance_admin()`;
`INSERT` when `app_is_instance_admin()`. No `UPDATE` or `DELETE` in phase 0.

### `users`

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id` | uuid | not null, references `tenants` |
| `username` | text | not null, unique across the instance ignoring case |
| `display_name` | text | not null |
| `password_hash` | text | not null; Argon2id encoded hash (AUTH-001) |
| `role` | text | `member` or `tenant_admin` |
| `instance_admin` | boolean | not null, default false |
| `created_at` | timestamptz | not null |
| `disabled_at` | timestamptz | null while active |
| `password_change_required` | boolean | not null, default false; true while the password is an initial password (AUTH-012, ADR-0105) |

Policies:
- `SELECT` where `tenant_id = app_tenant_id()`.
- `INSERT` where `password_change_required` and ((`tenant_id =
  app_tenant_id()` and `app_is_tenant_admin()` and not `instance_admin`) or
  `app_is_instance_admin()`) (to create a new tenant's first admin). Only an
  instance admin creates instance admins (AUTH-008). Every account created
  through the application has an initial password (AUTH-012).
- `UPDATE` where `tenant_id = app_tenant_id()` and (`id = app_user_id()` or
  `app_is_tenant_admin()`).

Column privileges: `sibillo_app` cannot `SELECT` `password_hash`; only
`auth_find_login` reads it. `sibillo_app` may `UPDATE` only `display_name`,
`password_hash`, `password_change_required`, `role` and `disabled_at`;
identifiers, `username` and `instance_admin` never change through the
application.

Changing `role` or `disabled_at` requires `app_is_tenant_admin()`, so that
users cannot promote themselves or re-enable their account, and of an
instance admin's row also `app_is_instance_admin()` (AUTH-008). Changing
`password_hash` or `password_change_required` requires `id = app_user_id()`,
so that only the user chooses their password, or `app_is_tenant_admin()`
with a new `password_hash` and the new row's `password_change_required`
true, so that a tenant admin gives only a new initial password, and of an
instance admin's row also `app_is_instance_admin()` (AUTH-011, AUTH-013).
Nobody sets `password_change_required` from false to true without a new
`password_hash`, and the user themself never does (AUTH-012, ADR-0105,
ADR-0144). Row-level security cannot compare a row's old and new values, so
a `BEFORE UPDATE` trigger on `users` enforces these rules.

Disabling an account, and giving it a new initial password, end its
sessions (AUTH-009, AUTH-013, ADR-0048, ADR-0144). When `disabled_at`
changes from null to a value, or `password_hash` changes in a row whose new
`password_change_required` is true, an `AFTER UPDATE` trigger on `users`
sets `revoked_at` to the current time on every session of that user that is
not yet revoked, in the same transaction; for a new initial password it also
deletes the user's notification subscriptions. Its function,
`revoke_sessions_of_user()`, is `SECURITY DEFINER`, owned by
`sibillo_owner`, with a fixed `search_path`, and not executable by `sibillo_app`; it
changes `device_sessions` and `notification_subscriptions` through the owner
policies. Re-enabling an account leaves its sessions revoked.

Every foreign key that references `users` deletes on cascade, so that
`delete_account` removes every row of the user (AUTH-014, ADR-0144).

### `device_sessions` (private)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id` | uuid | not null |
| `user_id` | uuid | not null; (`tenant_id`, `user_id`) references `users` |
| `token_hash` | bytea | not null, unique; SHA-256 of the token (AUTH-004) |
| `device_name` | text | not null |
| `created_at` | timestamptz | not null |
| `last_used_at` | timestamptz | not null |
| `expires_at` | timestamptz | not null; 90 days after the last use (ADR-0049); `infinity` for a paired device (ADR-0148) |
| `revoked_at` | timestamptz | null while valid |
| `kind` | text | not null, default `sibillo-web`; `sibillo-web` for a sign-in of the web app, `sibillo-device` for a paired device, whose token is its device credential (DEV-001, ADR-0148) |
| `needs_update` | text | `device` or `instance` while the device's latest handshake was refused for its protocol version, else null (DEV-014) |
| `device_status` | jsonb | the latest device status the web app reported over its device connection (DEV-006, ADR-0147); null until it first connects |
| `status_at` | timestamptz | when `device_status` was reported |
| `device_tools` | text[] | not null, default `{}`; the tools of its kind that Sibillo defines and that the device listed on its latest device connection (DEV-004, ADR-0147) |
| `event_cursor` | text | the cursor of the last answer to `events/poll` the instance recorded, which acknowledged the device events up to it (DEV-010, ADR-0150); null before the first |

Policies: all operations where `tenant_id = app_tenant_id()` and
`user_id = app_user_id()`. `INSERT` at login happens after the context is set
from the verified credentials. A device session of the web app is a
connected device (DEV-008): `device_name` is its name, which its user may
change. A paired device is a device session of kind `sibillo-device`,
inserted by the API as its user confirms the pairing code, with a token hash
of a random value that no one knows until `device_pairing_claim` sets the
hash of its device credential; it is not a sign-in.

### `device_connections` (private)

The device connections of a user's connected devices (DEV-002, ADR-0147).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `user_id` | uuid | as in `device_sessions` |
| `session_id` | uuid | not null; the device; (`tenant_id`, `user_id`, `session_id`) references `device_sessions` on delete cascade; indexed |
| `opened_at` | timestamptz | not null; when the connection was authenticated |
| `seen_at` | timestamptz | not null; refreshed with every device status, and at least every minute while the connection is open |
| `closed_at` | timestamptz | null while open; a connection whose `seen_at` is more than two minutes old counts as closed at `seen_at` |

A device is online while it has a connection that is open and does not count
as closed; it was last seen at the latest `seen_at` of its connections. When
a device connects, the API deletes the connections of its user closed more
than 30 days earlier.

### `device_calls` (private)

The device calls of a user's runs (DEV-005, ADR-0147).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | as in `runs` |
| `conversation_id` | uuid | not null; (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete cascade; indexed |
| `run_id` | uuid | not null; the run the call interrupted; (`tenant_id`, `owner_id`, `conversation_id`, `run_id`) references `runs` on delete cascade |
| `tool_call_id` | text | not null; unique with `run_id`; the interrupt's ID is `dev-` followed by it |
| `session_id` | uuid | not null; the device the call names; (`tenant_id`, `owner_id`, `session_id`) references `device_sessions` (`tenant_id`, `user_id`, `id`) on delete cascade; indexed with `status` |
| `tool` | text | not null; a tool of the device's kind, as Sibillo defines it (DEV-004) |
| `arguments` | jsonb | not null; the call's arguments, as approved |
| `status` | text | `pending`, `answered` or `given_up` |
| `sent_connection_id` | uuid | the connection the call was last sent on; (`tenant_id`, `owner_id`, `sent_connection_id`) references `device_connections` (`tenant_id`, `user_id`, `id`) on delete set null (`sent_connection_id`); a call is sent at most once per connection |
| `result` | jsonb | what the model receives, built by the server from the device's checked and bounded result; null until answered |
| `created_at`, `answered_at` | timestamptz | `created_at` not null |

### `device_events` (private)

The device events a paired device delivered (DEV-010, DEV-016, ADR-0150).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null |
| `session_id` | uuid | not null; the device; (`tenant_id`, `owner_id`, `session_id`) references `device_sessions` (`tenant_id`, `user_id`, `id`) on delete cascade |
| `event_id` | text | not null; the event's ID on the device; unique with `session_id` |
| `description` | text | not null; at most 200 characters |
| `data` | text | not null; at most 64 KiB |
| `account` | text | not null; the account that emitted it, at most 64 characters |
| `emitted_at` | timestamptz | not null; when the device says it was emitted |
| `received_at` | timestamptz | not null; when the instance recorded it; indexed with `session_id` |
| `outcomes` | jsonb | not null; for each task with a trigger on the device's events, `{task_id, outcome}`, where `outcome` is `fired`, `paused` or `over_limit`; empty when no task listens |

The API process holding the device connection inserts the events of an
answer to `events/poll`, their firings (`task_firings`) and the device's new
`event_cursor` in one transaction, with `ON CONFLICT DO NOTHING` on
(`session_id`, `event_id`). It then deletes the device's events received
more than 30 days earlier, and all but its latest 100.

### `notification_subscriptions` (private)

The Web Push subscription of a device session (UX-004, ADR-0101).

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` |
| `device_session_id` | uuid | primary key; (`tenant_id`, `owner_id`, `device_session_id`) references `device_sessions` (`tenant_id`, `user_id`, `id`) on delete cascade |
| `endpoint` | text | not null; an `https` URL on a push service of ADR-0101 |
| `p256dh` | text | not null; the browser's public key, base64url |
| `auth` | text | not null; the browser's authentication secret, base64url |
| `created_at` | timestamptz | not null |

A subscription is used only while its device session is valid (ADR-0101).

### `login_attempts`

| Column | Type | Notes |
|---|---|---|
| `id` | bigint | identity |
| `username` | text | as submitted; compared ignoring case |
| `source` | inet | client address |
| `success` | boolean | not null |
| `created_at` | timestamptz | not null |

No policies for `sibillo_app`: accessed only through
`auth_record_login_attempt`. Rows older than the rate-limit window are deleted.

### `device_pairings`

The pairings device services asked for (DEV-001, ADR-0148). Not private: a
pairing has no user until it is confirmed.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `code_hash` | bytea | not null, unique; SHA-256 of the pairing code, without its dash |
| `poll_hash` | bytea | not null, unique; SHA-256 of the poll token |
| `hostname`, `os`, `version` | text | not null; as the device gave them, untrusted |
| `source` | inet | the address the request came from |
| `protocol` | integer | not null; the device protocol version agreed (DEV-014) |
| `requested_at`, `expires_at` | timestamptz | not null; `expires_at` ten minutes after `requested_at` |
| `tenant_id`, `user_id`, `session_id` | uuid | null until confirmed; the paired device, (`tenant_id`, `user_id`, `session_id`) references `device_sessions` on delete cascade |
| `confirmed_at`, `claimed_at` | timestamptz | null until confirmed, and claimed |

No policies for `sibillo_app`: accessed only through the `device_pairing_*`
functions.

### `pairing_attempts`

| Column | Type | Notes |
|---|---|---|
| `id` | bigint | identity |
| `tenant_id`, `user_id` | uuid | not null; the user who looked a code up |
| `created_at` | timestamptz | not null |

The failed lookups and confirmations of pairing codes (DEV-001). No policies
for `sibillo_app`: accessed only through `device_pairing_find` and
`device_pairing_confirm`. Rows older than 10 minutes are deleted.

### `passkeys`

The passkeys of each user (AUTH-010, ADR-0094).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `user_id` | uuid | not null; (`tenant_id`, `user_id`) references `users` on delete cascade |
| `credential_id` | bytea | not null, unique across the instance |
| `public_key` | bytea | not null; the COSE public key |
| `sign_count` | bigint | not null; the last signature counter |
| `transports` | text[] | not null, default empty; as the device reported them |
| `name` | text | not null; given by the user, 1 to 100 characters |
| `created_at` | timestamptz | not null |
| `last_used_at` | timestamptz | null until the first sign-in with it |

Policies:
- `SELECT`, `DELETE` where `tenant_id = app_tenant_id()` and (`user_id =
  app_user_id()` or `app_is_tenant_admin()`): tenant admins count and remove
  a user's passkeys.
- `INSERT`, `UPDATE` where `tenant_id = app_tenant_id()` and `user_id =
  app_user_id()`. The passkey step of a sign-in sets the request context
  from the sign-in's user before reading the passkeys and updating
  `sign_count` and `last_used_at`.

### `passkey_challenges` (private)

WebAuthn challenges waiting for their answer, each valid for 5 minutes and
deleted when used (ADR-0094).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `user_id` | uuid | not null; (`tenant_id`, `user_id`) references `users` on delete cascade |
| `purpose` | text | `sign_in` or `registration` |
| `token_hash` | bytea | SHA-256 of the sign-in token; unique; not null exactly when `purpose` is `sign_in` |
| `challenge` | bytea | not null; 32 random bytes |
| `created_at` | timestamptz | not null |
| `expires_at` | timestamptz | not null; 5 minutes after `created_at` |

The `sign_in` row is inserted after the password is verified, with the
request context set from the verified credentials, like a device session.

### `linked_identities` (private)

The identity of the identity provider each user linked to their account
(AUTH-015, ADR-0152).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `user_id` | uuid | not null; (`tenant_id`, `user_id`) references `users` on delete cascade; `user_id` unique: one per account |
| `issuer` | text | not null; the issuer configured when it was linked |
| `subject` | text | not null; the ID token's `sub`, 1 to 255 characters; (`issuer`, `subject`) unique across the instance |
| `label` | text | not null; 1 to 255 characters, shown to the user and never compared |
| `created_at` | timestamptz | not null |
| `last_used_at` | timestamptz | null until the first sign-in with it |

Policies:
- `SELECT`, `DELETE` where `tenant_id = app_tenant_id()` and (`user_id =
  app_user_id()` or `app_is_tenant_admin()`): a new initial password removes
  the link of the account it is given to (AUTH-013).
- `INSERT`, `UPDATE` where `tenant_id = app_tenant_id()` and `user_id =
  app_user_id()`. A sign-in sets the request context from the account
  `auth_find_identity` found before updating `last_used_at`.

### `identity_sign_ins`

Sign-ins through the identity provider waiting for the redirect, each valid
for 10 minutes and deleted when used (AUTH-003, ADR-0152). Not private: a
sign-in has no user until it is completed.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `purpose` | text | `sign_in` or `link` |
| `tenant_id`, `user_id` | uuid | (`tenant_id`, `user_id`) references `users` on delete cascade; not null exactly when `purpose` is `link` |
| `state_hash` | bytea | not null, unique; SHA-256 of the `state` |
| `browser_hash` | bytea | not null; SHA-256 of the `__Host-sibillo_identity` cookie |
| `code_verifier` | text | not null; the PKCE code verifier |
| `nonce` | text | not null |
| `source` | inet | the address that started it |
| `created_at` | timestamptz | not null |
| `expires_at` | timestamptz | not null; 10 minutes after `created_at` |

No policies for `sibillo_app`: accessed only through
`auth_start_identity_sign_in` and `auth_take_identity_sign_in`.

### `folders` (private)

A user's groups of conversations (CNV-007, ADR-0073).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` |
| `name` | text | not null |
| `pinned_at` | timestamptz | when it was pinned; null when not pinned |
| `collapsed` | boolean | not null, default false |
| `created_at`, `updated_at` | timestamptz | not null |

### `conversations` (private)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key; also Pydantic AI's `conversation_id` (ADR-0031) |
| `tenant_id` | uuid | not null |
| `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` |
| `title` | text | not null; empty while untitled (ADR-0052), then named by its user or by its model (CNV-006); searched through a GIN index on its `simple` tsvector (CNV-009) |
| `active_run_id` | uuid | the last run of the active path (ADR-0037); null before the first run; (`tenant_id`, `owner_id`, `active_run_id`) references `runs` on delete set null (`active_run_id`) |
| `pending_interrupts` | jsonb | serialized `DeferredToolRequests` while an interrupt is pending: questions to the user, and approvals (ADR-0033, ADR-0083), with, for each approval, what the server showed the user: its reason and the scopes it offered (ADR-0090), and, for a request for internet access, the calls that wait for it (AGT-034, ADR-0113); else null |
| `approvals_expire_at` | timestamptz | 24 hours after the interrupt was stored while approvals are pending (AGT-007, ADR-0090); null when none is, also while questions alone are pending; indexed for the expiry job |
| `allowed_internet_access` | boolean | not null, default false; the conversation has internet access (AGT-034, ADR-0113): the web tools run and its sandbox has network; set when a resume answers a request for internet access with scope `conversation`, or when its user turns it on, at creation too (ADR-0115); cleared when its user withdraws it; not copied into a fork. Replaces `allowed_web_and_commands`, whose values it takes |
| `leftovers_untrusted` | boolean | not null, default false; a rewind deleted a run holding untrusted content, so the conversation's task list and workspace may carry it: every later run has untrusted content from its start (CNV-004, ADR-0123); set on a fork whose conversation is marked or has runs holding untrusted content (CNV-005); never cleared |
| `allowed_tools` | text[] | not null, default empty; the tools whose approval is lifted in this conversation (AGT-006), set the same way; not copied into a fork |
| `folder_id` | uuid | its folder, or null; (`tenant_id`, `owner_id`, `folder_id`) references `folders` on delete set null (`folder_id`) |
| `pinned_at` | timestamptz | when it was pinned; null when not pinned (CNV-008) |
| `forked_from_conversation_id`, `forked_from_run_id` | uuid | where a fork came from (CNV-005); (`tenant_id`, `owner_id`, `forked_from_conversation_id`) references `conversations` on delete set null (`forked_from_conversation_id`), indexed; the run is kept as an identifier, without a reference, so that a fork stays one when its original is gone |
| `last_message_at` | timestamptz | not null; its creation, then the time a run last added messages; the list's order (CNV-008) |
| `connection_id`, `model` | uuid, text | the model of the conversation (MOD-012): set from the tenant's default model on creation, or chosen by its user; both null when the tenant had no default model; (`tenant_id`, `connection_id`) references `connections` on delete set null (`connection_id`), so a removed connection leaves `model` without a connection and runs fail |
| `reasoning` | text | not null, default `on`; `off`, `on` or `deep` (CNV-013, ADR-0081) |
| `disabled_tools` | text[] | not null, default empty; the tools that are off, by the names of `ToolName` in the API contract, which the API alone checks (CNV-013, ADR-0087, ADR-0167) |
| `disabled_skills` | text[] | not null, default empty; the names of skills turned off in this conversation, built-in or the user's (AGT-017, ADR-0096); not copied from the user's settings, so that a skill turned on or added later is on; a name of no skill is ignored; copied into a fork |
| `disabled_servers` | uuid[] | not null, default empty; the remote MCP servers that are off (AGT-029, ADR-0099), without a reference: an ID of no server is ignored; copied from the user's settings on creation, and into a fork |
| `base_instructions`, `additional_instructions` | text | the conversation's own instructions; null to use the user's defaults (CNV-014) |
| `temporary` | boolean | not null, default false; set on creation and never changed (CNV-011, ADR-0082) |
| `task_id` | uuid | the task whose firing started it (TSK-002, ADR-0106); (`tenant_id`, `owner_id`, `task_id`) references `tasks` on delete set null (`task_id`); indexed; never set otherwise, and not copied into a fork |
| `task_name` | text | the task's name when it started the conversation, kept once the task is deleted; null when `task_id` was never set |
| `archived_at` | timestamptz | null when active |
| `created_at` | timestamptz | not null |
| `updated_at` | timestamptz | not null; updated when a run adds messages |

### `conversation_plans` (private)

The task list of a conversation (UX-009, ADR-0083); at most one row per
conversation, and none until the assistant writes one.

| Column | Type | Notes |
|---|---|---|
| `conversation_id` | uuid | primary key; (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete cascade |
| `tenant_id`, `owner_id` | uuid | not null |
| `items` | jsonb | not null; the steps, in order, each `{id, content, status, active_form}` as `Planning` writes them |
| `updated_at` | timestamptz | not null |

### `user_settings` (private)

A user's defaults for their conversations (CNV-013, CNV-014, ADR-0081); at
most one row per user, and none until they set one.

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `owner_id` | uuid | not null; primary key; (`tenant_id`, `owner_id`) references `users` |
| `connection_id`, `model` | uuid, text | the default model, both null when none; (`tenant_id`, `connection_id`) references `connections` on delete set null (`connection_id`), and a model without a connection is not offered |
| `reasoning` | text | `off`, `on` or `deep`; null when unset |
| `disabled_tools` | text[] | not null, default empty; as in `conversations` |
| `disabled_servers` | uuid[] | not null, default empty; as in `conversations` |
| `base_instructions`, `additional_instructions` | text | null when unset |
| `language` | text | the preferred language, a BCP 47 language tag of at most 35 characters that matches `^[a-z]{2,3}(-[A-Z][a-z]{3})?(-([A-Z]{2}|[0-9]{3}))?$`; null when unset (I18N-003, ADR-0103) |
| `memory_enabled` | boolean | not null, default true; whether memory is on for the user (MEM-006, ADR-0095); a user without a row has it on |
| `disabled_builtin_skills` | text[] | not null, default empty; the built-in skills the user turned off (AGT-024, ADR-0096) |
| `updated_at` | timestamptz | not null |

### `memory_items` (private)

A user's memory: the only copy of what the assistant remembers about them
(MEM-001 to MEM-008, ADR-0095).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` on delete cascade |
| `text` | text | not null; 1 to 500 characters, checked; a user's items hold at most 10,000 characters in all, checked by the application under a lock on the user's items |
| `origin` | text | not null; `user` when the user wrote or last saved it, `assistant` when a memory tool did |
| `untrusted` | boolean | not null; true only when a memory tool wrote it in a run with untrusted content (MEM-008); false whenever `origin` is `user`, checked |
| `conversation_id` | uuid | the conversation of the memory tool call that last wrote it; null when `origin` is `user`; an identifier without a reference, so that the item outlives its conversation |
| `created_at` | timestamptz | not null |
| `updated_at` | timestamptz | not null; when it was last written; index on (`tenant_id`, `owner_id`, `updated_at`) |

### `skills` (private)

A user's skills (AGT-017, AGT-025, ADR-0096). Built-in skills are not rows:
they come with the server's package.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` on delete cascade |
| `name` | text | not null; the name of its `SKILL.md`, by the Agent Skills rules; unique on (`tenant_id`, `owner_id`, `name`); never the name of a built-in skill, checked by the application |
| `description` | text | not null; the description of its `SKILL.md`, 1 to 1,024 characters, checked |
| `enabled` | boolean | not null, default true; whether the skill is on for the user |
| `origin` | text | not null; `user`, `upload`, `import` or `assistant`, checked |
| `source_url` | text | the URL it was imported from; not null exactly when `origin` is `import`, checked |
| `conversation_id` | uuid | the conversation of the `save_skill` call that last wrote it; not null exactly when `origin` is `assistant`, checked; an identifier without a reference, so that the skill outlives its conversation |
| `untrusted` | boolean | not null; true when uploaded, imported, or saved in a run with untrusted content, until the user marks it trusted (AGT-025) |
| `size_bytes` | bigint | not null; the sum of its files' sizes, at most 10 MiB, checked; a user's skills hold at most 100 skills and 100 MiB in all, checked by the application under a lock on the user's skills |
| `created_at` | timestamptz | not null |
| `updated_at` | timestamptz | not null; when its files last changed |

### `skill_files` (private)

The files of a user's skill, `SKILL.md` included; at most 200 per skill,
checked by the application.

| Column | Type | Notes |
|---|---|---|
| `skill_id` | uuid | not null; (`tenant_id`, `owner_id`, `skill_id`) references `skills` on delete cascade |
| `tenant_id`, `owner_id` | uuid | not null |
| `path` | text | not null; relative to the skill's folder, `/`-separated, without empty, `.` or `..` segments, at most 255 characters, checked; primary key (`skill_id`, `path`) |
| `content` | bytea | not null |
| `executable` | boolean | not null, default false; whether the sandbox sees it executable |

### `conversation_messages` (private)

The source of truth of a conversation: Pydantic AI messages, grouped by the
run that produced them (ADR-0031, ADR-0037). The history of a conversation is
the messages of its runs, from the first run, each run's messages in order.
History served to clients is a projection of these rows.

| Column | Type | Notes |
|---|---|---|
| `run_id` | uuid | (`tenant_id`, `owner_id`, `run_id`) references `runs` on delete cascade |
| `seq` | integer | position within the run, starting at 1, no gaps |
| `tenant_id`, `owner_id` | uuid | as in `conversations` |
| `conversation_id` | uuid | (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete cascade |
| `message` | jsonb | one `ModelMessage`, serialized with Pydantic AI's `ModelMessagesTypeAdapter`; a request is stored without its instructions, which each run builds anew (ADR-0081, ADR-0095) |
| `text` | text | not null, default empty; the text a person reads in it: the user's prompt or the assistant's answer, never tool calls or results (CNV-009) |
| `search` | tsvector | generated from `text` with the `simple` configuration, stored; GIN index (ADR-0073) |
| `created_at` | timestamptz | not null |

Primary key (`run_id`, `seq`).

### `compaction_checkpoints` (private)

The history a model receives in place of the conversation up to a run, once
it was compacted (AGT-016, ADR-0041). The stored messages never change.

| Column | Type | Notes |
|---|---|---|
| `run_id` | uuid | primary key; the run at which compaction happened; (`tenant_id`, `owner_id`, `run_id`) references `runs` on delete cascade |
| `tenant_id`, `owner_id` | uuid | as in `conversations` |
| `conversation_id` | uuid | not null; (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete cascade |
| `messages` | jsonb | the compacted `ModelMessage`s that replace the history up to the run |
| `created_at` | timestamptz | not null |

### `delegations` (private)

Each delegation of a run to a delegated run (AGT-035 to AGT-038, ADR-0136).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key; the delegated run's DBOS workflow ID, derived from `run_id` and `tool_call_id` (UUID version 5), so that a run started again after a crash finds it |
| `tenant_id`, `owner_id` | uuid | as in `runs` |
| `conversation_id` | uuid | not null; (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete cascade; indexed |
| `run_id` | uuid | not null; the delegating run; (`tenant_id`, `owner_id`, `conversation_id`, `run_id`) references `runs` on delete cascade |
| `tool_call_id` | text | not null; the call of `delegate`; unique with `run_id` |
| `brief` | text | not null |
| `status` | text | `queued`, `running`, `completed`, `failed` or `cancelled` |
| `error_code` | text | stable error code when failed (API-007) |
| `untrusted` | boolean | not null, default false; the delegated run held untrusted content: from its start, or at its end (AGT-037) |
| `report` | text | what the delegating run was given; null until the delegated run ends |
| `messages` | jsonb | not null, default `[]`; the delegated run's messages, without instructions, as `conversation_messages.message` keeps them |
| `created_at`, `started_at`, `finished_at` | timestamptz | `created_at` not null |

### `runs` (private)

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key; also Pydantic AI's `run_id` and the DBOS workflow ID (ADR-0034) |
| `tenant_id`, `owner_id` | uuid | as in `conversations` |
| `conversation_id` | uuid | not null; (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete cascade |
| `parent_run_id` | uuid | the run this run continues (ADR-0037); null for the first run; (`tenant_id`, `owner_id`, `parent_run_id`) references `runs` on delete cascade; indexed |
| `kind` | text | `message` (a new turn) or `resume` (answers to an interrupt, ADR-0033) |
| `turn_allows_internet_access` | boolean | not null, default false; the turn has internet access (AGT-034, ADR-0113): set on a resume run answering a request for internet access with scope `turn`, and copied from the parent by every resume run; cleared on the conversation's active run when its user turns internet access off (ADR-0115). Replaces `turn_allows_web_and_commands` |
| `turn_denied_internet_access` | boolean | not null, default false; internet access was denied in this turn, or its request expired, so later calls that need it are denied without asking (AGT-034): set on the resume run that carries the denial, and copied from the parent by every resume run |
| `task_grants` | boolean | not null, default false; the calls of the run follow its conversation's task's grants (TSK-004, ADR-0106): set on the run a firing starts, unless the task failed the check of TSK-005 at the firing, and copied from the parent by every resume run |
| `status` | text | `queued`, `running`, `interrupted`, `completed`, `failed`, `cancelled` |
| `error_code` | text | stable error code when failed (API-007) |
| `connection_id` | uuid | the connection that answered; (`tenant_id`, `connection_id`) references `connections` on delete set null (`connection_id`) |
| `model_provider`, `model_name` | text | set when known (MOD-005) |
| `last_event_seq` | integer | sequence number of the last event written to the run's stream |
| `created_at`, `started_at`, `finished_at` | timestamptz | `finished_at` of a cancelled run that had started is set when its workflow has ended, not when it is cancelled: until then a rewind or a deletion of its conversation waits (ADR-0132) |

Constraints:

- at most one run with status `queued` or `running` per conversation (partial
  unique index), in addition to the per-conversation queue partition of
  ADR-0034;
- a run's parent belongs to the same conversation;
- a run has at most one child, and a conversation at most one run without a
  parent, so its runs form one chain (ADR-0068); a run of kind `resume` has
  the interrupted run as parent.

### `run_followers` (private)

An open event stream of a run (UX-004, ADR-0101).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | as in `runs` |
| `run_id` | uuid | not null; (`tenant_id`, `owner_id`, `run_id`) references `runs` on delete cascade; indexed |
| `seen_at` | timestamptz | not null; when the stream opened, then refreshed at least every 10 seconds while it is open |

The API deletes the row when its stream closes.

### `usage_ledger` (private)

One entry per model request made by the model gateway (MOD-006, ADR-0042).
It never contains content.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | the user the request was made for; (`tenant_id`, `owner_id`) references `users` |
| `conversation_id` | uuid | null for requests outside a conversation; (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete set null (`conversation_id`) |
| `run_id` | uuid | null outside a run; (`tenant_id`, `owner_id`, `run_id`) references `runs` on delete set null (`run_id`) |
| `purpose` | text | `run`, `title`, `compaction`, `speech`, `memory`, `delegation` (a delegated run's request, with the delegating run's `run_id`, ADR-0136) `connection_test` (the request of a connection test, for the admin who asked, MOD-025) or `review` (a reviewing model's review of a call, for the user whose run made it, AGT-042) |
| `provider`, `model` | text | not null; the host of the connection's address and the model's name (MOD-005) |
| `input_tokens`, `cached_input_tokens`, `cache_write_tokens`, `output_tokens` | bigint | not null, default 0 |
| `cost` | numeric(20, 10) | null when the price is unknown |
| `currency` | text | ISO 4217 code, such as `USD`; null when `cost` is null |
| `price_source` | text | `provider`, `catalog`, `free` or `unknown` |
| `created_at` | timestamptz | not null; indexed with `owner_id` |

Totals per run, conversation, the last 24 hours and the last 30 days are computed from these rows (MOD-007, ADR-0073),
and so is the use of a budget's current period, under the user's own request
context (MOD-004, ADR-0145). Tenant admins see only sums per day, through
`usage_of_user` (MOD-021).

### `tool_permissions`

A tenant admin's settings of tools for each user (AGT-002, ADR-0090). No
row means the tool or class follows its approval default.

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `user_id` | uuid | not null; (`tenant_id`, `user_id`) references `users` |
| `subject_kind` | text | `tool` or `class` |
| `subject` | text | a name of `ToolName`, which the API alone checks (ADR-0167), or a `CapabilityClass` of the API contract |
| `setting` | text | `allow`, `ask` or `deny` |
| `updated_at` | timestamptz | not null |

Primary key (`tenant_id`, `user_id`, `subject_kind`, `subject`).

Policies:
- `SELECT` where `tenant_id = app_tenant_id()` and (`user_id = app_user_id()`
  or `app_is_tenant_admin()`): users read their own, so that runs and the
  tool switches apply them.
- `INSERT`, `UPDATE`, `DELETE` where `tenant_id = app_tenant_id()` and
  `app_is_tenant_admin()`.

### `egress_policies`

Data egress policies stricter than `any` (MOD-003, ADR-0091): the
tenant's, the one a tenant admin set for a user, and a user's own. No row
means `any`.

| Column | Type | Notes |
|---|---|---|
| `tenant_id` | uuid | not null, references `tenants` |
| `user_id` | uuid | null for the tenant's policy; (`tenant_id`, `user_id`) references `users` on delete cascade |
| `set_by` | text | not null; `admin`, or `user` for a user's own choice, which needs `user_id` |
| `policy` | text | not null; `local_only` |
| `updated_at` | timestamptz | not null |

Unique (`tenant_id`, `user_id`, `set_by`), with nulls not distinct.

Policies:
- `SELECT` where `tenant_id = app_tenant_id()` and (`user_id` is null or
  `user_id = app_user_id()` or (`set_by = 'admin'` and
  `app_is_tenant_admin()`)): every user reads the tenant's policy and
  their own, and tenant admins read what they set, never a user's own choice.
- `INSERT`, `UPDATE`, `DELETE` where `tenant_id = app_tenant_id()` and
  ((`set_by = 'admin'` and `app_is_tenant_admin()`) or (`set_by = 'user'`
  and `user_id = app_user_id()`)).

### `budgets`

A tenant admin's limits on one user's model requests (MOD-004, ADR-0145).
No row means no limit of that kind.

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `user_id` | uuid | not null; (`tenant_id`, `user_id`) references `users` on delete cascade |
| `kind` | text | `cost`, on requests to remote models, or `tokens`, on the input and output tokens of requests to local models |
| `amount` | numeric(20, 4) | not null, greater than 0, at most 1000000000000; an amount of `currency` for `cost`, a whole number of tokens for `tokens` |
| `currency` | text | ISO 4217 code for `cost`; null for `tokens` |
| `period` | text | `day`, `week` (from Monday) or `month` |
| `time_zone` | text | not null; the IANA name of the zone the period is counted in, at most 64 characters |
| `updated_at` | timestamptz | not null |

Primary key (`tenant_id`, `user_id`, `kind`).

Policies:
- `SELECT` where `tenant_id = app_tenant_id()` and (`user_id = app_user_id()`
  or `app_is_tenant_admin()`): users read their own, so that the model
  gateway checks it.
- `INSERT`, `UPDATE`, `DELETE` where `tenant_id = app_tenant_id()` and
  `app_is_tenant_admin()`.

### `audit_events` (private)

One entry per tool call (AGT-008, ADR-0090). It never contains content: no
arguments and no results. Entries outlive the conversation and its runs,
which they name only by identifier, without references, so that deleting or
rewinding a conversation keeps them; they are deleted with their user.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | the user the call acted for; (`tenant_id`, `owner_id`) references `users` on delete cascade |
| `conversation_id`, `run_id` | uuid | not null; identifiers only; for a call of a delegated run, `run_id` is the delegation's `id` (ADR-0136) |
| `tool_call_id` | text | not null; unique with `run_id`: the idempotency key of the call |
| `tool` | text | not null; the tool's name: one of `ToolName`, or a tool without a switch, such as `read_tool_result` |
| `outcome` | text | `not_needed`, `allowed`, `approved`, `denied`, `expired`, `refused`, `granted` (a task grant covered it), `not_granted` (it needed approval in a task's run and no grant covered it, ADR-0106) or `reviewed` (a reviewing model approved it because it only reads, AGT-042) |
| `scope` | text | `once`, `turn` or `conversation`, else null |
| `reason` | text | `untrusted_content`, `tool_default`, `permission`, `consequential`, `device`, `task_proposal` or `internet_access`, else null |
| `attempts` | integer | not null, default 0; incremented before each start of a call of a tool in the `external_communication`, `irreversible` or `physical` class, outside any durable step, so that a run replayed after a crash, which calls its tools again, increments it again; more than one means it may have run twice (ADR-0034) |
| `created_at` | timestamptz | not null; indexed with `owner_id` |

### `connections`

A tenant's access to one provider (MOD-008, MOD-022, ADR-0069, ADR-0159).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id` | uuid | not null, references `tenants` |
| `name` | text | not null; unique within the tenant |
| `kind` | text | not null; the provider, one of the API's `ConnectionKind` values (ADR-0159) |
| `base_url` | text | not null; the address of the API |
| `location` | text | not null; `local` or `remote`, always `remote` for a remote provider (MOD-010) |
| `api_key_ciphertext` | bytea | the API key, encrypted with AES-256-GCM under `SIBILLO_SECRET_KEY` (ADR-0051); null when the server needs no key |
| `private_network` | boolean | not null, default false; true when `base_url` was set by a user who is the instance admin (MOD-009) |
| `default_model` | text | the model of this connection that new conversations start with; at most one connection per tenant has one (MOD-012) |
| `transcription_model` | text | the model of this connection that transcribes the tenant's spoken turns; at most one connection per tenant has one (API-006, ADR-0088) |
| `speech_model` | text | the model of this connection that reads aloud for the tenant; at most one connection per tenant has one (API-006, ADR-0088) |
| `speech_voice` | text | the voice of `speech_model`; set exactly when it is |
| `context_window` | integer | for a local server or `openai_compatible`, the context window of its models in tokens, at least 512, 32768 unless set; null for a remote provider (ADR-0073, ADR-0168) |
| `image_models` | text[] | not null, default empty; the models a tenant admin says accept images, which count for those whose provider does not say, at most 200 names of at most 200 characters (MOD-020, ADR-0110) |
| `models_refreshed_at` | timestamptz | when its models were last listed |
| `server_product` | text | `ollama` when Sibillo recognized the server behind a connection of kind `ollama` or `openai_compatible`; else null (MOD-019, ADR-0093) |
| `server_version` | text | the recognized server's version; set exactly when `server_product` is |
| `created_at`, `updated_at` | timestamptz | not null |

Policies: `SELECT` where `tenant_id = app_tenant_id()`, since every user's
runs and model list need it; `INSERT`, `UPDATE` and `DELETE` where
`tenant_id = app_tenant_id()` and `app_is_tenant_admin()`.

A trigger keeps `private_network` honest: on `INSERT` it may be true only when
`app_is_instance_admin()`; on `UPDATE` it may become or stay true with a new
`base_url` only when `app_is_instance_admin()`, and otherwise a new
`base_url` sets it to false.

### `connection_models`

The models a connection offers, as last listed by its provider (MOD-011,
ADR-0069).

| Column | Type | Notes |
|---|---|---|
| `tenant_id` | uuid | not null |
| `connection_id` | uuid | not null; (`tenant_id`, `connection_id`) references `connections` on delete cascade |
| `model` | text | not null; the provider's name for the model |
| `name` | text | not null; the name to show |
| `position` | integer | not null; the provider's order, from 1: for OpenRouter, most used in the past week first |
| `context_window` | integer | the window from the provider's list or the price catalog, or the one a local server reports it runs the model with, which is used before the connection's (ADR-0159); null when unknown |
| `tools` | boolean | whether the model can call tools, as its provider or the catalog says, or as a connection test found (MOD-025); null when unknown (MOD-014) |
| `reasoning` | boolean | whether the model can reason; null when unknown (CNV-013, ADR-0081) |
| `images` | boolean | whether the model accepts images, as its provider says; null when it does not say: the connection's `image_models` then decides (MOD-020, ADR-0110) |
| `kind` | text | not null, default `chat`; `chat`, `transcription` or `speech` (ADR-0088) |
| `voices` | text[] | a speech model's voices, when its provider lists them; else null (ADR-0088) |
| `input_price`, `cached_input_price`, `output_price` | numeric(20, 10) | price per million tokens, or null |
| `currency` | text | ISO 4217 code; not null exactly when a price is set |

Primary key (`connection_id`, `model`). Policies as for `connections`;
listing the models again replaces the rows of the connection.

### `tenant_mcp_settings`

Whether a tenant's users may use remote MCP servers, and its internal
origins (AGT-029, AGT-041, ADR-0157). A tenant without a row allows
servers and has no internal origins.

| Column | Type | Notes |
|---|---|---|
| `tenant_id` | uuid | primary key, references `tenants` |
| `servers_allowed` | boolean | not null, default true |
| `internal_origins` | text[] | not null, default empty; at most 20 distinct origins, each `http` or `https`, `://`, a lowercase host name or IP literal, `:` and a port, as in `http://homeassistant.local:8123` |
| `updated_at` | timestamptz | not null |

Policies: `SELECT` where `tenant_id = app_tenant_id()`, since every user's
requests and runs read it; `INSERT` and `UPDATE` where `tenant_id =
app_tenant_id()` and `app_is_tenant_admin()`. A trigger refuses an `INSERT`
with origins, or an `UPDATE` that changes `internal_origins`, unless
`app_is_instance_admin()`.

### `tenant_approval_settings`

How a tenant's tool calls are approved (AGT-042, ADR-0164). A tenant
without a row asks its users for every approval.

| Column | Type | Notes |
|---|---|---|
| `tenant_id` | uuid | primary key, references `tenants` |
| `mode` | text | not null, default `ask`; `ask` or `review` |
| `connection_id` | uuid | the reviewing model's connection, or null for the tenant's default model; (`tenant_id`, `connection_id`) references `connections` on delete set null (`connection_id`) |
| `model` | text | the reviewing model's name at that connection, 1 to 200 characters; read only with a `connection_id` |
| `updated_at` | timestamptz | not null |

Policies: `SELECT` where `tenant_id = app_tenant_id()`, since every user's
runs read it; `INSERT` and `UPDATE` where `tenant_id = app_tenant_id()` and
`app_is_tenant_admin()`.

### `mcp_servers` (private)

Each user's own remote MCP servers (AGT-019, ADR-0064, ADR-0099,
ADR-0157). Tenant admins cannot read them.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` on delete cascade |
| `name` | text | not null; unique among the owner's servers; from 1 to 100 characters |
| `prefix` | text | not null; unique among the owner's servers; from 1 to 20 lowercase letters, digits and single underscores, starting with a letter; never changed |
| `url` | text | not null; the address of its Streamable HTTP endpoint |
| `auth` | text | not null; `none`, `token` or `oauth` (AGT-030, AGT-031) |
| `generation` | uuid | not null; a new random value whenever `url`, `auth` or the OAuth client changes; credentials and sign-ins of another generation are not used (ADR-0099) |
| `oauth` | jsonb | for `oauth`, what discovery found and the client (ADR-0100): `{issuer, authorization_endpoint, token_endpoint, iss_parameter_supported, scope, client_id, client_registration, token_endpoint_auth_method}`, where `client_registration` is `given`, `metadata_document` or `dynamic` and `token_endpoint_auth_method` is `none`, `client_secret_basic` or `client_secret_post`; null otherwise |
| `oauth_client_secret_ciphertext` | bytea | the OAuth client's secret, encrypted with AES-256-GCM under `SIBILLO_SECRET_KEY` with the server's ID as associated data (MOD-002); null when the client has none |
| `private_network` | boolean | not null, default false; true when `url` was set by a user who is the instance admin, as in `connections`; an address at one of the tenant's internal origins needs no flag, since the list is read at each connection (AGT-041) |
| `server_name`, `server_version` | text | what the server said of itself when last listed; null before |
| `listed_at` | timestamptz | when its tools were last listed |
| `created_at`, `updated_at` | timestamptz | not null |

Unique (`tenant_id`, `owner_id`, `id`), which the tables of its tools,
event types, credential and sign-ins, and the tasks' grants and triggers,
reference. At most 20 rows per owner. The same trigger as for
`connections` keeps `private_network` honest, with `url` for `base_url`.
`oauth` is not null exactly when `auth` is `oauth`.

### `mcp_server_tools` (private)

The tools of a remote MCP server, as last listed and as accepted (AGT-028,
ADR-0099).

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `owner_id` | uuid | not null |
| `server_id` | uuid | not null; (`tenant_id`, `owner_id`, `server_id`) references `mcp_servers` on delete cascade |
| `name` | text | not null; the server's name for the tool, without the prefix |
| `listed` | jsonb | the tool as last listed, `{title, description, inputSchema, annotations}`; null when the last listing did not have it |
| `accepted` | jsonb | the tool as the server's owner accepted it, `{title, description, inputSchema}`; null when not accepted |
| `problem` | text | why the listed tool cannot be accepted: `name`, `description_too_long`, `schema_too_large`, `too_many_tools`, `requires_tasks` or `hidden_characters` (ADR-0128); else null |
| `accepted_at` | timestamptz | set exactly when `accepted` is |

Primary key (`server_id`, `name`). Listing the tools again, when the owner
gives a credential or refreshes the server, and in a run that finds an
accepted tool changed or gone (AGT-028, ADR-0157), sets `listed` and
`problem` for every tool, and deletes the rows that end with neither
`listed` nor `accepted`; a new `url` sets `accepted` to null in every row
of the server.

### `mcp_credentials` (private)

Each user's own credential for a remote MCP server (AGT-030, AGT-031,
ADR-0099, ADR-0100). Tenant admins cannot read them.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` on delete cascade |
| `server_id` | uuid | not null; (`tenant_id`, `owner_id`, `server_id`) references `mcp_servers` on delete cascade |
| `server_generation` | uuid | not null; the server's `generation` when the credential was given; a credential of another generation is not used, and is deleted when its owner's requests or runs meet it |
| `kind` | text | not null; `token` when entered by the user, `oauth` when obtained by signing in |
| `access_token_ciphertext` | bytea | not null; encrypted with AES-256-GCM under `SIBILLO_SECRET_KEY`, with the row's ID followed by `:access` as associated data (MOD-002) |
| `refresh_token_ciphertext` | bytea | the OAuth refresh token, encrypted likewise with the row's ID followed by `:refresh`; null when there is none |
| `expires_at` | timestamptz | when the access token expires; null when unknown |
| `status` | text | not null; `valid`, or `expired` once the server refused it or renewing it failed |
| `created_at`, `updated_at` | timestamptz | not null |

Unique (`server_id`). Renewing a token locks its row (`SELECT …
FOR UPDATE`) until the new tokens are stored.

### `mcp_sign_ins` (private)

OAuth sign-ins to remote MCP servers waiting for their redirect, each valid
for 10 minutes and deleted when used (AGT-031, ADR-0100).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` on delete cascade |
| `server_id` | uuid | not null; (`tenant_id`, `owner_id`, `server_id`) references `mcp_servers` on delete cascade |
| `server_generation` | uuid | not null; the server's `generation` when the sign-in started |
| `state_hash` | bytea | not null; unique; SHA-256 of the `state` |
| `code_verifier` | text | not null; the PKCE code verifier |
| `created_at` | timestamptz | not null |
| `expires_at` | timestamptz | not null; 10 minutes after `created_at` |

Expired rows of a user are deleted when that user starts or completes a
sign-in.

### `served_context_windows`

The window each model of a recognized Ollama server last said it runs with
(MOD-019, ADR-0093). The API records it when a connection's test has asked a
model (ADR-0168), and the worker after a response, for whichever user of
the tenant the run is for, so any user of the tenant may write it;
it only ever lowers the window Sibillo uses, and the model list itself stays
with tenant admins.

| Column | Type | Notes |
|---|---|---|
| `tenant_id` | uuid | not null |
| `connection_id` | uuid | not null; (`tenant_id`, `connection_id`) references `connections` on delete cascade |
| `model` | text | not null; the provider's name for the model |
| `context_window` | integer | not null; between 1 and 10000000 |
| `observed_at` | timestamptz | not null |

Primary key (`connection_id`, `model`). Policies: `SELECT`, `INSERT` and
`UPDATE` where `tenant_id = app_tenant_id()`; no `DELETE` but through its
connection.

### `connection_statuses`

Whether each connection works, as its last test or model request found it
(MOD-024, ADR-0159). A connection without a row is untested. The worker
writes it after a model request, for whichever user of the tenant the run
is for, so any user of the tenant may write it.

| Column | Type | Notes |
|---|---|---|
| `tenant_id` | uuid | not null |
| `connection_id` | uuid | primary key; (`tenant_id`, `connection_id`) references `connections` on delete cascade |
| `state` | text | not null; `working` or `failing` |
| `since` | timestamptz | not null; when it became `state` |
| `reason` | text | why it fails, one of the API's `ConnectionFailure` values; set exactly when `state` is `failing` |
| `checked_at` | timestamptz | not null; the last test or model request that set it |

Policies: `SELECT`, `INSERT` and `UPDATE` where `tenant_id =
app_tenant_id()`; no `DELETE` but through its connection.

### `mcp_server_events` (private)

The event types of a remote MCP server, as last listed and as accepted
(TSK-008, ADR-0106).

| Column | Type | Notes |
|---|---|---|
| `tenant_id`, `owner_id` | uuid | not null |
| `server_id` | uuid | not null; (`tenant_id`, `owner_id`, `server_id`) references `mcp_servers` on delete cascade |
| `name` | text | not null; the server's name for the event type |
| `listed` | jsonb | the type as last listed, `{description, inputSchema, payloadSchema, delivery}`; null when the last listing did not have it |
| `accepted` | jsonb | the type as the server's owner accepted it, `{description, inputSchema, payloadSchema}`; null when not accepted |
| `problem` | text | why the listed type cannot be accepted: `name`, `description_too_long`, `schema_too_large`, `too_many_events` or `no_supported_delivery` (neither `poll` nor `webhook`); else null |
| `accepted_at` | timestamptz | set exactly when `accepted` is |

Primary key (`server_id`, `name`). Listing
the server again lists its event types as it lists its tools, with the same
rules; a new `url` sets `accepted` to null in every row of the server.

### `tasks` (private)

A user's tasks (TSK-001, ADR-0106).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null; (`tenant_id`, `owner_id`) references `users` on delete cascade |
| `name` | text | not null; from 1 to 100 characters; unique for its owner |
| `instructions` | text | not null; from 1 to 20,000 characters |
| `connection_id`, `model` | uuid, text | the model of its conversations, as in `conversations`: set from its owner's default model, else the tenant's, when the task is created, or chosen by its owner; (`tenant_id`, `connection_id`) references `connections` on delete set null (`connection_id`) |
| `reasoning` | text | not null, default `on`; as in `conversations` |
| `disabled_tools`, `disabled_skills` | text[] | not null, default empty; as in `conversations` |
| `disabled_servers` | uuid[] | not null, default empty; as in `conversations` |
| `uses_memory` | boolean | not null, default false; whether its runs use memory, when memory is on for its owner |
| `internet_access` | boolean | not null, default false; the task's grant of internet access (TSK-004, AGT-034, ADR-0113). A task that had an open grant of `web_search` or `read_page` has it, and loses those grants |
| `time_zone` | text | not null; an IANA time zone name, such as `Europe/Rome` |
| `paused_at` | timestamptz | when it was paused; null while it fires |
| `skipped_count` | integer | not null, default 0; firings that did not run, over the limit or while paused (TSK-009) |
| `last_skipped_at` | timestamptz | when the latest of them arrived; null when none did |
| `created_at`, `updated_at` | timestamptz | not null |

At most 50 rows per owner. Copied into each conversation it starts: the
model, the reasoning, the disabled tools, skills and servers. Its
instructions become the first message.

### `task_grants` (private)

The task grants of a task (TSK-004, TSK-005, ADR-0106).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null |
| `task_id` | uuid | not null; (`tenant_id`, `owner_id`, `task_id`) references `tasks` on delete cascade |
| `tool` | text | not null; the name the model knows the tool by: a `ToolName` of the API contract, or `<prefix>__<name>` of a remote MCP server's tool |
| `server_id` | uuid | the server of a server's tool, else null; (`tenant_id`, `owner_id`, `server_id`) references `mcp_servers` on delete cascade |
| `arguments` | jsonb | for a fixed grant, the call's arguments, a JSON object, at most 4 KiB; null for an open grant |
| `created_at` | timestamptz | not null |

Unique (`task_id`, `tool`, `arguments`), with nulls not distinct. At most 20
rows per task. A row with `server_id` has `arguments`: open grants never
cover a server's tool. No row names `web_search`, `read_page` or
`request_internet_access`, which follow the task's `internet_access`
(ADR-0113).

### `task_triggers` (private)

The triggers of a task (TSK-003, TSK-007, TSK-008, DEV-015, ADR-0106, ADR-0150).

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null |
| `task_id` | uuid | not null; (`tenant_id`, `owner_id`, `task_id`) references `tasks` on delete cascade |
| `kind` | text | not null; `schedule`, `webhook`, `mcp_event` or `device_event` |
| `schedule_start` | timestamp | for `schedule`, its start, a date and time without time zone, read in the task's time zone (ADR-0109); else null |
| `recurrence` | text[] | for `schedule`, its lines of RFC 5545 recurrence, at most 5; empty for once; else null |
| `next_fire_at` | timestamptz | for `schedule`, its next firing time, null once its last occurrence passed; indexed; else null |
| `token_hash` | bytea | for `webhook`, the SHA-256 of its token; unique; else null |
| `server_id` | uuid | for `mcp_event`, one of the owner's servers; (`tenant_id`, `owner_id`, `server_id`) references `mcp_servers` on delete cascade; else null |
| `server_generation` | uuid | for `mcp_event`, the server's `generation` when the subscription was made; a subscription of another generation is made again, with the owner's credential of the new one |
| `event_name` | text | for `mcp_event`, the event type; else null |
| `event_arguments` | jsonb | for `mcp_event`, the subscription's arguments, a JSON object of at most 4 KiB; else null |
| `device_id` | uuid | for `device_event`, the paired device; (`tenant_id`, `owner_id`, `device_id`) references `device_sessions` (`tenant_id`, `user_id`, `id`) on delete cascade; indexed; else null (DEV-015, ADR-0150) |
| `delivery` | text | for `mcp_event`, `poll` or `webhook`; else null |
| `cursor` | text | for `mcp_event`, the server's cursor after the last event received; null to start from now |
| `next_poll_at` | timestamptz | for `poll`, when to poll next: the server's `nextPollMs`, at least one minute after the last poll; indexed |
| `secret_ciphertext` | bytea | for `webhook` delivery, the subscription's secret (`whsec_` and 32 random bytes in base64), encrypted with AES-256-GCM under `SIBILLO_SECRET_KEY` with the row's ID followed by `:secret` as associated data (MOD-002); else null |
| `refresh_before` | timestamptz | for `webhook` delivery, the server's `refreshBefore` of the subscription |
| `problem` | text | for `mcp_event`, why it receives no events: `not_accepted` (the type is not, or no longer, an accepted event type), `credential_missing`, `unauthorized`, `unreachable` or `terminated`; else null. A `device_event` trigger has none: the API answers `device_revoked` while its device is revoked |
| `created_at` | timestamptz | not null |

At most 5 rows per task, and at least one while the task exists. Resuming a
paused task sets `cursor` to null, so that events of the pause do not fire
it.

### `task_firings` (private)

The firings of a task that wait, run or ran (TSK-002, TSK-009, ADR-0106).
Firings over the limit or while the task is paused have no row; the task
counts them.

| Column | Type | Notes |
|---|---|---|
| `id` | uuid | primary key |
| `tenant_id`, `owner_id` | uuid | not null |
| `task_id` | uuid | not null; (`tenant_id`, `owner_id`, `task_id`) references `tasks` on delete cascade |
| `trigger_id` | uuid | (`tenant_id`, `owner_id`, `trigger_id`) references `task_triggers` on delete set null (`trigger_id`) |
| `trigger_kind` | text | not null; the trigger's `kind`, or `manual` when the user fired the task at once (TSK-011) |
| `fire_key` | text | not null; what makes a firing one: the trigger's ID followed by `:` and, for a schedule, the firing time it stands for, for an MCP event or a device event, its event ID, for a webhook request, a random UUID; `manual:` and a random UUID for a manual firing |
| `event` | jsonb | the event, `{name, data}` for an MCP event, `{content_type, body}` for a webhook request, `{device, description, data, account, emitted_at}` for a device event, at most 64 KiB; set to null when the firing is `done`, so that its first run can be queued again after a crash until then |
| `status` | text | not null; `waiting`, `running` (its conversation's first run has not ended) or `done` |
| `without_grants` | boolean | not null, default false; the task failed the check of TSK-005 at the firing |
| `conversation_id` | uuid | the conversation it started; (`tenant_id`, `owner_id`, `conversation_id`) references `conversations` on delete set null (`conversation_id`); indexed |
| `created_at` | timestamptz | not null; when the trigger fired; indexed with `task_id` for the hourly limit |
| `started_at`, `finished_at` | timestamptz | when its conversation started, and when its first run ended |

Unique (`task_id`, `fire_key`): the worker inserts a firing with
`ON CONFLICT DO NOTHING` and starts its conversation in the transaction that
sets `status` to `running`, so that one firing starts one conversation
(TSK-003). At most one row per task is `running`. Rows are deleted with their
task: the task's list of conversations reads them (TSK-002).

### Change notifications

The API and the worker announce the changes of API-008 with
`pg_notify('sibillo_changes', payload)` in the transaction that makes them,
where the payload is a JSON object `{tenant_id, user_id, event}` and `event`
is a `ChangeEvent` of the API contract (ADR-0108): when a conversation is
created, a run starts or reaches a final status, a task fires, a connected
device connects, disconnects, is renamed, reports a status, delivers device
events or is revoked, or a device call is pending (ADR-0147, ADR-0150). Each API
process listens on the channel with one connection of `sibillo_app`, outside
any request context, and forwards an event only to the streams of that
tenant and user, and closes the device connections it holds of a device
session the event says was revoked. Payloads carry no content.

### Policies for private tables

`device_sessions`, `device_connections`, `device_calls`, `device_events`, `notification_subscriptions`, `passkey_challenges`, `folders`, `user_settings`, `memory_items`, `skills`, `skill_files`, `conversations`,
`conversation_plans`, `conversation_messages`, `compaction_checkpoints`, `delegations`, `runs`, `run_followers`, `usage_ledger`,
`audit_events`, `mcp_servers`, `mcp_server_tools`, `mcp_server_events`, `mcp_credentials`, `mcp_sign_ins`, `tasks`, `task_grants`,
`task_triggers` and `task_firings` use the same policy for
every operation:

```sql
USING      (tenant_id = app_tenant_id() AND owner_id = app_user_id())
WITH CHECK (tenant_id = app_tenant_id() AND owner_id = app_user_id())
```

(`device_sessions`, `device_connections` and `passkey_challenges` use `user_id` in place of
`owner_id`.)

## Privileges of `sibillo_app`

`sibillo_app` holds exactly these privileges, and nothing else (TEN-004). Rows
that a conversation's deletion removes or detaches are handled by the foreign
keys, not by privileges of `sibillo_app`.

| Object | Privileges |
|---|---|
| `tenants` | `SELECT`, `INSERT` |
| `users` | `SELECT` on every column except `password_hash`; `INSERT`; `UPDATE` of `display_name`, `password_hash`, `password_change_required`, `role`, `disabled_at` |
| `device_sessions` | `SELECT`, `INSERT`, `DELETE`; `UPDATE` of `revoked_at`, `device_name`, `device_status`, `status_at`, `device_tools`, `needs_update` and `event_cursor` |
| `device_connections` | `SELECT`, `INSERT`, `DELETE`; `UPDATE` of `seen_at` and `closed_at` |
| `device_calls` | `SELECT`, `INSERT`; `UPDATE` of `status`, `sent_connection_id`, `result` and `answered_at` |
| `device_events` | `SELECT`, `INSERT`, `DELETE` |
| `notification_subscriptions` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `login_attempts` | none |
| `device_pairings` | none |
| `pairing_attempts` | none |
| `passkeys` | `SELECT`, `INSERT`, `DELETE`; `UPDATE` of `sign_count` and `last_used_at` |
| `passkey_challenges` | `SELECT`, `INSERT`, `DELETE` |
| `linked_identities` | `SELECT`, `INSERT`, `DELETE`; `UPDATE` of `last_used_at` |
| `identity_sign_ins` | none |
| `folders` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `user_settings` | `SELECT`, `INSERT`, `UPDATE` |
| `memory_items` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `skills` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `skill_files` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `conversations` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `conversation_plans` | `SELECT`, `INSERT`, `UPDATE` |
| `compaction_checkpoints` | `SELECT`, `INSERT`: checkpoints never change (ADR-0041) |
| `conversation_messages` | `SELECT`, `INSERT`: stored messages never change (ADR-0041) |
| `delegations` | `SELECT`, `INSERT`, `UPDATE` |
| `runs` | `SELECT`, `INSERT`, `UPDATE`, `DELETE`: rewinding deletes runs (ADR-0068) |
| `run_followers` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `usage_ledger` | `SELECT`, `INSERT`: entries never change (ADR-0042) |
| `tool_permissions` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `egress_policies` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `budgets` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `audit_events` | `SELECT`, `INSERT`; `UPDATE` of `outcome`, `scope`, `reason` and `attempts`: an event is written when the call is decided and completed as it runs |
| `connections` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `connection_models` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `tenant_mcp_settings` | `SELECT`, `INSERT`, `UPDATE` |
| `tenant_approval_settings` | `SELECT`, `INSERT`, `UPDATE` |
| `mcp_servers` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `mcp_server_tools` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `mcp_credentials` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `mcp_sign_ins` | `SELECT`, `INSERT`, `DELETE` |
| `served_context_windows` | `SELECT`, `INSERT`, `UPDATE` |
| `connection_statuses` | `SELECT`, `INSERT`, `UPDATE` |
| `mcp_server_events` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `tasks` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `task_grants` | `SELECT`, `INSERT`, `DELETE` |
| `task_triggers` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| `task_firings` | `SELECT`, `INSERT`, `UPDATE`, `DELETE` |
| Helper functions | `EXECUTE` on `app_tenant_id()`, `app_user_id()`, `app_is_tenant_admin()`, `app_is_instance_admin()` |
| Pre-authentication functions | `EXECUTE` on every function of that section except `bootstrap_instance` and `remove_passkeys` |
| Administration functions | `EXECUTE` on every function of that section |

`EXECUTE` on functions is revoked from `PUBLIC`.

## Durable execution schema (`dbos`)

DBOS (ADR-0034) keeps its own tables in the `dbos` schema, created and
migrated by the DBOS system migrations, which the migration command runs as
`sibillo_owner` after the Alembic revisions, granting `sibillo_app` the access DBOS
needs (ADR-0052): workflow status, inputs and outputs, step outputs,
notifications and streams. They hold user content (prompts, model responses,
run events) **without row-level security**, which DBOS cannot apply. Rules
(TEN-009):

- Application code reads or writes DBOS data only for workflow IDs that are
  run IDs obtained from the row-level-secured `runs` table in the same
  request, or, to delete an account, the IDs of its runs and task firings
  that `account_storage` returns (AUTH-014, ADR-0144).
- Deleting a conversation deletes the DBOS workflows of its runs; deleting an
  account deletes those of its runs and its task firings.
- The application version of the workflows is the release version, `+`,
  and a workflow revision changed by hand when workflows change between
  releases, such as `0.1.0-alpha.1+2026.10.1` (ADR-0156). When the worker
  starts, and then with its sweep of expired approvals, it lists the
  workflows of another application version that are pending or enqueued: it cancels those of runs and delegated runs, deletes
  those of task firings, so that a `waiting` firing starts again, and,
  through `active_runs`, ends those runs under their owners' request
  context as `failed` with `run.worker_lost`, with their `queued` or
  `running` delegations, and the firings `running` on them as `done`
  (ADR-0155).
- Workflows of runs whose `finished_at` is more than `SIBILLO_RUN_RETENTION_DAYS`
  days ago (default 30) are deleted by the worker, when it starts and then
  every hour (ADR-0052).
- Temporary conversations whose last activity is more than 24 hours ago
  are deleted by the worker, with their workflows, every
  `SIBILLO_TEMPORARY_SWEEP_SECONDS` (CNV-011, ADR-0082).
- Workflow inputs carry the tenant and user IDs of the run; the worker sets
  the request context from them.

## Deletion

Deleting a conversation deletes its messages and runs in the same transaction,
and the DBOS workflows of those runs (API-003, TEN-009). Rewinding deletes the
runs after the turn it rewinds to, and their messages and workflows, the same
way (CNV-004, ADR-0068); the foreign key from a run to its parent cascades. Its entries in the
cost ledger are kept, detached from the conversation and its runs, so that
spending totals stay correct (ADR-0042), and so are its audit events
(ADR-0090), the memory items written in it (ADR-0095) and the skills saved
in it (ADR-0096). Deleting a task deletes its grants, triggers and firings,
and leaves the conversations it started, with their `task_name` (ADR-0106).

Deleting an account (AUTH-014, ADR-0144) deletes the DBOS workflows of its
runs and task firings and the workspaces of its conversations, from the
identifiers `account_storage` returns, and then its row through
`delete_account`, with every row of the user by cascade: its cost ledger
entries and audit events included. Deletion is physical; there is no soft
delete for user content.

## Migrations

Until the first release, `migrations/` holds a single initial migration that
creates this schema, rewritten whenever the contract changes; existing
databases are recreated (ADR-0071). Its revision is `0001` while the
server's version is a pre-release, and `0001_first_release` from the first
release on, so that an alpha's database is not taken for a released one
(ADR-0156).

From the first release on, migrations are only added, and upgrade every
released version (OPS-005, ADR-0155). A released migration never changes. A
change of the schema adds a revision, without a downgrade, that converts
the data it touches. `migrate` applies every pending revision in one
transaction, so that a failed upgrade leaves the database at the revision
it had; it refuses a database whose revision is none of its own, changing
nothing (see [releases.md](releases.md#upgrades)). The durable execution
engine's migrations follow in transactions of their own.

Row-level security is forced on the owner too, and the owner policies
open only what the pre-authentication functions need: a revision that
converts the rows of a table runs `ALTER TABLE … NO FORCE ROW LEVEL
SECURITY` on it, converts them, and runs `ALTER TABLE … FORCE ROW LEVEL
SECURITY` again, within the one transaction of the upgrade (ADR-0156).

## Properties verified by design tests

- Every table of the application schema has row-level security enabled and
  forced (TEN-003); the `dbos` schema is the documented exception (TEN-009).
- Every table holding user data has `tenant_id`, and private tables have an
  owner column (TEN-002).
- `sibillo_app` is not a superuser, lacks `BYPASSRLS` and owns no table or
  function (TEN-004).
- Every `SECURITY DEFINER` function is a pre-authentication function, an
  administration function or `revoke_sessions_of_user()`, is owned by
  `sibillo_owner` and has a fixed `search_path`.
- Every foreign key that references `users` deletes on cascade (AUTH-014).
- `sibillo_app` holds exactly the privileges listed in "Privileges of `sibillo_app`"
  (TEN-004).
- Policies for `sibillo_owner` are exactly the owner policies listed with the
  pre-authentication functions; every other policy is for `sibillo_app`.
- Every foreign key between tenant-scoped tables includes `tenant_id`, and
  every foreign key between private tables also includes the owner column.
- Users cannot change their own `role` or `disabled_at`, and only instance
  admins create instance admins (AUTH-008).
- Only a user who is the instance admin can set a connection's address while
  keeping `private_network` true (MOD-009).
- A tenant admin can neither read nor change a user's own data egress policy,
  and a user can change only their own (MOD-003).
- A tenant admin can read and remove the passkeys of the users of their
  tenant, but cannot add or change one; a user adds and changes only their
  own (AUTH-010).
