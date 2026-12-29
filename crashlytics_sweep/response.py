"""Validate the decoded JSON shared by the Firebase and GitHub clients."""

import json
from typing import TypeIs


class SweepError(Exception):
    """The sweep could not safely finish."""


def is_object(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


def is_array(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def decode(raw: bytes | str, operation: str) -> object:
    try:
        return json.loads(raw)
    except ValueError, RecursionError:
        raise SweepError(f"{operation} returned unreadable JSON") from None


def as_object(value: object, field: str) -> dict[str, object]:
    if not is_object(value):
        raise SweepError(f"{field} must be an object")
    return value


def as_array(value: object, field: str) -> list[object]:
    if not is_array(value):
        raise SweepError(f"{field} must be an array")
    return value


def string_field(fields: dict[str, object], key: str) -> str:
    value = fields.get(key)
    if not isinstance(value, str):
        raise SweepError(f"{key} must be a string")
    return value
