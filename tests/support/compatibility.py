"""Breaking changes between two versions of the public API's contract (API-005, ADR-0153).

`breaking_changes(old, new)` lists every change of `new` that a client written for `old` could notice, as the
contract's conventions define it: a request `old` allowed that `new` refuses, or a response `new` may send that `old`
did not describe. Additions that clients must tolerate are not breaking: new response properties, new values of a
response's enumerations, and new variants of a response that a new value of a discriminating constant names.

The comparison is conservative: where it cannot tell that a change keeps every value valid, such as a new pattern,
it reports the change.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal, cast

Schema = dict[str, Any]
Mode = Literal["request", "response"]

METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")
# Keywords that constrain a value; a schema with none of them accepts anything.
CONSTRAINING = {
    "type",
    "enum",
    "const",
    "oneOf",
    "anyOf",
    "allOf",
    "not",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "prefixItems",
    "pattern",
    "format",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
    "$ref",
}
LOWER_BOUNDS = ("minLength", "minimum", "exclusiveMinimum", "minItems", "minProperties")
UPPER_BOUNDS = ("maxLength", "maximum", "exclusiveMaximum", "maxItems", "maxProperties")
EXACT = ("pattern", "format", "multipleOf")
TEMPLATE = re.compile(r"\{[^}]*\}")


@dataclass(frozen=True)
class _Side:
    """One of the two contracts, which resolves its own local references."""

    document: Schema

    def resolve(self, item: Any, seen: frozenset[str] = frozenset()) -> Any:
        """The object behind a local `$ref`, with the reference's sibling keywords kept beside it."""
        if not isinstance(item, dict):
            return item
        item = cast(Schema, item)
        reference = item.get("$ref")
        if not isinstance(reference, str) or not reference.startswith("#/") or reference in seen:
            return item
        target: Any = self.document
        for part in reference[2:].split("/"):
            target = cast(Schema, target)[part.replace("~1", "/").replace("~0", "~")]
        siblings = {key: value for key, value in item.items() if key != "$ref"}
        resolved = self.resolve(target, seen | {reference})
        if not isinstance(resolved, dict):
            return resolved
        return {**cast(Schema, resolved), **siblings}

    def schema(self, item: Any) -> Schema | bool:
        """A schema with its references followed and its `allOf` merged into one."""
        resolved = self.resolve(item)
        if isinstance(resolved, bool):
            return resolved
        if not isinstance(resolved, dict):
            return True
        schema = dict(cast(Schema, resolved))
        parts = cast(list[Any], schema.pop("allOf", []))
        for part in parts:
            merged = self.schema(part)
            if merged is False:
                return False
            if merged is True:
                continue
            schema = _merge(schema, merged)
        return schema


def _merge(first: Schema, second: Schema) -> Schema:
    merged = dict(first)
    for key, value in second.items():
        if key == "properties" and key in merged:
            merged[key] = {**cast(Schema, merged[key]), **cast(Schema, value)}
        elif key == "required" and key in merged:
            merged[key] = sorted(set(cast(list[str], merged[key])) | set(cast(list[str], value)))
        elif key not in merged or key in ("description", "title", "example", "examples"):
            merged[key] = value
    return merged


def _constrains(schema: Schema | bool) -> bool:
    if isinstance(schema, bool):
        return not schema
    return any(key in CONSTRAINING for key in schema)


def _key(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def _value_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _values(schema: Schema) -> set[str] | None:
    if "const" in schema:
        return {_key(schema["const"])}
    if "enum" in schema:
        return {_key(value) for value in cast(list[Any], schema["enum"])}
    return None


def _types(schema: Schema) -> set[str] | None:
    declared = schema.get("type")
    if declared is not None:
        return {declared} if isinstance(declared, str) else set(cast(list[str], declared))
    if "const" in schema:
        return {_value_type(schema["const"])}
    if "enum" in schema:
        return {_value_type(value) for value in cast(list[Any], schema["enum"])}
    return None


def _uncovered(wide: set[str], narrow: set[str]) -> set[str]:
    extra = narrow - wide
    if "number" in wide:
        extra.discard("integer")
    return extra


def _describe(values: Iterable[str]) -> str:
    return ", ".join(sorted(values))


class _Comparison:
    """Compares the schemas of two contracts, the wider one first."""

    def __init__(self, old: _Side, new: _Side) -> None:
        self.old = old
        self.new = new

    def sides(self, mode: Mode) -> tuple[_Side, _Side]:
        """The side whose schema must accept every value of the other's: the new one for requests."""
        return (self.new, self.old) if mode == "request" else (self.old, self.new)

    def compare(self, wide_item: Any, narrow_item: Any, mode: Mode, where: str) -> list[str]:
        wide_side, narrow_side = self.sides(mode)
        return self._compare(wide_side.schema(wide_item), narrow_side.schema(narrow_item), mode, where, 0)

    def _variants(self, schema: Schema, side: _Side) -> list[Schema | bool]:
        for keyword in ("oneOf", "anyOf"):
            if keyword in schema:
                rest = {key: value for key, value in schema.items() if key not in (keyword, "description")}
                variants: list[Schema | bool] = []
                for variant in cast(list[Any], schema[keyword]):
                    resolved = side.schema(variant)
                    variants.append(_merge(resolved, rest) if isinstance(resolved, dict) else resolved)
                return variants
        return [schema]

    def _compare(self, wide: Schema | bool, narrow: Schema | bool, mode: Mode, where: str, depth: int) -> list[str]:
        if depth > 40 or not _constrains(wide) or narrow is False:
            return []
        if isinstance(wide, bool) or isinstance(narrow, bool):
            return [f"{where}: {_verb(mode)} any value" if narrow is True else f"{where}: {_verb(mode)} other values"]
        wide_side, narrow_side = self.sides(mode)
        wide_variants = self._variants(wide, wide_side)
        narrow_variants = self._variants(narrow, narrow_side)
        if len(wide_variants) == 1 and len(narrow_variants) == 1:
            return self._compare_variant(wide_variants[0], narrow_variants[0], mode, where, depth)
        problems: list[str] = []
        for variant in narrow_variants:
            attempts = [self._compare_variant(option, variant, mode, where, depth) for option in wide_variants]
            best = min(attempts, key=len)
            if best and not (mode == "response" and self._new_variant(wide_variants, variant)):
                problems.extend(best)
        return problems

    def _compare_variant(
        self, wide: Schema | bool, narrow: Schema | bool, mode: Mode, where: str, depth: int
    ) -> list[str]:
        if isinstance(wide, dict) and isinstance(narrow, dict):
            if "oneOf" in wide or "anyOf" in wide or "oneOf" in narrow or "anyOf" in narrow:
                return self._compare(wide, narrow, mode, where, depth + 1)
            return self._single(wide, narrow, mode, where, depth + 1)
        return self._compare(wide, narrow, mode, where, depth + 1)

    def _new_variant(self, wide_variants: list[Schema | bool], variant: Schema | bool) -> bool:
        """Whether a response's variant is a new kind, named by a constant no earlier variant has."""
        if not isinstance(variant, dict):
            return False
        properties = cast(Schema, variant.get("properties", {}))
        for name, item in properties.items():
            constant = self.new.schema(item)
            if not isinstance(constant, dict) or "const" not in constant:
                continue
            known: set[str] = set()
            for option in wide_variants:
                if not isinstance(option, dict):
                    return False
                earlier = self.old.schema(cast(Schema, option.get("properties", {})).get(name, {}))
                values = _values(earlier) if isinstance(earlier, dict) else None
                if values is None:
                    break
                known |= values
            else:
                if _key(constant["const"]) not in known:
                    return True
        return False

    def _single(self, wide: Schema, narrow: Schema, mode: Mode, where: str, depth: int) -> list[str]:
        problems: list[str] = []
        wide_types, narrow_types = _types(wide), _types(narrow)
        if wide_types is not None:
            if narrow_types is None:
                problems.append(f"{where}: {_verb(mode)} any type, not only {_describe(wide_types)}")
            elif extra := _uncovered(wide_types, narrow_types):
                problems.append(f"{where}: {_verb(mode)} {_describe(extra)}")
        problems.extend(self._values(wide, narrow, mode, where))
        for keyword in LOWER_BOUNDS:
            if keyword in wide and not (keyword in narrow and narrow[keyword] >= wide[keyword]):
                problems.append(f"{where}: {_verb(mode)} values below the {keyword} of {wide[keyword]}")
        for keyword in UPPER_BOUNDS:
            if keyword in wide and not (keyword in narrow and narrow[keyword] <= wide[keyword]):
                problems.append(f"{where}: {_verb(mode)} values above the {keyword} of {wide[keyword]}")
        for keyword in EXACT:
            if keyword in wide and narrow.get(keyword) != wide[keyword]:
                problems.append(f"{where}: {_verb(mode)} values outside the {keyword} {wide[keyword]!r}")
        if wide.get("uniqueItems") is True and narrow.get("uniqueItems") is not True:
            problems.append(f"{where}: {_verb(mode)} repeated items")
        if "items" in wide:
            problems.extend(self._nested(wide["items"], narrow.get("items", True), mode, f"{where}[]", depth))
        problems.extend(self._objects(wide, narrow, mode, where, depth))
        return problems

    def _values(self, wide: Schema, narrow: Schema, mode: Mode, where: str) -> list[str]:
        wide_values, narrow_values = _values(wide), _values(narrow)
        if wide_values is None:
            return []
        # A constant names a variant: it never changes. New values of a response's enumeration are tolerated.
        tolerated = mode == "response" and "const" not in wide
        if narrow_values is None:
            return [] if tolerated else [f"{where}: {_verb(mode)} values other than {_describe(wide_values)}"]
        extra = narrow_values - wide_values
        if extra and not tolerated:
            return [f"{where}: {_verb(mode)} {_describe(extra)}"]
        return []

    def _nested(self, wide_item: Any, narrow_item: Any, mode: Mode, where: str, depth: int) -> list[str]:
        wide_side, narrow_side = self.sides(mode)
        return self._compare(wide_side.schema(wide_item), narrow_side.schema(narrow_item), mode, where, depth + 1)

    def _objects(self, wide: Schema, narrow: Schema, mode: Mode, where: str, depth: int) -> list[str]:
        problems: list[str] = []
        wide_properties = cast(Schema, wide.get("properties", {}))
        narrow_properties = cast(Schema, narrow.get("properties", {}))
        wide_required = set(cast(list[str], wide.get("required", [])))
        narrow_required = set(cast(list[str], narrow.get("required", [])))
        for name in sorted(wide_required - narrow_required):
            if mode == "request":
                problems.append(f"{where}.{name}: is required")
            elif name in narrow_properties or name not in wide_properties:
                problems.append(f"{where}.{name}: may be left out")
        wide_additional = wide.get("additionalProperties", True)
        narrow_additional = narrow.get("additionalProperties", True)
        for name, item in narrow_properties.items():
            if name in wide_properties:
                problems.extend(self._nested(wide_properties[name], item, mode, f"{where}.{name}", depth))
            elif mode == "request":
                # A property the earlier contract accepted.
                if wide_additional is False:
                    problems.append(f"{where}.{name}: is no longer accepted")
                elif wide_additional is not True:
                    problems.extend(self._nested(wide_additional, item, mode, f"{where}.{name}", depth))
        if mode == "response":
            for name in sorted(set(wide_properties) - set(narrow_properties)):
                problems.append(f"{where}.{name}: is no longer described")
        if wide_additional is False and narrow_additional is not False and mode == "request":
            problems.append(f"{where}: no longer accepts properties it does not describe")
        elif isinstance(wide_additional, dict):
            if narrow_additional is True:
                problems.append(f"{where}.*: {_verb(mode)} any value")
            elif isinstance(narrow_additional, dict):
                problems.extend(self._nested(wide_additional, narrow_additional, mode, f"{where}.*", depth))
        return problems


def _verb(mode: Mode) -> str:
    return "accepted" if mode == "request" else "may return"


def _operations(document: Schema) -> dict[tuple[str, str], tuple[str, Schema, list[Any]]]:
    """Each operation by method and path template without parameter names, with its path and path-level parameters."""
    operations: dict[tuple[str, str], tuple[str, Schema, list[Any]]] = {}
    for path, item in cast(Schema, document.get("paths", {})).items():
        item = cast(Schema, item)
        for method in METHODS:
            if method in item:
                key = (method, TEMPLATE.sub("{}", path))
                operations[key] = (path, cast(Schema, item[method]), cast(list[Any], item.get("parameters", [])))
    return operations


def _parameters(side: _Side, path: str, shared: list[Any], own: list[Any]) -> dict[tuple[str, str], Schema]:
    """An operation's parameters by location and name; path parameters by their position in the template."""
    names = [name[1:-1] for name in TEMPLATE.findall(path)]
    parameters: dict[tuple[str, str], Schema] = {}
    for item in [*shared, *own]:
        parameter = cast(Schema, side.resolve(item))
        location, name = str(parameter.get("in")), str(parameter.get("name"))
        if location == "path" and name in names:
            name = f"#{names.index(name)}"
        parameters[(location, name)] = parameter
    return parameters


def _needs_session(document: Schema, operation: Schema) -> bool:
    requirements = cast(list[Any], operation.get("security", document.get("security", [])))
    return bool(requirements) and all(requirement for requirement in requirements)


def _responses(side: _Side, operation: Schema) -> dict[str, Schema]:
    return {
        str(status): cast(Schema, side.resolve(response))
        for status, response in cast(Schema, operation.get("responses", {})).items()
    }


def breaking_changes(old_document: Schema, new_document: Schema) -> list[str]:
    """Every change of `new_document` that breaks a client written for `old_document`."""
    old, new = _Side(old_document), _Side(new_document)
    comparison = _Comparison(old, new)
    problems: list[str] = []
    new_operations = _operations(new_document)
    for key, (path, old_operation, old_shared) in sorted(_operations(old_document).items()):
        name = f"{key[0].upper()} {path}"
        if key not in new_operations:
            problems.append(f"{name}: is no longer served")
            continue
        new_path, new_operation, new_shared = new_operations[key]
        if _needs_session(new_document, new_operation) and not _needs_session(old_document, old_operation):
            problems.append(f"{name}: needs a device session")
        problems.extend(
            _compare_parameters(
                comparison, name, (path, old_shared, old_operation), (new_path, new_shared, new_operation)
            )
        )
        problems.extend(_compare_body(comparison, name, old_operation, new_operation))
        problems.extend(_compare_responses(comparison, name, old_operation, new_operation))
    return problems


def _compare_parameters(
    comparison: _Comparison,
    name: str,
    old: tuple[str, list[Any], Schema],
    new: tuple[str, list[Any], Schema],
) -> list[str]:
    problems: list[str] = []
    old_parameters = _parameters(comparison.old, old[0], old[1], cast(list[Any], old[2].get("parameters", [])))
    new_parameters = _parameters(comparison.new, new[0], new[1], cast(list[Any], new[2].get("parameters", [])))
    for (location, parameter), old_parameter in sorted(old_parameters.items()):
        where = f"{name} {location} parameter {old_parameter.get('name')}"
        new_parameter = new_parameters.get((location, parameter))
        if new_parameter is None:
            problems.append(f"{where}: is no longer accepted")
            continue
        if new_parameter.get("required") is True and old_parameter.get("required") is not True:
            problems.append(f"{where}: is required")
        problems.extend(
            comparison.compare(new_parameter.get("schema", {}), old_parameter.get("schema", {}), "request", where)
        )
    for (location, parameter), new_parameter in sorted(new_parameters.items()):
        if (location, parameter) not in old_parameters and new_parameter.get("required") is True:
            problems.append(f"{name} {location} parameter {new_parameter.get('name')}: is a new required parameter")
    return problems


def _compare_body(comparison: _Comparison, name: str, old_operation: Schema, new_operation: Schema) -> list[str]:
    new_body = cast(Schema | None, comparison.new.resolve(new_operation.get("requestBody")))
    old_body = cast(Schema | None, comparison.old.resolve(old_operation.get("requestBody")))
    if new_body is None:
        return []
    problems: list[str] = []
    if new_body.get("required") is True and (old_body is None or old_body.get("required") is not True):
        problems.append(f"{name} request body: is required")
    if old_body is None:
        return problems
    new_content = cast(Schema, new_body.get("content", {}))
    for media, old_media in sorted(cast(Schema, old_body.get("content", {})).items()):
        where = f"{name} request body {media}"
        if media not in new_content:
            problems.append(f"{where}: is no longer accepted")
            continue
        old_schema = cast(Schema, old_media).get("schema", {})
        new_schema = cast(Schema, new_content[media]).get("schema", {})
        problems.extend(comparison.compare(new_schema, old_schema, "request", where))
    return problems


def _compare_responses(comparison: _Comparison, name: str, old_operation: Schema, new_operation: Schema) -> list[str]:
    problems: list[str] = []
    old_responses = _responses(comparison.old, old_operation)
    new_responses = _responses(comparison.new, new_operation)
    old_success = {status for status in old_responses if status.startswith("2")}
    new_success = {status for status in new_responses if status.startswith("2")}
    problems.extend(f"{name} response {status}: is no longer sent" for status in sorted(old_success - new_success))
    problems.extend(
        f"{name} response {status}: is a new success status" for status in sorted(new_success - old_success)
    )
    for status in sorted(set(old_responses) & set(new_responses)):
        old_content = cast(Schema, old_responses[status].get("content", {}))
        new_content = cast(Schema, new_responses[status].get("content", {}))
        for media, new_media in sorted(new_content.items()):
            where = f"{name} response {status} {media}"
            if media not in old_content:
                if status.startswith("2"):
                    problems.append(f"{where}: is a new content type")
                continue
            old_media = cast(Schema, old_content[media])
            new_media = cast(Schema, new_media)
            problems.extend(
                comparison.compare(old_media.get("schema", {}), new_media.get("schema", {}), "response", where)
            )
            if "x-event-schema" in old_media:
                problems.extend(
                    comparison.compare(
                        old_media["x-event-schema"], new_media.get("x-event-schema", {}), "response", f"{where} event"
                    )
                )
        if status.startswith("2"):
            problems.extend(
                f"{name} response {status} {media}: is no longer sent"
                for media in sorted(set(old_content) - set(new_content))
            )
    return problems
