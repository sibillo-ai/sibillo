"""A paired device service on the device connection, and its tools in runs (DEV-003, DEV-004, DEV-007, DEV-014,
AGT-014, AGT-018, ADR-0148).

The test plays the device service's side of the device protocol with the
device credential of a pairing (tests/support/pairing.py,
tests/support/devices.py), and the model the tests serve calls a tool when
the message is `tool:<name> <arguments>` (tests/support/model.py). The model
is offered the service's tools as `device_<tool>`; the device receives them
under their own names.
"""

from __future__ import annotations

import json
import time
from typing import Any, cast

import pytest

from tests.support.accounts import body
from tests.support.approvals import approve, asked, interrupts, resumed
from tests.support.database import Database
from tests.support.devices import (
    SERVICE_STATUS,
    SERVICE_TOOLS,
    FakeDevice,
    current_device,
    device_named,
    refusal,
    wait_until,
)
from tests.support.fixtures import HarnessModel
from tests.support.households import Member, new_member
from tests.support.pairing import Paired, pair
from tests.support.runs import create_conversation, get_run, messages, start_run, wait_for_run
from tests.support.server import Server

SERVICE_TOOL_NAMES = {
    "device_run_command",
    "device_read_file",
    "device_write_file",
    "device_edit_file",
    "device_list_directory",
    "device_find_files",
    "device_search_text",
}
RESULT_CHARS = 10_000


@pytest.fixture
def member(database: Database, server: Server, default_model: HarnessModel) -> Member:
    return new_member(database, server, default_model)


def _service(server: Server, member: Member, paired: Paired, **changes: Any) -> FakeDevice:
    arguments: dict[str, Any] = {
        "credential": paired.credential,
        "device_id": paired.device_id,
        "kind": "sibillo-device",
        "tools": [dict(tool) for tool in SERVICE_TOOLS],
        "status": dict(SERVICE_STATUS),
        "protocols": "1-1",
    }
    return FakeDevice(server, member.token, **(arguments | changes))


def _call(tool: str, device_id: str, **arguments: Any) -> str:
    return f"tool:{tool} {json.dumps({'device': device_id, **arguments})}"


def _text(text: str, **structured: Any) -> dict[str, Any]:
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if structured:
        result["structuredContent"] = structured
    return result


def _settled(server: Server, member: Member, conversation_id: str, text: str, timeout: float = 30) -> None:
    """Wait until the run the device's result continued has ended, with `text` in the conversation."""
    deadline = time.monotonic() + timeout
    while True:
        with server.client(member.token) as client:
            conversation = body(client.get(f"/conversations/{conversation_id}"))
        said = json.dumps(messages(server, member.token, conversation_id))
        active = conversation["active_run_id"]
        ended = active is None or get_run(server, member.token, active)["status"] in ("completed", "failed")
        if ended and not conversation["interrupts"] and text in said:
            return
        if time.monotonic() > deadline:
            raise AssertionError(f"the run did not continue with {text!r}")
        time.sleep(0.2)


def _tool_results(request: Any) -> list[str]:
    """The text of every tool result a request to the model carries."""
    found: list[str] = []
    for message in request.body.get("messages", []):
        if message.get("role") != "tool":
            continue
        content = message.get("content")
        if isinstance(content, str):
            found.append(content)
        elif isinstance(content, list):
            parts = cast(list[Any], content)
            found.append(
                "".join(str(cast(dict[str, Any], part).get("text", "")) for part in parts if isinstance(part, dict))
            )
    return found


# The handshake and its versions (DEV-014).


@pytest.mark.spec("DEV-014")
def test_the_handshake_says_which_protocol_version_is_used(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    with _service(server, member, paired) as device:
        assert device.response_headers["sibillo-device-protocol"] == "1"
        assert device.response_headers["sibillo-device-protocols"] == "1-1"
        assert device.response_headers["sibillo-version"]
        assert device.initialize_params["clientInfo"]["name"] == "sibillo"
        assert device.initialize_params["capabilities"]["experimental"]["sibillo/device-protocol"] == {"version": 1}


@pytest.mark.spec("DEV-014", "UX-047")
def test_a_device_whose_versions_the_instance_does_not_speak_is_refused_and_listed_as_needing_an_update(
    server: Server, member: Member
) -> None:
    paired = pair(server, member.token)
    status, problem = refusal(server, None, credential=paired.credential, protocols="3-4", no_origin=True)
    assert status == 409
    assert problem["code"] == "device.protocol_unsupported"
    assert problem["instance_protocols"] == {"min": 1, "max": 1}
    assert isinstance(problem["instance_version"], str)
    # The device is newer than the instance: the instance needs the update.
    assert device_named(server, member.token, paired.device_id)["needs_update"] == "instance"
    assert device_named(server, member.token, paired.device_id)["online"] is False
    # A handshake the instance accepts clears it.
    with _service(server, member, paired, protocols="1-4"):
        assert device_named(server, member.token, paired.device_id)["needs_update"] is None


@pytest.mark.spec("DEV-014")
def test_a_malformed_range_of_versions_is_refused(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    status, problem = refusal(server, None, credential=paired.credential, protocols="one", no_origin=True)
    assert status == 422
    assert problem["code"] == "request.validation_failed"
    status, _ = refusal(server, None, credential=paired.credential, protocols="4-2", no_origin=True)
    assert status == 422


@pytest.mark.spec("DEV-007", "DEV-006")
def test_the_status_says_which_account_the_service_runs_as(server: Server, member: Member) -> None:
    paired = pair(server, member.token)
    status = dict(SERVICE_STATUS) | {"account": "root", "sudo": False, "hostname": "x" * 300}
    with _service(server, member, paired, status=status):
        reported = device_named(server, member.token, paired.device_id)["status"]
    assert reported["account"] == "root"
    assert reported["sudo"] is False
    assert reported["hostname"] == "x" * 200
    assert reported["kind"] == "sibillo-device"


# The tools in runs (DEV-003, DEV-004).


@pytest.mark.spec("DEV-003", "DEV-004")
def test_runs_offer_the_services_tools_as_device_tools_with_the_device_listed(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    paired = pair(server, member.token, name="Garage NAS")
    conversation_id = create_conversation(server, member.token)["id"]
    with _service(server, member, paired):
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        run_id, _ = start_run(server, member.token, conversation_id, "check the nas")
        wait_for_run(server, member.token, run_id)
    (request,) = default_model.endpoint.requests_with("check the nas")
    offered = request.tool_names()
    assert offered >= SERVICE_TOOL_NAMES
    # The sandbox keeps its own tools of the same names; the web app's are not offered without a web device.
    assert not {"current_location", "take_photo", "pick_file"} & offered
    instructions = request.system_text()
    assert "Garage NAS" in instructions
    assert paired.device_id in instructions
    # The agent is told to search before reading, and to read only what it needs (DEV-003).
    assert "device_search_text" in instructions
    assert "only what" in instructions
    tools = {tool["function"]["name"]: tool["function"] for tool in request.body["tools"]}
    run_command = tools["device_run_command"]["parameters"]
    assert {"device", "command"} <= set(run_command["required"])
    assert {"cwd", "timeout_s"} <= set(run_command["properties"])
    assert run_command["properties"]["timeout_s"]["maximum"] == 600
    for name in SERVICE_TOOL_NAMES:
        assert "device" in tools[name]["parameters"]["required"]
        # Sibillo's own descriptions, never the device's.
        assert "The device's own" not in tools[name]["description"]


@pytest.mark.spec("DEV-003", "AGT-018", "DEV-005")
def test_an_approved_command_reaches_the_device_and_its_output_continues_the_run(
    server: Server, member: Member
) -> None:
    paired = pair(server, member.token, name="Garage NAS")
    conversation_id = create_conversation(server, member.token)["id"]
    with _service(server, member, paired) as device:
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        text = _call("device_run_command", paired.device_id, command="df -h /srv", timeout_s=30)
        _, request = asked(server, member.token, conversation_id, text)
        approval = json.dumps(request["metadata"]["approval"])
        # Every call is approved once, and the approval shows the command and the device (AGT-018).
        assert request["metadata"]["approval"]["scopes"] == ["once"]
        assert "df -h /srv" in approval
        assert "Garage NAS" in approval
        events = resumed(server, member.token, conversation_id, [approve(request["id"])])
        (waiting,) = interrupts(events)
        assert waiting["reason"] == "device_call"
        assert waiting["metadata"]["device_call"]["tool"] == "device_run_command"
        call = device.wait_for_call()
        assert call["params"]["name"] == "run_command"
        assert call["params"]["arguments"] == {"command": "df -h /srv", "timeout_s": 30}
        device.result(call["id"], _text("exit code 0\n/dev/sda1  2.0T  1.1T  55% /srv", exit_code=0, timed_out=False))
        _settled(server, member, conversation_id, "55% /srv")


@pytest.mark.spec("DEV-003", "AGT-014", "AGT-003")
def test_what_a_device_returns_is_cut_to_the_bound_by_the_instance(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    paired = pair(server, member.token)
    conversation_id = create_conversation(server, member.token)["id"]
    flood = "BEGIN" + "x" * 60_000 + "END"
    with _service(server, member, paired) as device:
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        text = _call("device_read_file", paired.device_id, path="/var/log/syslog")
        _, request = asked(server, member.token, conversation_id, text)
        resumed(server, member.token, conversation_id, [approve(request["id"])])
        call = device.wait_for_call()
        assert call["params"] == {"name": "read_file", "arguments": {"path": "/var/log/syslog"}}
        device.result(call["id"], _text(flood))
        _settled(server, member, conversation_id, "BEGIN")
    requests = list(default_model.endpoint.requests)
    results = [text for request in requests for text in _tool_results(request)]
    carried = [text for text in results if "BEGIN" in text]
    assert carried
    for text in carried:
        assert len(text) <= RESULT_CHARS + 500
        assert "x" * 50_000 not in text


@pytest.mark.spec("DEV-004")
def test_a_service_tool_naming_a_web_device_reaches_no_device(
    server: Server, member: Member, default_model: HarnessModel
) -> None:
    paired = pair(server, member.token)
    web_id = current_device(server, member.token)["id"]
    conversation_id = create_conversation(server, member.token)["id"]
    with _service(server, member, paired) as service, FakeDevice(server, member.token) as web:
        wait_until(lambda: device_named(server, member.token, paired.device_id)["online"])
        text = _call("device_run_command", web_id, command="id")
        run_id, events = start_run(server, member.token, conversation_id, text)
        # The web app offers no commands: refused before anything is asked.
        assert wait_for_run(server, member.token, run_id)["status"] == "completed"
        assert interrupts(events) == []
        assert web.received() == []
        assert service.received() == []
    request = default_model.endpoint.requests_with(text)[0]
    assert request.tool_names() >= {"current_location", "take_photo", "pick_file"} | SERVICE_TOOL_NAMES
