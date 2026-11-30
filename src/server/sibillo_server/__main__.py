"""Command line entry points of the server: `api` (ADR-0050), `worker` (ADR-0052), `init` and `setup` (ADR-0054),
`backup` and `restore` (ADR-0077), and `remove-passkeys` (ADR-0094)."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from sibillo_server import operator_commands
from sibillo_server.config import ConfigurationError, load_api_configuration, load_worker_configuration


def _api() -> int:
    try:
        configuration = load_api_configuration(os.environ)
    except ConfigurationError as error:
        print(f"sibillo: configuration error: {error}", file=sys.stderr)
        return 2
    # Imported once the configuration holds, so that a wrong one stops the process at once.
    import uvicorn

    from sibillo_server.app import create_app

    uvicorn.run(
        create_app(configuration),
        host=configuration.http_host,
        port=configuration.http_port,
        # The source address is derived from trusted proxies only (ADR-0050).
        proxy_headers=False,
        server_header=False,
        log_level="info",
        # A device's photo or file comes in one message, in base64 (specs/contracts/device-protocol.md).
        ws_max_size=(configuration.upload_max_mb * 1024 * 1024 * 4) // 3 + 64 * 1024,
    )
    return 0


def _worker() -> int:
    try:
        configuration = load_worker_configuration(os.environ)
    except ConfigurationError as error:
        print(f"sibillo: configuration error: {error}", file=sys.stderr)
        return 2
    # Imported here: only the worker registers workflows with DBOS.
    from sibillo_server.worker import run_worker

    run_worker(configuration)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m sibillo_server")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("api", help="run the public API")
    commands.add_parser("worker", help="execute runs")
    init = commands.add_parser("init", help="write a deployment's .env with fresh secrets")
    init.add_argument("--output", required=True, type=Path, help="the file to write, or to add missing secrets to")
    commands.add_parser("setup", help="create the first tenant and its administrator, once")
    commands.add_parser("migrate", help="refuse an older Compose file, then migrate the database")
    remove_passkeys = commands.add_parser("remove-passkeys", help="remove every passkey of a user, such as a lost one")
    remove_passkeys.add_argument("username")
    backup = commands.add_parser("backup", help="write an encrypted archive of the instance")
    backup.add_argument(
        "--schedule", action="store_true", help="back up every day at SIBILLO_BACKUP_TIME, until stopped"
    )
    restore = commands.add_parser("restore", help="restore an archive into a fresh installation")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--config", type=Path, help="the deployment's .env, which receives the archive's secret key")
    restore.add_argument("--workspace", metavar="USERNAME", help="restore only this user's workspace")
    arguments = parser.parse_args(argv)
    if arguments.command == "api":
        return _api()
    if arguments.command == "worker":
        return _worker()
    if arguments.command == "init":
        return operator_commands.init(arguments.output)
    if arguments.command == "migrate":
        from sibillo_server.releases import migrate

        return migrate(os.environ)
    if arguments.command == "setup":
        return operator_commands.setup(os.environ)
    if arguments.command == "remove-passkeys":
        return operator_commands.remove_passkeys(os.environ, arguments.username)
    if arguments.command == "backup":
        return operator_commands.run_backup(os.environ, scheduled=arguments.schedule)
    if arguments.command == "restore":
        return operator_commands.run_restore(os.environ, arguments.archive, arguments.config, arguments.workspace)
    parser.error(f"unknown command {arguments.command}")


if __name__ == "__main__":
    sys.exit(main())
