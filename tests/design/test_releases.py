"""Releases, the Compose files that pull or build their images, and the release workflow (OPS-007, OPS-012,
REPO-012, REPO-014, ADR-0149).

See specs/contracts/releases.md.
"""

from __future__ import annotations

import re
import tomllib
from typing import Any, cast

import pytest
import yaml

from tests.support.database import ROOT

DEPLOY = ROOT / "deploy"
COMPOSE = DEPLOY / "compose.yaml"
BUILD = DEPLOY / "compose.build.yaml"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
PUBLISHED = ("server", "sandboxd", "netguard", "engine")
PULLED = re.compile(r"^ghcr\.io/sibillo-ai/(?P<image>[a-z]+):\$\{SIBILLO_VERSION:-(?P<channel>[a-z0-9.]+)\}$")
BUILT = re.compile(r"^sibillo/(?P<image>[a-z]+):\$\{SIBILLO_IMAGE_TAG:-local\}$")
# What compose.build.yaml may give a service: its image and its build, and the engine the sandbox image it builds.
BUILD_KEYS = {"image", "build"}


def _services(path: Any) -> dict[str, dict[str, Any]]:
    return cast(dict[str, dict[str, Any]], cast(dict[str, Any], yaml.safe_load(path.read_text()))["services"])


def _server_version() -> str:
    project = tomllib.loads((ROOT / "src" / "server" / "pyproject.toml").read_text())
    return str(project["project"]["version"])


def _channel(version: str) -> str:
    """The channel of a PEP 440 version: `alpha` for an alpha, `stable` for a release (ADR-0170)."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(a\d+)?", version)
    assert match, f"the server's version {version} is not X.Y.Z or X.Y.ZaN"
    return "alpha" if match.group(4) else "stable"


@pytest.mark.spec("OPS-012", "REPO-012")
def test_the_compose_file_pulls_the_projects_images_by_the_channel_and_builds_nothing() -> None:
    services = _services(COMPOSE)
    assert "sandbox" not in services, "the sandbox image is built only with compose.build.yaml"
    channels: set[str] = set()
    pulled: set[str] = set()
    for name, service in services.items():
        assert "build" not in service, f"{name} builds its image"
        match = PULLED.match(str(service["image"]))
        if match:
            channels.add(match.group("channel"))
            pulled.add(match.group("image"))
        else:
            # Anyone else's image is named with its digest.
            assert re.search(r"@sha256:[0-9a-f]{64}$", str(service["image"])), name
    assert pulled == set(PUBLISHED)
    assert channels == {_channel(_server_version())}, "the channel is the one master's releases lead to"


@pytest.mark.spec("OPS-012")
def test_the_compose_file_states_its_version_to_migrate() -> None:
    from sibillo_server.releases import COMPOSE_VERSION

    migrate = _services(COMPOSE)["migrate"]
    assert migrate["command"] == ["sibillo_server", "migrate"]
    assert migrate["environment"]["SIBILLO_COMPOSE_VERSION"] == str(COMPOSE_VERSION)
    for name in ("api", "worker"):
        assert _services(COMPOSE)[name]["depends_on"]["migrate"] == {"condition": "service_completed_successfully"}


@pytest.mark.spec("OPS-012", "REPO-012")
def test_the_build_file_changes_only_the_images_and_their_builds() -> None:
    pulling, building = _services(COMPOSE), _services(BUILD)
    assert set(building) - set(pulling) == {"sandbox"}
    for name, service in building.items():
        if name == "sandbox":
            assert BUILT.match(str(service["image"])), service["image"]
            assert service["build"]["dockerfile"] == "deploy/images/sandbox/Dockerfile"
            continue
        allowed: set[str] = BUILD_KEYS | ({"depends_on"} if name == "engine" else set[str]())
        assert set(service) <= allowed, f"{name} changes {sorted(set(service) - allowed)}"
        assert set(service) >= BUILD_KEYS, name
        pulled = PULLED.match(str(pulling[name]["image"]))
        built = BUILT.match(str(service["image"]))
        assert pulled, name
        assert built, name
        assert built.group("image") == pulled.group("image"), name
        assert service["build"]["dockerfile"] == f"deploy/images/{built.group('image')}/Dockerfile", name
    # Every service of a project image builds it, and only those.
    assert {name for name, service in pulling.items() if PULLED.match(str(service["image"]))} == set(building) - {
        "sandbox"
    }
    engine = building["engine"]
    assert engine["build"]["additional_contexts"] == {"sandbox-image": "service:sandbox"}
    assert engine["depends_on"] == {"sandbox": {"condition": "service_completed_successfully"}}


@pytest.mark.spec("OPS-012")
def test_the_server_image_carries_its_compose_file_and_what_it_mounts() -> None:
    dockerfile = (DEPLOY / "images" / "server" / "Dockerfile").read_text()
    for path in ("compose.yaml", "postgres/initdb.sh", "search/settings.yml"):
        assert re.search(rf"^COPY deploy/{re.escape(path)} /opt/sibillo/deploy/{re.escape(path)}$", dockerfile, re.M), (
            path
        )


def _workflow() -> dict[str, Any]:
    return cast(dict[str, Any], yaml.safe_load(WORKFLOW.read_text()))


@pytest.mark.spec("REPO-014")
def test_releases_run_only_from_tags_or_by_hand_never_for_pull_requests() -> None:
    workflow = cast(dict[Any, Any], _workflow())
    # YAML reads the key `on` as true.
    events = cast(dict[str, Any], workflow.get("on", workflow.get(True)))
    assert set(events) == {"push", "workflow_dispatch"}
    assert set(events["push"]) == {"tags"}
    assert sorted(events["push"]["tags"]) == ["device/v*", "v*"]


@pytest.mark.spec("REPO-014", "OPS-007", "DEV-013")
def test_every_job_that_reads_secrets_or_publishes_waits_for_the_release_environment() -> None:
    jobs = cast(dict[str, dict[str, Any]], _workflow()["jobs"])
    text = WORKFLOW.read_text()
    assert "REPOSITORY_SIGNING_KEY" in text
    assert "REPOSITORY_SIGNING_PASSPHRASE" in text

    def environment(job: dict[str, Any]) -> str | None:
        value = job.get("environment")
        return cast(str, value["name"] if isinstance(value, dict) else value) if value else None

    def gated(name: str, seen: frozenset[str] = frozenset()) -> bool:
        job = jobs[name]
        if environment(job) == "release":
            return True
        needs = job.get("needs", [])
        return any(gated(other, seen | {name}) for other in ([needs] if isinstance(needs, str) else needs))

    for name, job in jobs.items():
        body = yaml.safe_dump(job)
        if "secrets." in body:
            assert environment(job) == "release", f"{name} reads secrets outside the release environment"
        writes = {key for key, value in cast(dict[str, str], job.get("permissions", {})).items() if value == "write"}
        if writes:
            assert gated(name), f"{name} publishes ({sorted(writes)}) without the release environment's approval"
    # Each release is checked against its sources before anything is built.
    assert "tools/check_release.py" in text


@pytest.mark.spec("OPS-007")
def test_the_images_are_built_natively_for_both_architectures_signed_and_described() -> None:
    text = WORKFLOW.read_text()
    assert "ubuntu-24.04-arm" in text, "arm64 images are built on arm64 runners"
    assert "sbom: true" in text
    assert "provenance: mode=max" in text
    assert "cosign sign" in text
    assert "id-token: write" in text, "keyless signing needs the workflow's identity"
    # One job per image and architecture, then one index per image.
    jobs = cast(dict[str, dict[str, Any]], _workflow()["jobs"])
    matrices = [cast(dict[str, Any], job.get("strategy", {}).get("matrix", {})) for job in jobs.values()]
    assert any(sorted(matrix.get("image", [])) == sorted(PUBLISHED) for matrix in matrices)


@pytest.mark.spec("OPS-012", "REPO-014")
def test_the_release_workflow_publishes_the_channel_the_compose_file_pulls() -> None:
    # A channel of one line, such as 0.1, would never bring the next one to an installation (ADR-0170).
    text = WORKFLOW.read_text()
    assert "*-alpha.*) channel=alpha; prerelease=true ;;" in text
    assert "*) channel=stable; prerelease=false ;;" in text


# --- Upgrades (OPS-005, ADR-0155, ADR-0156) ---

INITIAL_MIGRATION = ROOT / "migrations" / "versions" / "0001_initial_schema.py"
RELEASED_DATABASES = ROOT / "tests" / "upgrades"


@pytest.mark.spec("OPS-005")
def test_the_initial_revision_tells_a_release_from_a_pre_release() -> None:
    # An alpha's database must not pass for a release's, whose initial migration differs (ADR-0156).
    found = re.search(r'^revision = "([^"]+)"$', INITIAL_MIGRATION.read_text(), re.MULTILINE)
    assert found is not None, "the initial migration names no revision"
    pre_release = re.fullmatch(r"\d+\.\d+\.\d+", _server_version()) is None
    assert found.group(1) == ("0001" if pre_release else "0001_first_release")


@pytest.mark.spec("OPS-005")
def test_every_released_database_names_its_release() -> None:
    for path in sorted(RELEASED_DATABASES.glob("*.sql")):
        assert re.fullmatch(r"\d+\.\d+\.\d+", path.stem), f"{path.name} is not named after a release"
        assert path.read_text().split("\n", 1)[0] == f"-- Sibillo {path.stem}", f"{path.name} names another release"


@pytest.mark.spec("OPS-005")
def test_the_installation_creates_the_database_with_a_locale_that_never_changes() -> None:
    initialization = (DEPLOY / "postgres" / "initdb.sh").read_text()
    created = re.search(r"CREATE DATABASE sibillo [^;]*;", initialization)
    assert created is not None, "initdb.sh creates no database"
    for option in ("TEMPLATE template0", "LOCALE_PROVIDER builtin", "BUILTIN_LOCALE 'C.UTF-8'"):
        assert option in " ".join(created.group(0).split()), f"the database is created without {option}"
