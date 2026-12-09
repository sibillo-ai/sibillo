# Documentation

Documentation follows the [Diátaxis](https://diataxis.fr/) framework. The
[README](../README.md) is the installation guide: installing, updating,
backing up and restoring. The guides below cover the rest.

## How-to guides

| Guide | What it covers |
|---|---|
| [Models and voice](how-to/models-and-voice.md) | Connecting Ollama, other servers and OpenRouter; transcription and speech |
| [Reach it from other devices](how-to/reach-it-from-other-devices.md) | Reverse proxy, HTTPS and large uploads |
| [Members and accounts](how-to/members-and-accounts.md) | Members, passwords, budgets, passkeys, your identity provider |
| [Using Sibillo](how-to/everyday-use.md) | Internet access, sandboxes and files, memory, skills, search, delegation, notifications, languages |
| [MCP servers](how-to/mcp-servers.md) | Your mail, calendar, Home Assistant and other services, each person's own |
| [Tasks](how-to/tasks.md) | Schedules, webhooks, events and grants |
| [Your own machines](how-to/your-own-machines.md) | The device service: install, pair, choose its account |
| [Updates, backups and logs](how-to/maintenance.md) | Updating, backups, restore, logs, uninstalling |

## Reference

- [Configuration](../specs/contracts/configuration.md): every setting.
- [Public API](../specs/contracts/openapi.yaml): the HTTP API, for scripts
  and other clients.

## Planned

| Kind | Purpose | Location |
|---|---|---|
| Tutorials | Learning by doing: the first installation, the first conversation | `docs/tutorials/` |
| Explanation | Understanding: architecture, security model | `docs/explanation/` |

## Development

How the project is built: [`docs/development/`](development/).

The specifications in [`specs/`](../specs/) are also public documentation:
the requirements say what the system does, the ADRs explain why, and the
[threat model](../specs/threat-model.md) describes the security model.
