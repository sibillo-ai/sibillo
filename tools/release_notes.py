"""Print the changelog of a release, for its notes on GitHub (REPO-014, ADR-0171).

Usage: python3 tools/release_notes.py TAG [--root PATH]

For `vX.Y.Z`, the section of CHANGELOG.md that starts with `## [X.Y.Z]`; for
`vX.Y.Z-alpha.N`, the `## [Unreleased]` one. Links to files of the repository
become links to them at the tag. A missing or empty section is an error. See
specs/contracts/releases.md.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPOSITORY = "https://github.com/sibillo-ai/sibillo"
TAG = re.compile(r"^v(\d+\.\d+\.\d+)(-alpha\.[1-9]\d*)?$")
RELATIVE_LINK = re.compile(r"\]\((?![a-z]+:|#)([^)\s]+)\)")


def notes(changelog: str, tag: str) -> str | None:
    """The section of the release `tag`, without its title; None when there is none."""
    match = TAG.match(tag)
    if match is None:
        return None
    title = "Unreleased" if match.group(2) else match.group(1)
    section = re.search(rf"^## \[{re.escape(title)}\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog, re.MULTILINE | re.DOTALL)
    if section is None or not section.group(1).strip():
        return None
    return RELATIVE_LINK.sub(rf"]({REPOSITORY}/blob/{tag}/\1)", section.group(1).strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tag")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    arguments = parser.parse_args(argv)
    found = notes((arguments.root / "CHANGELOG.md").read_text(encoding="utf-8"), arguments.tag)
    if found is None:
        print(f"CHANGELOG.md has no section for {arguments.tag}", file=sys.stderr)
        return 1
    print(found)
    return 0


if __name__ == "__main__":
    sys.exit(main())
