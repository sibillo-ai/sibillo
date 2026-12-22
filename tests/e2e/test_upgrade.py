"""An installation of the latest release, updated to the images under test (OPS-005, ADR-0155).

A module of its own, with a deployment of its own, so that CI runs it in a
part of its own (specs/contracts/test-harness.md, "End-to-end"). The
release is installed from its published images, with the Compose file its
`init` writes; the update follows the README's commands. The version of the
sources keeps its released database before its tag exists: until its images
are published, the release before it is the latest. Without one, there is no
release to upgrade from, and the module skips (ADR-0170).
"""

from __future__ import annotations

import os
import re
import secrets
import subprocess
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from tests.support.database import ROOT, uuid7
from tests.support.deployment import (
    BUILD,
    UP_TIMEOUT_SECONDS,
    Deployment,
    admin_token,
    approved_answer,
    compose,
    configure,
    reachable_model,
    run_text,
    sandbox_resources,
)
from tests.support.model import ModelServer
from tests.support.sandbox import free_port
from tests.support.upgrades import released_databases

RELEASED = [path.stem for path in released_databases()]
COMPOSE_VERSION = re.compile(r'SIBILLO_COMPOSE_VERSION: "(\d+)"')


def _published(version: str) -> bool:
    """Whether the registry has the release's server image; anything but a plain no is a failure."""
    result = subprocess.run(  # noqa: S603 - Docker with arguments from the test
        ["docker", "manifest", "inspect", f"ghcr.io/sibillo-ai/server:{version}"],  # noqa: S607
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0 or "manifest unknown" in result.stderr, result.stderr
    return result.returncode == 0


@pytest.fixture(scope="module")
def latest() -> str:
    """The latest published release: only the sources' own version may still wait for its tag (ADR-0170)."""
    releases = list(RELEASED)
    sources = tomllib.loads((ROOT / "src" / "server" / "pyproject.toml").read_text())["project"]["version"]
    if releases and releases[-1] == sources and not _published(sources):
        releases.pop()
    if not releases:
        pytest.skip("no published release to upgrade from yet (OPS-005)")
    return releases[-1]


def _compose_version(path: Path) -> int:
    found = COMPOSE_VERSION.search(path.read_text())
    assert found is not None, f"{path} states no Compose file version"
    return int(found.group(1))


def _released(deployment: Deployment, *args: str, stdin: str | None = None) -> str:
    """Docker Compose on the Compose file the release's `init` wrote, as an installation of the release runs it."""
    result = subprocess.run(  # noqa: S603 - Docker Compose with arguments from the test
        [  # noqa: S607
            "docker",
            "compose",
            "--file",
            str(deployment.config_dir / "compose.yaml"),
            "--project-name",
            deployment.project,
            "--env-file",
            str(deployment.env_file),
            *args,
        ],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=UP_TIMEOUT_SECONDS,
        check=False,
        env={**os.environ, "SIBILLO_CONFIG_DIR": str(deployment.config_dir)},
    )
    assert result.returncode == 0, f"docker compose {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


@pytest.fixture(scope="module")
def deployment(latest: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Deployment]:
    """An installation of the latest release, by the README's commands, with its published images."""
    config_dir = tmp_path_factory.mktemp("upgrade")
    port = free_port()
    username, password = f"admin-{secrets.token_hex(3)}", secrets.token_urlsafe(18)
    deployment = Deployment(
        f"sibillo-e2e-{secrets.token_hex(3)}",
        config_dir,
        f"http://127.0.0.1:{port}/v1",
        username,
        password,
        others=sandbox_resources(),
    )
    try:
        init = subprocess.run(  # noqa: S603 - Docker with arguments from the test
            [  # noqa: S607
                "docker",
                "run",
                "--rm",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--volume",
                f"{config_dir}:/config",
                f"ghcr.io/sibillo-ai/server:{latest}",
                "sibillo_server",
                "init",
                "--output",
                "/config/.env",
            ],
            capture_output=True,
            text=True,
            timeout=UP_TIMEOUT_SECONDS,
            check=False,
        )
        assert init.returncode == 0, init.stderr
        with deployment.env_file.open("a") as env:
            env.write(f"SIBILLO_VERSION={latest}\n")
        configure(deployment, port)
        _released(deployment, "up", "--detach", "--wait")
        _released(
            deployment, "run", "--rm", "--no-TTY", "setup", stdin=f"Family\n{username}\nAdministrator\n{password}\n"
        )
        yield deployment
    finally:
        compose(deployment.project, config_dir, "down", "--volumes", "--timeout", "30", check=False, timeout=600)


@pytest.fixture(scope="module")
def model(deployment: Deployment) -> Iterator[ModelServer]:
    with reachable_model(deployment) as served:
        yield served


@dataclass(frozen=True)
class Upgraded:
    """What the tenant had before the update."""

    conversation_id: str
    last_run_id: str
    api_key: str


@pytest.fixture(scope="module")
def upgraded(deployment: Deployment, model: ModelServer) -> Upgraded:
    api_key = f"sk-{secrets.token_hex(16)}"
    headers = {"Authorization": f"Bearer {admin_token(deployment)}"}
    with httpx.Client(base_url=deployment.base_url, headers=headers, timeout=120) as client:
        connection = client.post(
            "/tenant/connections",
            json={
                "name": "With a key",
                "kind": "openai",
                "base_url": model.url,
                "api_key": api_key,
                "location": "local",
            },
        )
        assert connection.status_code == 201, connection.text
        default = {"connection_id": connection.json()["id"], "model": "test-model"}
        assert client.put("/tenant/default-model", json=default).status_code == 200
        conversation = client.post("/conversations", json={"title": "Kept across an update"}).json()
        last, _ = run_text(
            client, conversation["id"], "run:mkdir -p /workspace/notes && echo kept > /workspace/notes/a.txt"
        )

    # The README's update, to the images under test: a new Compose file first when the release's is older.
    deployment.env_file.write_text(
        "".join(
            line
            for line in deployment.env_file.read_text().splitlines(keepends=True)
            if not line.startswith("SIBILLO_VERSION=")
        )
    )
    if _compose_version(ROOT / "deploy" / "compose.yaml") > _compose_version(deployment.config_dir / "compose.yaml"):
        deployment.compose("run", "--rm", "--no-deps", "init")
    deployment.compose("up", "--detach", *BUILD, "--wait", timeout=UP_TIMEOUT_SECONDS)
    return Upgraded(conversation["id"], last, api_key)


@pytest.mark.spec("OPS-005")
def test_an_upgraded_installation_has_the_tenant_and_its_conversations(
    deployment: Deployment, upgraded: Upgraded
) -> None:
    headers = {"Authorization": f"Bearer {admin_token(deployment)}"}
    with httpx.Client(base_url=deployment.base_url, headers=headers, timeout=60) as client:
        conversation = client.get(f"/conversations/{upgraded.conversation_id}")
    assert conversation.status_code == 200, conversation.text
    assert conversation.json()["title"] == "Kept across an update"


@pytest.mark.spec("OPS-005")
def test_an_upgraded_installation_answers_with_its_workspaces_and_connection_keys(
    deployment: Deployment, upgraded: Upgraded, model: ModelServer
) -> None:
    headers = {"Authorization": f"Bearer {admin_token(deployment)}"}
    marker = f"run:cat /workspace/notes/a.txt # {uuid7()}"
    with httpx.Client(base_url=deployment.base_url, headers=headers, timeout=120) as client:
        _, answer = run_text(client, upgraded.conversation_id, marker, parent=upgraded.last_run_id)
        if not answer:
            # The conversation's second command asks for approval: its output is untrusted content (AGT-004).
            answer = approved_answer(client, upgraded.conversation_id)
    assert "kept" in answer
    (request,) = model.requests_with(marker)[:1]
    assert request.authorization == f"Bearer {upgraded.api_key}"
