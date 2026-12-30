"""Explicit JSON response conversions shared by Crafty's API handlers."""

import json
import math
from dataclasses import fields, is_dataclass
from datetime import date, datetime, time
from enum import Enum
from uuid import UUID


def _response_value(value, active):
    """Convert supported values without stringifying arbitrary objects."""
    if isinstance(value, Enum):
        return _response_value(value.value, active)
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        if not -(1 << 63) <= value < (1 << 64):
            raise TypeError("JSON response integer exceeds the 64-bit range")
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, time):
        if value.tzinfo is not None:
            raise TypeError(
                "Timezone-aware time is not a supported JSON response value"
            )
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)

    return _response_container(value, active)


def _response_mapping(value, active):
    """Convert dictionary values while enforcing string keys."""
    result = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise TypeError("JSON response keys must be strings")
        result[key] = _response_value(item, active)
    return result


def _response_container(value, active):
    """Convert containers and dataclasses with path-local cycle detection."""
    dataclass_instance = is_dataclass(value) and not isinstance(value, type)
    if not isinstance(value, (dict, list, tuple)) and not dataclass_instance:
        raise TypeError(f"Unsupported JSON response type: {type(value).__name__}")
    identity = id(value)
    if identity in active:
        raise ValueError("Circular reference in JSON response")
    active.add(identity)
    try:
        if isinstance(value, dict):
            return _response_mapping(value, active)
        if dataclass_instance:
            return {
                field.name: _response_value(getattr(value, field.name), active)
                for field in fields(value)
                if not field.name.startswith("_")
            }
        return [_response_value(item, active) for item in value]
    finally:
        active.remove(identity)


def encode_json_response(data) -> bytes:
    """Encode compact UTF-8 JSON with the existing API's value conventions.

    Dates retain ISO formatting and explicit UTC offsets. UUIDs become strings,
    enums use their values, tuples become arrays and dataclasses expose public
    fields. Non-finite floats become null, including in nested values. Unknown
    objects, non-string keys and circular references fail rather than silently
    changing the response schema. The input is never mutated.
    """
    return json.dumps(
        _response_value(data, set()),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
