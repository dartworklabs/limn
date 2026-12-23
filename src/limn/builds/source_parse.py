"""Read source identity from publication history and the optional forward SyncTeX input table."""

from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple, TypeGuard

from limn.platform.text import SyncTeXInputName

SOURCE_FORMAT = 1


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    """JSON objects always have string keys."""
    return isinstance(value, dict)


def publication_matches(history: Mapping[str, object], current: str, fingerprint: str) -> bool:
    """Match the recorded source of the published folder even if a later attempt failed.

    Exclude seeded entries, whose fingerprint can be inferred from the checkout at startup rather than the build.
    """
    by = history.get("by")
    entry = by.get(current) if is_object(by) else None
    return is_object(entry) and not entry.get("seeded") and entry.get("src_hash") == fingerprint


def is_list(value: object) -> TypeGuard[list[object]]:
    """Whether a decoded JSON value is a list."""
    return isinstance(value, list)


def is_utf8(rel: str) -> bool:
    """Whether the name rel can be written as UTF-8: False for one holding a lone surrogate."""
    try:
        rel.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


FORWARD_NAMES_MAX = 8


INPUT_NAME_MAX_BYTES = 4096


def valid_name(name: object) -> TypeGuard[SyncTeXInputName]:
    """A nonempty, bounded UTF-8 argument that subprocess can pass to SyncTeX."""
    if not isinstance(name, str) or not name or "\x00" in name or len(name) > INPUT_NAME_MAX_BYTES:
        return False
    try:
        return len(name.encode("utf-8")) <= INPUT_NAME_MAX_BYTES
    except UnicodeEncodeError:
        return False


class InputNames(NamedTuple):
    """Complete literal names for a published file, or an overflow marker for canonical-only lookup."""

    names: tuple[SyncTeXInputName, ...]
    overflow: bool = False


class PublishedInputs:
    """Names bound to exact publication keys, with a unique case-folded spelling as fallback."""

    def __init__(self, record: object) -> None:
        """A malformed optional field contributes no aliases or inferred keys."""
        self.by_key: dict[str, tuple[SyncTeXInputName, ...]] = {}
        self._folded: dict[str, str | None] = {}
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
                return
            self.by_key[key] = entry.names
        for key in files:
            self.by_key.setdefault(key, ())
            folded = key.casefold()
            self._folded[folded] = key if folded not in self._folded else None

    def key(self, src: Path, requested: str) -> str:
        """Accept a different case only if both current manuscript paths name the same file."""
        if requested in self.by_key:
            return requested
        folded = self._folded.get(requested.casefold())
        if folded is not None:
            try:
                if (src / requested).samefile(src / folded):
                    return folded
            except OSError:
                pass
        return requested


def _input_entry(value: object) -> InputNames | None:
    if not is_object(value):
        return None
    names = value.get("names")
    if not is_list(names) or len(names) > FORWARD_NAMES_MAX:
        return None
    # A full list written before the overflow flag might have been silently truncated.
    overflow = value.get("overflow", len(names) == FORWARD_NAMES_MAX)
    if not isinstance(overflow, bool):
        return None
    if overflow:
        return InputNames((), True)
    literals = tuple(n for n in names if valid_name(n))
    return InputNames(literals) if literals and len(literals) == len(names) else None
