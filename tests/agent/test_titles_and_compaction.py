"""Automatic titles and compaction, by the conversation's own model (CNV-006, AGT-016, ADR-0041, ADR-0073)."""

from __future__ import annotations

import secrets
import time
from typing import Any

import pytest

from tests.support.accounts import body
from tests.support.database import Database
from tests.support.fixtures import HarnessModel
from tests.support.runs import create_conversation, messages, start_run, wait_for_run
from tests.support.server import Server
from tests.support.tenants import Member, new_member

TITLE_SECONDS = 30
# A window small enough that a few long turns exceed 80% of it.
SMALL_WINDOW = 1200

# How the compaction summary introduces itself to the model (ADR-0127).
SUMMARY_LABEL = "[A summary the assistant wrote of the earlier conversation"


@pytest.fixture
def member(database: Database, server: Server, harness_model: HarnessModel) -> Member:
    return new_member(database, server, harness_model)


def _conversation(server: Server, token: str, conversation_id: str) -> dict[str, Any]:
    with server.client(token) as client:
        return body(client.get(f"/conversations/{conversation_id}"))


def _purposes(database: Database, conversation_id: str) -> list[str]:
    with database.superuser() as conn:
        rows = conn.execute(
            "SELECT purpose FROM usage_ledger WHERE conversation_id = %s ORDER BY created_at", (conversation_id,)
        ).fetchall()
    return [str(purpose) for (purpose,) in rows]


@pytest.mark.spec("CNV-006", "MOD-006")
def test_a_new_conversation_gets_a_title_from_its_model(database: Database, server: Server, member: Member) -> None:
    conversation = create_conversation(server, member.token)
    assert conversation["title"] == ""
    run_id, events = start_run(server, member.token, conversation["id"], f"plan a trip {secrets.token_hex(3)}")
    assert wait_for_run(server, member.token, run_id)["status"] == "completed"
    deadline = time.monotonic() + TITLE_SECONDS
    while not (title := _conversation(server, member.token, conversation["id"])["title"]):
        assert time.monotonic() < deadline, "the conversation got no title"
        time.sleep(0.3)
    assert 0 < len(title) <= 200
    # A title that arrives while the run goes on is announced on its stream, so clients show it while it is
    # answered; the run does not wait for one that arrives later (ADR-0146).
    announced = [e for e in events if e.type == "CUSTOM" and e.data.get("name") == "sibillo.title"]
    finished = next(index for index, e in enumerate(events) if e.type == "RUN_FINISHED")
    for each in announced:
        assert each.data["value"] == {"title": title}
        assert events.index(each) < finished
    assert len(announced) <= 1
    # The title is a model request of the conversation's own model, in the ledger; it is made
    # alongside the answer, so either may be recorded first.
    assert sorted(_purposes(database, conversation["id"])) == ["run", "title"]
    with database.superuser() as conn:
        models = conn.execute(
            "SELECT DISTINCT model FROM usage_ledger WHERE conversation_id = %s", (conversation["id"],)
        ).fetchall()
    assert models == [("test-model",)]
    # Later runs leave the title alone.
    run_id, _ = start_run(server, member.token, conversation["id"], "and another thing")
    wait_for_run(server, member.token, run_id)
    time.sleep(1)
    assert _conversation(server, member.token, conversation["id"])["title"] == title
    assert _purposes(database, conversation["id"]).count("title") == 1


def _title_request(model: HarnessModel, mark: str) -> int:
    """The place, among the model's requests, of the one for the title of the conversation that starts with `mark`."""
    deadline = time.monotonic() + TITLE_SECONDS
    while True:
        for index, request in enumerate(list(model.endpoint.requests)):
            last = (request.user_texts() or [""])[-1]
            if mark in last and last.startswith("Write a title"):
                return index
        assert time.monotonic() < deadline, "no title was asked for"
        time.sleep(0.2)


@pytest.mark.spec("CNV-006")
def test_a_server_of_your_own_is_asked_for_the_title_after_the_answer(
    server: Server, member: Member, harness_model: HarnessModel
) -> None:
    # Such a server may answer one request at a time: the answer never waits behind the title (ADR-0168).
    mark = secrets.token_hex(4)
    text = f"runs:echo {mark}"
    conversation = create_conversation(server, member.token)
    run_id, _ = start_run(server, member.token, conversation["id"], text)
    assert wait_for_run(server, member.token, run_id)["status"] == "completed"
    title = _title_request(harness_model, mark)
    answers = [i for i, r in enumerate(harness_model.endpoint.requests) if r.user_texts()[-1:] == [text]]
    assert len(answers) > 1
    assert max(answers) < title


@pytest.mark.spec("CNV-006")
def test_a_remote_provider_is_asked_for_the_title_alongside_the_answer(
    server: Server, member: Member, harness_model: HarnessModel
) -> None:
    with server.client(member.model.admin_token) as client:
        added = client.post(
            "/tenant/connections",
            json={
                "name": "OpenRouter",
                "kind": "openrouter",
                "base_url": harness_model.endpoint.openrouter_url,
                "api_key": f"sk-or-v1-{secrets.token_hex(8)}",
            },
        )
    assert added.status_code == 201, added.text
    mark = secrets.token_hex(4)
    with server.client(member.token) as client:
        model = {"connection_id": body(added)["id"], "model": "test/popular"}
        conversation = body(client.post("/conversations", json={"model": model}))
    began = len(harness_model.endpoint.requests)
    run_id, events = start_run(server, member.token, conversation["id"], f"runs:sleep 3 ||| echo {mark}")
    # The answer takes three seconds, and the title none: it is announced before the run ends.
    assert wait_for_run(server, member.token, run_id)["status"] == "completed"
    assert _title_request(harness_model, mark) >= began
    assert [e for e in events if e.type == "CUSTOM" and e.data.get("name") == "sibillo.title"]


@pytest.mark.spec("CNV-006", "CNV-013")
def test_the_title_is_short_and_not_reasoned_about(server: Server, member: Member, harness_model: HarnessModel) -> None:
    mark = secrets.token_hex(4)
    with server.client(member.token) as client:
        assert client.patch("/me/settings", json={"reasoning": "deep"}).status_code == 200
    conversation = create_conversation(server, member.token)
    run_id, _ = start_run(server, member.token, conversation["id"], f"plan a trip {mark}")
    wait_for_run(server, member.token, run_id)
    request = harness_model.endpoint.requests[_title_request(harness_model, mark)]
    assert request.reasoning_effort() == "none"
    # The message is set apart from what is asked, so that a small model does not answer it (ADR-0168).
    assert f"<message>\nplan a trip {mark}\n</message>" in request.user_texts()[-1]
    limit = request.body.get("max_completion_tokens") or request.body.get("max_tokens")
    assert limit is not None
    assert 100 <= limit <= 1000


@pytest.mark.spec("CNV-006")
def test_a_named_conversation_keeps_its_name(database: Database, server: Server, member: Member) -> None:
    conversation = create_conversation(server, member.token, "Our holidays")
    run_id, _ = start_run(server, member.token, conversation["id"], "hello")
    wait_for_run(server, member.token, run_id)
    time.sleep(1)
    assert _conversation(server, member.token, conversation["id"])["title"] == "Our holidays"
    assert "title" not in _purposes(database, conversation["id"])


@pytest.mark.spec("AGT-016", "MOD-008")
def test_connections_to_own_servers_carry_a_context_window(server: Server, member: Member) -> None:
    path = f"/tenant/connections/{member.model.connection_id}"
    with server.client(member.model.admin_token) as client:
        (connection,) = [
            c for c in body(client.get("/tenant/connections"))["items"] if c["id"] == member.model.connection_id
        ]
        assert connection["context_window"] == 32768
        changed = client.patch(path, json={"context_window": 65536})
        assert changed.status_code == 200, changed.text
        assert body(changed)["context_window"] == 65536
        windows = {
            m["context_window"]
            for m in body(client.get("/models"))["items"]
            if m["connection_id"] == member.model.connection_id
        }
        assert windows == {65536}
        assert client.patch(path, json={"context_window": 100}).status_code == 422


@pytest.mark.spec("AGT-016", "MOD-006")
def test_a_long_conversation_is_compacted_for_the_model_only(
    database: Database, server: Server, member: Member, harness_model: HarnessModel
) -> None:
    with server.client(member.model.admin_token) as client:
        path = f"/tenant/connections/{member.model.connection_id}"
        assert client.patch(path, json={"context_window": SMALL_WINDOW}).status_code == 200
    conversation = create_conversation(server, member.token)
    mark = secrets.token_hex(4)
    # Each turn is a long message and its echo; four of them exceed 80% of the window.
    texts = [f"turn {n} {mark} " + "lorem ipsum dolor sit amet " * 30 for n in range(1, 6)]
    for text in texts:
        run_id, _ = start_run(server, member.token, conversation["id"], text)
        assert wait_for_run(server, member.token, run_id)["status"] == "completed"
    with database.superuser() as conn:
        checkpoints = conn.execute(
            "SELECT count(*) FROM compaction_checkpoints WHERE conversation_id = %s", (conversation["id"],)
        ).fetchone()
    assert checkpoints is not None
    assert checkpoints[0] >= 1, "the conversation was never compacted"
    assert "compaction" in _purposes(database, conversation["id"])
    # The model no longer receives the first turn as it was...
    (last,) = harness_model.endpoint.requests_with(texts[-1])
    assert texts[0] not in last.user_texts()
    # ...but a summary that says it is the assistant's, not the user's words (AGT-016, ADR-0127).
    assert any(text.startswith(SUMMARY_LABEL) for text in last.user_texts())
    # ...while the stored conversation keeps every message.
    stored = [
        m.get("content") for m in messages(server, member.token, conversation["id"])["items"] if m["role"] == "user"
    ]
    assert stored == texts
