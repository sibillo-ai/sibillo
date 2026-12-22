"""The licenses of the programs the images take from releases of their own (REPO-015, ADR-0171)."""

from __future__ import annotations

import pytest

from tests.support.database import ROOT

IMAGES = ROOT / "deploy" / "images"


@pytest.mark.spec("REPO-015")
@pytest.mark.parametrize(("image", "program"), [("sandbox", "typst"), ("sandbox", "lightpanda"), ("engine", "gvisor")])
def test_a_program_from_a_release_of_its_own_brings_its_license(image: str, program: str) -> None:
    text = (IMAGES / image / "Dockerfile").read_text()
    assert f"/usr/share/doc/{program}/LICENSE" in text
