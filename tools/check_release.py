"""Check that a release's tag matches its sources (REPO-014, ADR-0149).

Usage: python3 tools/check_release.py TAG [--root PATH]

A tag `vX.Y.Z` releases the instance, whose version in
src/server/pyproject.toml must be `X.Y.Z`; `vX.Y.Z-alpha.N` an alpha of it,
whose version must be `X.Y.ZaN`, its PEP 440 form; `device/vX.Y.Z` the device
service, whose `Version` in src/device/main.go must be `X.Y.Z`. Any other tag
is refused. See specs/contracts/releases.md.

Read without a TOML or Go parser, like the other tools.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

INSTANCE = re.compile(r"^v(\d+\.\d+\.\d+)(?:-alpha\.([1-9]\d*))?$")
DEVICE = re.compile(r"^device/v(\d+\.\d+\.\d+)$")
SERVER_VERSION = re.compile(r'^version\s*=\s*"([^"]+)"\s*$', re.MULTILINE)
DEVICE_VERSION = re.compile(r'^const Version = "([^"]+)"\s*$', re.MULTILINE)


def _found(pattern: re.Pattern[str], path: Path) -> str | None:
    if not path.is_file():
        return None
    match = pattern.search(path.read_text(encoding="utf-8"))
    return match.group(1) if match else None


def check(root: Path, tag: str) -> list[str]:
    instance = INSTANCE.match(tag)
    if instance:
        wanted = instance.group(1) + (f"a{instance.group(2)}" if instance.group(2) else "")
        found = _found(SERVER_VERSION, root / "src" / "server" / "pyproject.toml")
        if found != wanted:
            return [
                f"{tag} does not match the server's version {found!r} in src/server/pyproject.toml: it needs {wanted!r}"
            ]
        return []
    device = DEVICE.match(tag)
    if device:
        wanted = device.group(1)
        found = _found(DEVICE_VERSION, root / "src" / "device" / "main.go")
        if found != wanted:
            return [
                f"{tag} does not match the device service's Version {found!r} in src/device/main.go:"
                f" it needs {wanted!r}"
            ]
        return []
    return [f"{tag} is not a release tag: vX.Y.Z, vX.Y.Z-alpha.N or device/vX.Y.Z (specs/contracts/releases.md)"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tag")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    arguments = parser.parse_args(argv)
    problems = check(arguments.root, arguments.tag)
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"{arguments.tag} matches its sources.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
