# ADR-0150: Events that scripts of a device emit

- **Status:** Proposed
- **Date:** 2026-11-30
- **Deciders:** @tapionx
- **Related:** DEV-010, DEV-015, DEV-016, UX-049, TSK-002, TSK-005, TSK-006, TSK-008, TSK-009, DEV-003, DEV-007, AGT-003, AGT-014, ADR-0063, ADR-0106, ADR-0147, ADR-0148

## Context

ADR-0106 said that devices would emit events over the MCP Events extension,
which a user's tasks could use as triggers (DEV-010), and gave examples:
low disk space, a failed service, a finished update. It left open which
events a device emits and how.

The case that matters is "watch my server": the assistant should say when
something goes wrong on a machine, why, and what it proposes, without the
user asking. Three ways to get there were weighed:

- **A task on a schedule** that checks the machine already works with fixed
  grants (ADR-0106 point 4), but every firing runs the model and starts a
  conversation, a schedule fires at most once every 15 minutes (TSK-003) and
  a task at most 10 times an hour (TSK-009). Watching a service that way
  costs 96 conversations a day that say "all is well", and still misses a
  service that fails and restarts between two firings.
- **Events built into the device service** (disk, failed units, reboot
  required) cover the cases we thought of today, and nothing else. Each new
  one needs a release of the service.
- **The machine already has hooks** for nearly everything: systemd's
  `OnFailure=`, timers and cron, udev rules, NetworkManager's dispatcher,
  PAM, inotify, the scripts of a backup tool. What they lack is a way to wake
  Sibillo.

A device's events are also different from a remote MCP server's (TSK-008):
the device belongs to one user, so there is no tenant admin to review its
event types, and a phone, where the richest events are (notifications of
other apps, places, the alarm), is today the web app, which runs only while
it is in the foreground (ADR-0147) and so can watch nothing.

## Decision

1. **One command, run by anything on the machine.** The device service gains
   `sibillo-device emit <description>`, with optional data from an argument or
   from stdin. Any script, cron job, timer or hook of the machine runs it to
   say that something happened. The device service watches nothing itself:
   what to watch, and when it counts, is the script's business, decided
   deterministically on the machine, without a model and at no cost (DEV-010).

2. **One event type, with a description.** A device has a single event type,
   `device_event`. An event carries a description, one line of at most 200
   characters that says what happened, such as `Nightly backup failed`; its
   data, text of at most 64 KiB, such as the last lines of a log; the account
   that emitted it; and when. There are no declared or named types: a task
   that listens to a device receives all its events and decides from the
   description and the data, as its instructions say. Sibillo defines the type
   for the device's kind, as it defines its tools (DEV-004), so a tenant admin
   reviews nothing.

3. **Who may emit.** Root, and the members of the group `sibillo-emit`, which
   the packages and `sibillo-device install` create, and of which the
   service's account is a member. `sibillo-device configure` adds the account
   it chooses (DEV-007). Any other account is refused, so that a process of
   another user of the machine cannot wake its owner's tasks.

4. **A queue on the device.** `emit` writes the event into a spool directory,
   `/var/spool/sibillo-device/events/`, owned by root and the group
   `sibillo-emit`, one file per event, written whole and then renamed. It
   needs neither the service nor the connection to be up. The spool keeps at
   most 1000 events; past that, the oldest is dropped, and the device status
   says how many were dropped. An event stays in the spool until the instance
   acknowledges it, so that one emitted while the machine is offline, the
   instance is down or the service is restarting arrives once the device
   connects again.

5. **Delivery over the device connection, with the MCP Events extension.**
   The device service declares the extension in `initialize`. When the
   connection is recorded, and whenever the device announces new events with
   `notifications/sibillo/events`, the instance asks for them with
   `events/poll` and the cursor it stored for the device, until it has them
   all. The poll's cursor acknowledges every event up to it: the device then
   removes them from the spool. The instance records the events, their
   firings and the new cursor in one transaction, and fires each task once
   per event, by its event ID (TSK-008). A device or an instance that does
   not support the extension exchanges no events: the device protocol version
   does not change.

6. **A trigger on a device's events.** A task's trigger may be the events of
   one of its user's paired devices (DEV-015). Only the device's owner can
   choose it, as every device is private to its user. Every event of the
   device fires every task that listens to it, within TSK-009's limits. The
   conversation's first message holds the task's instructions as trusted
   content, then the device's name, the description, the data and the account
   that emitted it, as untrusted content (TSK-002, AGT-003). A trigger on a
   device's events is an event trigger for the check of TSK-005: a source of
   private data and of untrusted content.

7. **Every event is shown.** The device's page lists the events it received
   in the last 30 days, at most 100, with their description, data, account and
   time, and what each did: the tasks it fired, or that no task listens, or
   that a task was paused or over its limit (DEV-016, UX-049). An event that
   fires nothing is not an error, and the list is how the user sees that a
   script works.

8. **The assistant sets it up with what exists.** "Watch my server" needs no
   new tool. The assistant writes the scripts and the cron entries or systemd
   units with the device tools (DEV-003), each call approved, and proposes the
   task that listens, with its instructions and its fixed grants for the
   commands that diagnose, with `propose_task` (TSK-006). Its instructions say
   how to write such scripts: emit when a state changes, not while it lasts,
   keeping the previous state in a file; put the evidence in the data; and
   install them for the service's account, or system-wide only when the
   device's owner gave it `sudo` (DEV-007).

9. **Phones later.** The web app emits no events. Events of a phone wait for
   a native app (phase 5), which can see notifications, places and the
   alarm; this ADR's single event type and its delivery are meant to serve it
   unchanged.

## Consequences

- What to watch is open-ended: a check that is a line of shell is an event,
  with no release of the device service.
- Watching costs nothing until something happens; the model runs only for an
  event.
- An event is not lost when the machine or the instance is offline, up to
  1000 waiting events per device.
- One event type means that a device's events go to the same tasks: a task
  that listens to a server holds the fixed grants of every diagnosis it may
  need, and every event counts against the same hourly limit. Scripts that
  emit on a change of state keep that limit for what matters; a trigger may
  later gain a filter on the description without changing the protocol.
- The description and the data come from a script that may quote a log or a
  file name an attacker chose: both are untrusted content, bounded as tool
  results are (AGT-014), and the trigger counts in the lethal trifecta check
  (T-56).
- The assistant leaves scripts on the user's machine that outlive the
  conversation. They were each approved, they are plain files the user can
  read and remove, and they run only as the account they were installed for.
- The device service gains a command, a group, a spool directory and the
  events of the extension; the instance gains a trigger kind, the events of a
  device and a page of them in the app.

## Alternatives considered

- **Events built into the device service** (disk space, failed units, reboot
  required): limited to what we foresee, and each new one a release.
- **Watchers defined on the instance and run by the device service**, each a
  command, an interval and a condition: they need a language for conditions
  and a new kind of standing permission to run commands on the device,
  while the machine's own cron, timers and hooks already do this, with
  nothing new to trust.
- **Event types declared by the scripts**, with a name each, among which a
  trigger chooses: more to keep in step on the device and in the app, for a
  routing that the task's instructions do from the description.
- **A condition checked before a scheduled task wakes the model**: it saves
  the conversations that say "all is well", but still polls at most every 15
  minutes and misses what fails and recovers in between. It may still come
  for tasks that watch remote MCP servers.
- **A local socket of the service in place of the spool**: an event emitted
  while the service is stopped or restarting would be lost.
- **Events pushed without acknowledgment**: lost when the connection drops
  between the device sending one and the instance recording it.
- **Events of the web app**: a page in the background of a phone cannot
  run, so it could emit nothing of interest.
