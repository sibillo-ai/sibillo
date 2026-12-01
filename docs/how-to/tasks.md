# Tasks

Work the assistant does while nobody writes: on a schedule, on a webhook, or on an event.

A task starts a conversation on its own, without anyone writing (TSK-001,
ADR-0106): a press review every morning, a weekly report, a word when
something happens. Each person makes theirs in **Settings**, then **Tasks**,
or asks the assistant in a chat, which proposes one for them to approve. A
task has instructions, written as in a chat, and one or more triggers:

- **A schedule**: a start, in the task's time zone, and how it repeats,
  written as calendars do (iCalendar, RFC 5545, as in Google Calendar):
  nothing to run once; `RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR` for
  weekdays; `RRULE:FREQ=MONTHLY;BYDAY=1MO;COUNT=2` for the first Monday of
  the next two months; `UNTIL=` to stop on a date, `EXDATE` to skip one,
  `RDATE` to add one (ADR-0109). No more often than every 15 minutes. If
  the server was off when it was due, it runs once when it is back; after
  its last time, the schedule shows as ended.
- **A webhook address**, shown once, for anything that can send an HTTP
  request, such as a Home Assistant automation: the request's body, up to
  64 KiB, is the event the task reads. Replacing the address stops the old
  one at once.
- **An event of an MCP server** that offers the MCP Events extension, such
  as a new mail, of one of your own servers. You accept a server's event
  types beside its tools, in **Review tools** under **Settings**,
  **Services** (see [MCP servers](mcp-servers.md)); Sibillo polls for them
  every minute or more, or, with `SIBILLO_PUBLIC_ORIGIN` set, the service
  delivers them to that address.

Each time it runs, the task starts a new conversation, listed with the
others and under the task, and the notification says it is ready. Nobody is
there to approve calls, so a task carries **grants**: **Internet access**,
for the web and its sandbox's network, the tools it may use without asking,
such as **Read files**, or one exact call, such as a fixed command. A call
no grant covers is denied without asking, and the answer says what could not
be done; continue the conversation to do it with the usual approvals.
Sibillo refuses grants that would let content read on the way send private
data out: a task with internet access can't also read files or use memory,
and a task started by an event can't have internet access. A task runs at most 10 times an hour and one run at a time; the
worker checks for due tasks every 30 seconds (`SIBILLO_TASK_SWEEP_SECONDS`).

**Run now** starts a task at once, also while it is paused, to try it;
**Edit** changes its instructions, triggers and grants. The new
conversation appears in the list as it starts, marked **Running** until its
answer is ready. In a chat, the assistant can list your tasks and how they
last went, and change one: it shows the whole change and waits for your
approval, as when it proposes a task.
