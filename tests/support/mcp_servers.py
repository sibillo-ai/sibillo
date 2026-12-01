"""Each user's own remote MCP servers, through the API, for the tests' scripted servers.

See ADR-0157. The scripted servers listen on the loopback address, so a user
who is not the instance admin adds one only once the instance admin listed
the service's origin among their household's internal origins (AGT-041):
`open_to_household` does that.
"""

from __future__ import annotations

import secrets
from typing import Any
from urllib.parse import urlsplit

from tests.support.accounts import body
from tests.support.mcp import McpServer, McpService
from tests.support.server import Server


def internal_origin(mcp_service: McpService) -> str:
    """The origin of the service that serves every scripted server, as the household lists it."""
    parts = urlsplit(mcp_service.url)
    return f"{parts.scheme}://{parts.hostname}:{parts.port}"


def mcp_settings(server: Server, admin_token: str) -> dict[str, Any]:
    with server.client(admin_token) as client:
        response = client.get("/tenant/mcp-settings")
    assert response.status_code == 200, response.text
    return body(response)


def set_mcp_settings(
    server: Server, admin_token: str, *, allowed: bool = True, origins: list[str] | None = None
) -> dict[str, Any]:
    """Store the household's settings of servers; `origins` left out keeps the household's."""
    current = mcp_settings(server, admin_token)
    request = {
        "servers_allowed": allowed,
        "internal_origins": current["internal_origins"] if origins is None else origins,
    }
    with server.client(admin_token) as client:
        response = client.put("/tenant/mcp-settings", json=request)
    assert response.status_code == 200, response.text
    return body(response)


def open_to_household(server: Server, instance_admin_token: str, mcp_service: McpService) -> None:
    """List the scripted service's origin among the household's internal origins, as its instance admin."""
    origins = mcp_settings(server, instance_admin_token)["internal_origins"]
    origin = internal_origin(mcp_service)
    if origin not in origins:
        set_mcp_settings(server, instance_admin_token, origins=[*origins, origin])


def new_prefix() -> str:
    return f"t{secrets.token_hex(4)}"


def add_server(
    server: Server,
    token: str,
    mcp: McpServer,
    *,
    prefix: str | None = None,
    auth: str | None = "",
    name: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Add the scripted server for the user: the server as the API answers.

    `auth` defaults to the scripted server's; `None` leaves it out, for Sibillo to find out.
    """
    request: dict[str, Any] = {
        # Names are unique among a user's servers, and a test may add one server twice.
        "name": name or f"Server {mcp.id} {secrets.token_hex(2)}",
        "prefix": prefix or new_prefix(),
        "url": mcp.url,
        **extra,
    }
    if auth is not None:
        request["auth"] = auth or mcp.auth
    with server.client(token) as client:
        response = client.post("/mcp-servers", json=request)
    assert response.status_code == 201, response.text
    return body(response)


def get_server(server: Server, token: str, server_id: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.get(f"/mcp-servers/{server_id}")
    assert response.status_code == 200, response.text
    return body(response)


def tools_of(added: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in added["tools"]}


def accept_tools(server: Server, token: str, server_id: str, names: list[str]) -> dict[str, Any]:
    """Accept the tools as last listed, with the digests the user saw."""
    listed = tools_of(get_server(server, token, server_id))
    with server.client(token) as client:
        response = client.put(
            f"/mcp-servers/{server_id}/accepted-tools",
            json={"tools": [{"name": name, "digest": listed[name]["digest"]} for name in names]},
        )
    assert response.status_code == 200, response.text
    return body(response)


def accept_event_types(server: Server, token: str, server_id: str, names: list[str]) -> dict[str, Any]:
    """Accept the event types as last listed, with the digests the user saw."""
    digests = {item["name"]: item["digest"] for item in get_server(server, token, server_id)["event_types"]}
    with server.client(token) as client:
        response = client.put(
            f"/mcp-servers/{server_id}/accepted-event-types",
            json={"event_types": [{"name": name, "digest": digests[name]} for name in names]},
        )
    assert response.status_code == 200, response.text
    return body(response)


def give_token(server: Server, token: str, server_id: str, credential: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.put(f"/mcp-servers/{server_id}/credential", json={"token": credential})
    assert response.status_code == 200, response.text
    return body(response)


def refresh(server: Server, token: str, server_id: str) -> dict[str, Any]:
    with server.client(token) as client:
        response = client.post(f"/mcp-servers/{server_id}/refresh")
    assert response.status_code == 200, response.text
    return body(response)


def servers_of(server: Server, token: str) -> dict[str, Any]:
    """The user's list of servers: `items`, `allowed` and `denied`."""
    with server.client(token) as client:
        response = client.get("/mcp-servers")
    assert response.status_code == 200, response.text
    return body(response)


def ready(server: Server, token: str, mcp: McpServer, names: list[str] | None = None) -> dict[str, Any]:
    """A server of the user's, connected and with its tools accepted: by default every tool it lists."""
    added = add_server(server, token, mcp)
    if mcp.auth == "token":
        added = give_token(server, token, added["id"], mcp.new_token())
    return accept_tools(server, token, added["id"], names if names is not None else [t["name"] for t in mcp.tools])
