"""Canonical JSON storage for predicate values."""

from __future__ import annotations

import json
import math
from decimal import Decimal, InvalidOperation
from typing import Literal, TypeAlias, TypeGuard

ValueType: TypeAlias = Literal["string", "boolean", "integer", "number", "numeric-range"]
JsonScalar: TypeAlias = str | bool | int | float


def is_value_type(value: object) -> TypeGuard[ValueType]:
    return value in {"string", "boolean", "integer", "number", "numeric-range"}


def _validate_numeric_range(value: str) -> None:
    low_text, separator, high_text = value.partition("..")
    try:
        low, high = Decimal(low_text), Decimal(high_text)
    except InvalidOperation as exc:
        raise ValueError("Expected a finite numeric range low..high") from exc
    if not separator or not low.is_finite() or not high.is_finite() or low > high:
        raise ValueError("Expected an ordered finite numeric range low..high")


def encode_value(value: str, value_type: ValueType) -> str:
    """Validate the caller's text value and encode it as compact JSON."""
    if value_type in {"string", "numeric-range"}:
        if value_type == "numeric-range":
            _validate_numeric_range(value)
        scalar: JsonScalar = value
    else:
        try:
            scalar = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Expected a JSON {value_type} value") from exc
        if value_type == "boolean" and type(scalar) is not bool:
            raise ValueError("Expected boolean")
        if value_type == "integer" and type(scalar) is not int:
            raise ValueError("Expected integer")
        if value_type == "number" and (
            type(scalar) not in {int, float}
            or (isinstance(scalar, float) and not math.isfinite(scalar))
        ):
            raise ValueError("Expected a finite number")
    return json.dumps(scalar, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def decode_value(value: str, value_type: ValueType) -> JsonScalar:
    """Decode and type-check the canonical JSON representation."""
    try:
        scalar = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("Stored claim value is not valid JSON") from exc
    if value_type == "string":
        if not isinstance(scalar, str):
            raise ValueError("Stored string value has the wrong JSON type")
    elif value_type == "numeric-range":
        if not isinstance(scalar, str):
            raise ValueError("Stored numeric-range value has the wrong JSON type")
        _validate_numeric_range(scalar)
    elif value_type == "boolean":
        if type(scalar) is not bool:
            raise ValueError("Stored boolean value has the wrong JSON type")
    elif value_type == "integer":
        if type(scalar) is not int:
            raise ValueError("Stored integer value has the wrong JSON type")
    elif value_type == "number":
        if type(scalar) not in {int, float} or (
            isinstance(scalar, float) and not math.isfinite(scalar)
        ):
            raise ValueError("Stored number value has the wrong JSON type")
    else:
        raise ValueError(f"Unsupported value type: {value_type}")
    if isinstance(scalar, (str, bool, int, float)):
        return scalar
    raise ValueError("Stored claim value must be a JSON scalar")


def value_text(value: str, value_type: ValueType) -> str:
    """Return the scalar text consumed by classifiers and temporal clients."""
    decoded = decode_value(value, value_type)
    return decoded if isinstance(decoded, str) else json.dumps(decoded, allow_nan=False)


def encode_legacy_value(value: str, value_type: ValueType) -> str:
    """Convert the pre-v3 representation to canonical JSON storage."""
    if value_type in {"string", "numeric-range"}:
        return encode_value(value, value_type)
    decoded = decode_value(value, value_type)
    return encode_value(json.dumps(decoded, allow_nan=False), value_type)
