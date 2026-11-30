"""The identity provider in the web client (UX-050, AUTH-003, AUTH-015, ADR-0152).

The app is opened at `http://localhost:PORT/`, the origin its API is given,
so that the identity provider the tests serve (tests/support/identity.py)
redirects back to it; its sign-in page is a form with a login.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.support.accounts import Account
from tests.support.database import Database, uuid7
from tests.support.identity import NAME, IdentityProvider
from tests.support.server import Process, Server, free_port
from tests.web.conftest import accessibility_violations, sign_in

REGION = f"Sign-in with {NAME}"
PROVIDER_BUTTON = f"Continue with {NAME}"
WITHOUT_PROVIDER = ("SIBILLO_OIDC_ISSUER", "SIBILLO_OIDC_CLIENT_ID", "SIBILLO_OIDC_CLIENT_SECRET", "SIBILLO_OIDC_NAME")


def _origin(server: Server, web_build: Path, without: tuple[str, ...] = ()) -> tuple[Process, str]:
    port = free_port()
    api, _ = server.start_twin_api(
        port=port,
        without=without,
        SIBILLO_WEB_ROOT=str(web_build),
        SIBILLO_PUBLIC_ORIGIN=f"http://localhost:{port}",
    )
    return api, f"http://localhost:{port}"


@pytest.fixture(scope="module")
def identity_origin(server: Server, web_build: Path) -> Iterator[str]:
    """The app, served at the origin the identity provider redirects to."""
    api, origin = _origin(server, web_build)
    yield origin
    api.close()


@pytest.fixture
def identity_page(browser: Browser, identity_origin: str) -> Iterator[Page]:
    context = browser.new_context(base_url=identity_origin, locale="en-US")
    page = context.new_page()
    page.set_default_timeout(15_000)
    yield page
    context.close()


def _person() -> str:
    return f"person-{uuid7()}"


def _at_the_provider(page: Page, login: str) -> None:
    """Sign in on the identity provider's page, as the person would."""
    expect(page.get_by_role("heading", name=f"Sign in to {NAME}")).to_be_visible()
    page.get_by_label("Login").fill(login)
    page.get_by_role("button", name="Continue").click()


def _security(page: Page) -> None:
    page.goto("/settings?section=security")


def _arrange_link(database: Database, account: Account, issuer: str, subject: str, label: str) -> None:
    with database.superuser() as conn:
        conn.execute(
            "INSERT INTO linked_identities (id, tenant_id, user_id, issuer, subject, label, created_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, now())",
            (uuid7(), account.tenant_id, account.id, issuer, subject, label),
        )


@pytest.mark.spec("UX-050", "AUTH-015", "AUTH-003", "UX-007")
def test_a_user_links_their_identity_and_then_signs_in_with_it(identity_page: Page, member: Account) -> None:
    page = identity_page
    sign_in(page, member)
    _security(page)
    region = page.get_by_role("region", name=REGION)
    expect(region).to_contain_text("Not linked")
    assert accessibility_violations(page) == []
    region.get_by_role("button", name=f"Link your {NAME} account").click()
    dialog = page.get_by_role("dialog", name=f"Link your {NAME} account")
    dialog.get_by_label("Password").fill(member.password)
    assert accessibility_violations(page) == []
    dialog.get_by_role("button", name="Continue").click()
    person = _person()
    _at_the_provider(page, person)
    # Back in the settings, with the identity linked.
    expect(page).to_have_url(re.compile(r"/settings\?section=security$"))
    region = page.get_by_role("region", name=REGION)
    expect(region).to_contain_text(person)
    expect(region).to_contain_text("Never used")
    assert accessibility_violations(page) == []

    # Signed out, the identity signs in without the password.
    page.context.clear_cookies()
    page.goto("/")
    assert accessibility_violations(page) == []
    page.get_by_role("button", name=PROVIDER_BUTTON).click()
    _at_the_provider(page, person)
    page.get_by_label("Message").wait_for()
    _security(page)
    expect(page.get_by_role("region", name=REGION)).not_to_contain_text("Never used")


@pytest.mark.spec("UX-050", "AUTH-003")
def test_an_identity_linked_to_no_account_is_told_how_to_link_it(identity_page: Page) -> None:
    page = identity_page
    page.goto("/")
    page.get_by_role("button", name=PROVIDER_BUTTON).click()
    _at_the_provider(page, _person())
    problem = page.get_by_role("alert")
    expect(problem).to_contain_text(f"This {NAME} account isn't linked to an account here")
    expect(problem).to_contain_text("Sign in with your password, then link it")
    assert accessibility_violations(page) == []
    # The password is still there to sign in with.
    page.get_by_role("button", name="Back to sign-in").click()
    expect(page.get_by_label("Username")).to_be_visible()


@pytest.mark.spec("UX-050", "AUTH-003")
def test_a_refused_sign_in_says_the_provider_refused_it(identity_page: Page) -> None:
    page = identity_page
    page.goto("/")
    page.get_by_role("button", name=PROVIDER_BUTTON).click()
    page.get_by_role("button", name="Refuse").click()
    expect(page.get_by_role("alert")).to_contain_text(f"{NAME} refused the sign-in, or it failed")


@pytest.mark.spec("UX-050", "AUTH-003")
def test_an_expired_sign_in_says_so(identity_page: Page) -> None:
    page = identity_page
    page.goto("/identity-sign-in?state=never-given&code=anything")
    expect(page.get_by_role("alert")).to_contain_text("This sign-in expired")


@pytest.mark.spec("UX-050", "AUTH-015")
def test_a_user_removes_their_link_with_their_password(
    identity_page: Page, database: Database, identity_provider: IdentityProvider, member: Account
) -> None:
    page = identity_page
    _arrange_link(database, member, identity_provider.issuer(), _person(), "alice@example.org")
    sign_in(page, member)
    _security(page)
    region = page.get_by_role("region", name=REGION)
    expect(region).to_contain_text("alice@example.org")
    region.get_by_role("button", name=f"Remove the link to {NAME}").click()
    dialog = page.get_by_role("dialog", name=f"Remove the link to {NAME}")
    dialog.get_by_label("Password").fill("wrong")
    dialog.get_by_role("button", name="Remove").click()
    expect(dialog.get_by_role("alert")).to_contain_text("password")
    dialog.get_by_label("Password").fill(member.password)
    dialog.get_by_role("button", name="Remove").click()
    expect(dialog).to_be_hidden()
    expect(region).to_contain_text("Not linked")


@pytest.mark.spec("UX-050", "AUTH-015")
def test_a_link_of_another_provider_says_it_no_longer_signs_in(
    identity_page: Page, database: Database, member: Account
) -> None:
    page = identity_page
    _arrange_link(database, member, "https://idp.before.example", _person(), "old-identity")
    sign_in(page, member)
    _security(page)
    region = page.get_by_role("region", name=REGION)
    expect(region).to_contain_text("old-identity")
    expect(region).to_contain_text("no longer signs in")


@pytest.mark.spec("UX-050")
def test_without_an_identity_provider_the_app_shows_neither(
    browser: Browser, server: Server, web_build: Path, member: Account
) -> None:
    api, origin = _origin(server, web_build, without=WITHOUT_PROVIDER)
    context = browser.new_context(base_url=origin, locale="en-US")
    try:
        page = context.new_page()
        page.set_default_timeout(15_000)
        page.goto("/")
        expect(page.get_by_label("Username")).to_be_visible()
        expect(page.get_by_role("button", name="Continue with")).to_have_count(0)
        sign_in(page, member)
        _security(page)
        expect(page.get_by_role("region", name="Passkeys")).to_be_visible()
        expect(page.get_by_role("region", name="Sign-in with")).to_have_count(0)
    finally:
        context.close()
        api.close()
