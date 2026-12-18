"""A message the user sends while requests are pending answers them (CNV-021, ADR-0160).

The model the tests serve calls a tool by name when the user's message is
`tool:<name> <arguments>`, and answers anything else with `Echo: <message>`
(tests/support/model.py). Its answer follows the last user message it
receives, so the answer to a message sent in place of an answer is the echo of
that message.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx
import pytest

from tests.support.accounts import assert_problem
from tests.support.approvals import activity, approve, asked, fresh_query, interrupts, resumed, search
from tests.support.database import Database, uuid7
from tests.support.devices import FakeDevice, current_device
from tests.support.fixtures import HarnessModel
from tests.support.runs import create_conversation, get_run, messages, parse_events, start_run, wait_for_run
from tests.support.search import SearchServer
from tests.support.server import Server
from tests.support.tenants import Member, new_member

QUESTION = {
    "questions": [
        {
            "header": "Colour",
            "question": "Which colour do you like?",
            "options": [{"label": "Red"}, {"label": "Blue"}],
            "multi_select": False,
        }
    ]
}


@pytest.fixture
def member(database: Database, server: Server, default_model: HarnessModel) -> Member:
    return new_member(database, server, default_model)


def _with_message(
    server: Server, token: str, conversation_id: str, entries: list[dict[str, Any]], text: str
) -> httpx.Response:
    """Answer the pending interrupts with `entries`, sending the message `text` with them."""
    payload = {
        "threadId": conversation_id,
        "runId": str(uuid7()),
        "messages": [{"id": str(uuid7()), "role": "user", "content": text}],
        "resume": entries,
    }
    with server.client(token) as client:
        return client.post(f"/conversations/{conversation_id}/runs", json=payload, timeout=60)


def _sent(server: Server, token: str, conversation_id: str, entries: list[dict[str, Any]], text: str) -> str:
    """Send `text` in place of the answers, and wait for the run it starts: its ID."""
    response = _with_message(server, token, conversation_id, entries, text)
    assert response.status_code == 200, response.text
    run_id = str(parse_events(response.text.splitlines())[0].data["runId"])
    assert wait_for_run(server, token, run_id)["status"] == "completed"
    return run_id


def _declined(*interrupt_ids: str) -> list[dict[str, Any]]:
    return [{"interruptId": interrupt_id, "status": "cancelled"} for interrupt_id in interrupt_ids]


def _roles_after_the_call(request_messages: list[dict[str, Any]]) -> list[str]:
    """The roles of the messages after the assistant's last call of a tool."""
    calls = [index for index, message in enumerate(request_messages) if message.get("tool_calls")]
    return [str(message.get("role")) for message in request_messages[calls[-1] + 1 :]]


@pytest.mark.spec("CNV-021", "AGT-008")
def test_a_message_denies_a_pending_approval_and_reaches_the_model_after_it(
    server: Server, member: Member, default_model: HarnessModel, search_service: SearchServer
) -> None:
    conversation_id = create_conversation(server, member.token)["id"]
    query = fresh_query("asked")
    run_id, request = asked(server, member.token, conversation_id, search(query))
    text = f"why do you need this? {fresh_query('why')}"
    resumed_id = _sent(server, member.token, conversation_id, _declined(request["id"]), text)
    # It continues the interrupted run, as an answer does.
    resumed_run = get_run(server, member.token, resumed_id)
    assert resumed_run["parent_run_id"] == run_id
    assert resumed_run["kind"] == "resume"
    # The search never ran.
    assert search_service.queries().count(query) == 0
    # The model reads that the call was denied, then the user's message, in the same request.
    (received,) = default_model.endpoint.requests_with(text)
    request_messages: list[dict[str, Any]] = received.body["messages"]
    assert _roles_after_the_call(request_messages) == ["tool", "user"]
    denial = next(str(m.get("content", "")) for m in request_messages if m.get("role") == "tool")
    assert "denied" in denial.lower(), denial
    # The message is the user's, in the history, and the answer follows it.
    contents = [(m["role"], m.get("content")) for m in messages(server, member.token, conversation_id)["items"]]
    assert ("user", text) in contents
    assert contents[-1] == ("assistant", f"Echo: {text}")
    # The denied call is audited as denied.
    (event,) = activity(server, member.token, conversation_id=conversation_id)
    assert (event["tool"], event["outcome"]) == ("web_search", "denied")
    # Nothing is pending any more: the next message is an ordinary one.
    follow_up, _ = start_run(server, member.token, conversation_id, "and now?")
    assert wait_for_run(server, member.token, follow_up)["status"] == "completed"


@pytest.mark.spec("CNV-021", "AGT-015")
def test_a_message_declines_a_pending_question(server: Server, member: Member, default_model: HarnessModel) -> None:
    conversation_id = create_conversation(server, member.token)["id"]
    run_id, events = start_run(server, member.token, conversation_id, f"tool:ask_user_question {json.dumps(QUESTION)}")
    assert wait_for_run(server, member.token, run_id)["status"] == "interrupted"
    (question,) = interrupts(events)
    assert question["reason"] == "ask_user"
    text = f"I would rather talk about something else {fresh_query('other')}"
    _sent(server, member.token, conversation_id, _declined(question["id"]), text)
    (received,) = default_model.endpoint.requests_with(text)
    request_messages: list[dict[str, Any]] = received.body["messages"]
    assert _roles_after_the_call(request_messages) == ["tool", "user"]
    declined = next(str(m.get("content", "")) for m in request_messages if m.get("role") == "tool")
    assert "declined" in declined.lower(), declined


@pytest.mark.spec("CNV-021", "AGT-012")
def test_a_message_never_comes_with_an_approval_or_an_answer(
    server: Server, member: Member, default_model: HarnessModel, search_service: SearchServer
) -> None:
    conversation_id = create_conversation(server, member.token)["id"]
    query = fresh_query("approved")
    _, request = asked(server, member.token, conversation_id, search(query))
    for scope in ("turn", "conversation"):
        refused = _with_message(server, member.token, conversation_id, [approve(request["id"], scope)], "go on")
        assert_problem(refused, 422, "approval.invalid")
    denied = {"interruptId": request["id"], "status": "resolved", "payload": {"approved": False}}
    assert_problem(_with_message(server, member.token, conversation_id, [denied], "go on"), 422, "approval.invalid")
    # Every pending request must be answered.
    assert_problem(_with_message(server, member.token, conversation_id, [], "go on"), 422, "approval.invalid")
    assert search_service.queries().count(query) == 0
    # Still pending, and answered as before.
    resumed(server, member.token, conversation_id, [approve(request["id"], "turn")])
    # A question answered with a choice cannot come with a message either.
    run_id, events = start_run(server, member.token, conversation_id, f"tool:ask_user_question {json.dumps(QUESTION)}")
    assert wait_for_run(server, member.token, run_id)["status"] == "interrupted"
    (question,) = interrupts(events)
    answered = {
        "interruptId": question["id"],
        "status": "resolved",
        "payload": {"answers": [{"header": "Colour", "selected": ["Blue"]}]},
    }
    assert_problem(_with_message(server, member.token, conversation_id, [answered], "go on"), 422, "approval.invalid")


@pytest.mark.spec("CNV-021", "DEV-005")
def test_a_message_gives_up_on_a_call_waiting_for_its_device(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    device_id = current_device(server, member.token)["id"]
    # The device connected once, and is closed now.
    with FakeDevice(server, member.token):
        pass
    conversation_id = create_conversation(server, member.token)["id"]
    _, request = asked(server, member.token, conversation_id, f"tool:take_photo {json.dumps({'device': device_id})}")
    (waiting,) = interrupts(resumed(server, member.token, conversation_id, [approve(request["id"])]))
    assert waiting["reason"] == "device_call"
    text = f"never mind the photo {fresh_query('photo')}"
    _sent(server, member.token, conversation_id, _declined(waiting["id"]), text)
    assert "gave up" in json.dumps(messages(server, member.token, conversation_id))
    # The device, once it connects, receives nothing.
    with FakeDevice(server, member.token) as device:
        time.sleep(1)
        assert device.received() == []
    # The model reads that the call was given up on, then the message.
    (received,) = default_model.endpoint.requests_with(text)
    assert _roles_after_the_call(received.body["messages"]) == ["tool", "user"]


@pytest.mark.spec("CNV-021")
def test_another_user_cannot_answer_with_a_message(
    database: Database, server: Server, member: Member, default_model: HarnessModel
) -> None:
    conversation_id = create_conversation(server, member.token)["id"]
    _, request = asked(server, member.token, conversation_id, search(fresh_query("mine")))
    other = new_member(database, server, default_model)
    response = _with_message(server, other.token, conversation_id, _declined(request["id"]), "not yours")
    assert_problem(response, 404, "resource.not_found")
