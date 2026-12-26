"""Whether a pin's mark may no longer match the PDF on screen (`est`), judged by build identity: the build the pin was
placed on (pdf_build) against the current one, and whether the two came from the same manuscript. The wall clock is never
read; the facts arrive as an EstContext from the build owner."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeAlias

from limn.platform.values import is_finite_num

# One stored pin record as JSON gives it (estimation still reads the record).
Row: TypeAlias = Mapping[str, Any]


#
# A mark is fixed to frac (the ratio relative to the page) at the moment the pin was placed. If those coordinates might
# no longer match the PDF currently on screen, it's "estimated" (dashed). The judgment is made by build identity:
# estimated if the build the pin was placed on screen with (pdf_build) differs from the current build and the two
# builds' manuscript fingerprints differ. Also estimated if anchor line matching moved or lost the pin. The wall clock
# is never used - browser timezone, a note-only edited_at, and a pin placed on a stale PDF were all wrong across the
# board.


def epoch(s: object) -> float | None:
    """A stored time -> epoch seconds, or None when s is not a readable time.

    Accepts 'YYYY-MM-DD HH:MM:SS' (server local time, the shape now_str writes) and ISO 8601 with an offset. A time
    without an offset is read in this process's local time zone - it was written by this server, on this machine.
    Platform conversion bounds and non-finite results are unreadable times, returned as None."""
    if not isinstance(s, str) or not s.strip():
        return None
    try:
        dt = datetime.fromisoformat(s.strip().replace(" ", "T", 1))
        if dt.tzinfo is None:
            dt = dt.astimezone()  # this value was written in server local time - read back on the same machine
        result = dt.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return result if is_finite_num(result) else None


def pin_build(r: Row) -> str | None:
    """The name of the build a pin's coordinates belong to, or None for a pin that never recorded one. frac_build is
    the field name older records carry, with the same meaning; pdf_build wins when both are set."""
    for k in ("pdf_build", "frac_build"):
        v = r.get(k)
        if isinstance(v, str) and v:
            return v
    return None


@dataclass(frozen=True)
class EstContext:
    """What estimation needs to know about one document's builds, read once per request (limn.pins.location.lookup.est_context).

    cur is the build on screen; exact_builds names builds sharing its source, already interpreted by the provider;
    built_at is when the current build finished and built_src_mtime the manuscript's
    mtime when it started (both epoch seconds, None when unknown)."""

    cur: str
    exact_builds: frozenset[str]
    built_at: float | None
    built_src_mtime: float | None


def legacy_est(r: Row, ctx: EstContext) -> bool:
    """Fallback for a legacy pin without pdf_build, in epoch seconds: estimated if the pin was placed before the
    current PDF, and the manuscript that produced the current PDF (src_mtime at start) changed after the pin.

    The only reference time is when it was placed (at): edited_at would turn estimation off just for editing the
    note. An edit that re-places frac (loc) records pdf_build, so such a pin never reaches this rule."""
    ba, pa = ctx.built_at, epoch(r.get("at"))
    if ba is None or pa is None or pa >= ba:
        return False
    return ctx.built_src_mtime is not None and ctx.built_src_mtime > pa


def pin_est(r: Row, ctx: EstContext) -> bool:
    """Is pin r's mark only an estimate on the current PDF? True when its anchor moved or was lost (stale, or a sync
    other than "ok"); otherwise by build identity (pdf_build against ctx.cur and ctx.exact_builds), or legacy_est for a pin
    that recorded no build."""
    sync = r.get("sync")
    if r.get("stale") or (isinstance(sync, str) and sync != "ok"):
        return True  # moved +-N / lost - the anchor shifted or was lost
    b = pin_build(r)
    if b is None:
        return legacy_est(r, ctx)
    if b == ctx.cur:
        return False
    return b not in ctx.exact_builds
