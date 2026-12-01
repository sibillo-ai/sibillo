"""Check that a release's tag matches its sources (REPO-014, API-005, OPS-005, ADR-0149, ADR-0153, ADR-0155).

Usage: python3 tools/check_release.py TAG [--root PATH]

A tag `vX.Y.Z` releases the instance, whose version in
src/server/pyproject.toml must be `X.Y.Z`; `vX.Y.Z-alpha.N` an alpha of it,
whose version must be `X.Y.ZaN`, its PEP 440 form; `device/vX.Y.Z` the device
service, whose `Version` in src/device/main.go must be `X.Y.Z`. Any other tag
is refused. An instance release `vX.Y.Z` also keeps its API contract:
specs/contracts/released/openapi-X.Y.Z.yaml must be identical to
specs/contracts/openapi.yaml, with `info.version` `X.Y.Z`, and its released
database: tests/upgrades/X.Y.Z.sql, whose first line is `-- Sibillo X.Y.Z`;
an alpha keeps neither. See specs/contracts/releases.md.

Read without a TOML, Go or YAML parser, like the other tools.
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
# The `version` of the top-level `info` object: the first key of that name indented once below it.
CONTRACT_VERSION = re.compile(r"^info:\s*\n(?:(?:  .*|\s*)\n)*?  version:\s*[\"']?([^\"'\s]+)", re.MULTILINE)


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
        if instance.group(2):
            return []
        return _kept_contract(root, tag, instance.group(1)) + _released_database(root, tag, instance.group(1))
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


def _kept_contract(root: Path, tag: str, version: str) -> list[str]:
    contracts = Path("specs") / "contracts"
    kept = contracts / "released" / f"openapi-{version}.yaml"
    if not (root / kept).is_file():
        return [
            f"{tag} does not keep its API contract:"
            f" add {kept.as_posix()}, a copy of {contracts.as_posix()}/openapi.yaml"
        ]
    text = (root / kept).read_text(encoding="utf-8")
    current = root / contracts / "openapi.yaml"
    if not current.is_file() or current.read_text(encoding="utf-8") != text:
        return [f"{tag}: {kept.as_posix()} differs from {contracts.as_posix()}/openapi.yaml"]
    found = CONTRACT_VERSION.search(text)
    if found is None or found.group(1) != version:
        return [f"{tag}: the info.version of {kept.as_posix()} is {found and found.group(1)!r}: it needs {version!r}"]
    return []


def _released_database(root: Path, tag: str, version: str) -> list[str]:
    kept = Path("tests") / "upgrades" / f"{version}.sql"
    if not (root / kept).is_file():
        return [
            f"{tag} does not keep its released database: add {kept.as_posix()}"
            f" with `uv run python -m tests.support.upgrades dump {version}`"
        ]
    with (root / kept).open(encoding="utf-8") as text:
        first = text.readline().rstrip("\n")
    if first != f"-- Sibillo {version}":
        return [f"{tag}: {kept.as_posix()} starts with {first!r}: it needs '-- Sibillo {version}'"]
    return []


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
