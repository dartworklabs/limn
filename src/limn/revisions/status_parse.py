"""The stored status of a finished comparison: the text of a cache folder's status.json as a comparison that is ready,
one that failed, or none. Pure."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, TypeAlias, TypeGuard

from limn.platform.text import is_text

# The engines a comparison may be made with. LuaLaTeX is none: it runs the manuscript's Lua (docs/adr/0118).
ComparisonEngine: TypeAlias = Literal["pdflatex", "xelatex"]


@dataclass(frozen=True)
class IdleComparison:
    """No usable comparison of a spec in the cache - never built, expired, or an entry that is corrupt, oversized, a
    symlink, not finished, or "ready" without a sane PDF. Answered as state "idle"."""


@dataclass(frozen=True)
class ReadyComparison:
    """A finished comparison whose PDF is in the cache: what its build warned of, and the engine that set it."""

    warnings: tuple[str, ...]
    engine: ComparisonEngine


@dataclass(frozen=True)
class FailedComparison:
    """A finished comparison that failed: the failure's text and its API reason (compile_failed, timeout, build_failed,
    ...), None when the file has none."""

    message: str | None
    reason: str | None


CachedComparison: TypeAlias = IdleComparison | ReadyComparison | FailedComparison

_loads: Callable[[str], object] = json.loads


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    """A JSON object, as json makes one."""
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    """A JSON list."""
    return isinstance(value, list)


def parse_stored_status(text: str) -> CachedComparison:
    """text as a finished comparison. A field that is not there is empty; one that no job of this server can have
    written - warnings that are no list of texts, a message or a reason that is no text, half a surrogate pair in any of
    them - makes the whole file none, so that the comparison is made again instead of answered with it."""
    try:
        stored = _loads(text)
    except (ValueError, RecursionError):
        return IdleComparison()
    if not _is_object(stored):
        return IdleComparison()
    if stored.get("state") == "ready":
        listed = stored.get("warnings", [])
        if _is_list(listed):
            warnings = tuple(filter(is_text, listed))
            if len(warnings) == len(listed):
                return ReadyComparison(warnings, "xelatex" if stored.get("engine") == "xelatex" else "pdflatex")
    if stored.get("state") == "error":
        message, reason = stored.get("error"), stored.get("reason")
        if (message is None or is_text(message)) and (reason is None or is_text(reason)):
            return FailedComparison(message, reason)
    return IdleComparison()
