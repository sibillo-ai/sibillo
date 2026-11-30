# Device service contract

The program `sibillo-device`, the device service for Linux (DEV-001,
DEV-003, DEV-007, DEV-009, DEV-010, DEV-012, DEV-014, ADR-0148, ADR-0150): its commands, its
files and how it is built. It talks to the instance as the
[device protocol contract](device-protocol.md) says, with the kind
`sibillo-device`, and supports device protocol versions 1 to 1.

## Build

From the repository root,

```
docker build --file deploy/images/device/Dockerfile --tag IMAGE .
```

builds and checks the service in containers only, into an image whose
directory `/out` holds the files below, which `docker create` and
`docker cp CONTAINER:/out/. DIR` copy to `DIR`; every base image of the
build is pinned by its digest (REPO-012):

| File | What |
|---|---|
| `sibillo-device-linux-amd64`, `sibillo-device-linux-arm64`, `sibillo-device-linux-armv7` | The static binaries |
| `sibillo-device_<version>_amd64.deb`, `_arm64.deb`, `_armhf.deb` | The Debian packages |
| `sibillo-device-<version>-1.x86_64.rpm`, `.aarch64.rpm`, `.armv7hl.rpm` | The RPM packages |
| `sibillo-device-<version>-linux-<arch>.tar.gz` | A directory `sibillo-device-<version>-linux-<arch>/` with the binary `sibillo-device` |
| `SHA256SUMS` | The SHA-256 of every other file, as `sha256sum` writes them |

A release publishes these files, signed, and the repositories at
`sibillo.org` serve its packages, as the [releases contract](releases.md)
says (DEV-013, ADR-0149).

The build fails when the Go code is not formatted (`gofmt`), when `go vet`
finds a problem, or when the module has a dependency.

## Commands

Every command but `run`, `version` and `emit` needs root. A command that fails
writes why on stderr and exits with a code other than 0.

| Command | What it does |
|---|---|
| `sibillo-device version` | Prints `sibillo-device <version> (device protocol <min>-<max>)` |
| `sibillo-device pair <instance URL>` | Starts a pairing, prints `Pairing code: XXXX-XXXX` and `Confirm it at <instance URL>/settings?section=devices`, each on a line of its own, and polls. Once confirmed, writes the configuration and the credential, prints `Paired as "<name>".`, and, when systemd runs, enables and starts the service. Exits `1` when the code expires, `2` when the protocol versions do not meet, after printing whether the device or the instance needs an update |
| `sibillo-device run` | The service: keeps the device connection, reports the status and runs the tools; exits `0` on `SIGTERM`, `3` when it is not paired, `4` when its device was revoked (`4401`) |
| `sibillo-device emit <description> [--data <text>]` | Queues a device event (DEV-010): its description, one line of 1 to 200 characters, and its data, the text of `--data`, or stdin when it is `-`, cut to its first 48 KiB and last 15 KiB, with a line in between, when longer than 64 KiB. Allowed to root and the members of `sibillo-emit`; exits `5` for another account and `6` for a description that is empty, too long or not one line. Needs neither the service nor the connection; prints nothing and exits `0` once the event is queued |
| `sibillo-device status` | Prints the instance, the device's name and the account it runs as, the latest state of its connection, from its state file, and the events queued and dropped |
| `sibillo-device configure --dedicated`, `--as-user <name>`, `--sudo` or `--root` | Chooses the account the service runs as (DEV-007), adds it to the group `sibillo-emit`, and restarts the service when systemd runs |
| `sibillo-device install` | Sets the binary up as the packages do (DEV-012): copies itself to `/usr/local/bin/sibillo-device`, writes the unit to `/etc/systemd/system/`, the user and the group to `/etc/sysusers.d/` and the spool to `/etc/tmpfiles.d/`, and creates them; it does not start the service |
| `sibillo-device uninstall` | Stops the service and removes what `install` wrote; with `--purge`, also the configuration and the state |

The instance URL must be `https`, except for a loopback host, which may be
`http`. `run` reconnects as the device protocol contract says; after `4409`
it waits 60 seconds, and after a refusal for its protocol version, an hour.

## Files

| Path | What |
|---|---|
| `/etc/sibillo-device/config.json` | `{"instance": <URL>, "device_id": <ID>, "name": <name>}`, mode `0644` |
| `/etc/sibillo-device/credential` | The device credential, mode `0600`, owned by root |
| `/var/lib/sibillo-device/` | The state directory, owned by the service's account: `state.json`, the latest state of the connection, and `outputs/`, the whole outputs that a result cut (DEV-003), each mode `0600`, removed after 24 hours |
| `sibillo-device.service` | The systemd unit: `User=sibillo-device`, `NoNewPrivileges=yes`, `StateDirectory=sibillo-device`, `LoadCredential=credential:/etc/sibillo-device/credential`, `ConditionPathExists=/etc/sibillo-device/credential`, `Restart=on-failure`, `RestartPreventExitStatus=3 4` |
| `sibillo-device.conf` of `sysusers.d` | The system user `sibillo-device`, home `/var/lib/sibillo-device`, no login shell; the system group `sibillo-emit`, of which `sibillo-device` is a member |
| `sibillo-device.conf` of `tmpfiles.d` | The spool `/var/spool/sibillo-device/events/` |
| `/var/spool/sibillo-device/events/` | The queue of device events (DEV-010, ADR-0150), owned by root and the group `sibillo-emit`, mode `2770`: one file per event, `<event ID>.json`, `{description, data, account, emitted_at}`, mode `0660`, written under a temporary name and renamed. An event ID is the time of emission in nanoseconds, 20 digits, followed by `-` and 8 random hexadecimal characters. At most 1000 events: `emit` removes the oldest to make room, and adds one to the count in the file `dropped` of the spool, mode `0660`, which the service reads. The service removes an event once the instance acknowledged it |
| `/etc/systemd/system/sibillo-device.service.d/account.conf` | Written by `configure` for any account but the dedicated one: `User=` of the account, and, for `--sudo` and `--root`, `NoNewPrivileges=no` |
| `/etc/sudoers.d/sibillo-device` | Written by `configure --sudo`, removed by any other choice: `sibillo-device ALL=(ALL) NOPASSWD: ALL` |

The service reads its credential from `$CREDENTIALS_DIRECTORY/credential`
when systemd gives it one, else from the configuration directory. The
environment variables `SIBILLO_DEVICE_CONFIG_DIR` and
`SIBILLO_DEVICE_STATE_DIR` move the configuration and the state directory,
for tests; the state directory is otherwise `$STATE_DIRECTORY`, when systemd
gives one.

## Packages

The `.deb` and the `.rpm` are named `sibillo-device`. They install
`/usr/bin/sibillo-device`, the unit in `/usr/lib/systemd/system/`, the
user and the group in `/usr/lib/sysusers.d/` and the spool in
`/usr/lib/tmpfiles.d/`, create them as they are installed, and
never pair or start the service. Removing a package stops the service and
keeps `/etc/sibillo-device/`.

## Status

The service reports, as `notifications/sibillo/status`, `kind`, `version`,
`os` (the `PRETTY_NAME` of `/etc/os-release`, else `Linux`), `hostname`,
`uptime_s`, `disk_free_bytes` of the file system of its state directory,
`temperature_c` where the kernel gives one, `account`, the name of the
account it runs as, `sudo`, whether that account may run `sudo` without
a password, and, when it delivers device events, `events_queued` and
`events_dropped`.
