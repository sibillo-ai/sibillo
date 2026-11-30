"""Tests for tools/check_release.py: a release's tag matches its sources (REPO-014, ADR-0149)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.check_release import check

from tests.tooling.marks import mark


@mark.spec("REPO-014")
class CheckReleaseTest(unittest.TestCase):
    def problems(self, tag: str, server: str = "0.1.0a1", device: str = "0.1.0") -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src" / "server").mkdir(parents=True)
            (root / "src" / "server" / "pyproject.toml").write_text(
                f'[project]\nname = "sibillo-server"\nversion = "{server}"\n'
            )
            (root / "src" / "device").mkdir(parents=True)
            (root / "src" / "device" / "main.go").write_text(
                f'package main\n\n// Version is the release.\nconst Version = "{device}"\n'
            )
            return check(root, tag)

    def test_an_alpha_of_the_instance_matches_its_pep_440_version(self) -> None:
        self.assertEqual(self.problems("v0.1.0-alpha.1"), [])

    def test_a_release_of_the_instance_matches_its_version(self) -> None:
        self.assertEqual(self.problems("v0.1.0", server="0.1.0"), [])

    def test_a_release_of_the_device_service_matches_its_version(self) -> None:
        self.assertEqual(self.problems("device/v0.1.0"), [])

    def test_a_tag_that_differs_from_the_sources_is_refused(self) -> None:
        for tag, server, device in (
            ("v0.1.0-alpha.2", "0.1.0a1", "0.1.0"),
            ("v0.1.0", "0.1.0a1", "0.1.0"),
            ("v0.1.0-alpha.1", "0.1.0", "0.1.0"),
            ("device/v0.2.0", "0.1.0a1", "0.1.0"),
        ):
            with self.subTest(tag=tag):
                found = self.problems(tag, server=server, device=device)
                self.assertTrue(found and "does not match" in found[0], found)

    def test_a_tag_of_no_known_form_is_refused(self) -> None:
        for tag in ("0.1.0", "v0.1", "v0.1.0-beta.1", "v0.1.0-alpha", "device/0.1.0", "device/v0.1.0-alpha.1", "x"):
            with self.subTest(tag=tag):
                found = self.problems(tag)
                self.assertTrue(found and "is not a release tag" in found[0], found)


if __name__ == "__main__":
    unittest.main()
