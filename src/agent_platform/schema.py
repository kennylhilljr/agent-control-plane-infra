"""A small, standard-library JSON Schema validator for committed evidence.

It supports the subset of JSON Schema draft 2020-12 that the files in
``schemas/`` use, and refuses a schema that uses any other keyword, so a
keyword it does not understand can never be ignored silently:

``$schema``, ``$id``, ``$comment``, ``title``, ``description``, ``$defs``,
``$ref`` (local ``#/$defs/<name>`` only), ``type``, ``properties``,
``required``, ``additionalProperties``, ``items``, ``enum``, ``const``,
``pattern``, ``minimum``, ``minLength``, ``minItems`` and ``anyOf``.

Findings are ``(path, reason)`` pairs, where ``path`` is a tuple of member
names and array indexes and ``reason`` is one of the fixed ``REASON_*``
strings. Values are never part of a finding.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterator

REASON_TYPE = "schema: wrong type"
REASON_REQUIRED = "schema: missing required member"
REASON_ADDITIONAL = "schema: unexpected member"
REASON_NOT_ALLOWED = "schema: value not allowed"
REASON_PATTERN = "schema: value does not match pattern"
REASON_RANGE = "schema: value out of range"
REASON_ANY_OF = "schema: no alternative matches"

SUPPORTED_KEYWORDS = frozenset(
    {
        "$schema",
        "$id",
        "$comment",
        "title",
        "description",
        "$defs",
        "$ref",
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "const",
        "pattern",
        "minimum",
        "minLength",
        "minItems",
        "anyOf",
    }
)
_TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})
_REF_PREFIX = "#/$defs/"


def _search(pattern: str, text: str) -> bool:
    """``re.search`` with ECMA-262 end anchoring for a final ``$``.

    JSON Schema patterns follow ECMA-262, where ``$`` matches only at the end
    of the input; Python's ``$`` also matches before a trailing newline, so a
    final unescaped ``$`` is checked as ``\\Z``.
    """
    if pattern.endswith("$"):
        stem = pattern[:-1]
        # An odd run of backslashes before it means the "$" is a literal.
        if (len(stem) - len(stem.rstrip("\\"))) % 2 == 0:
            pattern = stem + r"\Z"
    return re.search(pattern, text) is not None


class SchemaError(ValueError):
    """The schema itself is malformed or uses an unsupported keyword."""


def _is_type(value: Any, name: str) -> bool:
    if name == "object":
        return isinstance(value, dict)
    if name == "array":
        return isinstance(value, list)
    if name == "string":
        return isinstance(value, str)
    if name == "boolean":
        return isinstance(value, bool)
    if name == "null":
        return value is None
    if isinstance(value, bool):
        return False
    if name == "integer":
        return isinstance(value, int) or (isinstance(value, float) and value.is_integer())
    return isinstance(value, (int, float))  # number


def json_equal(left: Any, right: Any) -> bool:
    """JSON equality: ``true`` is not ``1``, and ``1`` equals ``1.0``."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right, strict=True))
    return type(left) is type(right) and bool(left == right)


def check_schema(schema: Any, root: Any | None = None) -> None:
    """Raise ``SchemaError`` unless ``schema`` uses only the supported subset."""
    root = schema if root is None else root
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise SchemaError("a schema must be an object or a boolean")
    unknown = sorted(set(schema) - SUPPORTED_KEYWORDS)
    if unknown:
        raise SchemaError(f"unsupported keyword {unknown[0]!r}")
    if "$ref" in schema:
        _resolve(schema["$ref"], root)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not types or any(not isinstance(item, str) or item not in _TYPES for item in types):
            raise SchemaError("invalid type")
    if "required" in schema and (
        not isinstance(schema["required"], list) or not all(isinstance(item, str) for item in schema["required"])
    ):
        raise SchemaError("required must be a list of strings")
    if "enum" in schema and not isinstance(schema["enum"], list):
        raise SchemaError("enum must be a list")
    if "pattern" in schema:
        if not isinstance(schema["pattern"], str):
            raise SchemaError("pattern must be a string")
        try:
            re.compile(schema["pattern"])
        except re.error as error:
            raise SchemaError("pattern does not compile") from error
    for keyword in ("minimum", "minLength", "minItems"):
        if keyword in schema and not _is_type(schema[keyword], "number"):
            raise SchemaError(f"{keyword} must be a number")
    for keyword in ("properties", "$defs"):
        if keyword in schema:
            if not isinstance(schema[keyword], dict):
                raise SchemaError(f"{keyword} must be an object")
            for child in schema[keyword].values():
                check_schema(child, root)
    for keyword in ("additionalProperties", "items"):
        if keyword in schema:
            check_schema(schema[keyword], root)
    if "anyOf" in schema:
        if not isinstance(schema["anyOf"], list) or not schema["anyOf"]:
            raise SchemaError("anyOf must be a non-empty list")
        for child in schema["anyOf"]:
            check_schema(child, root)


def _resolve(reference: Any, root: Any) -> Any:
    if not isinstance(reference, str) or not reference.startswith(_REF_PREFIX):
        raise SchemaError("only local #/$defs/<name> references are supported")
    name = reference[len(_REF_PREFIX) :]
    definitions = root.get("$defs") if isinstance(root, dict) else None
    if not isinstance(definitions, dict) or name not in definitions:
        raise SchemaError("unresolved reference")
    return definitions[name]


def load_schema(path: Path) -> Any:
    """Read and check a schema file; raise ``OSError``, ``ValueError`` or ``SchemaError``."""
    schema = json.loads(path.read_text(encoding="utf-8"))
    check_schema(schema)
    return schema


def validate(
    instance: Any, schema: Any, root: Any | None = None, path: tuple[str, ...] = ()
) -> Iterator[tuple[tuple[str, ...], str]]:
    """Yield ``(path, reason)`` for every place ``instance`` breaks ``schema``.

    ``schema`` must already have passed ``check_schema``.
    """
    root = schema if root is None else root
    if schema is True:
        return
    if schema is False:
        yield path, REASON_NOT_ALLOWED
        return
    if "$ref" in schema:
        yield from validate(instance, _resolve(schema["$ref"], root), root, path)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_is_type(instance, name) for name in types):
            yield path, REASON_TYPE
            return
    if "const" in schema and not json_equal(instance, schema["const"]):
        yield path, REASON_NOT_ALLOWED
    if "enum" in schema and not any(json_equal(instance, option) for option in schema["enum"]):
        yield path, REASON_NOT_ALLOWED
    if isinstance(instance, str):
        if "pattern" in schema and not _search(schema["pattern"], instance):
            yield path, REASON_PATTERN
        if "minLength" in schema and len(instance) < schema["minLength"]:
            yield path, REASON_RANGE
    if _is_type(instance, "number") and "minimum" in schema and instance < schema["minimum"]:
        yield path, REASON_RANGE
    if isinstance(instance, list):
        if "minItems" in schema and len(instance) < schema["minItems"]:
            yield path, REASON_RANGE
        if "items" in schema:
            for index, item in enumerate(instance):
                yield from validate(item, schema["items"], root, (*path, str(index)))
    if isinstance(instance, dict):
        for name in schema.get("required", []):
            if name not in instance:
                yield (*path, name), REASON_REQUIRED
        properties: dict[str, Any] = schema.get("properties", {})
        for name, item in instance.items():
            if name in properties:
                yield from validate(item, properties[name], root, (*path, name))
            elif "additionalProperties" in schema:
                additional = schema["additionalProperties"]
                if additional is False:
                    yield (*path, name), REASON_ADDITIONAL
                else:
                    yield from validate(item, additional, root, (*path, name))
    if "anyOf" in schema and not any(next(validate(instance, option, root, path), None) is None for option in schema["anyOf"]):
        yield path, REASON_ANY_OF
