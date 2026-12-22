# ADR-0172: Dependabot proposes only security updates

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** @tapionx
- **Related:** REPO-001, REPO-012, T-16, T-17, ADR-0121, ADR-0149, ADR-0171

## Context

ADR-0121 has Dependabot watch the actions, `uv`, `npm` and the Docker images
every week. It opens a pull request for each new version of each dependency:
most bring no fix that Sibillo needs, each asks for a CI run and a review,
and most were closed without a merge. A security update looks like any other
among them.

What GitHub's Dependabot can do sets limits:

- Security updates follow the alerts of the repository, not the schedule,
  and exist for the actions, `uv`, `npm` and `pip`, but not for Docker images
  or compose files.
- A group of security updates holds the dependencies of one package
  ecosystem; no group of them spans several.

The Python packages of the sandbox image, in the requirements files of
`deploy/images/sandbox/`, belong to the `pip` ecosystem. The configuration
did not name it, and the check of paths refused pull requests that change
those files.

## Decision

This replaces what ADR-0121 decides, in its point 6, on what Dependabot
watches and when. The rest of ADR-0121 stands.

1. **Only security updates.** Dependabot opens pull requests for the actions,
   `uv`, `npm` in `src/web` and `pip` in `deploy/images/sandbox`, and only to
   fix a known vulnerability. Updates of versions are turned off with a limit
   of zero open pull requests.
2. **One group for each ecosystem.** The security updates of an ecosystem
   come together in one pull request.
3. **Docker images are not watched.** Their digests are renewed before each
   release (ADR-0171), or by hand when a vulnerability asks for it.
4. **Dependabot may change the sandbox's requirements files**, besides the
   paths it already may (REPO-001).
5. **CI checks the configuration**: it fails when one of the four ecosystems
   is missing, proposes updates of versions, or does not group its security
   updates.

## Consequences

- A pull request of Dependabot means a vulnerability with a fix.
- Other updates are made on purpose, by a maintainer. Dependencies age
  between them, and a security update may then cross more versions.
- Between releases, nothing reports that a base image is out of date.
- A vulnerability without a fixed version gives an alert and no pull request.
- The alerts and the security updates are settings of the repository on
  GitHub: turned off there, the configuration proposes nothing.

## Alternatives considered

- **Every update, in groups:** fewer pull requests, but still a review every
  week for changes that nobody needs.
- **One pull request for all ecosystems:** Dependabot groups security updates
  only within an ecosystem.
- **Version updates for the Docker images only:** they would report old base
  images between releases, but also propose new major versions, which stay
  decisions of their own (ADR-0171).
