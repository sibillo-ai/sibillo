"""Fixtures of the device service's tests (ADR-0148): the service built once, run in containers, against a device
connection the tests play or the test server in this process, as the agent tier runs it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.support.database import Database
from tests.support.device_service import BINARY, FakeInstance, ServiceContainer, built_device
from tests.support.fake_sandboxes import FakeDriver, start_fake_driver
from tests.support.fixtures import database as database
from tests.support.fixtures import default_model as default_model
from tests.support.fixtures import harness_model as harness_model
from tests.support.fixtures import model_server as model_server
from tests.support.fixtures import push_service as push_service
from tests.support.fixtures import search_service as search_service
from tests.support.push import PushService
from tests.support.search import SearchServer
from tests.support.server import Server, start_server


@pytest.fixture(scope="session")
def device_build(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The directory of the built device service (device-service.md)."""
    return built_device(tmp_path_factory.mktemp("device-build"))


@pytest.fixture(scope="session")
def sandboxes() -> Iterator[FakeDriver]:
    driver = start_fake_driver()
    yield driver
    driver.close()


@pytest.fixture(scope="session")
def server(
    request: pytest.FixtureRequest,
    database: Database,
    sandboxes: FakeDriver,
    search_service: SearchServer,
    push_service: PushService,
) -> Server:
    return start_server(
        request.config,
        database,
        (sandboxes.url, sandboxes.token),
        search_service.url,
        (push_service.address, push_service.certificate_authority),
        inprocess=True,
    )


@pytest.fixture
def instance() -> Iterator[FakeInstance]:
    with FakeInstance() as played:
        yield played


@pytest.fixture
def box(device_build: Path) -> Iterator[ServiceContainer]:
    """A Debian container with the amd64 binary at /usr/local/bin/sibillo-device."""
    with ServiceContainer(binary=device_build / BINARY) as container:
        yield container
