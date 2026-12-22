"""The JSON a Limn server answers with -> the values a command needs from it."""

import json
from collections.abc import Callable
from typing import TypeGuard

_loads: Callable[[bytes], object] = json.loads


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """Is value a JSON object (a dict as json.loads makes it, whose keys are strings)?"""
    return isinstance(value, dict)


def created_pin(body: bytes) -> int | None:
    """The number POST /api/pin gave the new pin, or None when the answer holds none."""
    try:
        decoded = _loads(body)
    except ValueError:
        return None
    number: object = decoded.get("id") if _is_object(decoded) else None
    return number if type(number) is int else None
