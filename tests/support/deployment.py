"""A deployment installed as the README says, for end-to-end tests (specs/contracts/test-harness.md, "End-to-end").

The deployment runs with its own Compose project and an env file in a
temporary directory, so that nothing of the operator's own `deploy/.env` is
used or touched.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import subprocess
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import httpx

from tests.support.approvals import approve
from tests.support.database import ROOT, uuid7
from tests.support.model import ModelServer, start_model_server
from tests.support.runs import parse_events
from tests.support.sandbox import free_port

COMPOSE_FILE = ROOT / "deploy" / "compose.yaml"
# The README's commands for a checkout, which builds the images instead of pulling them (ADR-0149).
BUILD_FILE = ROOT / "deploy" / "compose.build.yaml"
UP_TIMEOUT_SECONDS = 1800
# CI builds the deployment's images with its build cache; `up` then uses them (ADR-0059).
BUILT = os.environ.get("TEST_DEPLOYMENT_IMAGES") == "built"
BUILD = [] if BUILT else ["--build"]
# The images the Compose file builds, by service; their tag is the deployment's own (ADR-0133).
BUILT_IMAGES = ("server", "sandboxd", "netguard", "engine", "sandbox")


def image_tag(project: str) -> str:
    """The tag of a test deployment's images: CI's `local` when it built them, else one of the project's own, so
    that a deployment on the same host keeps its images (ADR-0133)."""
    return "local" if BUILT else project.removeprefix("sibillo-")


SANDBOX_LABEL = "dev.sibillo.sandbox"
SANDBOX_NETWORK = "sibillo-sandboxes"


@dataclass(frozen=True)
class Deployment:
    project: str
    config_dir: Path
    base_url: str
    admin_username: str
    admin_password: str
    # Sandboxes, volumes and a sandbox bridge in the host's Docker before the deployment: not its own.
    others: frozenset[str] = frozenset()

    @property
    def env_file(self) -> Path:
        return self.config_dir / ".env"

    def compose(self, *args: str, stdin: str | None = None, timeout: float = 600, check: bool = True) -> str:
        return compose(self.project, self.config_dir, *args, stdin=stdin, timeout=timeout, check=check)


def compose(
    project: str, config_dir: Path, *args: str, stdin: str | None = None, timeout: float = 600, check: bool = True
) -> str:
    env_file = config_dir / ".env"
    command = ["docker", "compose", "--file", str(COMPOSE_FILE), "--file", str(BUILD_FILE), "--project-name", project]
    if env_file.exists():
        command += ["--env-file", str(env_file)]
    result = subprocess.run(  # noqa: S603 - Docker Compose with arguments from the test
        [*command, *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env={**os.environ, "SIBILLO_CONFIG_DIR": str(config_dir), "SIBILLO_IMAGE_TAG": image_tag(project)},
    )
    if check and result.returncode != 0:
        raise RuntimeError(
            f"docker compose {' '.join(args)} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}"
        )
    return result.stdout + result.stderr


def docker_cli(*args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["docker", *args],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    ).stdout


def sandbox_resources() -> frozenset[str]:
    """The sandbox containers, workspace volumes and sandbox bridge in the host's Docker, whoever made them.

    A deployment makes none: its sandboxes are in its sandbox engine (SBX-025, ADR-0114).
    """
    containers = docker_cli("ps", "-aq", "--no-trunc", "--filter", f"label={SANDBOX_LABEL}").split()
    volumes = docker_cli("volume", "ls", "-q", "--filter", f"label={SANDBOX_LABEL}").split()
    networks = docker_cli("network", "ls", "-q", "--filter", f"name=^{SANDBOX_NETWORK}$").split()
    return frozenset([*containers, *volumes, *(SANDBOX_NETWORK for _ in networks)])


def project_resources(project: str) -> list[str]:
    """The containers, volumes and networks of a Compose project in the host's Docker."""
    label = f"label=com.docker.compose.project={project}"
    return [
        *docker_cli("ps", "-aq", "--filter", label).split(),
        *docker_cli("volume", "ls", "-q", "--filter", label).split(),
        *docker_cli("network", "ls", "-q", "--filter", label).split(),
    ]


def host_firewall_tables(deployment: Deployment) -> str:
    """The tables of the host's firewall, listed with `nft` from the deployment's network guard image."""
    image = docker_cli("inspect", "--format", "{{.Config.Image}}", f"{deployment.project}-netguard-1").strip()
    return docker_cli(
        "run", "--rm", "--network", "host", "--cap-add", "NET_ADMIN", "--entrypoint", "nft", image, "list", "tables"
    )


def configure(deployment: Deployment, port: int) -> None:
    """Publish the API on `port`, and keep archives in the deployment's temporary directory."""
    (deployment.config_dir / "backups").mkdir(exist_ok=True)
    with deployment.env_file.open("a") as env:
        env.write(f"SIBILLO_PUBLISH=127.0.0.1:{port}\n")
        env.write(f"SIBILLO_BACKUP_DIR={deployment.config_dir / 'backups'}\n")


def env_values(deployment: Deployment) -> dict[str, str]:
    lines = deployment.env_file.read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def log_in(deployment: Deployment, username: str, password: str) -> httpx.Response:
    return httpx.post(
        f"{deployment.base_url}/auth/login",
        json={"username": username, "password": password, "device_name": "e2e"},
        timeout=60,
    )


def admin_token(deployment: Deployment) -> str:
    response = log_in(deployment, deployment.admin_username, deployment.admin_password)
    assert response.status_code == 201, response.text
    return str(response.json()["token"])


def run_text(client: httpx.Client, conversation_id: str, text: str, parent: str | None = None) -> tuple[str, str]:
    """Run `text` in the conversation; the run's ID and its answer."""
    run_id = str(uuid7())
    payload: dict[str, Any] = {
        "threadId": conversation_id,
        "runId": run_id,
        "messages": [{"id": "m1", "role": "user", "content": text}],
    }
    if parent is not None:
        payload["parentRunId"] = parent
    with client.stream("POST", f"/conversations/{conversation_id}/runs", json=payload) as response:
        assert response.status_code == 200, response.read().decode()
        events = parse_events(list(response.iter_lines()))
    assert events[-1].type == "RUN_FINISHED", events[-1]
    return run_id, "".join(str(event.data.get("delta", "")) for event in events if event.type == "TEXT_MESSAGE_CONTENT")


@contextlib.contextmanager
def installed(config_dir: Path) -> Generator[Deployment]:
    """A deployment installed in `config_dir`, removed with its volumes and its own images at the end."""
    project = f"sibillo-e2e-{secrets.token_hex(3)}"
    port = free_port()
    username, password = f"admin-{secrets.token_hex(3)}", secrets.token_urlsafe(18)
    deployment = Deployment(
        project, config_dir, f"http://127.0.0.1:{port}/v1", username, password, others=sandbox_resources()
    )
    try:
        # The README's steps: generate the secrets, start, create the first admin.
        deployment.compose("run", "--rm", "--no-deps", "init")
        configure(deployment, port)
        deployment.compose("up", "--detach", *BUILD, "--wait", timeout=UP_TIMEOUT_SECONDS)
        answers = f"Family\n{username}\nAdministrator\n{password}\n"
        deployment.compose("run", "--rm", "--no-TTY", "setup", stdin=answers)
        yield deployment
    finally:
        # Everything of the deployment goes with it: its sandboxes are in its engine (ADR-0114), and the images of
        # its own tag, never one another project runs (ADR-0133).
        compose(project, config_dir, "down", "--volumes", "--timeout", "30", check=False, timeout=600)
        tag = image_tag(project)
        if tag != "local":
            docker_cli("rmi", *(f"sibillo/{image}:{tag}" for image in BUILT_IMAGES))


@contextlib.contextmanager
def reachable_model(deployment: Deployment) -> Generator[ModelServer]:
    """The model the tests serve, at the host's address on the deployment's network."""
    networks = cast(
        list[dict[str, Any]],
        json.loads(docker_cli("network", "inspect", f"{deployment.project}_internal") or "[]"),
    )
    assert networks, "the deployment's internal network is missing"
    gateway = networks[0]["IPAM"]["Config"][0]["Gateway"]
    model, http = start_model_server(host="0.0.0.0", advertised=gateway)  # noqa: S104 - reached from containers
    yield model
    http.shutdown()


def approved_answer(client: httpx.Client, conversation_id: str) -> str:
    """Approve the conversation's pending requests once: the answer of the run that continues."""
    pending = client.get(f"/conversations/{conversation_id}").json()["interrupts"]
    assert pending, "the run neither answered nor asked for approval"
    payload = {
        "threadId": conversation_id,
        "runId": str(uuid7()),
        "messages": [],
        "resume": [approve(interrupt["id"]) for interrupt in pending],
    }
    with client.stream("POST", f"/conversations/{conversation_id}/runs", json=payload) as response:
        assert response.status_code == 200, response.read().decode()
        events = parse_events(list(response.iter_lines()))
    return "".join(str(event.data.get("delta", "")) for event in events if event.type == "TEXT_MESSAGE_CONTENT")
