# ADR-0171: What a first release carries

- **Status:** Accepted
- **Date:** 2026-12-22
- **Deciders:** @tapionx
- **Related:** AGT-017, REPO-012, REPO-014, REPO-015, OPS-012, ADR-0080, ADR-0096, ADR-0114, ADR-0121, ADR-0138, ADR-0149, ADR-0170

## Context

A review of the first release, before its tag, found that:

- **Licenses stayed behind.** The web app is built from some 160 packages,
  most under the MIT license, and fonts under the SIL Open Font License. These
  licenses ask that their text travels with every copy, and the build left
  them all out. So did the images for the three programs they take from
  their own releases, not from a package: Typst and gVisor (Apache-2.0), and
  Lightpanda (AGPL-3.0).
- **The base images were a year old.** They are named by digest (REPO-012),
  and Dependabot proposed only new versions of Python and nothing for the
  same one, so OpenSSL, the C library and Python missed a year of fixes.
- **Release notes did not say what to do.** The guides send people to them
  before an update, and they held only digests and pull request titles.
- **An import of a skill whose download never ended failed with `500`.**

## Decision

1. **What is distributed carries its licenses** (REPO-015). The web app's
   build writes `third-party-licenses.txt` from the packages in the app, with
   their license files, and fails for a package that states no license. The
   app serves it. The images keep the licenses of the programs copied from a
   release of their own in `/usr/share/doc/<program>/`; Debian's, Python's
   and npm's packages already bring theirs.
2. **Each release starts from current base images.** Before the tag, the
   digests of the images that Sibillo's are built on are renewed within their
   versions, Debian 13 and Python 3.13. A new major version stays a decision
   of its own.
3. **The release notes hold the version's changelog.** The release workflow
   takes the section of `CHANGELOG.md` that names the version, and refuses a
   tag without one; an alpha takes the unreleased section. The notes say that
   an installation is made with `init`, and that the `compose.yaml` attached
   is only part of what it writes.
4. **A download that ends without an answer is an import that failed:**
   `502` and `skill.import_failed`, or `503` when the sandbox is unavailable.

## Consequences

- The licenses file adds 200 KB to the image; it is not kept for use without
  a network.
- Renewing the digests is a step by hand of each release, which CI does not
  check.

## Alternatives considered

- **`apt-get upgrade` in the Dockerfiles:** the same commit would build
  different images on different days, and Python itself would stay old.
- **A list of licenses kept by hand:** wrong at the first new dependency.
