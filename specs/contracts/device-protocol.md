# Device protocol contract

How a connected device and the instance talk (DEV-002, DEV-011, ADR-0063,
ADR-0147). The web app is the first device to use it; the device service
will use it unchanged, with a credential of its own (DEV-001).

## Connection

- The device opens a WebSocket to `/v1/devices/connect` on the instance's
  public origin, with the subprotocol `mcp`. The instance never connects to
  a device.
- Authentication happens in the handshake, before any message (DEV-011):
  - the web app sends its session cookie (AUTH-005); the handshake is
    refused unless its `Origin` header is the instance's public origin, which
    `GET /me/devices` gives as `connect_origin`: a web app opened at another
    origin, or on an instance without one, does not try;
  - the device service will send its device credential in the
    `Authorization` header, as `Bearer <credential>` (DEV-001, not yet
    accepted).
- A refused handshake gets an HTTP status and a problem of the API contract
  (API-007): `401` with `auth.unauthenticated`, or `403` with
  `device.origin_refused`.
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

## Roles

The device is the MCP **server**; the instance is the MCP **client**. They
agree on the MCP version in `initialize`, as MCP says; the instance supports
`2025-11-25`. Once the handshake succeeds, the instance
sends `initialize`; the device answers with:

- `serverInfo.name`: the device's kind, `sibillo-web` for the web app or
  `sibillo-device` for the device service;
- `serverInfo.version`: the version of its program;
- `capabilities.tools`: `{}`, with no `listChanged`.

The instance then sends `notifications/initialized` and `tools/list`. A
device whose `serverInfo.name` is not a known kind is closed with `4400`.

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

Unknown fields are dropped; strings are cut to 200 characters. The status is
untrusted content: it is shown to its owner and told to the model in the
list of devices (DEV-004), never as instructions.
