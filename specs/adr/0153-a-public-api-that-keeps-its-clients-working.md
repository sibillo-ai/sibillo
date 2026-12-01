# ADR-0153: A public API that keeps its clients working

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** @tapionx
- **Related:** API-001, API-002, API-005, API-007, API-008, OPS-005, REPO-014, ADR-0018, ADR-0056, ADR-0071, ADR-0112, ADR-0149

## Context

Every client of Sibillo uses the public API (API-001), described by the
committed contract (API-002), which CI checks against the server's traffic
(ADR-0056). The contract changes with almost every feature, and nothing
stops a change from breaking a client: a property removed, a parameter
made required, a status that a client expects replaced by another.

Today that harms nobody, because the only client is the web app the same
instance serves, and the instance has had only alpha pre-releases, which
promise nothing across versions (ADR-0149). From the first release on it
will: an installed web app keeps running its previous version until it can
load the new one without losing anything (UX-040, ADR-0112), so it talks
for a while to a newer server; a household's scripts call the API; senders
of webhooks and MCP events post to it (TSK-007, TSK-008); and a native app
may follow (ROADMAP, phase 5), which people update when they want.

API-005 asked for breaking changes only with a new version, migration
notes and a deprecation period, without saying what breaks a client, how
a change is caught, or what a new version is. ADR-0018 promises SemVer and
migration notes, and the contracts' README says that breaking changes
follow it after the first release.

## Decision

We will:

1. **Promise compatibility from the first release.** From `v0.1.0` on, a
   client written for the contract of a release keeps working with every
   later release of the same major version. Alpha pre-releases keep
   promising nothing (ADR-0149), as they do for the database (ADR-0071).
2. **Make the major version the path.** `/v1` is the API's major version.
   Within it, the contract changes only in ways that keep every request
   valid that an earlier release's contract allowed, and every response
   valid that it described, except for the additions that clients must
   tolerate (point 3). A change is **breaking** when:
   - an operation, a parameter, a request content type or a property of a
     request is removed, or an operation stops accepting a value, a type,
     `null` or a length that it accepted;
   - a parameter, a request property or a request body becomes required,
     or a new one is required;
   - an operation that needed no device session needs one;
   - a success status is removed or added to an operation, a content type
     of a success response is removed, or a response property is removed,
     stops being required, or may hold a type, `null` or a length that it
     could not.
   Anything else is compatible: a new operation, an optional parameter or
   request property, an operation that accepts more, a new error status or
   error code, a response property, a value of an enumeration in a
   response, a variant of a response, such as an event type, that a new
   value of its discriminating property names, and descriptions.
3. **Ask clients to tolerate additions.** Clients, the web app included,
   ignore the properties, event types and variants they do not know, and
   handle a value of an enumeration or an error code that they do not know
   as an unknown one, not as a failure. The contract says so in its
   conventions, as `AgUiEvent` already does for event types.
4. **Keep the contract of every release.** An instance release `vX.Y.Z`
   keeps its contract in `specs/contracts/released/openapi-X.Y.Z.yaml`,
   identical to `specs/contracts/openapi.yaml` at its tag, whose
   `info.version` is `X.Y.Z`. A `spec:` change adds the copy before the
   tag; `tools/check_release.py` refuses an instance release without it,
   so the release workflow does too (REPO-014). Alpha pre-releases keep
   none.
5. **Check every change against them.** A design test compares the
   contract with each kept contract of the same major version, that is
   with the same server URL, and fails with every breaking change it
   finds, by operation and location. The comparison follows `$ref`,
   merges `allOf`, matches the variants of `oneOf` and `anyOf`, and looks
   at types, `null`, enumerations, constants, lengths, bounds, patterns,
   formats, required properties, closed objects (`additionalProperties:
   false`), the operations' parameters, bodies, success statuses, content
   types and `x-event-schema`. Where it cannot tell that a change is
   compatible, such as a new pattern, the change counts as breaking: the
   contract is then changed in a way that is, such as a new property. A
   test also runs the comparison on small contracts, with a case for each
   kind of change.
6. **Deprecate within the major version, remove with the next.** An
   operation, parameter or property that a better one replaces is marked
   `deprecated: true` in the contract, its description says
   `Deprecated in X.Y.Z:` and names its replacement, and the release's
   changelog lists it under **Deprecated**. It stays served for the whole
   major version.
7. **Start a new major version only for what cannot be added.** A breaking
   change comes with `/v2`, served beside `/v1` for at least six months
   and two minor releases of the instance, while every operation of `/v1`
   is deprecated, with migration notes in the changelog. The ADR that
   starts it decides how the contract describes both. None is planned.

## Consequences

- A change that would break a client fails CI with the operation and the
  location, from the first release on, and the author adds instead of
  changing. The contract grows deprecated parts that stay until a major
  version, which is the cost of the promise.
- Until the first release, the test has nothing to compare with and says
  so; the comparison itself is tested from today.
- A release gains one step: copying the contract, with its version, before
  the tag. A forgotten copy stops the release workflow before it builds.
- The comparison is conservative: it may call breaking a change that a
  person would accept, such as a rewritten pattern that accepts the same
  strings. That costs a property or an operation, never a client.
- The web app's tolerance of additions is a rule of review, not a test:
  nothing exercises an event type or a value that no server sends yet.
- Deprecated operations are announced in the contract and the changelog,
  not in responses. The `Deprecation` header (RFC 9745) can come with the
  first deprecated operation, which a test would then exercise.

## Alternatives considered

- **oasdiff, the common tool for breaking changes of OpenAPI documents:**
  many checks out of the box, but a new pinned tool in Go whose OpenAPI 3.1
  support is partial, and it knows neither the additions that this
  contract asks clients to tolerate nor `x-event-schema`.
- **Versions by date, chosen per request, as large public APIs do:** each
  client keeps the behavior it was written for, but the server must
  translate every request and response between versions, which is too
  much for a household project with one maintainer.
- **Compare with the contract at each release tag in git:** no copies in
  the repository, but every CI checkout would need the history and the
  tags, and the copy that matters would not be reviewed in a change.
- **A new major version for every breaking change, without deprecation:**
  simple rules, but each removal would cost clients a migration, and the
  server two versions served at once.
