"""Whether a value that json.loads gave is an object or a list, for every module that reads one into its own type. The
numbers are limn.platform.values', the texts limn.platform.text.is_text's."""

from typing import TypeGuard


def is_object(v: object) -> TypeGuard[dict[str, object]]:
    """A JSON object: a dict, whose keys json.loads always makes strings."""
    return isinstance(v, dict)


def is_list(v: object) -> TypeGuard[list[object]]:
    """A JSON list."""
    return isinstance(v, list)
