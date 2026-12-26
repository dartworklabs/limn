"""What the names of page folders and the bytes of builds.json say: which name is a build's and which build came before
another (previous_build), and a history whose fields and entries can be trusted (parsed_builds, restored_last)."""

import json
import re
from collections.abc import Iterable
from typing import Any, TypeGuard, get_args

from limn.builds.values import FinishedState, Json, LatexError
from limn.platform.values import is_finite_num, is_int, is_num

PAGES_DIR_RE = re.compile(r"pages(-\d{14}(-\d+)?)?")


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


def _empty_builds() -> dict[str, Any]:
    """The history of a document that has never built: no seq, no builds, no last result."""
    return {"seq": 0, "builds": [], "last": None}


def _valid_build_entry(b: object) -> bool:
    """Is b a history entry the server can trust (a page-directory name, a numeric or absent src_mtime, a string or absent hash)?"""
    return (
        isinstance(b, dict)
        and valid_build_name(b.get("build"))
        and (b.get("src_mtime") is None or is_num(b.get("src_mtime")))
        and (b.get("src_hash") is None or isinstance(b.get("src_hash"), str))
    )


def parsed_builds(raw: bytes) -> Json | None:
    """{seq, builds, last, by} from builds.json's bytes, dropping fields and entries the server cannot trust; None if
    the bytes are not a JSON object (or not UTF-8)."""
    try:
        d = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        d = None
    out = _empty_builds()
    if isinstance(d, dict):
        if is_int(d.get("seq")) and d["seq"] >= 0:
            out["seq"] = d["seq"]
        if isinstance(d.get("builds"), list):
            out["builds"] = [b for b in d["builds"] if _valid_build_entry(b)]
        if isinstance(d.get("last"), dict):
            out["last"] = d["last"]
    else:
        return None
    out["by"] = {b["build"]: b for b in out["builds"]}
    return out


def no_builds() -> Json:
    """The empty history, as load_builds and _history_for_write give it: no seq, no builds, no last, an empty index."""
    return dict(_empty_builds(), by={})


def restored_last(last: object, seq: int) -> Json | None:
    """Parse a persisted terminal build into display state, discarding malformed fields from a damaged history file.

    A missing or unknown state has no result to restore. The sequence remains the history's validated sequence even
    when individual display fields are unusable; a bad field must not prevent the server from starting.
    """
    if not isinstance(last, dict) or last.get("state") not in get_args(FinishedState):
        return None
    state = last["state"]
    saved_errors = last.get("errors")
    errors: list[LatexError] = []
    if isinstance(saved_errors, list):
        errors = [
            error
            for error in saved_errors
            if isinstance(error, dict)
            and isinstance(error.get("msg"), str)
            and (error.get("line") is None or is_int(error.get("line")))
        ][:5]
    log = last.get("log_tail")
    started = last.get("started_at")
    finished = last.get("finished_at")
    elapsed = last.get("elapsed_s")
    head = last.get("head")
    pull = last.get("pull")
    started = started if isinstance(started, str) else None
    finished = finished if isinstance(finished, str) else None
    elapsed = elapsed if is_finite_num(elapsed) else None
    head = head if isinstance(head, str) else None
    pull = pull if isinstance(pull, dict) else None
    return {
        "state": state,
        "errors": errors,
        "log_tail": log if isinstance(log, str) else "",
        "started_at": started,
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
