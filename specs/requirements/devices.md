# DEV — Connected devices

A user's own machines and phone, connected to the instance, offering tools
that run on them: diagnosing a server, installing updates, reading logs,
editing files. Background: ADR-0063. The web app is the first device, on
the protocol the device service will use (ADR-0147).

## DEV-001: Pairing a device to one user

- **Status:** draft
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

A user MUST be able to pair a device to their account by confirming, while
signed in, a code the device service shows. A paired device MUST belong to
exactly one user and MUST NOT be shared with or usable by any other user. The
user MUST be able to list their devices and revoke any of them; a revoked
device MUST be disconnected at once and unable to reconnect.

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

- **Status:** draft
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

On Linux, the device service MUST offer the tools `run_command`, `read_file`
(with line ranges), `write_file`, `edit_file` (replacing an exact piece of
text), `list_directory`, `find_files` and `search_text`. Output returned to
the instance MUST be bounded like the sandbox's (AGT-014), and the agent's
instructions MUST tell it to search before reading and to read only what it
needs.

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

- **Status:** draft
- **Priority:** MUST
- **Phase:** 3
- **Verification:** integration

The device service MUST run as a dedicated unprivileged user without `sudo`
by default. Running it with `sudo` rights or as root MUST be an explicit
choice of the device's owner at installation.

## DEV-008: The web app as a device

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** e2e

Each device session of the web app SHOULD be a connected device of its user,
without pairing, named by the session's device name, which the user can
change, and removed with the session. While open in the foreground, the web
app SHOULD keep its device connection open, report its status and offer the
tools `current_location`, `take_photo` and `pick_file`, each subject to the
browser's own permissions; it SHOULD close the connection when hidden. A
photo or a picked file SHOULD be uploaded into `/workspace/uploads/` of the
conversation's workspace, within the instance's upload limit, and the model
SHOULD receive its path (ADR-0147).

## DEV-009: Platforms

- **Status:** draft
- **Priority:** MUST
- **Phase:** 3
- **Verification:** e2e

The device service MUST support Linux. Support for macOS and Windows MAY
follow later.

## DEV-010: Events of a connected device

- **Status:** draft
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** integration

The device service SHOULD emit events over its connection with the MCP
Events extension, such as low disk space, a failed service or a finished
update, which its user can use as triggers of their tasks as for a remote MCP
server's (TSK-008). Only the device's owner MUST be able to subscribe to them
(ADR-0106).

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
