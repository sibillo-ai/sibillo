# ADR-0149: Releases, their images, updates by pull, and the device service's repositories

- **Status:** Accepted
- **Date:** 2026-11-30
- **Deciders:** @tapionx
- **Related:** OPS-001, OPS-005, OPS-007, OPS-012, OBS-002, REPO-007, REPO-008, REPO-012, REPO-014, DEV-012, DEV-013, UX-048, ADR-0018, ADR-0054, ADR-0071, ADR-0121, ADR-0133, ADR-0148

## Context

Until now an installation built every image from a checkout of the
repository, and the device service's packages were built the same way
(ADR-0148). ADR-0018 promised signed multi-architecture images with a
software bill of materials, and ADR-0148 signed apt and rpm repositories at
`sibillo.org`; neither exists. A household that wants Sibillo on a home
server expects what other self-hosted projects offer: copy a Compose file,
start it, and update it later with `docker compose pull` and
`docker compose up -d`.

That way of updating has one gap: `pull` brings new images, never a new
Compose file, so a release that needs a new service, volume or setting
breaks an installation that kept the old file. Projects that change their
Compose file often ship an update script instead; projects that do not,
tell their users in release notes, which not everyone reads.

The schema is still rewritten in one migration (ADR-0071), so a release
must not promise upgrades yet. And Sibillo never calls home: it sends
nothing to the project, so it cannot learn that a new version exists.

## Decision

We will:

1. **Version the instance and the device service apart.** A tag `vX.Y.Z`,
   or `vX.Y.Z-alpha.N` for a pre-release, releases the instance; a tag
   `device/vX.Y.Z` releases the device service. Each must match the version
   in its sources: `src/server/pyproject.toml`, as its PEP 440 equivalent
   (`0.1.0a1` for `0.1.0-alpha.1`), and the device service's `Version`. The
   device protocol's ranges keep the two compatible (ADR-0148).
2. **Release the instance as alpha pre-releases** until the first release
   of ADR-0071: `v0.1.0-alpha.N`, marked as pre-releases, with no upgrade
   guarantee; migration 0001 is still rewritten. `v0.1.0` stays the first
   release, which freezes the migration (OPS-005).
3. **Make releases only with the release workflow,** from a tag, in a
   GitHub environment `release` that a maintainer approves for each run and
   whose secrets no other workflow reads (REPO-014). It builds from the
   tagged commit, publishes a GitHub Release with the artifacts and their
   checksums, and never runs for a pull request.
4. **Publish the instance's images at `ghcr.io/sibillo-ai`:** `server`,
   `sandboxd`, `netguard` and `engine`, which carries the sandbox image as
   it does today (ADR-0114). Each is built natively on amd64 and arm64
   runners, joined into one multi-architecture index, with a software bill
   of materials and provenance attached by the builder, and signed with
   keyless cosign: the signature names the release workflow of
   `sibillo-ai/sibillo` and the tag, through Sigstore, with no key to keep
   (OPS-007). An image is tagged with its exact version and with its
   channel: `alpha` for the alpha pre-releases, `X.Y` for releases. Amended
   by ADR-0170: `stable` for releases.
5. **Install and update by pull.** `deploy/compose.yaml` names the
   project's images by channel, `ghcr.io/sibillo-ai/<image>:${SIBILLO_VERSION:-alpha}`,
   and builds nothing; `SIBILLO_VERSION` in `.env` pins an exact version
   instead. Updating is `docker compose pull`, then
   `docker compose up --detach`: the migrations run before the API and
   the worker start, as they do now. REPO-012 still pins every image of
   others by digest; the project's own are named by tag and verified by
   their signature, since whoever could move a tag could also publish a new
   digest (REPO-012). A checkout builds instead, with
   `deploy/compose.build.yaml`, named by `COMPOSE_FILE` in `.env`, which
   gives each service its local image and its build, and nothing else.
6. **Guard the Compose file.** The Compose file states its version in
   `SIBILLO_COMPOSE_VERSION`, a number that grows when a release needs a
   new Compose file; the server image knows the version it needs. Before it
   migrates anything, `migrate` refuses a Compose file older than that, and
   says the one command that writes the new one (OPS-012). The server image
   carries its Compose file and the files it mounts: `init` writes them
   next to `.env`, which it creates or completes as before. It replaces
   `compose.yaml` and the files Sibillo owns, keeping the previous Compose
   file beside it, and never replaces the search settings, which the
   operator may have changed. The same command installs and repairs:
   `docker compose run --rm init`.
7. **Serve the device service's repositories from GitHub Pages** at
   `https://sibillo.org`, the project repository's Pages site: `/apt` and
   `/rpm`, the public key at `/sibillo.asc`, and a page that says what
   Sibillo is and how to install it (DEV-013). The site is rebuilt from
   scratch at every release: the workflow downloads the packages of every
   device service release, writes and signs the repositories' metadata in
   a container whose image is pinned like the others, and deploys the
   result. The GitHub Releases are the only store of the packages; no
   branch holds binaries.
8. **Sign the repositories with a subkey.** The project's OpenPGP key is an
   RSA 4096 primary key that only certifies and stays offline with the
   maintainer; a signing subkey that expires after two years, protected by
   its passphrase, is the only secret of the `release` environment. A leaked
   subkey is revoked and replaced with the primary key, and devices keep
   trusting the same key (T-35). The rpm packages are signed, and so are the
   apt `InRelease` and `Release` and the rpm `repomd.xml`; the
   `SHA256SUMS` of each release carries a detached signature too.
9. **Never check for updates.** Sibillo fetches nothing to learn of new
   versions (OBS-002). The settings show an instance administrator the
   running version, where the releases and their changelog are, how to
   update, and that Sibillo leaves the check to them on purpose (UX-048).

## Consequences

- A household installs Sibillo from one command that writes its files, and
  updates it with the two commands it knows from other projects; a release
  that changes the Compose file stops before it changes anything, and says
  how to go on.
- An installation follows its channel: two installations made on different
  days may run different patch releases. `SIBILLO_VERSION` pins one.
- The maintainer's own installation builds from its checkout and sets
  `COMPOSE_FILE=compose.yaml:compose.build.yaml` in its `.env`.
- The `release` environment holds the most valuable secrets of the project;
  every release needs the maintainer's approval in GitHub, and a leaked
  subkey must be revoked from the offline primary key.
- The images become public packages of the organization, set public once
  by a maintainer.
- Alpha pre-releases promise nothing across versions: their notes say that
  an installation may have to be set up again.
- Sibillo cannot warn an administrator of a security release; the settings
  ask them to look.

## Alternatives considered

- **One version for the instance and the device service:** simpler, but
  each would be released whenever the other changes.
- **A bundle per release, with a Compose file pinned by digest:** exact and
  reproducible, but every update is an unpacking, like an update script.
- **An opt-in check for new versions:** convenient, but an installation
  that calls out at all is not one that never calls home.
- **A `gh-pages` branch that accumulates the repositories:** easy to
  inspect, but the repository grows with every binary.
- **A single signing key in the secret:** simpler, but a leak would make
  every device trust a new key by hand.
- **cosign with a key:** works without Sigstore's public services, at the
  cost of one more key to guard.
- **Emulated arm64 builds:** one runner, but the engine image, which carries
  the sandbox image, takes hours under emulation.
