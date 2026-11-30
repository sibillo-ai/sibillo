# Configuration contract

How the server is configured (ADR-0050). Each process reads only the
environment variables listed for it. In the API process, a required variable
that is missing, a value that is invalid, or an `SIBILLO_*` variable not listed
for it stops the process before it listens, with an error naming the
variable.

## API process

`python -m sibillo_server api`

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SIBILLO_DATABASE_URL` | yes | — | `postgresql://USER:PASSWORD@HOST:PORT/DATABASE`. The API connects as `sibillo_app` (TEN-004). |
| `SIBILLO_HTTP_HOST` | no | `0.0.0.0` | Address the API listens on. |
| `SIBILLO_HTTP_PORT` | no | `8000` | Port the API listens on, from 1 to 65535. |
| `SIBILLO_TRUSTED_PROXIES` | no | empty | Comma-separated IP addresses or CIDR networks of trusted proxies. The source address of a request from a trusted proxy is the rightmost address of `X-Forwarded-For` that is not a trusted proxy; from any other peer, it is the peer's address. |
| `SIBILLO_WEB_ROOT` | no | the web app built into the image | Directory of the built web app, served at `/` (ADR-0067). When it does not exist, only the API is served. |
| `SIBILLO_SANDBOXD_URL` | yes | — | Base URL of the sandbox driver's API, for `/health` (ADR-0054). |
| `SIBILLO_SANDBOXD_TOKEN` | yes | — | The secret shared with the sandbox driver. |
| `SIBILLO_SECRET_KEY` | yes | — | 32 random bytes, base64url-encoded (for example `python -c "import secrets; print(secrets.token_urlsafe(32))"`). Encrypts the API keys of connections (ADR-0051, ADR-0069), and the key that signs notifications is derived from it (ADR-0101). The API and the worker must share it; changing it makes stored API keys unusable and every notification subscription must be made again. |
| `SIBILLO_UPLOAD_MAX_MB` | no | `1024` | The largest file one upload may bring into a workspace, in MiB, from 1 to 1048576 (CNV-017, ADR-0079). A reverse proxy in front of the API must let bodies this large through. |
| `SIBILLO_PUBLIC_ORIGIN` | no | empty | The origin users open, `https://HOST[:PORT]` or `http://localhost[:PORT]`, with no path, such as `https://sibillo.example.org`. Passkeys are bound to its host and must come from exactly this origin (AUTH-010, ADR-0094), sign-ins to remote MCP servers come back to its `/mcp-sign-in` (AGT-031, ADR-0100), and it is the contact of notifications (UX-004, ADR-0101). When empty, passkeys, `oauth` MCP servers and notifications are unavailable. |
| `SIBILLO_OIDC_ISSUER` | no | empty | The issuer of the identity provider, `https://HOST[:PORT][/PATH]`, or `http://` with `localhost` or a loopback address, as its ID tokens name it, such as `https://auth.example.org`. When set, users with a linked identity sign in through it (AUTH-003, AUTH-015, ADR-0152), and `SIBILLO_OIDC_CLIENT_ID` and `SIBILLO_PUBLIC_ORIGIN` are required. The provider's redirect address for Sibillo is `SIBILLO_PUBLIC_ORIGIN` followed by `/identity-sign-in`. When empty, there is no identity provider. |
| `SIBILLO_OIDC_CLIENT_ID` | with `SIBILLO_OIDC_ISSUER` | empty | The client ID the identity provider registered for Sibillo. |
| `SIBILLO_OIDC_CLIENT_SECRET` | no | empty | The client secret of that client. When empty, Sibillo is a public client, protected by PKCE alone. |
| `SIBILLO_OIDC_NAME` | no | the issuer's host | The identity provider's name in the app, 1 to 40 characters, such as `Authelia`. |
| `SIBILLO_BACKUP_STATUS` | no | empty | Path of the backup service's `status.json` (ADR-0077). When set, `/health` is `degraded` when the file is missing, when the newest attempt failed, or when neither the last success nor the schedule's start is within the last two days (OPS-011). |

## Worker

`python -m sibillo_server worker` (ADR-0052)

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SIBILLO_DATABASE_URL` | yes | — | The same URL form, for `sibillo_app` (TEN-004). |
| `SIBILLO_SECRET_KEY` | yes | — | The same key as the API's. Notifications are signed with a key derived from it (ADR-0101). |
| `SIBILLO_PUBLIC_ORIGIN` | no | empty | The same origin as the API's. When empty, the worker sends no notifications (UX-004, ADR-0101). |
| `SIBILLO_RUN_RETENTION_DAYS` | no | `30` | Days after a run finishes before its durable workflow and event stream are deleted (TEN-009), from 1 to 3650. |
| `SIBILLO_TEMPORARY_SWEEP_SECONDS` | no | `600` | Seconds between two sweeps for temporary conversations to delete (CNV-011, ADR-0082), from 1 to 86400. |
| `SIBILLO_RUN_REQUEST_LIMIT` | no | `200` | The most model requests one run makes before it fails with `run.step_limit` (AGT-027, ADR-0097), from 10 to 10000. |
| `SIBILLO_MCP_CALL_SECONDS` | no | `120` | Seconds a call to a tool of a remote MCP server may take before it fails (AGT-019, ADR-0099), from 1 to 3600. |
| `SIBILLO_APPROVAL_SWEEP_SECONDS` | no | `60` | Seconds between two sweeps for expired approval requests to deny (AGT-007, ADR-0090), from 1 to 3600. |
| `SIBILLO_TASK_SWEEP_SECONDS` | no | `30` | Seconds between two sweeps for triggers with work due and firings waiting their turn (TSK-003, TSK-008, TSK-009, ADR-0106), from 1 to 3600. |
| `SIBILLO_SANDBOXD_URL` | yes | — | Base URL of the sandbox driver's API, such as `http://sandboxd:8100/v1`, on the internal network (ADR-0022). |
| `SIBILLO_SANDBOXD_TOKEN` | yes | — | The secret shared with the sandbox driver, at least 32 characters (ADR-0022). |
| `SIBILLO_SEARCH_URL` | no | empty | Base URL of the search service, such as `http://search:8080`, on the `search` network (ADR-0075). When empty, the agent has no `web_search` tool (AGT-020). |

The same rules apply as for the API: a missing, invalid or unknown `SIBILLO_*`
variable stops the worker before it takes work.

## Search service

The `search` service runs SearXNG (ADR-0075) with the settings in
`deploy/search/settings.yml`, which the deployment mounts read-only. An
instance admin changes the engines there, and restarts the service. The
service reads no `SIBILLO_*` variable and generates its own secret at start.

## Backup service

`python -m sibillo_server backup` makes one archive and exits;
`backup --schedule` makes one every day at `SIBILLO_BACKUP_TIME` and runs until
stopped (ADR-0077, OPS-006, OPS-010). When the schedule starts, and after
each attempt, it writes `status.json` into `SIBILLO_BACKUP_DIR`: `{"started",
"last_attempt", "last_success", "outcome", "archive", "error"}`, with times
in UTC, `null` for what has not happened yet, and `outcome` `succeeded` or
`failed`.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SIBILLO_DATABASE_URL` | yes | — | The database URL, for PostgreSQL's superuser, so that row-level security hides nothing from `pg_dump`. |
| `SIBILLO_SECRET_KEY` | yes | — | The instance's secret key, which the archive holds. |
| `SIBILLO_BACKUP_KEY` | yes | — | The backup key: an age identity, `AGE-SECRET-KEY-1…`, whose recipient encrypts archives and which decrypts them. |
| `SIBILLO_SANDBOXD_URL`, `SIBILLO_SANDBOXD_TOKEN` | yes | — | The sandbox driver, which exports workspaces (SBX-020). |
| `SIBILLO_BACKUP_DIR` | no | `/backups` | Where archives and `status.json` are written. |
| `SIBILLO_BACKUP_TIME` | no | `03:00` | When the daily backup starts, `HH:MM` in UTC. |
| `SIBILLO_BACKUP_KEEP` | no | `14` | How many of the newest archives are kept, from 1 to 365; older ones are deleted after a successful backup. |

`python -m sibillo_server restore FILE` restores an archive into a
fresh installation, decrypting it with `SIBILLO_BACKUP_KEY`, which must be the
key of the instance that made it; with `--config PATH` it writes the
archive's secret key into that `.env` file. `restore --workspace
USERNAME FILE` restores the workspaces of that user's conversations into a running instance. Both
read the variables above.

## Sandbox driver

`python -m sibillo_sandboxd` (ADR-0022, ADR-0053). It reaches the sandbox
engine's Docker, never the host's, through the standard `DOCKER_HOST`
variable, which names the Unix socket the two share (SBX-025, ADR-0114). The same
rules apply: a missing, invalid or unknown `SIBILLO_*` variable stops it before
it listens.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SIBILLO_SANDBOXD_HOST` | no | `0.0.0.0` | Address the driver listens on, on the internal network only (OPS-003). |
| `SIBILLO_SANDBOXD_PORT` | no | `8100` | Port the driver listens on. |
| `SIBILLO_SANDBOXD_TOKEN` | yes | — | The secret every request must present, at least 32 characters. |
| `SIBILLO_SANDBOX_IMAGE` | yes | — | The sandbox image, built from `deploy/images/sandbox`. |
| `SIBILLO_SANDBOX_RUNTIME` | no | `runsc` | The name gVisor has as a runtime of the sandbox engine's Docker; the canary checks that it is gVisor (SBX-002, SBX-003). |
| `SIBILLO_NETGUARD_SOCKET` | yes | — | The Unix socket of the network guard, in a volume only the two share: the driver follows the guard's health on it and gives it the sandbox bridges that have network (ADR-0113, ADR-0114). Replaces `SIBILLO_NETGUARD_CONTAINER`. |
| `SIBILLO_SANDBOX_SUBNETS` | no | `10.213.0.0/16` | The private IPv4 range the sandbox bridges take their subnets of four addresses from, inside the sandbox engine, from a /24 to a /12; it bounds how many sandboxes run at once, 16384 by default (SBX-024, ADR-0113). |
| `SIBILLO_SANDBOX_MINIMUM_GVISOR_RELEASE` | no | the built-in minimum | A gVisor release such as `release-20261101.0`, newer than the built-in minimum, that the driver requires instead; an older one is an error (ADR-0058, SBX-017). The release itself comes with the sandbox engine's image (ADR-0114). |
| `SIBILLO_SANDBOX_RESOLVER` | no | `9.9.9.9` | Public IPv4 address of the resolver written into sandboxes, the only one they reach (ADR-0021, ADR-0053, ADR-0098); an address of a range SBX-005 blocks is an error. |
| `SIBILLO_SANDBOX_CPUS` | no | `1` | CPUs per sandbox, from 0.1 to 64 (SBX-011). |
| `SIBILLO_SANDBOX_MEMORY_MB` | no | `1024` | Memory per sandbox in MiB, from 64 to 262144. |
| `SIBILLO_SANDBOX_PROCESSES` | no | `512` | Processes per sandbox, from 16 to 65536, enforced as `RLIMIT_NPROC`. |
| `SIBILLO_SANDBOX_COMMAND_TIMEOUT_SECONDS` | no | `300` | The longest a command may run, from 1 to 86400. |
| `SIBILLO_SANDBOX_MAX_OUTPUT_BYTES` | no | `1048576` | The most output a command returns, from 1024 to 67108864. |
| `SIBILLO_SANDBOX_WORKSPACE_QUOTA_MB` | no | `2048` | The workspace quota in MiB, from 1 to 1048576 (SBX-019). Each workspace's disk is the quota plus 10% and 32 MiB, its hard limit (SBX-016, ADR-0098); a larger quota grows existing disks, a smaller one applies to new disks only. |
| `SIBILLO_SANDBOX_DISK_MB` | no | `4096` | The disk a sandbox may use outside its workspace, in MiB, from 64 to 1048576 (SBX-016, ADR-0098). |
| `SIBILLO_SANDBOX_MAX_RUNNING` | no | `64` | The most sandboxes that run at once, from 1 to 16384; beyond it a sandbox is refused until one stops (SBX-011, ADR-0129). |
| `SIBILLO_SANDBOX_MAX_FILE_CONTAINERS` | no | `32` | The most containers of file operations, exports and imports that run at once, from 1 to 1024 (SBX-011, ADR-0129). |
| `SIBILLO_SANDBOX_IDLE_MINUTES` | no | `5` | Minutes without commands before a sandbox is stopped and its container removed, for a run that ended without stopping it (SBX-018, ADR-0078), from 1 to 10080. |

The minimum gVisor release is `release-20261026.0` (SBX-017, ADR-0053).

## Network guard

`python -m sibillo_netguard`, in a container that shares the sandbox
engine's network namespace, with `NET_ADMIN` and no other privilege, never
with host networking (ADR-0021, ADR-0053, ADR-0114). The table
`inet sibillo` and the prefix of the sandbox bridges' interface names,
`sbx`, are fixed. It listens on the Unix socket it shares with the driver,
where it reports its health and takes the whole list of the sandbox bridges
that have network; a table it reinstalls starts with none (ADR-0113).
Anything invalid or unknown stops it before it installs the table.

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SIBILLO_SANDBOX_RESOLVER` | no | `9.9.9.9` | The resolver of the sandboxes, as for the driver: the only address DNS traffic from a sandbox bridge may reach (SBX-007, ADR-0098). |
| `SIBILLO_NETGUARD_SOCKET` | yes | — | The Unix socket it listens on, as for the driver (ADR-0113). |

## Sandbox engine

The sandbox engine (SBX-025, ADR-0114) is a container of the image
`deploy/images/engine`: a Docker Engine with gVisor in it, of one release
pinned and verified when the image is built (SBX-017), and the sandbox image.
It is the only privileged container of the instance. Its Docker listens on
a Unix socket in a volume it shares with the sandbox driver alone, never on
a network address, and keeps its data, the workspaces among them, in a
volume of its own. It reads no `SIBILLO_*` variable and runs no project code
beyond starting Docker and loading the sandbox image when it changed, under
the name `sibillo/sandbox:engine`, which is the driver's
`SIBILLO_SANDBOX_IMAGE`. It starts no sandbox by itself: its containers have
no restart policy, and it removes those a previous run left when it starts.
It is built with the sandbox image as the named build context
`sandbox-image`.

The network guard stops with exit code 3 when the engine is no longer in its
network namespace, as after a restart of the engine; started again, by
Docker's restart policy in a deployment, it joins the engine's new one.

## Operator commands

`python -m sibillo_server init --output PATH` writes a deployment's
`.env` file with fresh random secrets (ADR-0054). When `PATH` exists, it adds
only the secrets missing from it, such as a backup key, and
changes nothing else in it. Next to it, it writes the Compose file and the
files it mounts, as the [releases contract](releases.md) says (ADR-0149).
It reads no configuration.

`python -m sibillo_server setup` creates the first tenant and its first
user, instance admin and tenant admin, through `bootstrap_instance`
(AUTH-007). It asks, in this order, for the tenant's name, the username, the
display name and the password; on a terminal the password is hidden and asked
twice, otherwise each answer is one line of standard input and the password
is read once. It refuses when any user exists.

`python -m sibillo_server remove-passkeys USERNAME` removes every passkey of
the user with that username, ignoring case, the instance admin included,
through `remove_passkeys` (AUTH-010, ADR-0094), and prints how many it
removed. It fails, removing nothing, when no user has that username.

Both commands read:

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SIBILLO_DATABASE_URL` | yes | — | The database URL, for `sibillo_owner`. |

## Deployment

`deploy/compose.yaml` reads `deploy/.env` (ADR-0054) and gives each service
only its own variables above. It pulls the project's images, and
`deploy/compose.build.yaml` builds them from a checkout instead, as the
[releases contract](releases.md) says (ADR-0149). `init` writes the file into the directory named
by `SIBILLO_CONFIG_DIR` in the environment of the `docker compose` command,
`deploy/` by default. The file holds:

| Variable | Written by `init` | Meaning |
|---|---|---|
| `SIBILLO_POSTGRES_PASSWORD` | yes | Password of PostgreSQL's superuser, used by the database initialization, backups and restores. |
| `SIBILLO_OWNER_PASSWORD` | yes | Password of `sibillo_owner`, used by migrations and `setup`. |
| `SIBILLO_APP_PASSWORD` | yes | Password of `sibillo_app`, used by the API and the worker. |
| `SIBILLO_SECRET_KEY` | yes | As above. |
| `SIBILLO_SANDBOXD_TOKEN` | yes | As above. |
| `SIBILLO_BACKUP_KEY` | yes | As above. Keep a copy away from the server: without it, no archive can be restored. |
| `SIBILLO_BACKUP_DIR` | no | The host folder for archives, relative to `deploy/` or absolute; default `./backups`. |
| `SIBILLO_PUBLISH` | no | Where the API is published, `HOST:PORT`; default `127.0.0.1:8080`. |
| `SIBILLO_VERSION` | no | The version of the project's images that `compose.yaml` pulls, such as `0.1.0-alpha.1`; default the channel of `compose.yaml`, such as `alpha` (ADR-0149). |
| `COMPOSE_FILE` | no | Read by Docker Compose itself: `compose.yaml:compose.build.yaml` in a checkout that builds its images. |
| `SIBILLO_IMAGE_TAG` | no | The tag of the images `compose.build.yaml` builds; default `local`. Only the end-to-end tests set it, so that their images are never a deployment's (ADR-0133). |
| `SIBILLO_TRUSTED_PROXIES`, `SIBILLO_RUN_RETENTION_DAYS`, `SIBILLO_RUN_REQUEST_LIMIT`, `SIBILLO_MCP_CALL_SECONDS`, `SIBILLO_TEMPORARY_SWEEP_SECONDS`, `SIBILLO_TASK_SWEEP_SECONDS`, `SIBILLO_SANDBOX_MINIMUM_GVISOR_RELEASE`, `SIBILLO_SANDBOX_RESOLVER`, `SIBILLO_SANDBOX_CPUS`, `SIBILLO_SANDBOX_MEMORY_MB`, `SIBILLO_SANDBOX_PROCESSES`, `SIBILLO_SANDBOX_COMMAND_TIMEOUT_SECONDS`, `SIBILLO_SANDBOX_MAX_OUTPUT_BYTES`, `SIBILLO_SANDBOX_MAX_RUNNING`, `SIBILLO_SANDBOX_MAX_FILE_CONTAINERS`, `SIBILLO_SANDBOX_IDLE_MINUTES`, `SIBILLO_SANDBOX_WORKSPACE_QUOTA_MB`, `SIBILLO_SANDBOX_DISK_MB`, `SIBILLO_BACKUP_TIME`, `SIBILLO_BACKUP_KEEP`, `SIBILLO_UPLOAD_MAX_MB`, `SIBILLO_PUBLIC_ORIGIN` | no | Passed to the services that read them, with the defaults above. |

## Migrations

`python -m sibillo_server migrate`, which first refuses a Compose file older
than the image needs (OPS-012, ADR-0149), then runs
`python -m alembic -c migrations/alembic.ini upgrade head`, from the
repository root; the latter alone migrates without the check, as the tests
do. After the Alembic revisions it runs the DBOS system
migrations in the `dbos` schema, granting `sibillo_app` access (ADR-0052).

| Variable | Required | Default | Meaning |
|---|---|---|---|
| `SIBILLO_DATABASE_URL` | yes | — | The same URL form, for `sibillo_owner`. |
| `SIBILLO_COMPOSE_VERSION` | for `migrate` | — | The version of the Compose file, which `compose.yaml` sets; `migrate` exits `78` when it is missing or lower than the image needs. |
