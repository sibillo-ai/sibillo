# Releases contract

How the instance and the device service are released, what each release
publishes, how an installation is made and updated, and what the project's
site at `https://sibillo.org` serves (OPS-005, OPS-007, OPS-012, REPO-012,
REPO-014, DEV-013, ADR-0149, ADR-0155, ADR-0170).

## Tags and versions

| Tag | Releases | Must match |
|---|---|---|
| `vX.Y.Z` | The instance | `version = "X.Y.Z"` in `src/server/pyproject.toml` |
| `vX.Y.Z-alpha.N` | An alpha pre-release of the instance | `version = "X.Y.ZaN"` in `src/server/pyproject.toml`, its PEP 440 form |
| `device/vX.Y.Z` | The device service | `Version = "X.Y.Z"` in `src/device/main.go` |

An instance release `vX.Y.Z` also keeps its API contract:
`specs/contracts/released/openapi-X.Y.Z.yaml` must be identical to
`specs/contracts/openapi.yaml`, and its `info.version` must be `X.Y.Z`. A
`spec:` change adds the copy before the tag. An alpha pre-release keeps
none (API-005, ADR-0153).

An instance release `vX.Y.Z` also keeps its released database:
`tests/upgrades/X.Y.Z.sql` must exist, and its first line must be
`-- Sibillo X.Y.Z`. A `test:` change adds it before the tag, with
`uv run python -m tests.support.upgrades dump X.Y.Z` (see
[test-harness.md](test-harness.md#upgrades)). An alpha pre-release keeps
none (OPS-005, ADR-0155).

`python3 tools/release_notes.py <tag>` prints the section of `CHANGELOG.md`
that names the version, `## [X.Y.Z] - DATE`, or for an alpha the unreleased
one, with its links to the repository's files at the tag; it exits `1` when
there is none (REPO-014, ADR-0171).

`python3 tools/check_release.py <tag>` exits `0` when the tag is one of
these and matches its sources, its kept contract included, and `1`
otherwise, saying why.

A release of the instance has a channel: `alpha` for `vX.Y.Z-alpha.N`,
`stable` for `vX.Y.Z`, which every later release moves, so that the
update's commands reach it (ADR-0170). Until `v0.1.0`, migration 0001 is still rewritten and
no release upgrades to another (ADR-0071); from `v0.1.0` on, every release
upgrades every earlier one (see [Upgrades](#upgrades)).

## The release workflow

`.github/workflows/release.yml` runs on the push of a tag above, and by hand
(`workflow_dispatch`) on `master`, to rebuild the site. It never runs on
pull requests. Every job that reads secrets runs in the GitHub environment
`release`, which a maintainer approves for each run, and every job that
publishes needs one of them: a run waits for one approval. The environment
holds:

| Secret | What |
|---|---|
| `REPOSITORY_SIGNING_KEY` | The signing subkey of the project's OpenPGP key, armored, exported with `gpg --export-secret-subkeys`: the primary key is not in it |
| `REPOSITORY_SIGNING_PASSPHRASE` | The subkey's passphrase |

The workflow builds from the tagged commit, and refuses a tag that
`check_release.py` refuses.

### An instance release

1. Builds `server`, `sandboxd`, `netguard` and `engine` (with the sandbox
   image in it, ADR-0114) natively on an amd64 and an arm64 runner, with a
   software bill of materials (SPDX) and the provenance of the build
   attached, and pushes them by digest.
2. Joins each image's two digests into one index,
   `ghcr.io/sibillo-ai/<image>`, tagged with the version (`0.1.0`)
   and the channel (`stable`), and signs the index with keyless cosign.
3. Publishes a GitHub Release named after the tag, a pre-release for an
   alpha, whose notes hold the version's section of `CHANGELOG.md`, how to
   install and update, and each image with its digest and how to verify it,
   with `images.txt` (`ghcr.io/sibillo-ai/<image>:<version>@sha256:<digest>`,
   one a line) and `compose.yaml`.

An image is verified with cosign 3 or later, which reads the signatures in the
form the workflow's cosign 3 stores them (cosign 2 finds none):

```
cosign verify ghcr.io/sibillo-ai/server:0.1.0 \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/sibillo-ai/sibillo/\.github/workflows/release\.yml@refs/tags/v'
```

### A device service release

1. Builds the packages as the [device service contract](device-service.md)
   says.
2. Signs them with the repository image's `sign` (below).
3. Publishes a GitHub Release named after the tag with every file of the
   build: the binaries, packages and tarballs, `SHA256SUMS` and
   `SHA256SUMS.asc`.
4. Rebuilds and deploys the site.

### The site

`site` downloads the files of every GitHub Release whose tag starts with
`device/v`, each into a directory of its own, and runs the repository
image's `site` with them and `docs/site/`; the result is deployed to GitHub
Pages, whose domain is `sibillo.org`.

## The repository image

`deploy/images/repository/Dockerfile`, built from the repository root, holds
the tools that sign packages and write the repositories, and runs
`sibillo-repository`. The key is given as files:

| Variable | What |
|---|---|
| `SIBILLO_SIGNING_KEY_FILE` | The armored signing subkey |
| `SIBILLO_SIGNING_PASSPHRASE_FILE` | Its passphrase |
| `SIBILLO_SIGNING_PUBLIC_KEY_FILE` | The project's public key, as published: a signing key whose primary key's fingerprint is not this key's is refused |
| `SIBILLO_SITE_URL` | The site's address, in the rpm repository's file; default `https://sibillo.org` |

| Command | What it does |
|---|---|
| `sibillo-repository sign DIR` | Signs every `.rpm` of `DIR` in place, writes `SHA256SUMS` again over every other file, and `SHA256SUMS.asc`, its armored detached signature |
| `sibillo-repository site RELEASES CONTENT OUT` | Writes the site into `OUT`: the files of `CONTENT`, the key and both repositories, from the packages found in the directories of `RELEASES` |

Both exit `0` on success and `1` otherwise, saying why on stderr. The
project's public key is `deploy/packages/sibillo.asc`.

## The site

| Path | What |
|---|---|
| `/` | The files of `docs/site/`: what Sibillo is and how to install the instance and the device service |
| `/sibillo.asc` | The project's public key, armored |
| `/apt/sibillo-archive-keyring.gpg` | The same key, unarmored, for `signed-by` |
| `/apt/pool/main/` | Every `.deb` of every device service release |
| `/apt/dists/stable/` | `Release`, `Release.gpg` and `InRelease`, signed, and `main/binary-amd64/`, `main/binary-arm64/`, `main/binary-armhf/`, each with `Packages` and `Packages.gz` |
| `/rpm/` | Every `.rpm` of every device service release, signed, and `repodata/`, whose `repomd.xml` has its armored signature in `repomd.xml.asc` |
| `/rpm/sibillo.repo` | The repository for dnf, with `gpgcheck=1`, `repo_gpgcheck=1` and the key at `/sibillo.asc` |

A Debian or Ubuntu machine uses

```
sudo install -d /etc/apt/keyrings
curl -fsSL https://sibillo.org/apt/sibillo-archive-keyring.gpg | sudo tee /etc/apt/keyrings/sibillo.gpg > /dev/null
echo "deb [signed-by=/etc/apt/keyrings/sibillo.gpg] https://sibillo.org/apt stable main" | sudo tee /etc/apt/sources.list.d/sibillo.list
sudo apt update && sudo apt install sibillo-device
```

and a Fedora or RHEL machine

```
sudo curl -fsSL -o /etc/yum.repos.d/sibillo.repo https://sibillo.org/rpm/sibillo.repo
sudo dnf install sibillo-device
```

## Installation and updates

`deploy/compose.yaml` names the project's images
`ghcr.io/sibillo-ai/<image>:${SIBILLO_VERSION:-<channel>}`, where the
channel is the one of the releases that `master` leads to, and builds
nothing. It sets `SIBILLO_COMPOSE_VERSION` in the environment of `migrate`,
a whole number: the version of the Compose file, which grows when a release
needs a new one.

The server image holds, in `/opt/sibillo/deploy/`, its `compose.yaml`,
`postgres/initdb.sh` and `search/settings.yml`; run from a checkout, without
that directory, `init` takes them from the checkout's `deploy/`. `init --output DIR/.env`
writes `.env` as before (or adds the secrets it lacks), and, next to it:

- `compose.yaml` and `postgres/initdb.sh`, replaced when they differ from
  the image's; a `compose.yaml` that differed is kept as
  `compose.yaml.previous`;
- `search/settings.yml`, only when there is none.

It prints each file it wrote. An installation is made with

```
mkdir sibillo && cd sibillo
docker run --rm --user "$(id -u):$(id -g)" --volume "$PWD:/config" ghcr.io/sibillo-ai/server:stable sibillo_server init --output /config/.env
docker compose up --detach --wait
docker compose run --rm setup
```

and updated with

```
docker compose pull
docker compose up --detach --wait
```

`migrate` runs `python -m sibillo_server migrate`: when
`SIBILLO_COMPOSE_VERSION` is missing or lower than the version the image
needs, it writes on stderr that the Compose file is older than this version
of Sibillo needs and that `docker compose run --rm init` writes the new one,
then exits `78` without connecting to the database. When the database's
revision is none of its migrations', it writes on stderr that another
version of Sibillo migrated the database, that `SIBILLO_VERSION` in `.env`
should name that version or a backup made before be restored, and exits
`78` without changing anything. Otherwise it applies every pending
revision in one transaction, then the durable execution engine's
migrations. `api` and `worker` start only once `migrate` has succeeded.

A checkout builds the images instead: `deploy/compose.build.yaml` gives each
service of `deploy/compose.yaml` that runs a project image the image
`sibillo/<image>:${SIBILLO_IMAGE_TAG:-local}` and its build, adds the
service that builds the sandbox image for the engine's build, and changes
nothing else. `COMPOSE_FILE=compose.yaml:compose.build.yaml` in `.env`
selects both, and `docker compose up --detach --build --wait` builds and
starts them.

## Upgrades

From `v0.1.0` on (OPS-005, ADR-0155, ADR-0156):

- An installation of any release, not a pre-release, updates to any later
  release with the update's two commands above, skipping the releases
  between them. When the Compose file version grew, `migrate` asks for
  `docker compose run --rm init` first (OPS-012). There is no downgrade:
  `migrate` refuses the database, and a backup made before the update is
  the way back.
- A failed migration leaves the database at the revision it had, and the
  earlier release's images still run on it.
- The runs that were answering when the worker stopped end as `failed`
  with `run.worker_lost`, since every release changes the application
  version of durable workflows (see [database.md](database.md)).
- A release never stops reading a variable of `.env` that an earlier
  release's `init` wrote, and never needs a new one without a default
  unless its `init` writes it, with a new Compose file version. The secret
  key is never changed.
- PostgreSQL stays at major version 17; a new major version comes only
  with an ADR that keeps upgrades automatic.

A backup archive's `manifest.json` records `version`, the release version
of the instance that made it (`0.1.0`, or `0.1.0-alpha.1`), and
`revision`, its database's revision. A restore accepts an archive of its
own version, or of an earlier release, not a pre-release, whose revision is
one of its migrations; it refuses any other, saying which version made it.
Before loading the archive's database, it drops every object that
`sibillo_owner` owns in the database (`DROP OWNED BY sibillo_owner`), so
that no object of a newer schema stays beside the archive's; after loading
it, it migrates it as `migrate` does, as `sibillo_owner` with the password
of `SIBILLO_OWNER_PASSWORD` in `.env`, before the instance starts again
(OPS-006).
