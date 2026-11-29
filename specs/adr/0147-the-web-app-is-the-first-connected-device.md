# ADR-0147: The web app is the first connected device

- **Status:** Accepted
- **Date:** 2026-11-29
- **Deciders:** @tapionx
- **Related:** DEV-002, DEV-004, DEV-005, DEV-006, DEV-008, DEV-011, AGT-003, AGT-012, AGT-018, AUTH-004, AUTH-005, API-008, UX-046, ADR-0025, ADR-0033, ADR-0049, ADR-0063, ADR-0083, ADR-0106, ADR-0108

## Context

ADR-0063 plans a device service for Linux and the web app as a device. The
service needs pairing, packaging, a dedicated user and an installer before
the first call reaches a machine. The web app is already installed and
signed in on every device of the household, and the user already approves
calls in it. Making it a device first tries the whole path, from the
connection to the approval and the result, on a small scale.

The web app must not take a shortcut the service could not take: it
announces its connection, reports its status, offers its tools over MCP and
receives calls through the same protocol the service will use, so that the
service only adds its own credential and its own tools.

Two facts shape the design. A browser cannot be reached by the instance: it
can only open a connection, and only while it is open, in the foreground
on phones. And a run is executed by the worker, while a device's
connection ends at an API process: the worker cannot hold the connection,
and a run should not wait, for days, on a device that is closed.

## Decision

1. **The device protocol is MCP over a WebSocket the device opens.** A
   device connects to `/v1/devices/connect` with the subprotocol `mcp` and
   is the MCP server of the connection; the instance is its client:
   `initialize`, `tools/list`, `tools/call`. The device reports its status
   with a notification of Sibillo's own. The contract is
   `specs/contracts/device-protocol.md` (DEV-002).
2. **A signed-in web app is a device.** Every device session of the web app
   is a connected device of its user, without a pairing code: being signed
   in is the pairing, and revoking the session, signing out or the expiry of
   ADR-0049 removes the device. Its name is the session's device name, which
   the user may change. The connection is authenticated by the session's
   cookie, and is refused unless its `Origin` is the instance's public
   origin, since a WebSocket handshake carries no CSRF token (AUTH-005,
   DEV-011). The device service will authenticate with a credential of its
   own (DEV-001).
3. **The web app connects while it is in the foreground** and closes its
   connection when it is hidden, so that "online" means that the user can
   act on the device. Every connection is recorded with when it opened and
   closed, kept 30 days and shown only to the device's owner. A connection
   whose status has not been refreshed for two minutes counts as closed at
   its last refresh, so that a crashed API process leaves no device online.
4. **Status.** About once a minute, and on connecting, the device reports
   its kind and version, its operating system and browser, whether it is
   visible, and its battery level and charging where the browser tells them.
   Only the latest status is kept (DEV-006).
5. **The instance offers only the tools it knows.** The device lists its
   tools, but the instance offers, of those listed, only the tools of the
   device's kind that Sibillo defines, with Sibillo's own descriptions and
   input schemas; a description or a schema a device sends is never shown
   to the model. A device that lies about its tools cannot inject
   instructions through them. What a device returns is untrusted content
   (AGT-003).
6. **One tool per kind of device, with a `device` argument.** The web app's
   tools are `current_location`, `take_photo` and `pick_file`, each with an
   argument `device` that names one of the user's devices of that kind. The
   instructions of the run list the user's devices that connected in the
   last 30 days, with their name, kind, whether they are online and when they
   were last seen; older devices are not offered. The list of tools does not
   grow with the household's devices (DEV-004).
7. **A device call is an interrupt.** Every call to a device is approved
   first (AGT-018). The approved call does not run in the worker: the resume
   run ends again, with an interrupt of reason `device_call` that names the
   device, and the call is stored. An API process that holds the device's
   connection, or the first that opens one, sends the call with `tools/call`;
   the device's result is checked against the stored call, bounded, kept,
   and starts the resume run once no other interrupt of the run is pending.
   The worker never waits on a device, and a call to a device that is closed
   stays pending, without a timeout, until the device connects or the user
   gives up on it (DEV-005). While it is pending the conversation shows that
   it waits for the device, and takes no new message, as for a question.
   A call is sent to its device at most once per connection; the first
   result for it is kept, and any later one is refused.
8. **One click on the device itself.** Taking a photo and picking a file
   need a gesture on the device. When the user approves such a call on the
   device it names, the same click opens the camera or the file picker, and
   the web app keeps what the user chose until the call reaches it. When the
   user approves it elsewhere, the device shows the call the next time it is
   open, with a button to take the photo or pick the file, and one to
   decline (UX-046).
9. **Results.** `current_location` returns the coordinates, their accuracy
   and when they were measured. A photo or a file is uploaded into
   `/workspace/uploads/` of the conversation's workspace, within the
   instance's upload limit, and the model receives its path, as for an
   attachment.
10. **Changes.** The stream of changes announces `device_changed` when a
    device of the user connects, disconnects, is renamed or reports a
    status, and `device_call` when a call to one of the user's devices is
    pending, so that other clients update their list of devices and the
    device named shows the call (API-008).

## Consequences

- The connection, the status, MCP, the approval and the waiting of every
  device are built and tested before the device service exists; the service
  adds pairing (DEV-001), its tools (DEV-003) and least privilege (DEV-007).
- A conversation can wait for days on a phone left closed. Giving up on the
  call is the way out, and the conversation says what it waits for.
- The instance holds one connection per open web app, in each API process
  it reaches; a household has a handful.
- A device call costs one more resume run than a sandbox call, which adds a
  second or two to a call to a device that is online.
- The user's location and photos reach the model, and, through it, a remote
  provider within the data egress policy (MOD-003), each only after an
  approval that names the device and the tool.
- Every web app session becomes a device, so a session the user no longer
  uses stays offered until it has not connected for 30 days or is revoked.
- The app's `Permissions-Policy` allows the location and the camera to the
  app's own origin, as ADR-0131 allows where the app needs them; every other
  origin is still denied them.
- A user who answers a run's other interrupts while one of its device calls
  still waits is refused until the device answers or they give up on it;
  once the device has answered, their answer carries its result.

## Alternatives considered

- **Deferred calls without a connection:** the web app reads pending calls
  from the stream of changes and posts their results. Simpler for a browser,
  but the device service could not reuse it, and online and offline would
  not be known.
- **The worker waits on the call in the durable workflow:** the run stays
  `running` for as long as the device is closed, and the API must route the
  result to the worker through messages of the durable execution engine.
  An interrupt already waits without a workflow, and survives restarts.
- **The tools of each device under its own name**, as ADR-0063 first said:
  every device adds three tools to every run, and a device's name, chosen by
  the user, becomes part of a tool's name.
- **Opt-in per browser:** fewer devices offered, but one more setting before
  anything works; the 30-day window keeps old sessions out instead.
