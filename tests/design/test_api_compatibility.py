"""The public API stays compatible with the contract kept for each release (API-005, ADR-0153).

The comparison is tested on small contracts, a case for each kind of change; then the contract is compared with
every released contract of its major version in specs/contracts/released/.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from tests.support.compatibility import breaking_changes
from tests.support.contract import contract
from tests.support.database import ROOT

RELEASED = ROOT / "specs" / "contracts" / "released"
KEPT = re.compile(r"^openapi-(?P<version>\d+\.\d+\.\d+)\.yaml$")
DEPRECATED = re.compile(r"Deprecated in \d+\.\d+\.\d+: \S")

Schema = dict[str, Any]


def _api() -> Schema:
    """A small contract in the style of Sibillo's: references, nullable values, variants and an event stream."""
    return {
        "openapi": "3.1.0",
        "info": {"title": "API", "version": "0.1.0"},
        "servers": [{"url": "/v1"}],
        "security": [{"deviceSession": []}],
        "paths": {
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "parameters": [
                        {"name": "cursor", "in": "query", "schema": {"type": "string", "maxLength": 100}},
                    ],
                    "responses": {
                        "200": {
                            "description": "Items.",
                            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ItemPage"}}},
                        },
                        "401": {"$ref": "#/components/responses/Unauthenticated"},
                    },
                },
                "post": {
                    "operationId": "createItem",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {"schema": {"$ref": "#/components/schemas/CreateItemRequest"}},
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "Created.",
                            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}},
                        },
                        "422": {"$ref": "#/components/responses/Invalid"},
                    },
                },
            },
            "/items/{item_id}": {
                "parameters": [{"name": "item_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "delete": {"operationId": "deleteItem", "responses": {"204": {"description": "Deleted."}}},
            },
            "/items/{item_id}/events": {
                "parameters": [{"name": "item_id", "in": "path", "required": True, "schema": {"type": "string"}}],
                "get": {
                    "operationId": "streamItemEvents",
                    "responses": {
                        "200": {
                            "description": "Events.",
                            "content": {
                                "text/event-stream": {
                                    "schema": {"type": "string"},
                                    "x-event-schema": {"$ref": "#/components/schemas/ItemEvent"},
                                },
                            },
                        },
                    },
                },
            },
            "/hooks/{token}": {
                "post": {
                    "operationId": "deliverHook",
                    "security": [],
                    "parameters": [{"name": "token", "in": "path", "required": True, "schema": {"type": "string"}}],
                    "responses": {"202": {"description": "Accepted."}},
                },
            },
        },
        "components": {
            "responses": {
                "Unauthenticated": {
                    "description": "No session.",
                    "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
                },
                "Invalid": {
                    "description": "Invalid.",
                    "content": {"application/problem+json": {"schema": {"$ref": "#/components/schemas/Problem"}}},
                },
            },
            "schemas": {
                "Problem": {
                    "type": "object",
                    "required": ["status", "code"],
                    "properties": {"status": {"type": "integer"}, "code": {"type": "string"}},
                },
                "Timestamp": {"type": "string", "format": "date-time"},
                "CreateItemRequest": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["name"],
                    "properties": {
                        "name": {"type": "string", "minLength": 1, "maxLength": 100},
                        "colour": {"type": ["string", "null"], "enum": ["red", "green", None]},
                        "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
                    },
                },
                "Item": {
                    "type": "object",
                    "required": ["id", "name", "state", "created_at", "done_at"],
                    "properties": {
                        "id": {"type": "string", "format": "uuid"},
                        "name": {"type": "string", "maxLength": 100},
                        "state": {"type": "string", "enum": ["open", "done"]},
                        "created_at": {"$ref": "#/components/schemas/Timestamp"},
                        "done_at": {"oneOf": [{"$ref": "#/components/schemas/Timestamp"}, {"type": "null"}]},
                        "count": {"type": "integer", "minimum": 0},
                    },
                },
                "ItemPage": {
                    "type": "object",
                    "required": ["items"],
                    "properties": {
                        "items": {"type": "array", "items": {"$ref": "#/components/schemas/Item"}},
                        "next_cursor": {"type": ["string", "null"]},
                    },
                },
                "ItemEvent": {
                    "oneOf": [
                        {
                            "type": "object",
                            "required": ["type", "item"],
                            "properties": {
                                "type": {"const": "created"},
                                "item": {"allOf": [{"$ref": "#/components/schemas/Item"}]},
                            },
                        },
                        {
                            "type": "object",
                            "required": ["type", "id"],
                            "properties": {"type": {"const": "deleted"}, "id": {"type": "string"}},
                        },
                    ],
                },
            },
        },
    }


def _changed(change: Callable[[Schema], object]) -> list[str]:
    old = _api()
    new = copy.deepcopy(old)
    change(new)
    return breaking_changes(old, new)


def _schemas(api: Schema) -> Schema:
    return cast(Schema, api["components"]["schemas"])


def _properties(api: Schema, schema: str) -> Schema:
    return cast(Schema, _schemas(api)[schema]["properties"])


def _operation(api: Schema, path: str, method: str) -> Schema:
    return cast(Schema, api["paths"][path][method])


COMPATIBLE: dict[str, Callable[[Schema], object]] = {
    "nothing changes": lambda api: None,
    "descriptions change": lambda api: _operation(api, "/items", "get").update(description="Lists items."),
    "a new operation": lambda api: api["paths"].update(
        {"/tags": {"get": {"operationId": "listTags", "responses": {"200": {"description": "Tags."}}}}}
    ),
    "a new optional query parameter": lambda api: _operation(api, "/items", "get")["parameters"].append(
        {"name": "state", "in": "query", "schema": {"type": "string"}}
    ),
    "a renamed path parameter": lambda api: api["paths"].update(
        {
            "/items/{id}": {
                **api["paths"].pop("/items/{item_id}"),
                "parameters": [{"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}],
            }
        }
    ),
    "a new optional request property": lambda api: _properties(api, "CreateItemRequest").update(
        {"note": {"type": "string"}}
    ),
    "a request that accepts longer values": lambda api: _properties(api, "CreateItemRequest")["name"].update(
        maxLength=200
    ),
    "a request that accepts a new value": lambda api: _properties(api, "CreateItemRequest")["colour"].update(
        enum=["red", "green", "blue", None]
    ),
    "a request that accepts any number of tags": lambda api: _properties(api, "CreateItemRequest")["tags"].pop(
        "maxItems"
    ),
    "a request body that becomes optional": lambda api: _operation(api, "/items", "post")["requestBody"].update(
        required=False
    ),
    "a new response property": lambda api: _properties(api, "Item").update({"note": {"type": "string"}}),
    "a new value of a response's enumeration": lambda api: _properties(api, "Item")["state"].update(
        enum=["open", "done", "archived"]
    ),
    "a response property that becomes required": lambda api: _schemas(api)["Item"]["required"].append("count"),
    "a response value that is never null now": lambda api: _properties(api, "Item").update(
        done_at={"$ref": "#/components/schemas/Timestamp"}
    ),
    "a new error status": lambda api: _operation(api, "/items", "get")["responses"].update(
        {"429": {"$ref": "#/components/responses/Invalid"}}
    ),
    "a new property of a problem": lambda api: _properties(api, "Problem").update({"detail": {"type": "string"}}),
    "a new event type": lambda api: _schemas(api)["ItemEvent"]["oneOf"].append(
        {
            "type": "object",
            "required": ["type", "id"],
            "properties": {"type": {"const": "renamed"}, "id": {"type": "string"}},
        }
    ),
    "an operation that becomes deprecated": lambda api: _operation(api, "/items/{item_id}", "delete").update(
        deprecated=True, description="Deprecated in 0.2.0: use `archiveItem`."
    ),
    "an operation that needs no session now": lambda api: _operation(api, "/items", "get").update(security=[]),
    "a schema moved behind a reference": lambda api: (
        _schemas(api).update({"Name": {"type": "string", "minLength": 1, "maxLength": 100}}),
        _properties(api, "CreateItemRequest").update(name={"$ref": "#/components/schemas/Name"}),
    ),
}


@pytest.mark.spec("API-005")
@pytest.mark.parametrize("change", COMPATIBLE.values(), ids=COMPATIBLE.keys())
def test_a_compatible_change_is_allowed(change: Callable[[Schema], object]) -> None:
    assert _changed(change) == []


BREAKING: dict[str, tuple[Callable[[Schema], object], str]] = {
    "an operation removed": (
        lambda api: api["paths"]["/items/{item_id}"].pop("delete"),
        "DELETE /items/{item_id}: is no longer served",
    ),
    "a query parameter removed": (
        lambda api: _operation(api, "/items", "get").update(parameters=[]),
        "GET /items query parameter cursor: is no longer accepted",
    ),
    "a query parameter that becomes required": (
        lambda api: _operation(api, "/items", "get")["parameters"][0].update(required=True),
        "GET /items query parameter cursor: is required",
    ),
    "a new required query parameter": (
        lambda api: _operation(api, "/items", "get")["parameters"].append(
            {"name": "state", "in": "query", "required": True, "schema": {"type": "string"}}
        ),
        "GET /items query parameter state: is a new required parameter",
    ),
    "a query parameter that accepts shorter values": (
        lambda api: _operation(api, "/items", "get")["parameters"][0]["schema"].update(maxLength=50),
        "GET /items query parameter cursor: accepted values above the maxLength of 50",
    ),
    "a request body that becomes required": (
        lambda api: _operation(api, "/hooks/{token}", "post").update(
            requestBody={"required": True, "content": {"application/json": {"schema": {"type": "object"}}}}
        ),
        "POST /hooks/{token} request body: is required",
    ),
    "a request content type removed": (
        lambda api: _operation(api, "/items", "post")["requestBody"].update(
            content={"multipart/form-data": {"schema": {"$ref": "#/components/schemas/CreateItemRequest"}}}
        ),
        "POST /items request body application/json: is no longer accepted",
    ),
    "a new required request property": (
        lambda api: (
            _properties(api, "CreateItemRequest").update({"note": {"type": "string"}}),
            _schemas(api)["CreateItemRequest"]["required"].append("note"),
        ),
        "POST /items request body application/json.note: is required",
    ),
    "a request property removed from a closed object": (
        lambda api: _properties(api, "CreateItemRequest").pop("tags"),
        "POST /items request body application/json.tags: is no longer accepted",
    ),
    "a request that accepts shorter values": (
        lambda api: _properties(api, "CreateItemRequest")["name"].update(maxLength=50),
        "POST /items request body application/json.name: accepted values above the maxLength of 50",
    ),
    "a request that needs longer values": (
        lambda api: _properties(api, "CreateItemRequest")["name"].update(minLength=3),
        "POST /items request body application/json.name: accepted values below the minLength of 3",
    ),
    "a request value no longer accepted": (
        lambda api: _properties(api, "CreateItemRequest")["colour"].update(enum=["red", None]),
        'POST /items request body application/json.colour: accepted "green"',
    ),
    "a request that no longer accepts null": (
        lambda api: _properties(api, "CreateItemRequest").update(colour={"type": "string", "enum": ["red", "green"]}),
        "POST /items request body application/json.colour: accepted null",
    ),
    "a request item that changes type": (
        lambda api: _properties(api, "CreateItemRequest")["tags"].update(items={"type": "integer"}),
        "POST /items request body application/json.tags[]: accepted string",
    ),
    "a request that gains a pattern": (
        lambda api: _properties(api, "CreateItemRequest")["name"].update(pattern="^[a-z]+$"),
        "POST /items request body application/json.name: accepted values outside the pattern '^[a-z]+$'",
    ),
    "an operation that needs a session now": (
        lambda api: _operation(api, "/hooks/{token}", "post").pop("security"),
        "POST /hooks/{token}: needs a device session",
    ),
    "a success status replaced": (
        lambda api: _operation(api, "/items", "post")["responses"].update(
            {"200": _operation(api, "/items", "post")["responses"].pop("201")}
        ),
        "POST /items response 201: is no longer sent",
    ),
    "a success content type removed": (
        lambda api: _operation(api, "/items", "get")["responses"]["200"].update(
            content={"application/x-ndjson": {"schema": {"type": "string"}}}
        ),
        "GET /items response 200 application/json: is no longer sent",
    ),
    "a response property removed": (
        lambda api: _properties(api, "Item").pop("count"),
        "POST /items response 201 application/json.count: is no longer described",
    ),
    "a response property that may be left out": (
        lambda api: _schemas(api)["Item"]["required"].remove("name"),
        "POST /items response 201 application/json.name: may be left out",
    ),
    "a response value that may be null": (
        lambda api: _properties(api, "Item").update(
            created_at={"oneOf": [{"$ref": "#/components/schemas/Timestamp"}, {"type": "null"}]}
        ),
        "POST /items response 201 application/json.created_at: may return null",
    ),
    "a response value that changes type": (
        lambda api: _properties(api, "Item").update(count={"type": "number", "minimum": 0}),
        "POST /items response 201 application/json.count: may return number",
    ),
    "a response that returns longer values": (
        lambda api: _properties(api, "Item")["name"].pop("maxLength"),
        "POST /items response 201 application/json.name: may return values above the maxLength of 100",
    ),
    "a response that loses its format": (
        lambda api: _schemas(api)["Timestamp"].pop("format"),
        "POST /items response 201 application/json.created_at: may return values outside the format 'date-time'",
    ),
    "a problem that may lack its code": (
        lambda api: _schemas(api)["Problem"]["required"].remove("code"),
        "POST /items response 422 application/problem+json.code: may be left out",
    ),
    "an event type that changes": (
        lambda api: _schemas(api)["ItemEvent"]["oneOf"][1]["properties"].update(id={"type": "integer"}),
        "GET /items/{item_id}/events response 200 text/event-stream event.id: may return integer",
    ),
    "an event's item, behind allOf, that changes": (
        lambda api: _properties(api, "Item")["state"].update(type="integer", enum=[0, 1]),
        "GET /items/{item_id}/events response 200 text/event-stream event.item.state: may return integer",
    ),
}


@pytest.mark.spec("API-005")
@pytest.mark.parametrize(("change", "expected"), BREAKING.values(), ids=BREAKING.keys())
def test_a_breaking_change_is_found(change: Callable[[Schema], object], expected: str) -> None:
    assert expected in _changed(change)


def _released() -> list[Path]:
    return sorted(path for path in RELEASED.glob("*.yaml"))


@pytest.mark.spec("API-005")
def test_each_released_contract_is_named_by_its_release() -> None:
    for path in _released():
        match = KEPT.match(path.name)
        assert match, f"{path.name}: a released contract is openapi-X.Y.Z.yaml"
        kept = cast(Schema, yaml.safe_load(path.read_text()))
        assert kept["info"]["version"] == match["version"], f"{path.name}: its info.version is its release"


@pytest.mark.spec("API-005")
def test_the_contract_keeps_every_released_contract_of_its_major_version_working() -> None:
    current = contract()
    compared = 0
    for path in _released():
        kept = cast(Schema, yaml.safe_load(path.read_text()))
        if kept["servers"] != current["servers"]:
            continue
        compared += 1
        problems = breaking_changes(kept, current)
        assert problems == [], f"breaking changes since {path.name}:\n" + "\n".join(problems)
    if compared == 0:
        pytest.skip("no release has kept a contract of this major version yet")


def _deprecated(item: Any, where: str) -> list[tuple[str, Schema]]:
    found: list[tuple[str, Schema]] = []
    if isinstance(item, dict):
        item = cast(Schema, item)
        if item.get("deprecated") is True:
            found.append((where, item))
        for key, value in item.items():
            found.extend(_deprecated(value, f"{where}/{key}"))
    elif isinstance(item, list):
        for index, value in enumerate(cast(list[Any], item)):
            found.extend(_deprecated(value, f"{where}/{index}"))
    return found


@pytest.mark.spec("API-005")
def test_a_deprecated_part_names_its_release_and_its_replacement() -> None:
    for where, item in _deprecated(contract(), "#"):
        description = str(item.get("description", ""))
        assert DEPRECATED.search(description), f"{where}: says `Deprecated in X.Y.Z:` and names its replacement"
