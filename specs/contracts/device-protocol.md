# Device protocol contract

How a connected device and the instance talk (DEV-002, DEV-010, DEV-011,
DEV-014, ADR-0063, ADR-0147, ADR-0148, ADR-0150). The web app and the device service use it
alike; the device service authenticates with its device credential
(DEV-001).

This document describes version 1 of the device protocol.

## Connection

- The device opens a WebSocket to `/v1/devices/connect` on the instance's
  public origin, with the subprotocol `mcp`. The instance never connects to
  a device.
- Authentication happens in the handshake, before any message (DEV-011):
  - the web app sends its session cookie (AUTH-005); the handshake is
    refused unless its `Origin` header is the instance's public origin, which
    `GET /me/devices` gives as `connect_origin`: a web app opened at another
    origin, or on an instance without one, does not try;
  - the device service sends its device credential in the `Authorization`
    header, as `Bearer <credential>` (DEV-001); a handshake with an
    `Authorization` header is authenticated by it alone, whatever its
    `Origin` and cookies. A device credential is accepted only here, and a
    session cookie only for a device session of the web app.
- A refused handshake gets an HTTP status and a problem of the API contract
  (API-007): `401` with `auth.unauthenticated`, `403` with
  `device.origin_refused`, or `409` with `device.protocol_unsupported`
  (see Versions).
- A device has at most one open connection: a new one, from another tab or
  after a reload, replaces the older, which the instance closes with code
  `4409`, wherever it is held. A device does not reconnect after `4409`
  unless it is the visible tab again.
- The instance closes the connection with code `4401` when its session or
  credential is revoked or expires, `4408` when the device sent no status
  for two minutes, and `1001` when the API process stops. A device
  reconnects after a close other than `4401`, waiting between 1 and 30
  seconds, doubling each time, with jitter, except after `4409`.
- Each WebSocket message is one JSON-RPC 2.0 message of MCP, as text, of at
  most the instance's upload limit plus 64 KiB; a larger message closes the
  connection with `1009`.

## Pairing

A device service obtains its device credential with the operations of the
API contract tagged `devices` (DEV-001):

1. `POST /v1/devices/pairings`, without an account, with the device's
   hostname, operating system, version and the protocol versions it
   supports, answers with a pairing code, a poll token, when they expire
   and how often to poll.
2. The device shows the code and the page `<instance>/settings?section=devices`,
   and polls `POST /v1/devices/pairings/claim` with its poll token, no more
   often than it was told; the answer is `202` while the code waits.
3. A signed-in user looks the code up and confirms it in the app
   (`/me/devices/pairings/lookup`, `/me/devices/pairings/confirm`).
4. The next poll answers, once, with the device's ID, its name and its
   device credential, `sbd_` followed by 43 characters of base64url. A code
   that expired, was never issued or was claimed answers `404`.

## Versions

The device protocol has a version, an integer that grows only with a change
a device or an instance of the previous version could not follow (DEV-014).
The instance supports versions 1 to 1.

- The device service states the versions it supports in the handshake, as
  the header `Sibillo-Device-Protocols: <min>-<max>`, and when it starts a
  pairing. The web app sends none, and speaks the instance's version, as it
  is served by the instance.
- The instance answers an accepted handshake with the headers
  `Sibillo-Device-Protocol: <version>`, the highest version both support,
  `Sibillo-Device-Protocols: <min>-<max>`, its own range, and
  `Sibillo-Version: <version>`, its release version.
- When the ranges do not meet, the handshake is refused, once the device is
  authenticated, with `409` and the problem `device.protocol_unsupported`,
  which carries `instance_protocols` as `{min, max}` and `instance_version`.
  The instance records which side needs an update: the device, when its
  highest version is below the instance's lowest, else the instance; the
  list of devices shows it (`needs_update`) until a handshake of the device
  is accepted. The device service says so too, and does not retry sooner
  than once an hour.
- A malformed `Sibillo-Device-Protocols` header is refused with `422` and
  `request.validation_failed`.

## Roles

The device is the MCP **server**; the instance is the MCP **client**. They
agree on the MCP version in `initialize`, as MCP says; the instance supports
`2025-11-25`. Once the handshake succeeds, the instance
sends `initialize`; the device answers with:

- `serverInfo.name`: the device's kind, `sibillo-web` for the web app or
  `sibillo-device` for the device service;
- `serverInfo.version`: the version of its program;
- `capabilities.tools`: `{}`, with no `listChanged`;
- `capabilities.extensions["io.modelcontextprotocol/events"]`: `{}`, from a
  device service that delivers device events (see Events); the web app
  omits it.

The instance sends, in `initialize`, `clientInfo` with its name `sibillo`
and its release version, and the version of the device protocol in use as
`capabilities.experimental["sibillo/device-protocol"]`, `{version}`.
It declares `capabilities.extensions["io.modelcontextprotocol/events"]`,
`{}`, when it receives device events.

The instance then sends `notifications/initialized` and `tools/list`. A
device whose `serverInfo.name` is not a known kind, or not the kind of its
device session (`sibillo-web` for a cookie, `sibillo-device` for a device
credential), is closed with `4400`.

The connection is recorded, and the device counts as online, only once it
has answered `tools/list`, so that a device shown online already offers its
tools; a device closed with `4400` is never recorded, and no call is sent
before the connection is recorded.

## Tools

Of the tools a device lists, the instance offers only those that Sibillo
defines for the device's kind, with Sibillo's own descriptions and input
schemas (DEV-004). The device's descriptions and schemas are ignored, and a
listed tool that Sibillo does not define for its kind is never offered.

### Tools of `sibillo-web` (DEV-008)

| Tool | Arguments | Result |
|---|---|---|
| `current_location` | none | `structuredContent`: `{latitude, longitude, accuracy_m, measured_at}`, `measured_at` in RFC 3339 |
| `take_photo` | none | one `image` content block: `data` in base64, `mimeType` `image/jpeg`, `image/png` or `image/webp` |
| `pick_file` | `accept`: optional, a list of media types or file extensions, as the HTML `accept` attribute | one `resource` content block with a `blob` in base64, its `mimeType`, and its file name as the last segment of `uri`, of the form `file:///<name>` |

The `device` argument the model gives (ADR-0147) chooses the connection, and
is not sent to the device. A tool the user declines on the device, or that
the browser cannot run, answers with `isError: true` and one text block that
says why, in the user's words or as one of `declined`, `permission_denied`,
`unavailable`.

The instance stores a photo or a file in `/workspace/uploads/` of the
call's conversation, under its file name, or `photo-<time>.<extension>` for
a photo, adding a number if the name is taken, and gives the model its path
and size. A result larger than the upload limit is refused, and the model is
told so.

### Tools of `sibillo-device` (DEV-003)

The model is offered each tool as `device_<tool>`, with the `device`
argument of every device tool; the device lists and receives it under the
name below. Paths are absolute, or relative to the home directory of the
service's account.

| Tool | Arguments | What it does |
|---|---|---|
| `run_command` | `command`: string, at most 10 000 characters; `cwd`: optional path; `timeout_s`: optional integer from 1 to 600, 120 by default | Runs `bash -c <command>` without a terminal, stdin closed, stdout and stderr together, in `cwd` or the home directory; after the timeout, kills its process group. Answers with the exit code, whether it timed out, and the output |
| `read_file` | `path`; `offset`: optional first line, from 1; `limit`: optional number of lines, 2000 by default | The lines, each preceded by its number and a tab |
| `write_file` | `path`; `content`: string, at most 1 MiB | Writes the file, creating its parent directories; answers with the bytes written |
| `edit_file` | `path`; `old_text`; `new_text`; `replace_all`: optional boolean, false by default | Replaces `old_text`, which must occur exactly once unless `replace_all`; answers with the number of replacements |
| `list_directory` | `path`: optional, the home directory by default | One line per entry, at most 1000: its type, size, time of change and name |
| `find_files` | `pattern`: a glob, where `**` matches any number of directories; `path`: optional root | The matching paths, at most 1000 |
| `search_text` | `pattern`: a regular expression of Go's syntax; `path`: optional root; `glob`: optional, the files to search; `ignore_case`: optional boolean | One line per match, `<path>:<line>:<text>`; binary files and files over 10 MiB are skipped |

Every result is one text block, and `structuredContent` where the table
says what it answers with: for `run_command`, `{exit_code, timed_out}`. Its
text is at most 10 000 characters: a longer one is cut to its first 6 000
and last 3 000 characters, with a line in between that gives the length of
the whole and where it is kept, in the service's state directory, for 24
hours, so that `device_read_file` reads the rest (AGT-014). A tool that
cannot run answers with `isError: true` and one text block that says why.
The instance cuts any text it receives to the same bound, and treats it as
untrusted content (AGT-003).

## Calls

- The instance sends a device call with `tools/call`. Its JSON-RPC `id` is
  the interrupt's ID, `dev-` followed by the call's `toolCallId`.
- A call is sent at most once per connection; when a connection closes
  before the result, the call is sent again on the next connection of the
  device.
- The instance accepts the first result of a call that is pending, from the
  device it names; a result for an unknown, answered or given-up call, or
  from another connection than the one it was last sent on, is dropped.
- The instance never cancels a call over the connection; giving up on a
  call (DEV-005) only drops its later result.

## Status

The device sends `notifications/sibillo/status` when it connects, right
after `notifications/initialized`, and about once a minute after that, with
`params` (DEV-006):

| Field | Type | For |
|---|---|---|
| `kind` | string | `sibillo-web` or `sibillo-device` |
| `version` | string | the program's version |
| `os` | string | the operating system, as the device knows it |
| `browser` | string | the web app: the browser and its major version |
| `visible` | boolean | the web app: whether the page is visible |
| `battery` | object | where available: `{level, charging}`, `level` from 0 to 1 |
| `uptime_s` | integer | the device service |
| `disk_free_bytes` | integer | the device service |
| `temperature_c` | number | the device service, where available |
| `hostname` | string | the device service |
| `account` | string | the device service: the account it runs as |
| `sudo` | boolean | the device service: whether its account may use `sudo` |
| `events_queued` | integer | the device service: the device events waiting in its queue |
| `events_dropped` | integer | the device service: the device events dropped since it was paired, because its queue was full |

Unknown fields are dropped; strings are cut to 200 characters. The status is
untrusted content: it is shown to its owner and told to the model in the
list of devices (DEV-004), never as instructions.

## Events

A device service delivers its device events with the MCP Events extension
(`io.modelcontextprotocol/events`), on the device connection, when both
sides declared it in `initialize` (DEV-010, ADR-0150). Otherwise no events
are exchanged, and the device keeps them queued.

- A device has one event type, `device_event`, which Sibillo defines for the
  kind `sibillo-device`; the instance never asks for `events/list`, and does
  not subscribe.
- The device sends `notifications/sibillo/events`, without `params`, within
  five seconds of an event being queued while the connection is open.
- The instance sends `events/poll` with `params`
  `{name: "device_event", arguments: {}, cursor, maxEvents: 20}`, where
  `cursor` is the one it stored for the device, or `null` before its first
  event, once the connection is recorded and whenever the device sends
  `notifications/sibillo/events`, one poll at a time. It polls again at once,
  with the new cursor, while an answer holds events, so that the device
  learns that they were recorded and removes them.
- The device answers with `{events, cursor}`: the queued events after
  `cursor`, oldest first, at most `maxEvents`, and the cursor of the last of
  them, or the cursor it was given when there are none. A cursor the device
  does not know answers every queued event.
- Each event is `{eventId, name: "device_event", timestamp, data}`, where
  `eventId` is the event's ID on the device, unique and growing in the order
  of emission, `timestamp` when it was emitted, in RFC 3339, and `data`
  `{description, data, account}`: the description, one line of at most 200
  characters; the data, a string of at most 64 KiB, possibly empty; and the
  name of the account that emitted it.
- A poll's `cursor` acknowledges every event up to it: the device removes
  them from its queue. The instance stores the cursor of an answer in the
  transaction that records its events and their firings, so that an event is
  recorded once, by its `eventId`, even when an answer is lost and the next
  poll repeats it.
- The instance drops an event whose `data` is not of this shape, cuts a
  longer description or data to these bounds, and treats all of it as
  untrusted content (AGT-003).
