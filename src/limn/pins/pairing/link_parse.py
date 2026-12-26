"""The link state file pairs.json as bytes (spec §2 연결 스위치): its parse into a typed link file, what that file says
of one pair, and the bytes a switch writes next.

The file is `{"format": "limn-pairs/1", "links": {"<source>=<translation>": {"linked": bool, "at", "ts", "by"}}}`.
Only `format`, `links` and each entry's `linked` decide whether the file is of that shape; `at`, `ts` and `by` are
read when they have their kind and are otherwise read as absent. Everything else the file holds - other top-level
fields, other fields of an entry, entries of keys no pair declares now - is never read and is carried unchanged
through a write that changes one entry. Pure: no file is opened here (link_queries reads, the pin store writes).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import TypeGuard

from limn.pins.pairing.model import (
    By,
    LinkDamaged,
    LinkEntry,
    LinkFile,
    LinkMissing,
    LinkRead,
    LinkUnreadable,
    LinkValue,
    PairKey,
)

FORMAT = "limn-pairs/1"

_loads: Callable[[str], object] = json.loads


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """Is value a JSON object (a dict as json.loads makes it, whose keys are strings)?"""
    return type(value) is dict


def _text(value: object) -> str | None:
    """value when it is a string, else None."""
    return value if isinstance(value, str) else None


def _entry(value: object) -> LinkEntry | None:
    """One entry of `links`: a JSON object whose `linked` is a JSON boolean, or None for any other value."""
    if not _is_object(value):
        return None
    linked = value.get("linked")
    if not isinstance(linked, bool):
        return None
    by = value.get("by")
    person = None
    login = _text(by.get("login")) if _is_object(by) else None
    if _is_object(by) and login is not None:
        person = By(login, _text(by.get("name")) or login)
    return LinkEntry(linked, _text(value.get("at")), person)


def _loaded(data: bytes) -> tuple[dict[str, object], dict[str, object], dict[PairKey, LinkEntry]] | None:
    """data as the JSON object of the limn-pairs/1 shape, its `links` object and each entry read, or None: not UTF-8
    JSON, not an object, another `format`, `links` not an object, or an entry that is not an object with a boolean
    `linked`."""
    try:
        obj = _loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not _is_object(obj) or obj.get("format") != FORMAT:
        return None
    links = obj.get("links")
    if not _is_object(links):
        return None
    entries: dict[PairKey, LinkEntry] = {}
    for key, value in links.items():
        entry = _entry(value)
        if entry is None:
            return None
        entries[PairKey(key)] = entry
    return obj, links, entries


def parse_links(data: bytes) -> LinkRead | LinkDamaged:
    """The link file data holds: LinkRead with every entry by its key, or LinkDamaged when data is not of the
    limn-pairs/1 shape. Never raises for any bytes."""
    loaded = _loaded(data)
    if loaded is None:
        return LinkDamaged(data)
    return LinkRead(loaded[2], data)


def link_value(file: LinkFile, key: PairKey) -> LinkValue:
    """What the link of the pair key is in file: linked with no file or no entry; the entry's value; unlinked with
    the error "damaged" or "unreadable" for a file of another shape or one that cannot be opened."""
    match file:
        case LinkMissing():
            return LinkValue(True, None, None, None)
        case LinkRead(entries=entries):
            entry = entries.get(key)
            if entry is None:
                return LinkValue(True, None, None, None)
            return LinkValue(entry.linked, None, entry.at, entry.by)
        case LinkDamaged():
            return LinkValue(False, "damaged", None, None)
        case LinkUnreadable():
            return LinkValue(False, "unreadable", None, None)


def _dump(obj: Mapping[str, object]) -> bytes:
    """obj as the file's bytes: one line of JSON ending in a newline, non-ASCII kept - unless a text of it is no
    Unicode (half a surrogate pair, which a JSON escape may name), when every such character is an escape."""
    try:
        return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
    except UnicodeEncodeError:
        return (json.dumps(obj) + "\n").encode("ascii")


def next_bytes(
    file: LinkFile,
    declared: Sequence[PairKey],
    key: PairKey,
    linked: bool,
    at: str,
    ts: float,
    by: Mapping[str, str],
) -> bytes | None:
    """The bytes of pairs.json after the pair key is switched to linked at `at` (ts) by `by` ({login, name}; other
    fields are not written), or None when nothing is to be written.

    None: a readable file (or none at all) that already says linked for key - an absent entry says linked - and a
    file that cannot be opened, which the caller refuses before it asks (503 pair_state_unreadable). A readable file
    keeps every byte's meaning but the one entry: its other fields stay, as do the other entries and top-level fields.
    A damaged file is replaced by one that names every declared pair - key with the value asked, every other one
    unlinked - so no pair comes back linked by the rule that an absent entry is linked."""
    person = {"login": by.get("login", ""), "name": by.get("name", "")}
    written: dict[str, object] = {"linked": linked, "at": at, "ts": ts, "by": person}
    match file:
        case LinkUnreadable():
            return None
        case LinkMissing():
            if linked:
                return None
            return _dump({"format": FORMAT, "links": {key: written}})
        case LinkRead(original=original):
            loaded = _loaded(original)
            if loaded is None or link_value(file, key).linked == linked:
                return None
            obj, links, _ = loaded
            old = links.get(key)
            links[key] = {**old, **written} if _is_object(old) else written
            return _dump(obj)
        case LinkDamaged():
            named: dict[str, object] = {pair: {"linked": False} for pair in declared}
            named[key] = written
            return _dump({"format": FORMAT, "links": named})
