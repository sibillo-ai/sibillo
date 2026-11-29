"""The device service against a device connection the test plays: its handshake, status, reconnections and
tools (DEV-002, DEV-003, DEV-006, DEV-007, DEV-011, DEV-014, ADR-0148).

See specs/contracts/device-service.md and device-protocol.md. The service
runs in a Debian container (tests/support/device_service.py) with what
pairing writes, and connects to `FakeInstance`, which plays the instance:
it initializes MCP, lists the tools, and sends device calls.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import pytest

from tests.support.device_service import Connection, FakeInstance, ServiceContainer, paired_configuration

TOOLS = {"run_command", "read_file", "write_file", "edit_file", "list_directory", "find_files", "search_text"}
RESULT_CHARS = 10_000
CREDENTIAL = "sbd_" + "k" * 43


def _text(result: dict[str, Any]) -> str:
    (block,) = result["content"]
    assert block["type"] == "text"
    text: str = block["text"]
    return text


def _ok(result: dict[str, Any]) -> str:
    assert result.get("isError") is not True, result
    return _text(result)


def _failed(result: dict[str, Any]) -> str:
    assert result.get("isError") is True, result
    return _text(result)


@pytest.fixture
def device(box: ServiceContainer, instance: FakeInstance) -> Any:
    paired_configuration(box, instance.url, CREDENTIAL)
    with box.background("sibillo-device run"):
        yield instance.wait_for_connection()


# The connection (DEV-002, DEV-011, DEV-014).


@pytest.mark.spec("DEV-011", "DEV-014", "DEV-002")
def test_the_service_connects_with_its_credential_and_its_protocol_versions(
    box: ServiceContainer, instance: FakeInstance, device: Connection
) -> None:
    assert device.headers["authorization"] == f"Bearer {CREDENTIAL}"
    assert device.headers["sibillo-device-protocols"] == "1-1"
    assert device.headers["sec-websocket-protocol"] == "mcp"
    assert device.initialize["serverInfo"]["name"] == "sibillo-device"
    assert device.initialize["capabilities"]["tools"] == {}
    assert {tool["name"] for tool in device.tools} == TOOLS
    version = box.run("sibillo-device version").stdout.strip()
    assert re.fullmatch(r"sibillo-device \S+ \(device protocol 1-1\)", version), version
    assert device.initialize["serverInfo"]["version"] in version


@pytest.mark.spec("DEV-006", "DEV-007")
def test_the_status_says_what_the_device_is_and_which_account_runs_it(
    box: ServiceContainer, device: Connection
) -> None:
    status = device.wait_for_notification("notifications/sibillo/status")["params"]
    assert status["kind"] == "sibillo-device"
    assert status["hostname"] == "devicebox"
    assert status["os"].startswith("Debian GNU/Linux")
    assert status["account"] == "root"
    assert status["sudo"] is False
    assert isinstance(status["uptime_s"], int)
    assert isinstance(status["disk_free_bytes"], int)
    assert status["disk_free_bytes"] > 0


@pytest.mark.spec("DEV-007")
def test_an_unprivileged_account_is_reported_as_it_is(box: ServiceContainer, instance: FakeInstance) -> None:
    paired_configuration(box, instance.url, CREDENTIAL)
    box.run("chmod 0644 /etc/sibillo-device/credential && mkdir -p /srv/state && chown nobody /srv/state")
    with box.background("SIBILLO_DEVICE_STATE_DIR=/srv/state sibillo-device run", user="nobody"):
        connection = instance.wait_for_connection()
        status = connection.wait_for_notification("notifications/sibillo/status")["params"]
    assert status["account"] == "nobody"
    assert status["sudo"] is False


@pytest.mark.spec("DEV-002")
def test_the_service_reconnects_when_the_instance_goes_away(
    box: ServiceContainer, instance: FakeInstance, device: Connection
) -> None:
    device.close(1001)
    again = instance.wait_for_connection(2, timeout=20)
    assert again.headers["authorization"] == f"Bearer {CREDENTIAL}"


@pytest.mark.spec("DEV-001", "DEV-011")
def test_a_revoked_device_stops_and_does_not_reconnect(box: ServiceContainer, instance: FakeInstance) -> None:
    paired_configuration(box, instance.url, CREDENTIAL)
    with box.background("sibillo-device run") as running:
        connection = instance.wait_for_connection()
        connection.close(4401)
        assert running.wait(15) == 4
    time.sleep(2)
    assert len(instance.connections) == 1


@pytest.mark.spec("DEV-001")
def test_an_unpaired_service_does_not_run(box: ServiceContainer) -> None:
    ran = box.run("sibillo-device run", check=False, timeout=15)
    assert ran.code == 3
    assert ran.stderr.strip()


@pytest.mark.spec("DEV-014")
def test_a_refusal_for_the_protocol_version_says_which_side_needs_an_update(box: ServiceContainer) -> None:
    with FakeInstance(protocols="5-6") as newer:
        paired_configuration(box, newer.url, CREDENTIAL)
        with box.background("sibillo-device run"):
            deadline = time.monotonic() + 15
            while newer.refused == 0:
                assert time.monotonic() < deadline, "the service did not try to connect"
                time.sleep(0.1)
            time.sleep(1)
            status = box.run("sibillo-device status").stdout
            # The instance speaks only newer versions: this device needs the update.
            assert "update" in status.lower()
            assert "this device" in status.lower()
            # It does not retry at once.
            time.sleep(3)
            assert newer.refused == 1


@pytest.mark.spec("DEV-001")
def test_the_instance_must_be_https_but_on_the_loopback(box: ServiceContainer) -> None:
    ran = box.run("sibillo-device pair http://sibillo.example", check=False, timeout=15)
    assert ran.code not in (0, None)
    assert "https" in ran.stderr


# run_command (DEV-003).


@pytest.mark.spec("DEV-003")
def test_a_command_runs_with_bash_and_answers_its_exit_code_and_output(device: Connection) -> None:
    result = device.call("run_command", {"command": "echo out; echo err >&2; [[ 1 == 1 ]] && exit 3"})
    text = _ok(result)
    assert "out" in text
    assert "err" in text
    assert result["structuredContent"] == {"exit_code": 3, "timed_out": False}


@pytest.mark.spec("DEV-003")
def test_a_command_has_no_terminal_and_no_input(device: Connection) -> None:
    result = device.call("run_command", {"command": "cat; if [ -t 1 ]; then echo tty; else echo notty; fi"})
    assert _ok(result).strip().endswith("notty")
    assert result["structuredContent"]["exit_code"] == 0


@pytest.mark.spec("DEV-003")
def test_a_command_runs_in_the_home_directory_or_in_the_one_given(device: Connection) -> None:
    assert "/root" in _ok(device.call("run_command", {"command": "pwd"}))
    assert "/srv" in _ok(device.call("run_command", {"command": "pwd", "cwd": "/srv"}))
    assert "/root" in _ok(device.call("run_command", {"command": "pwd", "cwd": "."}))
    _failed(device.call("run_command", {"command": "pwd", "cwd": "/no/such/dir"}))


@pytest.mark.spec("DEV-003")
def test_a_command_past_its_timeout_is_killed_with_its_whole_process_group(
    box: ServiceContainer, device: Connection
) -> None:
    started = time.monotonic()
    command = "sleep 300 & echo $! > /srv/child; sleep 300"
    result = device.call("run_command", {"command": command, "timeout_s": 1}, timeout=15)
    assert time.monotonic() - started < 10
    assert result["structuredContent"]["timed_out"] is True
    child = box.read("/srv/child").strip()
    time.sleep(0.5)
    assert box.run(f"kill -0 {child}", check=False).code != 0, "the command's child outlived its timeout"


@pytest.mark.spec("DEV-003")
def test_a_timeout_beyond_ten_minutes_is_refused(device: Connection) -> None:
    _failed(device.call("run_command", {"command": "true", "timeout_s": 601}))
    _failed(device.call("run_command", {"command": "true", "timeout_s": 0}))


@pytest.mark.spec("DEV-003", "AGT-014")
def test_a_long_output_is_cut_and_kept_whole_on_the_device_for_reading(
    box: ServiceContainer, device: Connection
) -> None:
    result = device.call("run_command", {"command": "seq 1 100000"}, timeout=20)
    text = _ok(result)
    assert len(text) <= RESULT_CHARS
    assert text.startswith("1\n2\n3\n")
    assert "100000" in text
    kept = re.search(r"(/\S*/outputs/\S+)", text)
    assert kept, text
    path = kept.group(1).rstrip(".,;:)")
    assert box.mode(path) == "600 root"
    assert box.run(f"wc -l < {path}").stdout.strip() == "100000"
    rest = _ok(device.call("read_file", {"path": path, "offset": 50000, "limit": 2}))
    assert rest.splitlines() == ["50000\t50000", "50001\t50001"]


# The file tools (DEV-003).


@pytest.mark.spec("DEV-003")
def test_reading_a_file_gives_numbered_lines_of_the_range_asked(box: ServiceContainer, device: Connection) -> None:
    box.write("/srv/notes.txt", "".join(f"line {n}\n" for n in range(1, 3001)))
    whole = _ok(device.call("read_file", {"path": "/srv/notes.txt"}))
    lines = whole.splitlines()
    assert lines[0] == "1\tline 1"
    # 2000 lines by default, within the bound.
    assert len(whole) <= RESULT_CHARS
    assert "3000\tline 3000" not in whole
    part = _ok(device.call("read_file", {"path": "/srv/notes.txt", "offset": 10, "limit": 3}))
    assert part.splitlines() == ["10\tline 10", "11\tline 11", "12\tline 12"]
    _failed(device.call("read_file", {"path": "/srv/missing.txt"}))


@pytest.mark.spec("DEV-003")
def test_writing_a_file_creates_its_directories(box: ServiceContainer, device: Connection) -> None:
    result = device.call("write_file", {"path": "/srv/new/dir/hello.txt", "content": "héllo\n"})
    assert "7" in _ok(result)
    assert box.read("/srv/new/dir/hello.txt") == "héllo\n"
    relative = device.call("write_file", {"path": "relative.txt", "content": "home"})
    _ok(relative)
    assert box.read("/root/relative.txt") == "home"


@pytest.mark.spec("DEV-003")
def test_editing_replaces_text_that_occurs_exactly_once(box: ServiceContainer, device: Connection) -> None:
    box.write("/srv/app.conf", "port = 80\nhost = a\nhost = b\n")
    _ok(device.call("edit_file", {"path": "/srv/app.conf", "old_text": "port = 80", "new_text": "port = 8080"}))
    assert box.read("/srv/app.conf") == "port = 8080\nhost = a\nhost = b\n"
    # Twice is ambiguous, unless every occurrence is asked for.
    _failed(device.call("edit_file", {"path": "/srv/app.conf", "old_text": "host", "new_text": "name"}))
    _failed(device.call("edit_file", {"path": "/srv/app.conf", "old_text": "absent", "new_text": "x"}))
    assert box.read("/srv/app.conf") == "port = 8080\nhost = a\nhost = b\n"
    every = device.call(
        "edit_file", {"path": "/srv/app.conf", "old_text": "host", "new_text": "name", "replace_all": True}
    )
    assert "2" in _ok(every)
    assert box.read("/srv/app.conf") == "port = 8080\nname = a\nname = b\n"


@pytest.mark.spec("DEV-003")
def test_listing_a_directory_gives_each_entry_with_its_type_and_size(box: ServiceContainer, device: Connection) -> None:
    box.run("mkdir -p /srv/list/sub && printf 12345 > /srv/list/five.txt")
    listing = _ok(device.call("list_directory", {"path": "/srv/list"}))
    lines = listing.splitlines()
    (five,) = [line for line in lines if line.endswith("five.txt")]
    (sub,) = [line for line in lines if line.endswith("sub")]
    assert " 5 " in f" {five} "
    assert five != sub
    assert "/root" not in listing
    _failed(device.call("list_directory", {"path": "/srv/nothing-here"}))


@pytest.mark.spec("DEV-003")
def test_finding_files_matches_globs_across_directories(box: ServiceContainer, device: Connection) -> None:
    box.run("mkdir -p /srv/tree/a/b && cd /srv/tree && touch top.log a/mid.log a/b/deep.log a/b/x.txt")
    found = set(_ok(device.call("find_files", {"pattern": "**/*.log", "path": "/srv/tree"})).splitlines())
    assert {line for line in found if line.endswith(".log")} == {
        "/srv/tree/top.log",
        "/srv/tree/a/mid.log",
        "/srv/tree/a/b/deep.log",
    }
    top = set(_ok(device.call("find_files", {"pattern": "*.log", "path": "/srv/tree"})).splitlines())
    assert "/srv/tree/top.log" in top
    assert "/srv/tree/a/mid.log" not in top


@pytest.mark.spec("DEV-003")
def test_searching_text_gives_path_line_and_text_and_skips_binary_files(
    box: ServiceContainer, device: Connection
) -> None:
    box.write("/srv/logs/app.log", "ok\nERROR disk full\nok\nerror again\n")
    box.write("/srv/logs/other.txt", "ERROR elsewhere\n")
    box.run("printf 'ERROR\\000binary' > /srv/logs/blob.bin")
    matches = _ok(device.call("search_text", {"pattern": "ERROR", "path": "/srv/logs"})).splitlines()
    assert "/srv/logs/app.log:2:ERROR disk full" in matches
    assert "/srv/logs/other.txt:1:ERROR elsewhere" in matches
    assert not [line for line in matches if "blob.bin" in line]
    insensitive = _ok(
        device.call("search_text", {"pattern": "error", "path": "/srv/logs", "glob": "*.log", "ignore_case": True})
    ).splitlines()
    assert insensitive == ["/srv/logs/app.log:2:ERROR disk full", "/srv/logs/app.log:4:error again"]
    _failed(device.call("search_text", {"pattern": "(", "path": "/srv/logs"}))


@pytest.mark.spec("DEV-003")
def test_an_unknown_tool_or_bad_arguments_answer_an_error(device: Connection) -> None:
    answer = device.request("tools/call", {"name": "format_disk", "arguments": {}})
    assert answer.get("error") or answer.get("result", {}).get("isError") is True, answer
    _failed(device.call("read_file", {"path": 42}))
    _failed(device.call("run_command", {}))


@pytest.mark.spec("DEV-003")
def test_calls_run_concurrently_and_answer_by_their_ids(device: Connection) -> None:
    import threading

    results: dict[str, dict[str, Any]] = {}

    def slow() -> None:
        results["slow"] = device.call("run_command", {"command": "sleep 2; echo slow"}, timeout=15)

    thread = threading.Thread(target=slow)
    thread.start()
    time.sleep(0.3)
    started = time.monotonic()
    fast = device.call("run_command", {"command": "echo fast"})
    assert time.monotonic() - started < 1.5
    assert "fast" in _ok(fast)
    thread.join(15)
    assert "slow" in _ok(results["slow"])
    assert json.dumps(results)
