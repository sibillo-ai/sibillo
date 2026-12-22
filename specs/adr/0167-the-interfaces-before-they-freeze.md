# ADR-0167: The API and the database before they freeze

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** @tapionx
- **Related:** ADR-0079, ADR-0081, ADR-0087, ADR-0088, ADR-0100, ADR-0153, ADR-0155, ADR-0156, ADR-0157, ADR-0164, API-005, CNV-013, OPS-005, UX-019

## Context

From `0.1.0` on, the API only grows (ADR-0153) and a change of the schema
costs a migration (ADR-0155). We read both once more, for what would then
be costly to change:

- Four operations replace a whole group of settings: the user's defaults,
  the tenant's approvals, MCP settings and speech models. A client sends
  back every setting it read, so one that read them a while ago undoes what
  another device changed since, and one that does not know a setting added
  by a later release resets it. The comparison of the contracts cannot see
  this: such a request stays valid.
- A workspace's sizes and times are `size`, `quota` and `modified`, where the
  rest of the API says `size_bytes`, `limit_bytes` and `…_at`. Starting a
  sign-in to an MCP server answers `200`, and to the identity provider `201`.
- Five constraints of the database list the name of every tool. Each new
  tool would need a migration that writes all of them again.
- Two indexes repeat the first columns of a unique one, and deleting a
  conversation reads four whole tables for the rows that refer to it.

## Decision

1. **Settings are changed one by one.** `PATCH` takes the place of `PUT` on
   `/me/settings`, `/tenant/approvals`, `/tenant/mcp-settings` and
   `/tenant/speech`: what a request leaves out stays as it is, and `null`,
   where a setting allows it, clears it. An empty request is refused, as by
   the other `PATCH` operations. The app sends only what its user changed.
   This amends ADR-0081 point 7.
2. **`PUT` is only for what is one thing.** An operation keeps `PUT` when its
   body is a single choice, such as a policy or a budget, a map whose keys
   say what they set, such as tool permissions, or the content of a file. A
   group of settings that may grow never does. The contract's conventions
   say so.
3. **One name for one thing.** A workspace says `used_bytes` and
   `limit_bytes`, its entries and a message's attachments `size_bytes`, and
   its entries `modified_at`. Starting an MCP sign-in answers `201`. The
   sandbox driver's own interface, which no client sees, keeps its names.
4. **The API alone checks the names of tools.** The database keeps them as
   text, as it already does for skills; `ToolName` in the contract is the
   list. A stored name of no tool switches nothing.
5. **An index for each reference that a deletion follows.** The two
   repeated indexes go; `delegations`, `device_calls` and `task_firings` get
   one on their conversation, and `conversations` one on the conversation a
   fork came from.

## Consequences

- Two devices may change different settings at the same time, and an app of
  an earlier release leaves alone the settings it does not know.
- Two devices that change the same setting still end with the last one.
- A client written for an alpha must be changed; alphas promise nothing.
- A new tool needs no migration. A mistake of the server that stored a name
  of no tool would no longer be refused by the database.

## Alternatives considered

- **Keeping `PUT`, and reading an absent property as unchanged:** valid for
  later additions, but the app would still undo changes made elsewhere, and
  a `PUT` that keeps part of what it replaces is not one.
- **A version of the settings, refused when stale (`If-Match`):** asks the
  user to try again over changes that do not touch each other.
- **A table of tools that the columns reference:** arrays cannot reference
  one, and it would need a migration for each tool just the same.
- **Leaving the names as they are:** they would stay for the whole major
  version, and each client would convert them.
