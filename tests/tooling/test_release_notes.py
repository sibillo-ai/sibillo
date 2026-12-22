"""Tests for tools/release_notes.py: a release's notes hold its changelog (REPO-014, ADR-0171)."""

from __future__ import annotations

import unittest

from tools.release_notes import notes

from tests.tooling.marks import mark

CHANGELOG = """# Changelog

## [Unreleased]

- Next.

## [0.2.0] - 2027-02-01

See [the guide](docs/how-to/maintenance.md#updating) and [the web](https://example.com/a).

### Fixed

- A thing.

## [0.1.0] - 2026-12-22

The first.
"""


@mark.spec("REPO-014")
class ReleaseNotesTests(unittest.TestCase):
    def test_a_release_has_its_own_section_alone(self) -> None:
        found = notes(CHANGELOG, "v0.2.0") or ""
        self.assertTrue(found.endswith("### Fixed\n\n- A thing."), found)
        self.assertNotIn("Next.", found)
        self.assertEqual(notes(CHANGELOG, "v0.1.0"), "The first.")

    def test_links_to_the_repository_lead_to_its_files_at_the_tag(self) -> None:
        found = notes(CHANGELOG, "v0.2.0") or ""
        self.assertIn("(https://github.com/sibillo-ai/sibillo/blob/v0.2.0/docs/how-to/maintenance.md#updating)", found)
        self.assertIn("(https://example.com/a)", found)

    def test_an_alpha_has_the_unreleased_changes(self) -> None:
        self.assertEqual(notes(CHANGELOG, "v0.3.0-alpha.1"), "- Next.")

    def test_a_version_without_a_section_or_with_an_empty_one_has_none(self) -> None:
        self.assertIsNone(notes(CHANGELOG, "v0.3.0"))
        self.assertIsNone(notes("## [0.1.0] - 2026-12-22\n\n## [0.0.1]\n\nOld.\n", "v0.1.0"))
        self.assertIsNone(notes(CHANGELOG, "device/v0.2.0"))


if __name__ == "__main__":
    unittest.main()
