# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Until 1.0.0, minor versions may contain breaking changes; each one will come
with migration notes. The public API is the exception: from 0.1.0 on, it
stays compatible within its major version (API-005).

## [Unreleased]

### Security

- A security audit's findings, fixed in ADR-0116 to ADR-0132: untrusted
  skills, connection keys and MCP client secrets sent to new addresses,
  sign-in rate limits checked before passwords, bounded request bodies and
  outbound responses, the egress table kept while sandboxes run, gates of
  the repository run from the base branch, OAuth mix-up, what a rewind
  leaves behind, web pages and links, memory in untrusted runs, the sandbox
  driver's bounds, backups, accounts and the HTTP surface, and durable runs.
- Migration notes: the database must be recreated (migration 0001 changed);
  everyone signs in again once (the session cookie is now
  `__Host-sibillo_session`); archives made before ADR-0130 cannot be
  restored; an MCP service with a client given by hand needs its new
  callback registered at the service, shown in its settings (ADR-0122).

### Added

- A promise to the API's clients from the first release on: the API
  changes within `/v1` only by additions, what is replaced stays as
  deprecated until a new major version, and each release keeps its
  contract in `specs/contracts/released/`, which CI compares every change
  with (API-005, ADR-0153). The release check refuses a release without
  it.
- Signing in through the household's identity provider: the instance
  administrator sets an OpenID Connect provider, such as Authelia or
  Keycloak, with `SIBILLO_OIDC_ISSUER`, `SIBILLO_OIDC_CLIENT_ID`,
  `SIBILLO_OIDC_CLIENT_SECRET` and `SIBILLO_OIDC_NAME`; each person links
  their account to their identity there in **Settings**, then **Security**,
  and then signs in with it, without the password (AUTH-003, AUTH-015,
  UX-050, ADR-0152). No account is created at a sign-in, and a new initial
  password removes the link. Migration notes: the database must be
  recreated (migration 0001 changed).
- Device events: scripts on a device run `sibillo-device emit` with a
  description and optional data; the device queues them while offline,
  the instance records them, fires the tasks with a trigger on that
  device's events, and shows each device's latest events in its settings
  (DEV-010, DEV-015, DEV-016, UX-049, ADR-0150). The device service
  0.2.0 brings `emit`; installing it creates the group `sibillo-emit`,
  whose members may emit. Migration notes: the database must be recreated
  (migration 0001 changed).
- Members in the settings: a household's admins add members, change their
  role, disable them, give a new initial password and delete a disabled
  account with everything of its user (AUTH-013, AUTH-014, UX-044,
  ADR-0144).
- Budgets per member: a cost limit on remote models and a token limit on
  local ones, per day, week or month, checked before each model request,
  with each member's usage over time for them and their admins (MOD-004,
  MOD-021, UX-045, ADR-0145). Migration notes: the database must be
  recreated (migration 0001 changed).
- Project foundation: vision, governance, contribution rules, security policy.
- Specifications: glossary, threat model, architecture decision records
  ADR-0001 to ADR-0020, draft requirements for phases 0–3.
- Repository governance checks: spec linting, pull request path policy, DCO
  sign-off verification.
