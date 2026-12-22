# ADR-0170: A channel that follows every release

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** @tapionx
- **Related:** OPS-005, OPS-012, REPO-014, ADR-0149, ADR-0155

## Context

ADR-0149 gave a release `vX.Y.Z` the channel `X.Y`, and the Compose file
pulls the project's images by its channel. The Compose file stays on the
operator's server: an installation of `0.1.0` would pull `:0.1` for good, so
`docker compose pull` would bring `0.1.1` and never `0.2.0`, without a word.
ADR-0155 promises that any release updates to any later one with the update's
two commands, and security fixes come for the latest release only.

Preparing the first release showed a second gap. A release keeps its database
in `tests/upgrades/` before its tag, and the end-to-end test of the upgrade
installs the latest release that kept one, from its published images: the pull
request that prepares a release would fail, since they do not exist yet.

## Decision

1. **Releases share the channel `stable`.** The release workflow tags the
   images of `vX.Y.Z` with their version and with `stable`, and
   `deploy/compose.yaml` pulls `stable`. Alpha pre-releases keep `alpha`. No
   `X.Y` tag is published. This amends ADR-0149.
2. **Releases only go forward.** `stable` is whatever was released last, so a
   version lower than the latest release is never released.
3. **The upgrade is tested from the latest published release.** When the
   latest released database is the one of the sources' own version and its
   images are not published, the test installs the release before it, and
   skips when there is none. Images of any other release that are missing
   fail the test.

## Consequences

- The two commands reach every later release, as OPS-005 says. An operator
  who wants to choose when to change version sets `SIBILLO_VERSION`.
- An update may cross a minor version, which before `1.0.0` may bring
  changes with migration notes: the guide asks for a backup first.
- An installation of an alpha stays on the channel `alpha`, and its database
  is refused by a release (ADR-0156): it is set up again.
- The upgrade itself is first tested against published images after `0.1.0`
  is out.

## Alternatives considered

- **Keep `X.Y` and document how to change channel:** every installation would
  stop at a minor version until somebody read the guide, also for security
  fixes.
- **`latest`:** the usual name, and Docker's default for an image without a
  tag, so a forgotten tag would pass for a choice.
- **Publish `X.Y` beside `stable`:** a line that gets no fixes once the next
  one is out, which its name would hide.
