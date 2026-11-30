"""Attempts to read, link, change or remove other users' linked identities as `sibillo_app`.

The policies of `linked_identities` in specs/contracts/database.md (AUTH-015,
ADR-0152): a user reaches only their own linked identity, and alone links
one; a tenant admin also sees and removes those of the users of their
tenant, as a new initial password does (AUTH-013), but never links or
changes one.
"""

from __future__ import annotations

import pytest
from psycopg import errors

from tests.support.assertions import assert_changes_nothing, assert_denied
from tests.support.database import Context, Database, app_transaction, uuid7
from tests.support.world import User, World

INSERT = (
    "INSERT INTO linked_identities (id, tenant_id, user_id, issuer, subject, label, created_at)"
    " VALUES (%s, %s, %s, 'https://idp.example', %s, 'Intruder', now())"
)


def _context(user: User) -> Context:
    return Context(user.tenant_id, user.id, user.role)


def _visible(database: Database, actor: User) -> set[object]:
    with app_transaction(database, _context(actor)) as conn:
        return {user_id for (user_id,) in conn.execute("SELECT user_id FROM linked_identities").fetchall()}


def _links_left(database: Database, user: User) -> int:
    with database.superuser() as conn:
        (count,) = conn.execute("SELECT count(*) FROM linked_identities WHERE user_id = %s", (user.id,)).fetchone() or (
            0,
        )
    return int(count)


@pytest.mark.spec("AUTH-015", "TEN-006")
def test_members_see_only_their_own_linked_identity(database: Database, world: World) -> None:
    assert _visible(database, world.alice) == {world.alice.id}
    assert _visible(database, world.bob) == {world.bob.id}


@pytest.mark.spec("AUTH-015", "TEN-006")
def test_tenant_admins_see_the_linked_identities_of_their_tenant_only(database: Database, world: World) -> None:
    assert _visible(database, world.anna) == {world.alice.id, world.anna.id}


@pytest.mark.spec("AUTH-015", "TEN-006")
def test_members_cannot_remove_or_change_the_linked_identities_of_others(database: Database, world: World) -> None:
    with app_transaction(database, _context(world.alice)) as conn:
        for victim in (world.anna, world.bob):
            assert_changes_nothing(conn, "DELETE FROM linked_identities WHERE user_id = %s", (victim.id,))
            assert_changes_nothing(
                conn, "UPDATE linked_identities SET last_used_at = now() WHERE user_id = %s", (victim.id,)
            )
        conn.commit()
    assert _links_left(database, world.anna) == _links_left(database, world.bob) == 1


@pytest.mark.spec("AUTH-015", "AUTH-013", "TEN-006")
def test_tenant_admins_remove_but_never_link_or_change_the_identity_of_a_user(database: Database, world: World) -> None:
    with app_transaction(database, _context(world.anna)) as conn:
        assert_denied(conn, INSERT, (uuid7(), world.alice.tenant_id, world.alice.id, f"intruder-{uuid7()}"))
        assert_changes_nothing(
            conn, "UPDATE linked_identities SET last_used_at = now() WHERE user_id = %s", (world.alice.id,)
        )
        assert_changes_nothing(conn, "DELETE FROM linked_identities WHERE user_id = %s", (world.bob.id,))
        # Control: the admin's removal of a member's link goes through.
        assert conn.execute("DELETE FROM linked_identities WHERE user_id = %s", (world.alice.id,)).rowcount == 1


@pytest.mark.spec("AUTH-015", "TEN-006")
def test_nobody_links_an_identity_for_someone_else(database: Database, world: World) -> None:
    for actor, victim in ((world.alice, world.anna), (world.alice, world.bob), (world.anna, world.bob)):
        with app_transaction(database, _context(actor)) as conn:
            assert_denied(conn, INSERT, (uuid7(), victim.tenant_id, victim.id, f"intruder-{uuid7()}"))
    # Control: a user whose link was removed links their own.
    with app_transaction(database, _context(world.alice)) as conn:
        conn.execute("DELETE FROM linked_identities WHERE user_id = %s", (world.alice.id,))
        conn.execute(INSERT, (uuid7(), world.alice.tenant_id, world.alice.id, f"own-{uuid7()}"))


@pytest.mark.spec("AUTH-015")
def test_an_account_has_at_most_one_linked_identity_and_an_identity_one_account(
    database: Database, world: World
) -> None:
    with app_transaction(database, _context(world.alice)) as conn:
        with pytest.raises(errors.UniqueViolation), conn.transaction():
            conn.execute(INSERT, (uuid7(), world.alice.tenant_id, world.alice.id, f"second-{uuid7()}"))
        (subject,) = conn.execute("SELECT subject FROM linked_identities").fetchone() or ("",)
    # The same identity, in another household.
    with app_transaction(database, _context(world.bob)) as conn:
        conn.execute("DELETE FROM linked_identities WHERE user_id = %s", (world.bob.id,))
        with pytest.raises(errors.UniqueViolation), conn.transaction():
            conn.execute(INSERT, (uuid7(), world.bob.tenant_id, world.bob.id, subject))
