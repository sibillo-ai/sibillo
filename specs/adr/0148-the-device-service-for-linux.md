# ADR-0148: The device service for Linux

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** @tapionx
- **Related:** DEV-001, DEV-003, DEV-007, DEV-009, DEV-011, DEV-012, DEV-013, DEV-014, UX-047, AGT-003, AGT-014, AGT-018, AUTH-004, ADR-0049, ADR-0063, ADR-0131, ADR-0147

## Context

ADR-0147 built the device connection, the device calls and the device
status with the web app as the first connected device. What is left of
ADR-0063 is the program that runs on the household's own machines: pairing
it to one user, the tools it offers, the account it runs as, and how it
reaches a machine and stays up to date.

The device service runs, always on, on servers, desktops and laptops, mostly
Debian and Ubuntu in the maintainer's household, but on any Linux in
others. It executes commands chosen by a model, possibly as root, so its own
code and the code it depends on are part of what a household trusts. Its
version will not follow the instance's: a package manager updates the one,
the instance admin the other.

## Decision

1. **Go, with its standard library only.** The device service is a Go
   program, `src/device/`, whose module has no dependency: TLS, HTTP, JSON,
   processes, files and regular expressions come from the standard library,
   and the WebSocket client of RFC 6455 is written in the module. It builds
   to one static binary per architecture (`amd64`, `arm64`, `armv7`), which
   runs on any Linux of that architecture, with nothing to install beside
   it. It is built and tested in a container, never with a toolchain on the
   host (`deploy/images/device/`).
2. **Pairing with a code the device shows,** in the manner of the device
   authorization grant of RFC 8628 (DEV-001). `sibillo-device pair <url>`
   asks the instance for a pairing, without an account, and shows a code of
   eight letters and digits, valid for ten minutes, and the page to enter
   it in; it then polls the instance. A signed-in user types the code in the
   app, which shows them the machine's name and operating system, the
   address the request came from and when it was made, with a warning to
   confirm only a code their own machine shows; they name the device and
   confirm. The next poll receives the device credential, once. Starting a
   pairing and looking up a code are rate-limited.
3. **A device credential is not a sign-in.** A paired device is a device
   session of kind `sibillo-device`, so that its connections, calls and
   status are those of every connected device; its token is the device
   credential, of which the instance keeps only a hash. The credential is
   accepted only by the device connection, as `Authorization: Bearer`, never
   by the API, and a cookie is accepted only for a session of the web app.
   It does not expire with use, as a sign-in does (ADR-0049, ADR-0131): an
   always-on server must not drop off after a quiet season. It ends when its
   user revokes the device, or when their account is disabled or given a new
   initial password, and the device's connection is closed at once (DEV-011).
   Paired devices are listed and revoked with the user's devices, not with
   their sign-ins (AUTH-004).
4. **The tools.** The device service offers `run_command`, `read_file`,
   `write_file`, `edit_file`, `list_directory`, `find_files` and
   `search_text` (DEV-003). The model is offered them as `device_<tool>`,
   since the sandbox has tools of the same names, each with a `device`
   argument as for the web app (ADR-0147, point 6), and with Sibillo's own
   descriptions and input schemas. `run_command` runs `bash -c` with no
   terminal and stdin closed, in a working directory the call may give, for
   at most the call's timeout, 120 seconds by default and 600 at most; on a
   timeout the whole process group is killed. Paths are absolute, or
   relative to the home directory of the service's account.
5. **Output is bounded on the device.** A result's text is at most 10 000
   characters, under the instance's own bound (AGT-014). A longer output is
   cut to its beginning and end, and kept whole in the service's state
   directory on the device for 24 hours, where `device_read_file` reads the
   rest; what a device holds does not leave it unless the model asks for it.
   The instance still bounds what it receives, since a device is not trusted
   to behave.
6. **Least privilege, changed on the device.** The service runs as the
   dedicated system user `sibillo-device`, without `sudo` (DEV-007). Its
   owner may choose, on the device, with `sudo sibillo-device configure`, to
   run it as an existing user (`--as-user <name>`, for one's own files and
   checkouts), as the dedicated user with `sudo` (`--sudo`), or as root
   (`--root`). The choice is written as a drop-in of the systemd unit, and a
   file in `sudoers.d` for `--sudo`; the device's status says which account
   it runs as and whether it has `sudo`, so that the user and the model know.
   The credential is handed to the service by systemd's credentials, so it
   stays readable by root alone whatever account the service runs as.
7. **Packages, a tarball and repositories.** Each release builds a `.deb` and
   an `.rpm` for each architecture, and a tarball with the binary (DEV-012).
   The packages install the binary, a systemd unit and a `sysusers.d` file
   that creates the dedicated user; they never pair, since a package manager
   does not wait for a code. The tarball's binary sets itself up with
   `sudo sibillo-device install`, the same files written by its own code, for
   any other Linux with systemd. Signed apt and rpm repositories serve the
   packages from `https://sibillo.org/apt` and `https://sibillo.org/rpm`,
   GitHub Pages of the project's repository, built by a release workflow of
   the monorepo next to the project's public site; the key that signs them
   is a secret of an environment that only the release workflow reads, after
   a maintainer's approval (DEV-013). The repositories come with the release
   engineering of phase 4; the packages come now.
8. **Protocol versions.** The device protocol has a version, a number that
   grows only with a change a device or an instance of the previous version
   could not follow. Each side states the range it supports: the device in
   the handshake and when it starts a pairing, the instance in its answers
   to both. The highest version in both ranges is used; when there is none,
   the instance refuses the handshake or the pairing with the range it
   supports, the device says which of the two needs an update, and the app
   shows it for the device (DEV-014). The web app, served by the instance,
   always speaks the instance's version.

## Consequences

- The household's machines are reachable from the assistant, behind an
  approval of every call (AGT-018). The approval shows the command or the
  path, and the device's name; what a device returns is untrusted content
  (AGT-003, T-28).
- The project has a second language. Its module has no dependency, so there
  is no supply chain to watch for it beyond Go itself, pinned by the digest
  of its image; the WebSocket client, a few hundred lines, is the project's
  to maintain and test.
- A pairing code is a phishing target: a stranger who has someone confirm
  the code of the stranger's machine receives that person's approved calls
  and can answer them (T-34). The confirmation shows where the request comes
  from, warns, and the device appears in the user's list, which they can
  revoke.
- A device credential is a long-lived secret on the device; a device revoked
  is the remedy if it leaks (T-30). It is never usable as a sign-in, so a
  leaked one gives no access to the user's conversations.
- A device that runs as root, or with `sudo`, is a full administrator of its
  machine for whoever can make its user approve a command; that is its
  owner's explicit choice, and it shows.
- The repositories' signing key becomes the most valuable secret of the
  project: whoever holds it can ship code to every machine that installed
  the packages (T-35).
- Coding on one's own laptop needs `--as-user`; the dedicated user reads only
  what is readable by everyone.

## Alternatives considered

- **Python, the language of the rest of the repository:** the same tooling
  and tests, but a runtime of the right version on every machine, which
  Debian and Ubuntu do not ship alike, and packages that carry it.
- **Rust:** strong guarantees and smaller binaries, but its standard library
  has no TLS, HTTP or JSON, so it cannot be built without libraries; cross
  compilation and builds are slower.
- **A pairing token made in the app and given to the installer:** no
  polling, but a secret that passes through a terminal or a script; the code
  shown by the device keeps the secret on the device.
- **A credential that expires like a sign-in:** a server left alone for a
  season would need pairing again; revocation is the remedy instead.
- **The installer choosing the account:** a package cannot ask, so the
  choice moves to a command run on the device after it is installed.
- **Snap or Flatpak:** Flatpak is for desktop applications, and a confined
  snap cannot run a shell on its system.
- **Only a shell script piped from the network:** common, but untested code
  run as root; the binary's own `install` is tested like the rest.
- **Exact version match:** an automatic update of either side would
  disconnect every device until the other followed.
