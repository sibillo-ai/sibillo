"""Fixtures shared by the test directories that need the database or the API."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field

import pytest

from tests.support.accounts import body, create_account, login
from tests.support.database import Database, start_database
from tests.support.identity import IdentityProvider, start_identity_provider
from tests.support.mcp import McpService, start_mcp_service
from tests.support.model import ModelServer, start_model_server
from tests.support.push import PushService, start_push_service
from tests.support.sandbox import Driver, start_sandboxes
from tests.support.search import SearchServer, start_search_server
from tests.support.server import Server, start_server
from tests.support.world import World, create_world


@pytest.fixture(scope="session")
def database(request: pytest.FixtureRequest) -> Database:
    return start_database(request.config)


@pytest.fixture
def world(database: Database) -> World:
    return create_world(database)


@pytest.fixture(scope="session")
def sandboxes(request: pytest.FixtureRequest) -> Driver:
    return start_sandboxes(request.config)


_SEARCH_SERVICE = pytest.StashKey[SearchServer]()


@pytest.fixture(scope="session")
def search_service(request: pytest.FixtureRequest) -> SearchServer:
    """The search service the tests serve (ADR-0075).

    One per test session, as the worker that queries it is, whichever test directory asks first.
    """
    service = request.config.stash.get(_SEARCH_SERVICE, None)
    if service is None:
        service, http = start_search_server()
        request.config.add_cleanup(http.shutdown)
        request.config.stash[_SEARCH_SERVICE] = service
    return service


@pytest.fixture(scope="session")
def identity_provider(request: pytest.FixtureRequest) -> IdentityProvider:
    """The identity provider the tests serve, whose issuer `tenant` the API is given (ADR-0152)."""
    return start_identity_provider(request.config)


@pytest.fixture(scope="session")
def mcp_service() -> Iterator[McpService]:
    """The remote MCP servers the tests serve (ADR-0099)."""
    service, http = start_mcp_service()
    yield service
    http.shutdown()


_PUSH_SERVICE = pytest.StashKey[PushService]()


@pytest.fixture(scope="session")
def push_service(request: pytest.FixtureRequest) -> PushService:
    """The push service the tests serve, for the push services' hosts (ADR-0101).

    One per test session, as the worker that sends to it is, whichever test directory asks first.
    """
    service = request.config.stash.get(_PUSH_SERVICE, None)
    if service is None:
        service, http = start_push_service()
        request.config.add_cleanup(http.shutdown)
        request.config.stash[_PUSH_SERVICE] = service
    return service


@pytest.fixture(scope="session")
def server(
    request: pytest.FixtureRequest,
    database: Database,
    sandboxes: Driver,
    search_service: SearchServer,
    push_service: PushService,
) -> Server:
    return start_server(
        request.config,
        database,
        (sandboxes.url, sandboxes.token),
        search_service.url,
        (push_service.address, push_service.certificate_authority),
    )


@dataclass(frozen=True)
class TenantModel:
    """The harness model as one tenant reaches it: its connection and default model (ADR-0069)."""

    connection_id: str
    # A user of the tenant who is its tenant admin and the instance admin.
    admin_token: str
    endpoint: ModelServer


@dataclass(frozen=True)
class HarnessModel:
    """The model served by the tests, which tenants reach through a connection of their own."""

    endpoint: ModelServer
    database: Database
    server: Server
    tenants: dict[uuid.UUID, TenantModel] = field(default_factory=dict[uuid.UUID, TenantModel])

    def connect(self, tenant_id: uuid.UUID) -> TenantModel:
        """Give the tenant a connection to the harness model and make `test-model` its default model.

        The connection is added by a user who is also the instance admin, since
        only such a connection may use the loopback address (MOD-009).
        """
        tenant = self.tenants.get(tenant_id)
        if tenant is None:
            admin = create_account(self.database, tenant_id, "tenant_admin", instance_admin=True)
            token = login(self.server, admin)
            with self.server.client(token) as client:
                response = client.post(
                    "/tenant/connections",
                    json={
                        "name": "Test server",
                        "kind": "openai_compatible",
                        "base_url": self.endpoint.url,
                        "location": "local",
                    },
                )
            assert response.status_code == 201, response.text
            tenant = TenantModel(body(response)["id"], token, self.endpoint)
            self.tenants[tenant_id] = tenant
        with self.server.client(tenant.admin_token) as client:
            response = client.put(
                "/tenant/default-model", json={"connection_id": tenant.connection_id, "model": "test-model"}
            )
        assert response.status_code == 200, response.text
        return tenant


@pytest.fixture(scope="session")
def model_server() -> Iterator[ModelServer]:
    model, http = start_model_server()
    yield model
    http.shutdown()


@pytest.fixture(scope="session")
def harness_model(database: Database, server: Server, model_server: ModelServer) -> HarnessModel:
    return HarnessModel(model_server, database, server)


@pytest.fixture
def default_model(harness_model: HarnessModel) -> HarnessModel:
    """The harness model; tests connect the tenants that need a model with `connect`."""
    return harness_model
