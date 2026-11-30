"""The device service, built and run in containers (DEV-003, DEV-007, DEV-009, DEV-012, ADR-0148).

See specs/contracts/device-service.md and the device service section of
specs/contracts/test-harness.md. The service is built once per test session
into an image whose files are copied out, unless `SIBILLO_TEST_DEVICE_DIR` names a
directory where it was built already. A `ServiceContainer` runs the binary
in a container of the pinned Debian image, with host networking, so that it
reaches a device connection the test plays (`FakeInstance`) or the test
server. Nothing of the service runs on the host.
"""

from __future__ import annotations

import json
import os
import shlex
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from websockets.typing import Subprotocol

ROOT = Path(__file__).resolve().parents[2]
# The Debian image the repository pins (deploy/images/sandboxd/Dockerfile).
DEBIAN_IMAGE = "debian:13.2-slim@sha256:4bcb9db66237237d03b55b969271728dd3d955eaaa254b9db8a3db94550b1885"
# An RPM-based system to install the `.rpm` on.
FEDORA_IMAGE = "fedora:43"
BUILD_SECONDS = 900
ARRIVAL_SECONDS = 10
BINARY = "sibillo-device-linux-amd64"
EVENTS_EXTENSION = "io.modelcontextprotocol/events"


def built_device(directory: Path) -> Path:
    """The directory of the built device service: `SIBILLO_TEST_DEVICE_DIR`, or built into `directory`.

    The build is an image whose `/out` holds the files (device-service.md), copied out with `docker cp`.
    """
    given = os.environ.get("SIBILLO_TEST_DEVICE_DIR")
    if given:
        path = Path(given)
        if not path.is_absolute():
            path = ROOT / path
        assert (path / BINARY).is_file(), f"{path} holds no built device service"
        return path
    directory.mkdir(parents=True, exist_ok=True)
    image = f"sibillo-test/device-build:{uuid.uuid4().hex[:12]}"
    result = subprocess.run(  # noqa: S603 - a fixed command
        ["docker", "build", "--quiet", "--file", "deploy/images/device/Dockerfile", "--tag", image, "."],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=BUILD_SECONDS,
        check=False,
    )
    assert result.returncode == 0, f"the device service did not build:\n{result.stdout}\n{result.stderr}"
    try:
        container = docker("create", image, "true").strip()
        try:
            docker("cp", f"{container}:/out/.", str(directory))
        finally:
            docker("rm", container, check=False)
    finally:
        docker("image", "rm", image, check=False)
    return directory


def docker(*arguments: str, check: bool = True, timeout: float = 120, stdin: str | None = None) -> str:
    result = subprocess.run(  # noqa: S603 - the docker CLI with arguments of the tests
        ["docker", *arguments],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        input=stdin,
    )
    if check:
        assert result.returncode == 0, f"docker {' '.join(arguments)} failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


@dataclass
class ServiceContainer:
    """A container of `image`, kept running, in which the tests run the device service."""

    image: str = DEBIAN_IMAGE
    binary: Path | None = None
    name: str = field(default_factory=lambda: f"sibillo-test-device-{uuid.uuid4().hex[:12]}")
    hostname: str = "devicebox"

    def start(self) -> ServiceContainer:
        mounts: list[str] = []
        if self.binary is not None:
            mounts = ["--volume", f"{self.binary}:/usr/local/bin/sibillo-device:ro"]
        docker(
            "run",
            "--detach",
            "--name",
            self.name,
            "--hostname",
            self.hostname,
            "--network",
            "host",
            *mounts,
            "--entrypoint",
            "sleep",
            self.image,
            "infinity",
            timeout=300,
        )
        return self

    def remove(self) -> None:
        docker("rm", "--force", self.name, check=False)

    def __enter__(self) -> ServiceContainer:
        return self.start()

    def __exit__(self, *_: object) -> None:
        self.remove()

    def run(self, command: str, *, user: str | None = None, check: bool = True, timeout: float = 60) -> Ran:
        """Run `command` with `sh -c` in the container."""
        as_user = ["--user", user] if user is not None else []
        result = subprocess.run(  # noqa: S603 - the docker CLI with arguments of the tests
            ["docker", "exec", *as_user, self.name, "sh", "-c", command],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        ran = Ran(result.returncode, result.stdout, result.stderr)
        if check:
            assert ran.code == 0, f"{command!r} failed with {ran.code}:\n{ran.stdout}\n{ran.stderr}"
        return ran

    def copy_in(self, source: Path, destination: str) -> None:
        docker("cp", str(source), f"{self.name}:{destination}")

    def write(self, path: str, content: str, mode: str = "0644") -> None:
        directory = shlex.quote(str(Path(path).parent))
        quoted = shlex.quote(path)
        docker(
            "exec",
            "-i",
            self.name,
            "sh",
            "-c",
            f"mkdir -p {directory} && cat > {quoted} && chmod {mode} {quoted}",
            stdin=content,
        )

    def read(self, path: str) -> str:
        return self.run(f"cat {shlex.quote(path)}").stdout

    def mode(self, path: str) -> str:
        return self.run(f"stat -c '%a %U' {shlex.quote(path)}").stdout.strip()

    def exists(self, path: str) -> bool:
        return self.run(f"test -e {shlex.quote(path)}", check=False).code == 0

    @contextmanager
    def background(self, command: str, *, user: str | None = None) -> Generator[Background]:
        """`command`, running in the container while the block runs."""
        as_user = ["--user", user] if user is not None else []
        process = subprocess.Popen(  # noqa: S603 - the docker CLI with arguments of the tests
            ["docker", "exec", "-i", *as_user, self.name, "sh", "-c", command],  # noqa: S607
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
        )
        running = Background(process)
        try:
            yield running
        finally:
            running.stop(self)


@dataclass(frozen=True)
class Ran:
    code: int
    stdout: str
    stderr: str


@dataclass
class Background:
    """A command running in a container: its output, line by line, and its exit code."""

    process: subprocess.Popen[str]
    lines: list[str] = field(default_factory=list[str])
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _reader: threading.Thread | None = None

    def __post_init__(self) -> None:
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            with self._lock:
                self.lines.append(line.rstrip("\n"))

    def output(self) -> list[str]:
        with self._lock:
            return list(self.lines)

    def wait_for_line(self, check: Callable[[str], bool], timeout: float = ARRIVAL_SECONDS) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for line in self.output():
                if check(line):
                    return line
            if self.process.poll() is not None and self._reader is not None:
                self._reader.join(1)
                for line in self.output():
                    if check(line):
                        return line
                raise AssertionError(f"the command ended with {self.process.returncode}: {self.output()}")
            time.sleep(0.05)
        raise AssertionError(f"no such line in time: {self.output()}")

    def wait(self, timeout: float = ARRIVAL_SECONDS) -> int:
        code = self.process.wait(timeout)
        if self._reader is not None:
            self._reader.join(1)
        return code

    def stop(self, container: ServiceContainer) -> None:
        if self.process.poll() is None:
            container.run("pkill -TERM -x sibillo-device || true", check=False)
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(5)


def paired_configuration(container: ServiceContainer, instance: str, credential: str = "sbd_" + "t" * 43) -> None:
    """Write what pairing writes (device-service.md), so that `run` connects to `instance`."""
    configuration = {"instance": instance, "device_id": str(uuid.uuid4()), "name": "test box"}
    container.write("/etc/sibillo-device/config.json", json.dumps(configuration))
    container.write("/etc/sibillo-device/credential", credential, mode="0600")


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@dataclass
class Connection:
    """One device connection the service opened to the fake instance."""

    websocket: Any
    headers: dict[str, str]
    messages: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    closed: threading.Event = field(default_factory=threading.Event)
    # What the device answered to `initialize` and `tools/list`, once it did.
    initialize: dict[str, Any] = field(default_factory=dict[str, Any])
    tools: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])
    ready: threading.Event = field(default_factory=threading.Event)
    _answers: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])
    _lock: threading.Condition = field(default_factory=threading.Condition)

    def send(self, message: dict[str, Any]) -> None:
        self.websocket.send(json.dumps(message))

    def request(self, method: str, params: dict[str, Any], timeout: float = ARRIVAL_SECONDS) -> dict[str, Any]:
        """Send a request and wait for its answer."""
        request_id = f"req-{uuid.uuid4().hex}"
        self.send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        with self._lock:
            arrived = self._lock.wait_for(lambda: request_id in self._answers, timeout)
            assert arrived, f"the device did not answer {method} in time"
            return self._answers.pop(request_id)

    def call(self, tool: str, arguments: dict[str, Any], timeout: float = ARRIVAL_SECONDS) -> dict[str, Any]:
        """A device call, as the instance sends it: the result of the tool."""
        answer = self.request("tools/call", {"name": tool, "arguments": arguments}, timeout)
        assert "result" in answer, answer
        result: dict[str, Any] = answer["result"]
        return result

    def poll(self, cursor: str | None, max_events: int = 20) -> dict[str, Any]:
        """`events/poll` of the device's events after `cursor`, as the instance asks (device-protocol.md)."""
        answer = self.request(
            "events/poll", {"name": "device_event", "arguments": {}, "cursor": cursor, "maxEvents": max_events}
        )
        assert "result" in answer, answer
        result: dict[str, Any] = answer["result"]
        return result

    def notifications(self, method: str) -> list[dict[str, Any]]:
        with self._lock:
            return [m for m in self.messages if m.get("method") == method]

    def wait_for_notification(self, method: str, timeout: float = ARRIVAL_SECONDS) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = self.notifications(method)
            if found:
                return found[-1]
            time.sleep(0.05)
        raise AssertionError(f"no {method} arrived")

    def received(self, message: dict[str, Any]) -> None:
        with self._lock:
            if "id" in message and ("result" in message or "error" in message):
                self._answers[str(message["id"])] = message
            else:
                self.messages.append(message)
            self._lock.notify_all()

    def close(self, code: int) -> None:
        self.websocket.close(code)

    def close_code(self) -> int | None:
        """The code the device closed the connection with, once it is closed."""
        assert self.closed.wait(ARRIVAL_SECONDS), "the connection is still open"
        received = getattr(self.websocket, "close_rcvd", None)
        return received.code if received is not None else None


@dataclass
class FakeInstance:
    """The instance's side of the device connection, played by the test (device-protocol.md)."""

    port: int = field(default_factory=free_port)
    # The device protocol versions this instance supports, as `<min>-<max>`.
    protocols: str = "1-1"
    # Whether it declares the MCP Events extension, to receive device events (DEV-010, ADR-0150).
    events: bool = False
    connections: list[Connection] = field(default_factory=list[Connection])
    refused: int = 0
    _server: Any = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self) -> FakeInstance:
        from websockets.sync.server import serve

        self._server = serve(
            self._handle,
            "127.0.0.1",
            self.port,
            subprotocols=[Subprotocol("mcp")],
            process_request=self._process_request,
            max_size=None,
        )
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()

    def _process_request(self, connection: Any, request: Any) -> Any:
        if request.path != "/v1/devices/connect":
            return connection.respond(404, "Not found\n")
        low, high = (int(part) for part in self.protocols.split("-"))
        given = request.headers.get("Sibillo-Device-Protocols", "")
        try:
            device_low, device_high = (int(part) for part in given.split("-"))
        except ValueError:
            device_low, device_high = 0, -1
        if device_high < low or device_low > high:
            with self._lock:
                self.refused += 1
            from websockets.datastructures import Headers
            from websockets.http11 import Response

            problem = {
                "type": "about:blank",
                "title": "Unsupported device protocol",
                "status": 409,
                "code": "device.protocol_unsupported",
                "instance_protocols": {"min": low, "max": high},
                "instance_version": "9.9.9",
            }
            body = json.dumps(problem).encode()
            headers = Headers([("Content-Type", "application/problem+json"), ("Content-Length", str(len(body)))])
            return Response(409, "Conflict", headers, body)
        return None

    def _handle(self, websocket: Any) -> None:
        from websockets.exceptions import ConnectionClosed

        headers = {name.lower(): value for name, value in websocket.request.headers.raw_items()}
        connection = Connection(websocket, headers)
        with self._lock:
            self.connections.append(connection)
        try:
            capabilities: dict[str, Any] = {"experimental": {"sibillo/device-protocol": {"version": 1}}}
            if self.events:
                capabilities["extensions"] = {EVENTS_EXTENSION: {}}
            initialize = {
                "protocolVersion": "2025-11-25",
                "capabilities": capabilities,
                "clientInfo": {"name": "sibillo", "version": "9.9.9"},
            }
            request_id = "initialize"
            websocket.send(
                json.dumps({"jsonrpc": "2.0", "id": request_id, "method": "initialize", "params": initialize})
            )
            for raw in websocket:
                message: dict[str, Any] = json.loads(raw)
                if message.get("id") == "initialize" and "result" in message:
                    connection.initialize = message["result"]
                    websocket.send(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}))
                    websocket.send(json.dumps({"jsonrpc": "2.0", "id": "tools/list", "method": "tools/list"}))
                    continue
                if message.get("id") == "tools/list" and "result" in message:
                    connection.tools = message["result"].get("tools", [])
                    connection.ready.set()
                    continue
                connection.received(message)
        except ConnectionClosed:
            pass
        finally:
            connection.closed.set()

    def wait_for_connection(self, count: int = 1, timeout: float = ARRIVAL_SECONDS) -> Connection:
        """The `count`-th connection, once its MCP handshake is done."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if len(self.connections) >= count:
                    connection = self.connections[count - 1]
                    break
            time.sleep(0.05)
        else:
            raise AssertionError(f"the device service did not open connection {count}")
        assert connection.ready.wait(max(0.1, deadline - time.monotonic())), "the MCP handshake did not finish"
        return connection
