"""The conversation list, headed by when each entry's most recent message was (CNV-008, I18N-006)."""

from __future__ import annotations

import uuid

import pytest
from playwright.sync_api import Page, expect

from tests.support.accounts import Account, login
from tests.support.database import Database
from tests.support.runs import create_conversation
from tests.support.server import Server
from tests.web.conftest import accessibility_violations, sign_in


@pytest.mark.spec("CNV-008", "I18N-006", "UX-007")
def test_the_list_is_headed_by_when_its_conversations_were(
    page: Page, server: Server, database: Database, member: Account
) -> None:
    token = login(server, member)
    recent = create_conversation(server, token, "Tomatoes this week")
    older = create_conversation(server, token, "Spring seedlings")
    with database.superuser() as conn:
        conn.execute(
            "UPDATE conversations SET last_message_at = '2025-03-15 12:00:00+00' WHERE id = %s",
            (uuid.UUID(older["id"]),),
        )
    sign_in(page, member)
    nav = page.get_by_role("navigation", name="Conversations")
    expect(nav.get_by_role("region", name="Today")).to_contain_text(recent["title"])
    expect(nav.get_by_role("region", name="March 2025")).to_contain_text(older["title"])
    expect(nav.get_by_role("region", name="Today")).not_to_contain_text(older["title"])
    # A heading with nothing under it is not shown.
    expect(nav.get_by_role("region", name="Yesterday")).to_have_count(0)
    assert accessibility_violations(page) == []
