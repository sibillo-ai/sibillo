"""The status of a connection: working, failing since a time and why, or untested (MOD-024, ADR-0159).

Its tests set it, and so does every model request of a run: the served
model answers `fail` with a server error, and `refuse` as a content filter
refuses, which is the model's refusal of one request, not a failure of the
connection (tests/support/model.py).
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from tests.support.accounts import body, create_account, create_tenant, login
from tests.support.database import Database, uuid7
from tests.support.fixtures import HarnessModel, TenantModel
from tests.support.runs import create_conversation, start_run, wait_for_run
from tests.support.server import Server


def _status(server: Server, token: str, connection_id: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.get("/tenant/connections")
    assert response.status_code == 200, response.text
    (connection,) = [item for item in body(response)["items"] if item["id"] == connection_id]
    return connection["status"]


def _run(server: Server, token: str, text: str) -> str:
    run_id, _ = start_run(server, token, create_conversation(server, token)["id"], text)
    return str(wait_for_run(server, token, run_id)["status"])


@pytest.fixture
def tenant_id(database: Database) -> uuid.UUID:
    return create_tenant(database)


@pytest.fixture
def tenant(tenant_id: uuid.UUID, default_model: HarnessModel) -> TenantModel:
    return default_model.connect(tenant_id)


@pytest.mark.spec("MOD-024")
def test_a_connection_that_passed_its_test_is_working(server: Server, tenant: TenantModel) -> None:
    status = _status(server, tenant.admin_token, tenant.connection_id)
    assert status["state"] == "working"
    assert status["reason"] is None
    assert status["since"] is not None
    assert status["checked_at"] >= status["since"]


@pytest.mark.spec("MOD-024")
def test_a_connection_never_tested_is_untested(database: Database, server: Server) -> None:
    tenant_id = create_tenant(database)
    admin = create_account(database, tenant_id, "tenant_admin")
    connection_id = uuid7()
    # A connection from before statuses, which no test or request has reached since.
    with database.superuser() as connection:
        connection.execute(
            "INSERT INTO connections (id, tenant_id, name, kind, base_url, location, context_window, created_at,"
            " updated_at) VALUES (%s, %s, 'Old', 'openai_compatible', 'https://models.example/v1', 'remote', 8192,"
            " now(), now())",
            (connection_id, tenant_id),
        )
    status = _status(server, login(server, admin), str(connection_id))
    assert status == {"state": "untested", "since": None, "checked_at": None, "reason": None}


@pytest.mark.spec("MOD-024")
def test_runs_set_the_status_and_a_refusal_does_not(
    database: Database, server: Server, tenant_id: uuid.UUID, tenant: TenantModel
) -> None:
    member = create_account(database, tenant_id)
    token = login(server, member)
    working = _status(server, tenant.admin_token, tenant.connection_id)

    assert _run(server, token, "fail") == "failed"
    failing = _status(server, tenant.admin_token, tenant.connection_id)
    assert (failing["state"], failing["reason"]) == ("failing", "http_error")
    assert failing["since"] > working["since"]

    # The model refuses one request: the connection still fails as it did, since the same time.
    assert _run(server, token, "refuse") == "failed"
    refused = _status(server, tenant.admin_token, tenant.connection_id)
    assert (refused["state"], refused["since"]) == ("failing", failing["since"])

    assert _run(server, token, "hello") == "completed"
    again = _status(server, tenant.admin_token, tenant.connection_id)
    assert (again["state"], again["reason"]) == ("working", None)
    assert again["since"] > failing["since"]


@pytest.mark.spec("MOD-024", "MOD-025")
def test_a_failed_test_makes_a_saved_connection_failing(server: Server, tenant: TenantModel) -> None:
    with server.client(tenant.admin_token) as client:
        chosen = client.put(
            "/tenant/default-model", json={"connection_id": tenant.connection_id, "model": "refuses-tools"}
        )
        assert chosen.status_code == 200, chosen.text
        result = body(client.post(f"/tenant/connections/{tenant.connection_id}/test"))
    assert result["passed"] is False
    status = _status(server, tenant.admin_token, tenant.connection_id)
    assert (status["state"], status["reason"]) == ("failing", "model_refused")
