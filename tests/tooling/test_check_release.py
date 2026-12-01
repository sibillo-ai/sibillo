"""Tests for tools/check_release.py: a release's tag matches its sources, and an instance release keeps its API
contract and its released database (REPO-014, API-005, OPS-005, ADR-0149, ADR-0153, ADR-0155)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.check_release import check

from tests.tooling.marks import mark


def _contract(version: str) -> str:
    return (
        "openapi: 3.1.0\n"
        "info:\n"
        "  title: Sibillo public API\n"
        f"  version: {version}\n"
        "  description: |\n"
        "    Items.\n"
        "servers:\n"
        "  - url: /v1\n"
        "paths:\n"
        "  /items:\n"
        "    get:\n"
        "      responses:\n"
        "        '200':\n"
        "          description: Items.\n"
        "      x-version:\n"
        "        version: 9.9.9\n"
    )


@mark.spec("REPO-014", "API-005", "OPS-005")
class CheckReleaseTest(unittest.TestCase):
    def problems(
        self,
        tag: str,
        server: str = "0.1.0a1",
        device: str = "0.1.0",
        released: dict[str, str] | None = None,
        databases: dict[str, str] | None = None,
    ) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            contracts = root / "specs" / "contracts"
            (contracts / "released").mkdir(parents=True)
            (contracts / "openapi.yaml").write_text(_contract("0.1.0"))
            for name, text in (
                released if released is not None else {"openapi-0.1.0.yaml": _contract("0.1.0")}
            ).items():
                (contracts / "released" / name).write_text(text)
            (root / "tests" / "upgrades").mkdir(parents=True)
            for name, text in (databases if databases is not None else {"0.1.0.sql": "-- Sibillo 0.1.0\n"}).items():
                (root / "tests" / "upgrades" / name).write_text(text)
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

    def test_an_alpha_keeps_no_contract(self) -> None:
        self.assertEqual(self.problems("v0.1.0-alpha.1", released={}), [])

    def test_a_release_of_the_instance_without_its_kept_contract_is_refused(self) -> None:
        found = self.problems("v0.1.0", server="0.1.0", released={})
        self.assertTrue(found and "specs/contracts/released/openapi-0.1.0.yaml" in found[0], found)

    def test_a_kept_contract_that_differs_from_the_contract_is_refused(self) -> None:
        kept = _contract("0.1.0").replace("Items.", "Things.")
        found = self.problems("v0.1.0", server="0.1.0", released={"openapi-0.1.0.yaml": kept})
        self.assertTrue(found and "differs from specs/contracts/openapi.yaml" in found[0], found)

    def test_a_kept_contract_of_another_version_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src" / "server").mkdir(parents=True)
            (root / "src" / "server" / "pyproject.toml").write_text('[project]\nversion = "0.2.0"\n')
            contracts = root / "specs" / "contracts"
            (contracts / "released").mkdir(parents=True)
            (contracts / "openapi.yaml").write_text(_contract("0.1.9"))
            (contracts / "released" / "openapi-0.2.0.yaml").write_text(_contract("0.1.9"))
            found = check(root, "v0.2.0")
        self.assertTrue(found and "info.version" in found[0] and "'0.1.9'" in found[0], found)

    def test_an_alpha_keeps_no_released_database(self) -> None:
        self.assertEqual(self.problems("v0.1.0-alpha.1", databases={}), [])

    def test_a_release_of_the_instance_without_its_released_database_is_refused(self) -> None:
        found = self.problems("v0.1.0", server="0.1.0", databases={})
        self.assertTrue(found and "tests/upgrades/0.1.0.sql" in found[0], found)

    def test_a_released_database_that_names_another_release_is_refused(self) -> None:
        found = self.problems("v0.1.0", server="0.1.0", databases={"0.1.0.sql": "-- Sibillo 0.0.9\n"})
        self.assertTrue(found and "-- Sibillo 0.1.0" in found[0], found)

    def test_a_tag_of_no_known_form_is_refused(self) -> None:
        for tag in ("0.1.0", "v0.1", "v0.1.0-beta.1", "v0.1.0-alpha", "device/0.1.0", "device/v0.1.0-alpha.1", "x"):
            with self.subTest(tag=tag):
                found = self.problems(tag)
                self.assertTrue(found and "is not a release tag" in found[0], found)


if __name__ == "__main__":
    unittest.main()
