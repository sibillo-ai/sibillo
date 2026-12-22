# Updates, backups and logs

Keeping an installation up to date, backed up and healthy. The files and
folders named here, such as `.env` and `backups/`, are in the installation's
directory: the one where you ran `init`, or `deploy/` in a checkout.

## Updating

Sibillo never checks for new versions by itself: it sends nothing to the
project, so look at the [releases and their changelog](https://github.com/sibillo-ai/sibillo/releases)
now and then; **Settings**, then **Updates**, reminds the instance's
administrator, with the version it runs (UX-048). To update, in the
installation's directory:

```bash
docker compose pull
docker compose up --detach --wait
```

The database is migrated before the API and the worker start. When a
release needs a new Compose file, `migrate` stops before it changes
anything and says so (OPS-012): `docker compose run --rm init` writes the
new file, keeping `.env`, your search settings and the previous Compose file
as `compose.yaml.previous`; then run `up` again. When `up` ends with
`service "migrate" didn't complete successfully`, Sibillo stays stopped, with
its data as it was, and `docker compose logs migrate` says why. A checkout updates with
`git pull` and `docker compose up --detach --build --wait`.

From `0.1.0` on, any release updates to any later one with these two
commands, even when you skipped the releases between them, and without any
step of yours on the data (OPS-005). Make a backup first
(`docker compose exec backup python -m sibillo_server backup`): a migration
that fails leaves the database as it was, and the previous version still
runs on it, but there is no way back to an earlier version but a backup
made before, since `migrate` refuses a database that a later version
migrated. An answer the assistant was writing when the update stopped the
worker ends as interrupted: send the message again. A backup made by an
earlier release restores into a later one, which migrates it.

Until the first release, `0.1.0`, the database schema is rewritten instead
of migrated (ADR-0071), and the alpha releases promise no upgrade from one
to the next, nor to `0.1.0`: `migrate` refuses an alpha's database. After
an update whose release notes say so, set the installation up again, which
deletes its conversations, accounts and settings; `.env` and its secrets
stay:

```bash
docker compose down --volumes
docker compose up --detach --wait
docker compose run --rm setup
```

## Backups

The `backup` service backs everything up every night at 03:00 UTC
(`SIBILLO_BACKUP_TIME`) into `backups/` (`SIBILLO_BACKUP_DIR`), and keeps the
newest 14 archives (`SIBILLO_BACKUP_KEEP`). Each archive is one encrypted file
with the database, the secret key and every workspace (ADR-0077). To make
one now:

```bash
docker compose exec backup python -m sibillo_server backup
```

Archives are encrypted with `SIBILLO_BACKUP_KEY` from `.env`. **Keep a
copy of that key away from the server**, for example in your password
manager: without it, no archive can be restored. An installation from
before backups gets its key with `docker compose run --rm --no-deps init`,
which adds only missing secrets. `/health` reports `degraded` when the last
backup failed or is more than two days old.

A backup waits up to ten minutes for answers in progress, then goes on, and
its manifest names the chats that were still answering. Nothing unencrypted
is ever written to the backup folder, even when a backup is stopped halfway
(ADR-0130).

Copy the archives elsewhere too, for example with restic:
`restic -r sftp:nas:/backups/sibillo backup backups`, as root, which
owns them. They are already encrypted, and authenticated with your backup key: a restore refuses
an archive that was not made with it, so a copy someone else changed cannot
be restored. Archives made before this check cannot be restored by this
version.

## Restore

Into a fresh installation, on this server or another one, with the same
version of Sibillo:

1. Install as the [README](../../README.md#quick-start) says, with `init` and `up`,
   but without `setup`.
2. In the new `.env`, replace `SIBILLO_BACKUP_KEY` with your saved key,
   then put the archive into `backups/`, as root, which owns the folder:
   `sudo cp sibillo-20261106T030000Z.tar.age backups/`.
3. Restore, then restart with the restored secret key:

```bash
docker compose run --rm restore /backups/sibillo-20261106T030000Z.tar.age
docker compose up --detach --wait
```

The archive holds the secret key, but nothing else of `.env`: set again what
you had changed there, such as `SIBILLO_PUBLIC_ORIGIN`, without which
passkeys do not work, `SIBILLO_TRUSTED_PROXIES` or your identity provider.
Everyone's accounts, connections and conversations are back; the archive's
place in the last command is `/backups/`, where the container sees the folder.

To bring back only one user's workspaces from an earlier archive, for example
after something went wrong in them, in a running instance:

```bash
docker compose run --rm restore --workspace alice /backups/sibillo-20261101T030000Z.tar.age
```

## Logs

Every service logs to Docker, so `docker compose logs` shows them, for
example `docker compose logs --follow worker`. Docker keeps at most three
files of 10 MB per service and drops the oldest lines first (OBS-005), with
no change to the host: services created before this setting get it when they
are recreated, as `docker compose up --detach --wait` does after an update. Logs
never carry messages, files, memory or credentials (OBS-003), and nothing
sends them anywhere. Sibillo collects no metrics (OBS-002, ADR-0104).

## Uninstall

In the installation's directory (`sibillo/deploy` in a checkout):

```bash
docker compose down --volumes
```

This deletes the database, with every account and conversation, and the
sandbox engine, with every sandbox and workspace. Nothing of Sibillo is left
on the host but the images, which `docker compose down --volumes --rmi all`
removes too.

## Upgrading an installation that had gVisor on the host

Earlier versions ran the sandboxes in the host's Docker, with gVisor
installed on the host. The database stays where it is, but workspaces do not
move by themselves: make a backup before the upgrade, and bring each user's
workspaces back from it after.

```bash
cd sibillo/deploy
docker compose exec backup python -m sibillo_server backup   # before updating the code
docker compose down
docker ps -aq --filter label=dev.sibillo.sandbox | xargs -r docker rm -f
docker volume ls -q --filter label=dev.sibillo.sandbox | xargs -r docker volume rm
docker network rm sibillo-sandboxes
git pull
docker compose up --detach --build --wait
docker compose run --rm restore --workspace alice /backups/THE-ARCHIVE-YOU-MADE.tar.age
```

Run the last command once for each user. gVisor on the host is no longer
used, and can be removed.
