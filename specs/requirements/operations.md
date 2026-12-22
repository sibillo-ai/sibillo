# OPS — Deployment and operations

How Sibillo is installed, exposed, upgraded and backed up. Background:
ADR-0007, ADR-0018.

## OPS-001: Docker Compose deployment

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** e2e, design

The system MUST be deployable on a single host with Docker Compose, with
every component running in a container, from a documented configuration file.
The host MUST need Docker Engine with Compose and nothing else: no other
software installed, and no change to its Docker configuration or to its
firewall (SBX-025, ADR-0114). A slow host MUST NOT make the first start fail:
a service that is still starting MUST NOT be reported unhealthy for at least
5 minutes, and the sandbox engine, which imports the sandbox image, for at
least 15 (ADR-0168).

## OPS-002: Supported platforms are checked

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

The supported platforms are Linux on x86_64 and arm64 with Docker Engine,
cgroup v2 and privileged containers allowed. At startup the system MUST
check the platform, the availability of the
isolation runtime and the egress rules, and MUST report unsupported
configurations clearly, such as rootless Docker (ADR-0114).

## OPS-003: Minimal exposed surface

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** integration

By default the deployment MUST publish a single HTTP entry point. Databases,
queues, the sandbox driver, model servers and other internal services MUST
NOT be published on host ports. Services that need not reach the internet
MUST NOT be able to, and services MUST run without capabilities and with
read-only root filesystems where they work so (ADR-0134).

## OPS-004: No host execution

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** design

Components MUST NOT execute commands on the host on behalf of users or the
agent. All such execution MUST happen in sandboxes.

## OPS-005: Upgrades across versions

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** e2e

From `v0.1.0` on, an installation of any earlier release, not a
pre-release, MUST upgrade to the current one with the commands of an update
and without manual data migration, skipping the releases between them; a
failed upgrade MUST leave the database as the earlier release left it.
`migrate` MUST refuse a database that a later release migrated, and the
worker MUST end the runs that an update left without a workflow it can
recover. A restore MUST accept the backup archive of an earlier release and
upgrade it. Each instance release MUST keep its released database, and CI
MUST test the upgrade of the database from every released one, and of a
whole installation from the latest release (ADR-0155).

## OPS-006: Backup and restore

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** e2e

An operator command MUST back up an instance into one encrypted archive
holding its database, its secret key and its conversations' workspaces, and another
MUST restore it into a fresh installation with only the archive and its
backup key; a single user's workspaces MUST be restorable from an archive into
a running instance. Backup and restore MUST be documented, and CI MUST verify
that a backup can be restored into a working instance (ADR-0077). A run that
is still active MUST NOT stop a backup; nothing unencrypted MUST reach the
backup folder; and a restore MUST refuse an archive it cannot authenticate
with the backup key, or one with entries its manifest does not list
(ADR-0130). While a restore loads the database, no other client but a
superuser MUST be connected to it (ADR-0154). A restore given another backup
key than the archive's, or a path without an archive, MUST say which to
correct (ADR-0169).

## OPS-007: Verifiable release images

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** review

Release container images MUST be published at `ghcr.io/sibillo-ai` for
amd64 and arm64, as one multi-architecture image each, signed with keyless
cosign by the release workflow, and accompanied by a software bill of
materials and the provenance of their build (ADR-0018, ADR-0149).

## OPS-008: Models are not bundled

- **Status:** deprecated
- **Priority:** MUST
- **Phase:** 4
- **Verification:** review

Container images MUST NOT include model weights or voice models. They MUST be
downloaded at setup time, with their licenses shown to the instance admin.

Withdrawn: Sibillo reaches every model through a connection, and neither
ships nor downloads any (ADR-0151).

## OPS-009: Cloud VMs without hardware virtualization

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** e2e

The system MUST run, with all its isolation guarantees, on a host without
hardware virtualization support (no `/dev/kvm`), such as a cloud VM without
nested virtualization. It MAY use hardware virtualization when available, for
performance only.

## OPS-010: Nightly backups

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

The deployment MUST back the instance up every day, at a time the instance
admin can change, and keep a number of the newest archives the instance
admin can change, 14 by default (ADR-0077).

## OPS-011: Backups that fail are reported

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 1
- **Verification:** integration

The instance's health MUST be `degraded` when the newest backup attempt
failed, or when the last successful backup is older than two days
(ADR-0077).

## OPS-012: Updates by pull

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration, design

An installation MUST be made from the server image alone and updated with
`docker compose pull` and `docker compose up --detach`. `deploy/compose.yaml`
MUST name the project's images by the channel of `SIBILLO_VERSION`, which
follows every later release, build nothing, and state its version in `SIBILLO_COMPOSE_VERSION`; `migrate` MUST
refuse a Compose file older than the server image needs before it changes
anything, naming the command that writes the new one. `init` MUST write the
Compose file and the files it mounts next to `.env`, keep the previous
Compose file beside the new one, and never replace the search settings. A
checkout MUST be able to build the images instead, with a second Compose
file that changes only the services' images and builds (ADR-0149, ADR-0170).

Rationale: `pull` brings new images and never a new Compose file; an
installation must stop before an old file breaks it, not after.

