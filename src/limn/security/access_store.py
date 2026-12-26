"""The instance access flag: <state>/access.json.

While the flag is on, people.json is the source of truth for who is admitted and the owner manages members from the
viewer. This module holds only the file: its read (read_access), its stored text (access_text) and its write
(write_access). It knows no run arguments, no HTTP and no admission rule; the caller decides what the flag means.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path

from limn.platform.files import settle_folder, staged_write, text_if_there
from limn.security.values import ManagedAccess


@dataclass(frozen=True)
class AccessFile:
    """What access.json says. `managed` is "managed" or "not-managed" for a usable file (or none), and "unusable" for
    a file that exists but cannot be used; `reason` then names the file and why, as the server's warning shows it.
    `at` and `by` are the stamp and actor of the last change, when the file records them."""

    managed: ManagedAccess
    at: str | None
    by: str | None
    reason: str | None


def _unusable(reason: str) -> AccessFile:
    """An AccessFile for a file that exists but cannot be used."""
    return AccessFile("unusable", None, None, reason)


def _text_or_none(value: object) -> str | None:
    """value when it is a string, else None (a stamp or actor that is not text is left out, not an error)."""
    return value if type(value) is str else None


class _Object(dict[str, object]):
    """A JSON object as _parse makes it. The subclass lets `type(d) is _Object` tell one from a list or a string and
    leaves a fully typed dict behind, with no cast and no isinstance."""


def _pairs(items: list[tuple[str, object]]) -> _Object:
    """json.loads hook: every JSON object becomes an _Object."""
    return _Object(items)


_loads: Callable[..., object] = json.loads


def _parse(text: str) -> object:
    """text as parsed JSON, its objects as _Object; ValueError when it is not JSON."""
    return _loads(text, object_pairs_hook=_pairs)


def read_access(path: Path) -> AccessFile:
    """The access flag at path. Same split as limn.security.people_store.load_people: a file that does not exist is the
    ordinary "not managed" (nothing was ever switched on); a file that exists but cannot be used - it cannot be read
    (a link to a file that is away included), is not UTF-8 JSON (including a document nested past the parser's depth),
    is not an object, has a `version` other than 1, or a `managed` that is not a boolean - is "unusable" with a reason
    naming the file. Never raises for a bad file."""
    try:
        text = text_if_there(path)
        if text is None:
            return AccessFile("not-managed", None, None, None)
        d = _parse(text)
    # UnicodeDecodeError and JSONDecodeError are ValueErrors; a document nested past the parser's depth raises
    # RecursionError, which is neither (limn.platform.tailnet reads a status body the same way).
    except (OSError, ValueError, RecursionError) as e:
        return _unusable("cannot read %s: %s" % (path, e))
    if type(d) is not _Object:
        return _unusable("%s is not a Limn access file" % path)
    doc: dict[str, object] = d
    version, managed = doc.get("version"), doc.get("managed")
    if type(version) is not int or version != 1 or not (managed is True or managed is False):
        return _unusable("%s is not a Limn access file" % path)
    return AccessFile(
        "managed" if managed else "not-managed",
        _text_or_none(doc.get("managed_at")),
        _text_or_none(doc.get("managed_by")),
        None,
    )


def access_text(managed: bool, at: str, by: str) -> str:
    """The stored text of access.json: {"version": 1, "managed", "managed_at", "managed_by"}, one-space indent,
    non-ASCII kept, ending in a newline."""
    doc = {"version": 1, "managed": managed, "managed_at": at, "managed_by": by}
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"


def write_access(path: Path, managed: bool, at: str, by: str) -> None:
    """Writes the access file at path (RunConfig.access_file) atomically with mode 0600. Takes no lock: the caller
    holds store_lock(state, "people"), the cross-process lock that serialises the flag against people.json.
    Raises OSError when the write fails."""
    with staged_access(path, managed, at, by) as put:
        put()


@contextlib.contextmanager
def staged_access(path: Path, managed: bool, at: str, by: str) -> Generator[Callable[[], None], None, None]:
    """The access file written beside path, as write_access would write it, and the step that puts it in place and makes
    it outlive a loss of power. What needs room on the disk has then succeeded before the caller changes another file
    (limn.platform.files.staged_write). The caller holds the lock write_access names. OSError when it cannot be written."""
    with staged_write(path, access_text(managed, at, by), mode=0o600) as put_in_place:

        def put() -> None:
            """The new flag from here on."""
            put_in_place()
            settle_folder(path.parent)

        yield put
