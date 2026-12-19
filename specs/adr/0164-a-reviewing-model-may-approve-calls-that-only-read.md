# ADR-0164: A reviewing model may approve calls that only read

- **Status:** Accepted
- **Date:** 2026-12-19
- **Deciders:** @tapionx
- **Related:** AGT-006, AGT-008, AGT-018, AGT-042, MOD-003, MOD-004, TSK-004, UX-022, ADR-0043, ADR-0090

## Context

Every call to a connected device or to a remote MCP server waits for the
user's approval (AGT-018), and so does every call of a tool asked by
default or by a tool permission (AGT-006). Used every day, most of those
calls only read: the uptime of a server, the free space of a disk, the
list of a calendar's events. A user asked to approve them all approves
without reading, and an approval given without reading protects nothing:
the one call that matters is approved with the others.

ADR-0043 (decision 4) chose not to use second-model judges of actions,
because a model approving actions can be manipulated by the content it
judges, which weakens fail-closed approvals. That holds; but approvals
given without reading are weakened too, and the household should be able
to choose which risk it takes. Pydantic AI Harness offers
`ApprovalReviewer`, which approves a call a second model answers `no` to a
risk question about, and leaves the rest to the person; it gives two
answers, and the household also wants to be warned of a call that looks
harmful.

## Decision

1. **A setting of the household, off by default.** The tenant admin sets
   how tool calls are approved, for every member: **Always ask** (the
   default: every call that needs approval waits for its user), or
   **Auto-approve read-only calls** (a reviewing model allows the calls
   that only read; the others wait for their user, with what it thought).
   The settings page says, beside the second, that a model can be misled
   by what it reviews, and that the calls it allows run without anyone
   looking.

2. **The reviewing model.** The admin chooses it in the same setting among
   the household's models, and by default it is the household's default
   model; the page recommends a local one, since every reviewed call is
   sent to it. A member whose data egress policy refuses the reviewing
   model (MOD-003) has no call reviewed: every call waits for them. Each
   review is a model request, counted in the household's usage and spend
   limits like a run's (MOD-004).

3. **What it reviews.** The approval requests of tool calls in a run that
   waits for its user: calls to a device (AGT-018), to a remote MCP server
   (AGT-018), and of a tool asked by default or by a tool permission
   (AGT-006). It never reviews a tool of the `irreversible` or `physical`
   class, the web app's tools that a phone answers (its location, a photo,
   a file), which wait for the user on the phone anyway and hand over what
   it holds (T-54), a request for internet access, a proposed task, a question to
   the user, nor any call of a task's run, which a grant covers or which
   is denied (TSK-004).

4. **Three verdicts.** The reviewing model is shown the tool's name and
   description, the call's arguments, and the device or server it goes
   to; never the conversation, whose content may carry injected
   instructions. It answers with one of:
   - `reads`: the call only reads, and sends nothing out but its request
     to the device or server it is made to. It is approved at once, as if
     its user had allowed it once.
   - `changes`: it changes, creates, deletes, starts or sends something,
     or it cannot be told. It waits for its user, as without a review.
   - `harmful`: it could destroy data, expose secrets, weaken security, or
     send data to a third party. It waits for its user, with a warning that
     the reviewing model thinks it could cause harm.
   A review that fails, or that the spend limits do not allow, counts as
   `changes`: the call waits for its user.

5. **Seen and recorded.** A call the reviewing model approved shows in the
   conversation as approved by it, and its audit event records that it
   was approved by the reviewing model (AGT-008). An approval request says
   the verdict of a call it reviewed.

6. **Built on the harness.** The review is a capability of the agent that
   handles its deferred tool calls before they reach the user, as
   `ApprovalReviewer` does, with its own three-answer output; each review
   is a durable step of the run, so that a run that resumes does not ask
   again. This supersedes decision 4 of ADR-0043 for this use only: no
   second model ever denies a call or approves a call outside point 3.

## Consequences

- With the setting on, members approve only the calls that change
  something, and read them, since they are fewer.
- A reviewing model misled by a call's arguments, or wrong, can let a call
  run that a person would have denied; the setting is the admin's choice,
  off by default, and limited to calls that are neither irreversible nor
  physical (T-61).
- Reviews cost a model request for each call that needs approval.

## Alternatives considered

- **`ApprovalReviewer` as it is:** approves or asks, but cannot warn of a
  call that looks harmful.
- **Allowances for a tool in a conversation (ADR-0090):** they already
  cover a tool asked by default, but not calls to devices or remote MCP
  servers, which AGT-018 approves one by one, and a command's arguments
  decide whether it only reads.
- **A list of commands that only read:** reliable for the commands it
  names, but a device's commands and an MCP server's tools are open-ended,
  and a list would miss most of them.
- **Each member choosing for themselves:** the risk is the household's,
  as are the model and its cost.
