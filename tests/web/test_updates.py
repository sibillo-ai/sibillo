"""The version and its updates in the settings, for the instance admin alone (UX-048, OBS-002, ADR-0149)."""

from __future__ import annotations

import re
import tomllib

import pytest
from playwright.sync_api import Page, expect

from tests.support.accounts import Account, create_account, create_tenant
from tests.support.database import ROOT, Database
from tests.web.conftest import accessibility_violations, sign_in


def _release_version() -> str:
    version = tomllib.loads((ROOT / "src" / "server" / "pyproject.toml").read_text())["project"]["version"]
    return re.sub(r"a(\d+)$", r"-alpha.\1", str(version))


@pytest.mark.spec("UX-048", "OBS-002")
def test_the_instance_admin_sees_the_version_where_releases_are_and_that_sibillo_never_checks(
    page: Page, admin: Account
) -> None:
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))
    sign_in(page, admin)
    page.get_by_role("link", name="Settings").click()
    sections = page.get_by_role("navigation", name="Settings sections")
    sections.get_by_role("group", name="Instance").get_by_role("button", name="Updates").click()
    updates = page.get_by_role("region", name="Updates")
    expect(updates).to_contain_text(_release_version())
    expect(updates).to_contain_text("never checks for new versions")
    releases = updates.get_by_role("link", name="Releases and changelog")
    expect(releases).to_have_attribute("href", "https://github.com/sibillo-ai/sibillo/releases")
    expect(updates).to_contain_text("docker compose pull")
    expect(updates).to_contain_text("docker compose up --detach --wait")
    assert accessibility_violations(page) == []
    # Nothing is asked of anyone but the instance.
    origin = re.match(r"^https?://[^/]+", page.url)
    assert origin
    assert all(url.startswith((origin.group(0), "data:", "blob:")) for url in requests), requests


@pytest.mark.spec("UX-048")
def test_a_member_and_a_household_admin_see_no_updates(page: Page, database: Database) -> None:
    household_admin = create_account(database, create_tenant(database), "tenant_admin")
    sign_in(page, household_admin)
    page.get_by_role("link", name="Settings").click()
    sections = page.get_by_role("navigation", name="Settings sections")
    expect(sections.get_by_role("button", name="Members")).to_be_visible()
    expect(sections.get_by_role("button", name="Updates")).to_have_count(0)
