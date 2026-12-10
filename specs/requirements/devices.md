# DEV — Connected devices

A user's own machines and phone, connected to the instance, offering tools
that run on them: diagnosing a server, installing updates, reading logs,
editing files. Background: ADR-0063. The web app is the first device, on
the protocol the device service uses (ADR-0147); the device service for
Linux is ADR-0148.

## DEV-001: Pairing a device to one user

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration, security

A user MUST be able to pair a device to their account by confirming, while
signed in, a code the device service shows. A paired device MUST belong to
exactly one user and MUST NOT be shared with or usable by any other user. The
user MUST be able to list their devices and revoke any of them; a revoked
device MUST be disconnected at once and unable to reconnect.

A code MUST be valid for ten minutes and confirmed once. Before the user
confirms it, the app MUST show the name and operating system the device
gave, the address its request came from and when it was made, with a
warning to confirm only a code shown by their own machine. The device MUST
receive its device credential once, on its first poll after the
confirmation. Starting a pairing MUST be limited per source address, and
looking up a code per user. The device credential MUST be accepted only by
the device connection, never as a sign-in of the API; it MUST NOT expire
with time, and MUST end when the device is revoked, or the user's account
is disabled or given a new initial password. Paired devices MUST NOT be
listed among the user's sign-ins (AUTH-004) (ADR-0148).

Rationale: a stranger may try to have a user confirm the code of the
stranger's machine, which would then receive the user's approved calls
(T-34).

## DEV-002: Outbound connection

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

A device MUST connect to the instance on its own initiative, over the
instance's public endpoint, so that a device never needs an open port, and
MUST offer its tools over that connection with the Model Context Protocol,
as the device protocol contract says. Tool calls and their results MUST
travel over that connection only. Each connection MUST be recorded with when
it opened and closed, kept 30 days and visible only to the device's owner;
a connection whose status was not refreshed for two minutes MUST count as
closed (ADR-0147).

## DEV-003: The device service's tools

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

On Linux, the device service MUST offer the tools `run_command`, `read_file`
(with line ranges), `write_file`, `edit_file` (replacing an exact piece of
text), `list_directory`, `find_files` and `search_text`, which the model is
offered as `device_<tool>`, as the device protocol contract describes them.
`run_command` MUST run its command with `bash -c`, without a terminal and
with stdin closed, and MUST kill the command's whole process group after its
timeout, 120 seconds unless the call gives another of at most 600. The text
of a result MUST be at most 10 000 characters; a longer output MUST be cut
to its beginning and end and kept whole on the device for 24 hours, where
`device_read_file` can read the rest (AGT-014). The agent's instructions
MUST tell it to search before reading and to read only what it needs
(ADR-0148).

## DEV-004: Several devices in one run

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

The tools of the user's connected devices MUST be offered to the agent
alongside the sandbox's tools, once per kind of device, each with an
argument that names the device, so that one run can act on the sandbox and
on several devices. The run's instructions MUST list the user's devices that
connected in the last 30 days, with their name, kind, whether they are
online and when they were last seen; a call MUST name one of them. Devices
of other users MUST NOT be offered, listed or reachable (ADR-0147).

Only the tools that Sibillo defines for the device's kind, among those the
device lists, MUST be offered, with Sibillo's own descriptions and input
schemas; what a device says of its tools MUST NOT reach the model.

## DEV-005: A call waits for an offline device

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

An approved tool call to a device MUST end the run with an interrupt that
names the device, and MUST be sent to the device once it is connected; an
approved call to a device that is offline MUST wait until the device
reconnects, without a timeout, unless the user gives up on it or answers it
themselves. The device's result MUST be accepted only for a call that is
pending and was sent to that device, only once, and MUST continue the run
in a resume run. A conversation with such a call MUST be marked as waiting
in the conversation list (ADR-0147).

## DEV-006: Device status

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** integration

A connected device SHOULD report a short status when it connects and about
once a minute: its kind and version, operating system, and, where
available, uptime, free disk space, temperature and battery; the web app
reports its browser and whether it is visible in place of uptime and disk.
Online and last seen come from its connections (DEV-002). Only the latest
status is kept, and only the device's owner can see it (ADR-0147).

## DEV-007: Least privilege by default

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

The device service MUST run as a dedicated unprivileged user without `sudo`
by default. Running it as another existing user, with `sudo` rights or as
root MUST be an explicit choice of the device's owner, made on the device
with `sibillo-device configure`. The device's status MUST say which account
the service runs as and whether it has `sudo`, and its credential MUST stay
readable by root alone, whatever the account (ADR-0148).

## DEV-008: The web app as a device

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** e2e, unit

Each device session of the web app SHOULD be a connected device of its user,
without pairing, named by the session's device name, which the user can
change, and removed with the session. The web app SHOULD name its session
by the browser and the operating system, such as "Chrome on Linux", in the
interface language, never by the browser's whole user agent. While open in the foreground, the web
app SHOULD keep its device connection open, report its status and offer the
tools `current_location`, `take_photo` and `pick_file`, each subject to the
browser's own permissions; it SHOULD close the connection when hidden. A
photo or a picked file SHOULD be uploaded into `/workspace/uploads/` of the
conversation's workspace, within the instance's upload limit, and the model
SHOULD receive its path (ADR-0147).

## DEV-009: Platforms

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

The device service MUST support Linux with systemd on `amd64`, `arm64` and
`armv7`, as one static binary per architecture that needs nothing else
installed. Support for macOS and Windows MAY follow later (ADR-0148).

## DEV-010: Events that scripts of a device emit

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** integration, security

The device service SHOULD offer the command `sibillo-device emit
<description>`, by which any script, timer or hook of the machine says that
something happened, with optional data given as an argument or on stdin.
A description MUST be one line of 1 to 200 characters, and data text of at
most 64 KiB, cut to its beginning and end when longer. Only root and the
members of the group `sibillo-emit`, of which the service's account is one,
MUST be able to emit; any other account MUST be refused.

An event MUST be queued on the device, with the account that emitted it and
when, whether or not the service or its connection is up, and MUST stay
queued until the instance acknowledges it, so that events emitted while the
device is offline arrive once it connects. The queue MUST hold at most 1000
events, dropping the oldest, and the device status MUST say how many were
dropped. The device service MUST deliver its events over the device
connection with the MCP Events extension, as one event type,
`device_event`, as the device protocol contract says; the instance MUST
record each event once, by its event ID. The web app emits no events
(ADR-0150).

The agent's instructions MUST tell it how to write scripts that emit: emit
when a state changes rather than while it lasts, keeping the previous state
on the device, put the evidence in the data, and install them for the
service's account unless the device's owner gave it `sudo` (DEV-007).

Rationale: what is worth watching on a machine cannot be listed in advance,
and the machine's own cron, timers and hooks already decide when something
happens, without a model and at no cost.

## DEV-015: Tasks fired by a device's events

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** integration, security

A user SHOULD be able to give their task a trigger on the events of one of
their paired devices. Only the device's owner MUST be able to choose a
device for a trigger, and a revoked device MUST fire nothing. Every event of
the device SHOULD fire each task that has such a trigger, once per event,
within the limits of TSK-009; the conversation's first message MUST hold the
device's name, the event's description and data and the account that emitted
it as untrusted content (TSK-002, AGT-003), and the data MUST be bounded as
tool results are (AGT-014). A trigger on a device's events MUST count as an
event trigger in the check of TSK-005. No tenant admin reviews a device's
event type (ADR-0150).

## DEV-016: A device's events are listed

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** integration

The instance SHOULD keep the events each device delivered in the last 30
days, at most the latest 100, each with its description, data, account, when
it was emitted and received, and what it did: the tasks it fired, the tasks
that skipped it because they were paused or over their limit, or that no
task listens to the device. Only the device's owner MUST be able to read
them, and they MUST be deleted with the device (ADR-0150).

Rationale: an event that fires nothing is not an error, and the list is how
the user sees that a script works.

## DEV-011: An authenticated device connection

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** security

The device connection MUST be authenticated before any MCP message is
exchanged: the web app's by a valid device session, and only when the
handshake's `Origin` is the instance's public origin; the device service's
by its own device credential (DEV-001). A connection whose session or
credential is revoked or expires MUST be closed at once. A connection MUST
act only as the device it authenticated as, of its own user (ADR-0147).

Rationale: a WebSocket handshake carries cookies but no CSRF token, so
another site could otherwise open the device connection with the user's
session, receive their calls and answer them.

## DEV-012: Packages of the device service

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

The device service MUST be built, from the repository alone, as a `.deb`
and an `.rpm` for each architecture of DEV-009, and as a tarball with its
binary. Installing a package MUST install the binary, a systemd unit and
the dedicated user of DEV-007, and MUST NOT pair the device or start the
service unpaired. The binary of the tarball MUST set itself up the same way
with `sibillo-device install`, and undo it with `sibillo-device uninstall`.
Pairing MUST be the command `sibillo-device pair` (ADR-0148).

## DEV-013: Repositories of the packages

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** integration

The packages of DEV-012 SHOULD be served from signed apt and rpm
repositories at `https://sibillo.org/apt` and `https://sibillo.org/rpm`,
rebuilt at every release from the packages of every device service release
and published with the project's site, so that installed devices receive
updates from their package manager. The rpm packages, the apt `InRelease`
and `Release` and the rpm `repomd.xml` MUST be signed with a subkey of the
project's key, readable only by the release workflow after a maintainer's
approval, and the key's public part published at `https://sibillo.org/sibillo.asc`
(ADR-0148, ADR-0149).

Rationale: whoever signs the repositories ships code to every machine that
installed the packages (T-35).

## DEV-014: Versions of the device protocol

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

A device and the instance MUST each state the range of device protocol
versions they support, and MUST use the highest version in both. When the
ranges do not meet, the instance MUST refuse the device connection and the
pairing with the range it supports and its version, the device service MUST
say whether the device or the instance needs an update, and the user's list
of devices MUST show which (ADR-0148).

Rationale: a package manager updates a device on its own schedule, and the
instance admin the instance on theirs.
