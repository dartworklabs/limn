"""Read the source identity a publication recorded and the optional forward SyncTeX input table."""

import hashlib
from pathlib import Path
from typing import NamedTuple, TypeGuard

from limn.platform.text import SyncTeXInputName
from limn.platform.values import is_int

SOURCE_FORMAT = 1


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    """JSON objects always have string keys."""
    return isinstance(value, dict)


def is_list(value: object) -> TypeGuard[list[object]]:
    """A JSON list, whatever it holds."""
    return isinstance(value, list)


def number_pairs(value: object) -> dict[str, tuple[int, int]] | None:
    """A JSON object whose every value is a list of two whole numbers, as pairs by name; None for anything else."""
    if not is_object(value):
        return None
    pairs: dict[str, tuple[int, int]] = {}
    for name, given in value.items():
        numbers = [number for number in given if is_int(number)] if is_list(given) else []
        if len(numbers) != 2:
            return None
        pairs[name] = (numbers[0], numbers[1])
    return pairs


REGISTRATION_DIGITS = 16


def bind_registration(registration: bytes, digest: str) -> str:
    """digest, 32 hex digits, with its first half replaced by the registration's: 32 digits that still differ whenever
    either differs, and whose first half alone says which registration they were made for (names_registration)."""
    return hashlib.sha256(registration).hexdigest()[:REGISTRATION_DIGITS] + digest[REGISTRATION_DIGITS:]


def names_registration(value: object, registration: bytes) -> bool:
    """Whether value was bound to this registration (bind_registration), whatever its second half says.

    False means another registration or a digest from before the binding; the value cannot tell which."""
    return (
        isinstance(value, str)
        and len(value) == 2 * REGISTRATION_DIGITS
        and value == bind_registration(registration, value)
    )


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
