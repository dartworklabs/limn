"""What the names of page folders and the bytes of builds.json say: which name is a build's and which build came before
another (previous_build), and a history whose every field is what it should be (parsed_builds, restored_last)."""

import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import TypeAlias, TypedDict, TypeGuard, get_args

from limn.builds.source_parse import REGISTRATION_DIGITS, names_registration
from limn.builds.values import FinishedState, Json, LatexError
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text, is_utf8
from limn.platform.values import is_finite_num, is_int

PAGES_DIR_RE = re.compile(r"pages(-\d{14}(-\d+)?)?")


class _NamedBuild(TypedDict):
    """What every entry of the history has (a base class, since Python 3.10 has no typing.Required)."""

    build: str


class BuildEntry(_NamedBuild, total=False):
    """One build that made new pages, by the name of its page folder. src_mtime and src_hash say what it was made from,
    absent or None when that is unknown; a true seeded marks an entry that startup made for pages the history did not name. An
    entry may hold fields of a newer version, which stay in it and are written back."""

    seq: int
    src_mtime: float | None
    src_hash: str | None
    finished_at: str | None
    seeded: object


class _EndedBuild(TypedDict):
    """How a build ended, before it is counted. started_at is as the build state had it."""

    state: FinishedState
    errors: list[LatexError]
    finished_at: str | None
    elapsed_s: float | None
    log_tail: str
    head: str | None
    pull: Json | None
    started_at: object


class LastBuild(_EndedBuild, total=False):
    """The last finished build, successful or not: what a restart restores of it. The history adds its number and the
    page folder it made, None for none."""

    seq: int
    build: str | None


class History(TypedDict):
    """builds.json with an index: the number of finished builds, the builds in the order they were made and by name, and
    the last result."""

    seq: int
    builds: list[BuildEntry]
    last: LastBuild | None
    by: dict[str, BuildEntry]


def valid_build_name(v: object) -> TypeGuard[str]:
    """Is v the name of a page directory (pages, pages-<14 digits>, pages-<14 digits>-<n>)? The only names a client may send back."""
    return isinstance(v, str) and PAGES_DIR_RE.fullmatch(v) is not None


def _build_order(name: str) -> tuple[str, int]:
    """Where page directory `name` falls in time: its 14-digit stamp, then its -<n> suffix as a number (0 without one),
    so pages-<t>-10 comes after pages-<t>-9. The legacy name pages comes before every stamped one."""
    stamp, _, n = name.removeprefix("pages").removeprefix("-").partition("-")
    return stamp, int(n) if n else 0


def previous_build(names: Iterable[str], current: str) -> str | None:
    """The page directory shown just before `current`: of names (a document folder's entries), the latest page
    directory name (valid_build_name) older than current, or None when there is none. Pure.

    commit_pages keeps current and the one it replaced, so this is that replaced build. A directory newer than current
    - an import that has published its folder and not yet moved pages.cur - is never the previous build. Names are
    ordered by _build_order, the order page_publication_service.new_build_name gives them."""
    if not valid_build_name(current):
        return None
    now = _build_order(current)
    older = [n for n in names if valid_build_name(n) and _build_order(n) < now]
    return max(older, key=_build_order) if older else None


_loads: Callable[[bytes | str], object] = json.loads


def _is_state(value: object) -> TypeGuard[FinishedState]:
    """Is value how a finished build ends?"""
    return value in get_args(FinishedState)


def _writable(value: object) -> bool:
    """Can value be written as JSON in UTF-8 again: no half of a surrogate pair and no NaN, at any depth?"""
    try:
        return is_utf8(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (ValueError, RecursionError):
        return False


def _is_name(value: object) -> bool:
    """Is value the name of a page folder, or null?"""
    return value is None or valid_build_name(value)


def _is_word(value: object) -> bool:
    """Is value a text, or null?"""
    return value is None or is_text(value)


def _is_measure(value: object) -> bool:
    """Is value a finite number, or null?"""
    return value is None or is_finite_num(value)


# What each field of an entry and of the last result holds; any other field is kept as long as it can be written.
_Fields: TypeAlias = Mapping[str, Callable[[object], bool]]
_ENTRY: _Fields = {
    "build": valid_build_name,
    "seq": is_int,
    "src_mtime": _is_measure,
    "src_hash": _is_word,
    "finished_at": _is_word,
}
_LAST: _Fields = {
    "state": _is_state,
    "errors": is_list,
    "finished_at": _is_word,
    "elapsed_s": _is_measure,
    "log_tail": is_text,
    "head": _is_word,
    "pull": lambda value: value is None or (is_object(value) and _writable(value)),
    "started_at": _is_word,
    "seq": is_int,
    "build": _is_name,
}
# The fields of a last result that a reader finds whatever was stored.
_NOTHING_KNOWN: dict[str, object] = {
    "finished_at": None,
    "elapsed_s": None,
    "log_tail": "",
    "head": None,
    "pull": None,
    "started_at": None,
}


def _kept(row: dict[str, object], fields: _Fields) -> dict[str, object]:
    """row without the fields that are not what fields says, or that no file can hold."""
    return {name: value for name, value in row.items() if is_utf8(name) and fields.get(name, _writable)(value)}


def _is_entry(kept: dict[str, object]) -> TypeGuard[BuildEntry]:
    """Does what _kept left of an entry name a build?"""
    return "build" in kept


def _is_last(kept: dict[str, object]) -> TypeGuard[LastBuild]:
    """Does what _kept left of the last result, over _NOTHING_KNOWN, say how it ended?"""
    return "state" in kept


def _entry(row: object) -> BuildEntry | None:
    """A stored row as an entry, without the fields that are wrong; None when it names no build."""
    kept = _kept(row, _ENTRY) if is_object(row) else {}
    return kept if _is_entry(kept) else None


def _last(row: object) -> LastBuild | None:
    """The stored last result without the fields and errors that are wrong; None when it does not say how it ended."""
    if not is_object(row):
        return None
    kept = _NOTHING_KNOWN | _kept({**row, "errors": _errors(row.get("errors"))}, _LAST)
    return kept if _is_last(kept) else None


def _errors(rows: object) -> list[LatexError]:
    """The stored errors that have words, and a line or none."""
    found: list[LatexError] = []
    for row in filter(is_object, rows if is_list(rows) else []):
        line, words = row.get("line"), row.get("msg")
        if is_text(words) and (line is None or is_int(line)):
            found.append({"line": line, "msg": words})
    return found


def parsed_builds(raw: bytes) -> History | None:
    """The history of builds.json's bytes. An entry or a last result loses the fields that cannot be right, and only
    those: a build stays in the history as long as it has a name. None if the bytes are not a JSON object (or not
    UTF-8)."""
    try:
        stored = _loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if not is_object(stored):
        return None
    seq, rows = stored.get("seq"), stored.get("builds")
    entries = [entry for entry in map(_entry, rows if is_list(rows) else []) if entry is not None]
    return {
        "seq": seq if is_int(seq) and seq >= 0 else 0,
        "builds": entries,
        "last": _last(stored.get("last")),
        "by": {entry["build"]: entry for entry in entries},
    }


def no_builds() -> History:
    """The history of a document that has never built: no seq, no builds, no last result, an empty index."""
    return {"seq": 0, "builds": [], "last": None, "by": {}}


def restored_last(last: LastBuild, seq: int) -> Json:
    """The build state that the last result of a history with this sequence leaves after a restart."""
    state, errors, elapsed = last["state"], last["errors"][:5], last["elapsed_s"]
    finished, head, pull = last["finished_at"], last["head"], last["pull"]
    return {
        "state": state,
        "errors": errors,
        "log_tail": last["log_tail"],
        "started_at": last["started_at"],
        "finished_at": finished,
        "last_s": elapsed,
        "elapsed_s": elapsed,
        "head": head,
        "pull": pull,
        "last": {
            "state": state,
            "errors": errors,
            "finished_at": finished,
            "seq": seq,
            "head": head,
            "pull": pull,
        },
    }


def publication_matches(history: History, current: str, fingerprint: str) -> bool:
    """Match the recorded source of the published folder even if a later attempt failed.

    Exclude seeded entries, whose fingerprint can be inferred from the checkout at startup rather than the build.
    """
    return _published_hash(history, current) == fingerprint


def _published_hash(history: History, current: str) -> str | None:
    """The src_hash the build of folder current recorded, or None without one or when startup only inferred it."""
    entry = history["by"].get(current)
    return entry.get("src_hash") if entry is not None and not entry.get("seeded") else None


def content_entries(history: History) -> dict[str, BuildEntry]:
    """The history's builds by name, each src_hash cut to the digits that binding leaves alone: builds of the same
    content compare equal whichever registration they are bound to, and beside one from before the binding."""
    found: dict[str, BuildEntry] = {}
    for name, entry in history["by"].items():
        digest = entry.get("src_hash")
        found[name] = {**entry, "src_hash": None if digest is None else digest[REGISTRATION_DIGITS:]}
    return found


def published_for(history: History, current: str, registration: bytes) -> bool:
    """Whether the build that published folder current recorded this registration, whatever the source holds now."""
    return names_registration(_published_hash(history, current), registration)


def restated_builds(history: History, name: str, fingerprint: str) -> list[BuildEntry]:
    """The history's builds with fingerprint in build `name`, which was proved to be made from it: an entry startup only
    guessed at becomes a recorded one. Builds that hold the digest it replaces get it too, so builds of one manuscript
    still compare equal."""
    entries = history["builds"]
    replaced = {entry.get("src_hash") for entry in entries if entry["build"] == name} - {None}
    found: list[BuildEntry] = []
    for entry in entries:
        restated: BuildEntry = {**entry, "src_hash": fingerprint}
        if entry["build"] == name:
            restated.pop("seeded", None)
        found.append(restated if entry["build"] == name or entry.get("src_hash") in replaced else entry)
    return found
