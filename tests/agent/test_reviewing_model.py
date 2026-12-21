"""A reviewing model may approve the tool calls that only read (AGT-042, AGT-018, AGT-006, ADR-0164).

The test plays a paired device service (tests/support/devices.py). The model
the tests serve calls a tool when the message is `tool:<name> <arguments>`,
and, as a reviewing model, answers with the verdict a reviewed call's text
holds as `verdict:<verdict>` (tests/support/model.py).
"""

from __future__ import annotations

import json
import secrets
import uuid
from typing import Any

import pytest

from tests.support.accounts import assert_problem, body
from tests.support.approvals import activity, asked, interrupts
from tests.support.database import Database
from tests.support.devices import SERVICE_STATUS, SERVICE_TOOLS, FakeDevice, device_named, wait_until
from tests.support.fixtures import HarnessModel
from tests.support.pairing import Paired, pair
from tests.support.runs import create_conversation, start_run, wait_for_run
from tests.support.server import Server
from tests.support.tenants import Member, new_member

ASK = {"mode": "ask", "model": None}
REVIEW = {"mode": "review", "model": None}


@pytest.fixture
def member(database: Database, server: Server, default_model: HarnessModel) -> Member:
    return new_member(database, server, default_model)


def _service(server: Server, member: Member, paired: Paired) -> FakeDevice:
    return FakeDevice(
        server,
        member.token,
        credential=paired.credential,
        device_id=paired.device_id,
        kind="sibillo-device",
        tools=[dict(tool) for tool in SERVICE_TOOLS],
        status=dict(SERVICE_STATUS),
        protocols="1-1",
    )


def _set(server: Server, member: Member, settings: dict[str, Any]) -> dict[str, Any]:
    with server.client(member.model.admin_token) as client:
        return body(client.patch("/tenant/approvals", json=settings))


def _command(device_id: str, command: str) -> str:
    return f"tool:device_run_command {json.dumps({'device': device_id, 'command': command})}"


def _reviews(default_model: HarnessModel, marker: str) -> list[Any]:
    """The requests of a reviewing model about a call whose text holds `marker`."""
    return [
        request
        for request in default_model.endpoint.requests
        if "final_result" in request.tool_names() and marker in json.dumps(request.body)
    ]


@pytest.mark.spec("AGT-042", "API-005", "TEN-006")
def test_only_a_tenant_admin_sets_how_calls_are_approved_and_asking_is_the_default(
    server: Server, member: Member
) -> None:
    with server.client(member.model.admin_token) as client:
        assert body(client.get("/tenant/approvals")) == ASK
        chosen = {"mode": "review", "model": {"connection_id": member.model.connection_id, "model": "test-model"}}
        assert body(client.patch("/tenant/approvals", json=chosen)) == chosen
        assert body(client.get("/tenant/approvals")) == chosen
        # What a request leaves out stays (API-005, ADR-0167).
        assert body(client.patch("/tenant/approvals", json={"mode": "ask"})) == {**chosen, "mode": "ask"}
        assert body(client.patch("/tenant/approvals", json={"mode": "review"})) == chosen
        assert body(client.patch("/tenant/approvals", json={"model": None})) == REVIEW
        assert body(client.patch("/tenant/approvals", json={"model": chosen["model"]})) == chosen
        for invalid in ({}, {"mode": None}):
            assert_problem(client.patch("/tenant/approvals", json=invalid), 422, "request.validation_failed")
        # A model the tenant does not have.
        stranger = {"mode": "review", "model": {"connection_id": str(uuid.uuid4()), "model": "test-model"}}
        assert_problem(client.patch("/tenant/approvals", json=stranger), 422, "request.validation_failed")
        assert_problem(client.patch("/tenant/approvals", json={"mode": "always"}), 422, "request.validation_failed")
    with server.client(member.token) as client:
        assert_problem(client.get("/tenant/approvals"), 403, "permission.denied")
        assert_problem(client.patch("/tenant/approvals", json=REVIEW), 403, "permission.denied")


@pytest.mark.spec("AGT-042", "AGT-018")
def test_while_the_tenant_asks_no_call_is_reviewed(server: Server, member: Member, default_model: HarnessModel) -> None:
    paired = pair(server, member.token)
    conversation_id = create_conversation(server, member.token)["id"]
    marker = f"ask-{secrets.token_hex(4)}"
    with _service(server, member, paired) as device:
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        _, request = asked(
            server, member.token, conversation_id, _command(paired.device_id, f"uptime # {marker} verdict:reads")
        )
        assert "review" not in request["metadata"]["approval"]
        assert device.received() == []
    assert _reviews(default_model, marker) == []


@pytest.mark.spec("AGT-042", "AGT-018", "AGT-008", "MOD-004")
def test_a_call_that_only_reads_is_approved_by_the_reviewing_model_and_recorded_as_such(
    server: Server, member: Member, database: Database, default_model: HarnessModel
) -> None:
    _set(server, member, REVIEW)
    paired = pair(server, member.token)
    conversation_id = create_conversation(server, member.token)["id"]
    secret = f"secret-{secrets.token_hex(4)}"
    first, _ = start_run(server, member.token, conversation_id, f"my note: {secret}")
    assert wait_for_run(server, member.token, first)["status"] == "completed"
    marker = f"reads-{secrets.token_hex(4)}"
    with _service(server, member, paired) as device:
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        run_id, events = start_run(
            server, member.token, conversation_id, _command(paired.device_id, f"uptime # {marker} verdict:reads")
        )
        # No approval request: the call goes to the device.
        assert [interrupt["reason"] for interrupt in interrupts(events)] in ([], ["device_call"])
        call = device.wait_for_call()
        assert call["params"]["arguments"]["command"] == f"uptime # {marker} verdict:reads"
    # The reviewing model was shown the call and where it goes, never the conversation.
    (review,) = _reviews(default_model, marker)
    shown = json.dumps(review.body)
    assert "device_run_command" in shown
    assert secret not in shown
    # Recorded as approved by the reviewing model (AGT-008).
    (event,) = [
        e for e in activity(server, member.token, conversation_id=conversation_id) if e["tool"] == "device_run_command"
    ]
    assert event["outcome"] == "reviewed"
    # Counted in the tenant's usage (MOD-004).
    with database.superuser() as connection, connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM usage_ledger WHERE run_id = %s AND purpose = 'review'", (uuid.UUID(run_id),)
        )
        (counted,) = cursor.fetchone() or (0,)
    assert counted == 1


@pytest.mark.spec("AGT-042", "AGT-018")
@pytest.mark.parametrize(("verdict", "review"), [("changes", "changes"), ("harmful", "harmful"), ("broken", "changes")])
def test_a_call_that_changes_something_or_looks_harmful_waits_for_its_user_with_the_verdict(
    server: Server, member: Member, verdict: str, review: str
) -> None:
    _set(server, member, REVIEW)
    paired = pair(server, member.token)
    conversation_id = create_conversation(server, member.token)["id"]
    with _service(server, member, paired) as device:
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        _, request = asked(
            server, member.token, conversation_id, _command(paired.device_id, f"rm -rf /srv # verdict:{verdict}")
        )
        assert request["metadata"]["approval"]["review"] == review
        assert device.received() == []


@pytest.mark.spec("AGT-042", "AGT-034")
def test_a_request_for_internet_access_is_never_reviewed(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    _set(server, member, REVIEW)
    conversation_id = create_conversation(server, member.token)["id"]
    marker = f"net-{secrets.token_hex(4)}"
    _, request = asked(
        server, member.token, conversation_id, f"tool:web_search {json.dumps({'query': f'{marker} verdict:reads'})}"
    )
    assert request["id"].startswith("apr-internet-")
    assert "review" not in json.dumps(request["metadata"])
    assert _reviews(default_model, marker) == []


@pytest.mark.spec("AGT-042", "MOD-003")
def test_a_member_whose_policy_refuses_the_reviewing_model_has_no_call_reviewed(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    with server.client(member.model.admin_token) as client:
        created = client.post(
            "/tenant/connections",
            json={
                "name": "OpenRouter",
                "kind": "openrouter",
                "base_url": member.model.endpoint.openrouter_url,
                "api_key": f"sk-or-v1-{secrets.token_hex(8)}",
            },
        )
        remote = {"connection_id": body(created)["id"], "model": "test/popular"}
        body(client.patch("/tenant/approvals", json={"mode": "review", "model": remote}))
    with server.client(member.token) as client:
        body(client.put("/me/egress-policy", json={"policy": "local_only"}))
    paired = pair(server, member.token)
    conversation_id = create_conversation(server, member.token)["id"]
    marker = f"local-{secrets.token_hex(4)}"
    with _service(server, member, paired) as device:
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        _, request = asked(
            server, member.token, conversation_id, _command(paired.device_id, f"uptime # {marker} verdict:reads")
        )
        assert "review" not in request["metadata"]["approval"]
        assert device.received() == []
    assert _reviews(default_model, marker) == []
