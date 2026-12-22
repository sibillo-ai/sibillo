# ADR-0169: What a power cut, a restore and a proxy need

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** @tapionx
- **Related:** ADR-0032, ADR-0053, ADR-0077, ADR-0098, ADR-0108, ADR-0155, API-004, OPS-005, OPS-006, SBX-015

## Context

We restored a backup into a second clean machine, updated it to simulated
later releases, and put it behind Caddy and nginx, following only the guides.
Nothing was lost: every table and file came back the same, and a migration
that failed, or that a power cut stopped, left the database as it was. Three
things did not hold:

- **A power cut could leave the instance down for good.** The sandbox driver
  reads the isolation runtime's release, and tries a workspace's disk, once,
  when it starts (ADR-0053). As the machine started again, the sandbox engine
  was still settling and refused to remove the probe's container a second
  time. The driver took that for a runtime it cannot read, and answered `503`
  until somebody restarted it; the API and the worker, which wait for it,
  never started.
- **An answer was cut after a minute of silence.** Nothing is sent while a
  model reads a long prompt, which a slow computer does for minutes. nginx
  closes a silent response after 60 seconds, and other proxies do too: the
  app shows a failure while the answer goes on.
- **A restore said what `age` said.** With the new installation's backup key
  still in `.env`, or a path outside the container, its message named
  neither the key nor the folder.

## Decision

1. **The driver verifies again by itself.** While the platform, the runtime
   or the disks are not verified, it checks those that failed again every ten
   seconds, and then runs the canary. It still refuses every sandbox until
   all are verified. A runtime that was read and is too old is not read
   again: only an update changes it. A probe's container that cannot be
   removed does not fail what the probe found.
2. **A run's stream is never silent.** Like the stream of the user's changes
   (ADR-0108), it carries an SSE comment after every 15 seconds without an
   event. Comments have no sequence number and are no event of the run.
3. **A restore says what to correct:** the backup key in `.env` when the
   archive was made with another, and the path when there is no archive there.
4. **The guide gives nginx's whole configuration:** the client's address,
   without which everyone shares one limit of sign-in attempts, and the
   WebSocket of connected devices.

## Consequences

- An instance comes back after a power cut without anybody's help, as long
  as its engine does.
- A client that reads SSE as the standard says ignores the comments.
- An installation whose engine is broken starts a small container every ten
  seconds until it is repaired.

## Alternatives considered

- **Exit when verification fails, and let Docker restart the driver.** It
  would lose the health report that says what is wrong.
- **Only document a longer timeout in the proxy.** Hosted proxies and tunnels
  do not all let their users change it.
