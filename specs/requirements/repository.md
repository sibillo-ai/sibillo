# REPO — Repository governance

Rules for changing the repository itself, enforced by CI. Background:
ADR-0003, ADR-0004, ADR-0002.

## REPO-001: Pull request types and allowed paths

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

Every pull request MUST have a type given by its branch prefix (`spec/`,
`test/`, `impl/`, `docs/`, `rules/`), and CI MUST reject a pull request that
changes files outside the paths allowed for its type. Files governing the
project's rules MUST be changeable only by `rules/` pull requests.
Implementation pull requests MUST NOT change tests.

A milestone pull request, from a `milestone/` branch, has no type of its
own: each of its commits MUST have a type given by the start of its subject
(`spec:`, `test:`, `impl:`, `docs:`), and CI MUST reject a commit without a
type, of type `rules:`, or changing files outside the paths allowed for its
type. `rules/` pull requests MUST target `master` (ADR-0060). A merge commit
of a milestone MUST change nothing but what merging its parents gives,
conflicting paths aside, none of which may be a rules file; a commit without
parents MUST be rejected, and so MUST a milestone that changes a rules file.
The `dependabot/` type MUST apply only to pull requests that GitHub says
Dependabot opened. CI MUST run these checks with the tools of the base
branch, not those of the pull request (ADR-0121).

## REPO-002: DCO sign-off

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

Every non-merge commit in a pull request MUST contain a `Signed-off-by`
trailer whose email matches the commit author's email. Only commits authored
as `dependabot[bot]`, in pull requests that GitHub says Dependabot opened,
are exempt (ADR-0121).

## REPO-003: Spec format and cross-references

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

CI MUST validate the format of requirements and ADRs (IDs, fields, allowed
values, normative keywords) and MUST fail when any document references a
requirement ID or ADR that does not exist.

## REPO-004: Traceability

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

Tests reference the requirements they verify with the `spec` pytest marker.
CI MUST fail when a test references a requirement that does not exist or whose
status is `draft` or `deprecated`, and when an `implemented` requirement with
priority MUST and an automated verification kind has no test referencing it.
CI MUST report, without failing, the `accepted` requirements of that kind that
have no test yet, so that tests can be written incrementally before a
requirement is marked `implemented`. A test that is always skipped MUST NOT
count as referencing a requirement (ADR-0121).

## REPO-005: Maintainer review of rules and specs

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** review

Changes to specifications, project rules, CI configuration and governance
files MUST require approval by a maintainer, enforced through code owners
and branch protection on `master`. A merge into `master` MUST require the
checks Spec lint, Tooling tests, Traceability, Python checks and Pull
request policy to pass, and the repository MUST keep the rulesets of
`master` in `.github/rulesets/` (ADR-0121).

## REPO-006: English artifacts

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** review

Every repository artifact MUST be written in English, except i18n resources
(ADR-0005).

## REPO-007: Hardened CI

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

CI workflows MUST pin third-party actions to full commit SHAs, and Docker
actions to digests, MUST declare minimal permissions, never `write-all`, and
MUST NOT interpolate untrusted input (such as branch names) into scripts or
the inputs of actions. They MUST NOT run on `pull_request_target`,
`workflow_run` or `issue_comment` (ADR-0121).

## REPO-008: No secrets or write access for untrusted pull requests

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

Workflows triggered by pull requests from forks, including AI review agents,
MUST run without secrets and without write permissions. Automation that needs
secrets MUST be triggered explicitly by a maintainer.

## REPO-009: Code quality gates

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

CI MUST run, on every pull request and on `master`, the formatter check, the
linter, the type checker in strict mode and the test suite of the Python
workspace, the project's tools and their tests included, and MUST fail on
any finding. Dependencies MUST be installed from the committed lock file
only (ADR-0121).

## REPO-010: Framework upgrades reviewed against release notes

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** review

A pull request that changes the version of Pydantic AI, its harness or the
durable execution engine in the lock file MUST summarize the relevant release
notes since the previous version, and MUST record new features that could
replace project code or change an ADR as issues or ADR proposals (ADR-0030).

## REPO-011: CI time budget

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 0
- **Verification:** unit

CI MUST fail when a single test takes longer than the per-test limit, or when
a CI test job's test session takes longer than that job's budget. The limit
and the budgets MUST be written in the CI configuration, and only `rules/`
pull requests MAY raise them (ADR-0059).

## REPO-012: Images and tools pinned by digest

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 2
- **Verification:** unit

Every base image of the Dockerfiles of `deploy/images/`, other than a stage
of the same file or a build context, and every image that
`deploy/compose.yaml` pulls, MUST be named with its digest, and the web
app's package manager with its hash; CI MUST fail otherwise. The project's
own images, `ghcr.io/sibillo-ai/<image>:${SIBILLO_VERSION:-<channel>}`, are
the exception: they are named by tag and verified by their signature
(OPS-007), and `deploy/compose.build.yaml` names only images it builds.
Dependabot MUST propose updates of the actions, the Python and web
dependencies and the sandbox image's Python packages only to fix known
vulnerabilities, grouped in one pull request for each package ecosystem; CI
MUST fail when its configuration does otherwise (ADR-0121, ADR-0149,
ADR-0172).

Rationale: threats T-16 and T-17; a tag can point to other contents
tomorrow.

## REPO-013: A fast tier of tests

- **Status:** implemented
- **Priority:** SHOULD
- **Phase:** 3
- **Verification:** unit

The tests SHOULD be in tiers: unit, database, agent and infrastructure. The
unit, database and agent tiers, the fast tier, SHOULD run within two minutes
on CI, without starting a sandbox, a browser or a container;
the agent tier SHOULD replace real components only with fakes that a
contract suite checks against the real ones, in the infrastructure tier.
Each security invariant that crosses a process or a container boundary MUST
keep at least one test in the infrastructure tier. CI and a developer SHOULD
run the tests the same way, through one entrypoint, `tools/run_ci_parts.py`, which reads the parts and
their budgets from CI's workflow (ADR-0139).

Rationale: in November 2026 most of the suite's hour was spent starting
infrastructure that the tests did not check, and every feature waited for
it.

## REPO-014: Releases

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 3
- **Verification:** unit, review

Releases MUST be made only by the release workflow, from a tag: `vX.Y.Z`
or `vX.Y.Z-alpha.N` for the instance, `device/vX.Y.Z` for the device
service, each matching the version in its sources. The workflow MUST run
in an environment that a maintainer approves for each run, whose secrets no
other workflow reads, and MUST NOT run for pull requests. Each release MUST
publish its artifacts on a GitHub Release with their checksums, signed for
the device service (ADR-0149). The notes of a release of the instance MUST
hold the section of `CHANGELOG.md` for its version, and a tag without one
MUST be refused (ADR-0171).

Rationale: whoever releases ships code to every installation and every
device (T-63).

## REPO-015: Licenses of what is distributed

- **Status:** implemented
- **Priority:** MUST
- **Phase:** 4
- **Verification:** integration, design

What Sibillo distributes MUST carry the licenses of the work of others in
it. The web app MUST serve, at `/third-party-licenses.txt`, the name, version
and license text of each package it is built from, written by its build, which
MUST fail for a package that states no license. The images MUST hold, in
`/usr/share/doc/<program>/`, the license of each program they take from a
release of its own instead of a package (ADR-0171).

Rationale: the licenses of these packages allow copies only with their
notices.
