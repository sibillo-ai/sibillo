"""The licenses of the packages the web app is built from, served with it (REPO-015, ADR-0171)."""

from __future__ import annotations

import json

import httpx
import pytest

from tests.support.database import ROOT


@pytest.mark.spec("REPO-015")
def test_the_app_serves_the_license_of_every_package_it_is_built_from(web_origin: str) -> None:
    response = httpx.get(f"{web_origin}/third-party-licenses.txt")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    dependencies = json.loads((ROOT / "src" / "web" / "package.json").read_text())["dependencies"]
    for name, version in dependencies.items():
        assert f"\n{name} {version} (" in response.text, name
    # A package that another one brings, and the texts themselves.
    assert "\nscheduler " in response.text
    assert "Permission is hereby granted, free of charge" in response.text
    assert "SIL OPEN FONT LICENSE" in response.text.upper()
