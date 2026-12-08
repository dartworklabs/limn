"""Decode the optional forward SyncTeX input table independently of the published source lines."""

from typing import NamedTuple, TypeGuard

from limn.platform.text import SyncTeXInputName
from limn.platform.values import is_int

SOURCE_FORMAT = 1


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    """JSON objects always have string keys."""
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def is_utf8(rel: str) -> bool:
    """Whether the name rel can be written as UTF-8: False for one holding a lone surrogate."""
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


FORWARD_NAMES_MAX = 8


class InputNames(NamedTuple):
    """Names known to the PDF and the identity of their checkout file when the build was published."""

    names: tuple[SyncTeXInputName, ...]
    identity: tuple[int, int]


class PublishedInputs:
    """Build-time names indexed by record key and checkout identity; a malformed field contributes no names."""

    def __init__(self, record: object) -> None:
        """Validate the optional field independently of the stored source lines."""
        self.by_key: dict[str, tuple[SyncTeXInputName, ...]] = {}
        self.by_identity: dict[tuple[int, int], str] = {}
        if not is_object(record):
            return
        field = record.get("inputs")
        files = record.get("files")
        if record.get("format") != SOURCE_FORMAT or not is_object(field) or not is_object(files):
            return
        for key, value in field.items():
            entry = _input_entry(value)
            if key not in files or entry is None:
                self.by_key.clear()
                self.by_identity.clear()
                return
            self.by_key[key] = entry.names
            self.by_identity[entry.identity] = key


def _input_entry(value: object) -> InputNames | None:
    if not is_object(value):
        return None
    ident, names = value.get("identity"), value.get("names")
    if not _is_list(ident) or not _is_list(names):
        return None
    if len(ident) != 2 or not is_int(ident[0]) or not is_int(ident[1]):
        return None
    valid = tuple(SyncTeXInputName(n) for n in names if isinstance(n, str) and n and "\x00" not in n and is_utf8(n))
    if not 1 <= len(valid) <= FORWARD_NAMES_MAX or len(valid) != len(names):
        return None
    return InputNames(valid, (ident[0], ident[1]))
