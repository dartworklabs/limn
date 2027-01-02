"""The JSON a Limn server answers with -> the values a command needs from it."""

import json
from collections.abc import Callable

from limn.platform.json_parse import is_object

_loads: Callable[[bytes], object] = json.loads


def created_pin(body: bytes) -> int | None:
    """The number POST /api/pin gave the new pin, or None when the answer holds none."""
    try:
        decoded = _loads(body)
    except ValueError:
        return None
    number: object = decoded.get("id") if is_object(decoded) else None
    return number if type(number) is int else None
