<div align="center">

<img src="src/web/public/icon-192.png" width="96" height="96" alt="">

# Sibillo

**The personal AI assistant you can self-host and trust.**

It searches the web, writes documents, runs code and works while you sleep:
each conversation in a sandbox of its own, and nothing leaves your network
unless you say so.

[![CI](https://github.com/sibillo-ai/sibillo/actions/workflows/ci.yml/badge.svg)](https://github.com/sibillo-ai/sibillo/actions/workflows/ci.yml)
[![License: AGPL v3+](https://img.shields.io/badge/license-AGPL--3.0--or--later-blue)](LICENSE)

[Quick start](#quick-start) · [Documentation](docs/README.md) · [Security](#security) · [Roadmap](ROADMAP.md)

</div>

<img src="docs/images/hero-dark.png" alt="Sibillo in the browser: a conversation where the assistant analysed a year of electricity bills from an attached file, ran its analysis in the sandbox and made a chart, which is open in the files panel beside the chat. The user's other chats sit in Home and School folders on the left.">

## What it does

- 🐳 **Self-hosted with one command.** `docker compose up` on any Linux
  server with Docker. gVisor comes inside the images: nothing else to
  install. See the [quick start](#quick-start).
- 📦 **A sandbox for every conversation.** The assistant installs software
  and runs code in a sandbox of its own, isolated by gVisor, with no secrets
  inside, no network until you allow it, and never your local network.
- 🧠 **Any model, local or remote.** Your own Ollama, DwarfStar, LM Studio,
  llama.cpp or vLLM, or OpenAI, Anthropic, Gemini, Mistral, DeepSeek,
  OpenRouter and more, side by side, each showing whether it works.
- 🔎 **Searches the web, privately.** Through its own SearXNG: search
  engines see your server's address and the query, never who asked. Then it
  reads and browses the pages it finds.
- 🔌 **Your services, through MCP.** Home Assistant, GitHub, your mail and
  calendar, or any MCP server. You choose which tools it may use, and it
  asks before every call.
- 🎙️ **Talk to it.** Dictate, listen to answers, or go hands-free in the
  car. With your own speech server, your voice never leaves your network.

And much more:

- 👨‍👩‍👧 **One server for everyone:** your family, your flatmates or your small
  team, each with their own chats, memory, files and budget, kept apart by
  the database itself.
- ⏰ **Tasks while you sleep,** on a schedule, a webhook or an event.
- 🖥️ **Your own Linux machines,** with every command approved by you.
- 📄 **Work you can keep:** documents, PDFs, data and charts.
- 🛡️ **Hard to turn against you:** it tracks what each chat has read, and
  asks you before anything could leave.
- 🌍 **Any browser, 53 languages,** on the phone or the computer.
- 🔒 **Nothing phones home:** no telemetry and no update checks; see
  [what leaves your server](#what-leaves-your-server). Encrypted backups
  every night.

## Quick start

Sibillo runs with `docker compose up`; the other commands only prepare it.
On a Linux server, x86_64 or arm64, with Docker Engine running as root and a
recent Compose plugin, in an empty directory:

```bash
mkdir sibillo && cd sibillo

# Generate the Docker Compose file, and a .env with fresh random secrets
docker run --rm --user "$(id -u):$(id -g)" --volume "$PWD:/config" ghcr.io/sibillo-ai/server:stable sibillo_server init --output /config/.env

# Download the images and start Sibillo
docker compose up --detach --wait

# Name your tenant, such as your family or your company, and create its first administrator
docker compose run --rm setup
```

Open `http://127.0.0.1:8080/` on that computer. When it is a server without a
screen, run `ssh -L 8080:127.0.0.1:8080 your-server` on your own computer
first, and open the same address there. Sign in, and in **Settings**, then
**Models**, add a connection: choose a provider, a server on your network such as
Ollama or DwarfStar, or a key from OpenAI, Anthropic, OpenRouter or another,
and choose the default model. That's it.

A model of your own needs a context window of 32768 tokens, and Ollama often
starts with less: set `OLLAMA_CONTEXT_LENGTH=32768` on its server. Sibillo
warns you when the window is smaller.

Keep `.env` private: it is never overwritten, and there are no default
passwords anywhere. To use Sibillo from your phone, put it behind your HTTPS
reverse proxy: see [Reach it from other devices](docs/how-to/reach-it-from-other-devices.md).

<details>
<summary><b>Requirements</b></summary>

- Docker Engine running as root, not rootless, with a recent Compose plugin
  (2.40 is the one tested).
- Privileged containers allowed, cgroup v2 and loop devices, as every common
  distribution provides: the sandboxes run in a Docker of their own inside
  one privileged container, and each workspace is a disk of its own.
- 2 GB of memory at least, 4 GB recommended, beside what your models take if
  they run on the same computer: each sandbox may use up to 1 GB while it
  works.
- About 8 GB of disk. No hardware virtualization, and nothing else installed
  on the host: gVisor comes inside Sibillo's images.

On a small board or a slow disk, the first start can take several minutes: the
sandbox engine unpacks its image once.

</details>

<details>
<summary><b>Verify the images</b></summary>

Each image is signed by the project's release workflow, and `cosign verify`,
from cosign 3 or later, checks it (cosign 2 reads an older form of
signatures, and finds none):

```bash
cosign verify ghcr.io/sibillo-ai/server:stable \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com \
  --certificate-identity-regexp '^https://github\.com/sibillo-ai/sibillo/\.github/workflows/release\.yml@refs/tags/v'
```

Set `SIBILLO_VERSION` in `.env`, such as `SIBILLO_VERSION=0.1.0`, to
stay on one version; without it, updating brings the latest release.

</details>

<details>
<summary><b>Update</b></summary>

Sibillo never checks for new versions by itself; **Settings**, then
**Updates**, reminds the administrator. Make a backup first, then, in the
installation's directory:

```bash
docker compose pull
docker compose up --detach --wait
```

The database is migrated before Sibillo starts. When a release needs a new
Compose file, `migrate` stops before it changes anything and says so:
`docker compose run --rm init` writes the new file, keeping `.env`; then run
`up` again. `docker compose logs migrate` shows what it said. Read the [release notes](https://github.com/sibillo-ai/sibillo/releases)
before updating, and see [Updates, backups and logs](docs/how-to/maintenance.md).

</details>

<details>
<summary><b>Back up and restore</b></summary>

Every night at 03:00 UTC, Sibillo backs up everything into
`backups/`, in the installation's directory, as one encrypted archive with the database, the secret key
and every workspace, and keeps the newest 14. To make one now:

```bash
docker compose exec backup python -m sibillo_server backup
```

**Keep a copy of `SIBILLO_BACKUP_KEY`, from `.env`, away from the server**:
without it, no archive can be restored. Copy the archives elsewhere too, for
example with restic: `restic -r sftp:nas:/backups/sibillo backup backups`.

To restore into a fresh installation of the same version: install with
`init` and `up` but without `setup`, put your saved key in the new `.env`
and the archive in `backups/` (with `sudo`: root owns the folder), then:

```bash
docker compose run --rm restore /backups/sibillo-20261106T030000Z.tar.age
docker compose up --detach --wait
```

</details>

<details>
<summary><b>Run from a checkout</b></summary>

To work on Sibillo, build the images instead of downloading them:

```bash
git clone https://github.com/sibillo-ai/sibillo.git
cd sibillo/deploy
echo COMPOSE_FILE=compose.yaml:compose.build.yaml >> .env
docker compose run --rm --no-deps init
docker compose up --detach --build --wait
docker compose run --rm setup
```

A checkout updates with `git pull` and
`docker compose up --detach --build --wait`.

</details>

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/architecture-dark.svg">
  <img src="docs/images/architecture-light.svg" alt="Everyone reaches Sibillo on your server over HTTPS. Sibillo talks to the models you choose and to approved services, and runs code in a gVisor sandbox per conversation; a network guard lets sandboxes reach the internet only when you allow it, and your local network never.">
</picture>

## What leaves your server

Sibillo sends nothing to its project: no telemetry, no crash reports, no
update checks. The server connects only to what you chose, and tests check
that it reaches nothing else:

- 🧠 **The models you connect.** A remote provider receives what its model
  is sent; models on your own network keep everything there.
- 🔎 **Search engines, through your own SearXNG.** They see your server's
  address and the query, never who asked.
- 🔌 **The services you add**, such as Home Assistant or GitHub, and their
  sign-in pages.
- 🔔 **Your browser's push service** (Google, Mozilla, Apple or Microsoft),
  for notifications that say only that something happened.
- 🪪 **Your identity provider**, if you set one up.

A chat's sandbox has no network at all until you allow internet access.
Then it reaches the internet, for web pages and packages, but never your
local network, and resolves names only through one public resolver, Quad9
by default. The web app loads nothing from other sites: no CDN, no web
fonts, no analytics.

## Security

Sibillo is built to hold private data and to run code a model
wrote after reading the internet. Every user's data is scoped by Postgres
row-level security; every conversation runs in its own gVisor sandbox,
behind a firewall it cannot touch; credentials never enter a sandbox; and
whatever came from elsewhere is tracked, so that you are asked before it
could send anything out. Images are signed. The details are in the
[threat model](specs/threat-model.md).
Please report vulnerabilities privately: see [SECURITY.md](SECURITY.md).

## Documentation

| Guide | What it covers |
|---|---|
| [Models and voice](docs/how-to/models-and-voice.md) | Local servers and remote providers; transcription and speech |
| [Reach it from other devices](docs/how-to/reach-it-from-other-devices.md) | Reverse proxy, HTTPS and large uploads |
| [Members and accounts](docs/how-to/members-and-accounts.md) | Members, passwords, budgets, passkeys, your identity provider |
| [Using Sibillo](docs/how-to/everyday-use.md) | Internet access, files, memory, skills, search, notifications |
| [MCP servers](docs/how-to/mcp-servers.md) | Your mail, calendar, Home Assistant and other services |
| [Tasks](docs/how-to/tasks.md) | Schedules, webhooks, events and grants |
| [Your own machines](docs/how-to/your-own-machines.md) | The device service for Linux |
| [Updates, backups and logs](docs/how-to/maintenance.md) | Keeping an installation healthy |

## How it is built

Sibillo is written by AI agents under strict human direction, in the open.
Specs are the source of truth: every behavior is a requirement with an ID,
every requirement is traced to its tests, and CI enforces the rules. See
[AGENTS.md](AGENTS.md) and the [specs](specs/).

## The name

In the folklore of central Italy, the *mazzamurello* is a small household
spirit: it lives in the house, knows everything that happens there, and
quietly helps the family. Sibillo is a mazzamurello, and the sprite in the
app is its portrait.

## Contributing

Contributions are welcome, and they start from the specs: read
[CONTRIBUTING.md](CONTRIBUTING.md) first. Every commit needs a
[DCO](https://developercertificate.org/) sign-off (`git commit -s`). See
also the [Code of Conduct](CODE_OF_CONDUCT.md) and
[GOVERNANCE.md](GOVERNANCE.md).

## License

The server is free software under the
[GNU AGPL v3.0 or later](LICENSE); specifications and documentation are
under [CC BY 4.0](LICENSES/CC-BY-4.0.txt). The packages in the web app keep their
own licenses, which each installation serves at `/third-party-licenses.txt`. See [`REUSE.toml`](REUSE.toml)
and [ADR-0002](specs/adr/0002-licensing-agpl-dco-reuse.md).
