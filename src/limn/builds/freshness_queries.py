"""Is the PDF of a build older than its manuscript: by the contents that a judge compares, else by the times, measured now for
a pick and as the manuscript watch keeps it for a summary."""

from collections.abc import Callable
from pathlib import Path
from typing import TypeAlias

from limn.builds.build_history_store import load_builds
from limn.builds.document_store import BuildDoc, cur_pages, cur_pdf, pages_dir_for, read_built_src_mtime
from limn.builds.source_mtime_store import SRC_MEMO_S, SRC_WATCH_TRUST_S, src_mtime
from limn.runtime.documents import GivenVerdict


def build_ref_mtime(D: BuildDoc, name: str, shown: Path | None = None) -> float | None:
    """The manuscript src_mtime at the time that build started (looked up via build history -> built_src_mtime.txt -> PDF timestamp, in that order).

    shown is the page directory on screen when the caller has already read it (cur_pages) and `name` is its name:
    the page pointer is then not read again, neither to learn whether `name` is the build on screen nor to find its
    PDF."""
    entry = load_builds(D)["by"].get(name)
    recorded = None if entry is None else entry.get("src_mtime")
    if recorded is not None:
        return float(recorded)
    if shown is not None or name == cur_pages(D).name:
        v = read_built_src_mtime(D)
        if v is not None:
            return v
    try:
        return cur_pdf(D, shown if shown is not None else pages_dir_for(D, name)).stat().st_mtime
    except OSError:
        return None


MTIME_NOISE_S = 0.001  # built_src_mtime.txt keeps a baseline to the microsecond, and a float may round


def _edited_after(mtime: float, ref: float | None) -> float:
    """Seconds between a build's baseline ref and a manuscript mtime saved after it; 0.0 for the version the build
    compiled (within MTIME_NOISE_S), for an older one and without a baseline. Two saves may lie a fraction of a second
    apart, and a build that copied the first lacks the second: any later mtime is an edit."""
    return mtime - ref if ref is not None and mtime - ref > MTIME_NOISE_S else 0.0


def source_newer(D: BuildDoc, state_dir: Path, name: str | None = None) -> float:
    """If the manuscript is newer than that build (default: the build currently on screen), returns the difference in seconds; otherwise 0.0.

    If the screen shows a stale PDF, the dragged spot and the source text drift apart. Yet the text path
    can still find a similar-looking paragraph and just barely clear the warning threshold (0.3) - in one
    observed case, selecting the Nomenclature returned the introduction's contribution list at 0.32 with no
    warning. A score alone can't filter that out, so the fact itself is surfaced instead. The comparison
    baseline is "src_mtime at the moment the build started" - this also catches files edited mid-build, and
    src_mtime already excludes diff/, which isn't part of the build (the old implementation looked at every
    *.tex plus the PDF timestamp). state_dir is skipped when the manuscript is scanned (see iter_sources). The
    manuscript is measured as that build saw it: the figure-set files that build read count (build_inputs)."""
    ref = build_ref_mtime(D, name or cur_pages(D).name)
    if ref is None:
        return 0.0
    return _edited_after(src_mtime(D, state_dir, build=name), ref)


def shown_source_newer(D: BuildDoc, pages: Path, mtime: float) -> float:
    """source_newer for a summary, which has already read which page directory D has on screen (pages, from cur_pages)
    and D's manuscript mtime (mtime, from shown_src_mtime): how many seconds that mtime is newer than that build,
    else 0.0. The page pointer is not read again (build_ref_mtime with shown) and neither is the manuscript's mtime:
    the staleness a summary reports is judged on the very value it reports as src_mtime. Read a second time, the
    mtime could be another measurement - the manuscript watch stores one every second - and one answer would say
    "not modified since" beside a stale build, or the reverse."""
    return _edited_after(mtime, build_ref_mtime(D, pages.name, pages))


Judge: TypeAlias = Callable[[BuildDoc, Path], bool | None]
"""Does the manuscript differ from what the build of a page folder read (limn.builds.page_validity.outdated)? None when
that build does not say what it read; times decide then."""


def by_times_alone(_doc: BuildDoc, _pages: Path) -> bool | None:
    """The Judge of queries that were given none."""
    return None


def is_outdated(D: BuildDoc, state_dir: Path, pages: Path, judge: Judge) -> bool:
    """Is the PDF of page folder `pages` of D older than its manuscript? Measured now, for a pick."""
    found = judge(D, pages)
    return source_newer(D, state_dir, pages.name) > 0 if found is None else found


def _verdict(D: BuildDoc, pages: Path) -> GivenVerdict | None:
    """The kept verdict on `pages` while a summary may answer it: as long as a kept mtime (_memo_hit)."""
    given = D.freshness.given(pages.name)
    if given is None:
        return None
    trust = SRC_WATCH_TRUST_S if given.by_watch else SRC_MEMO_S
    return given if D.mcache_clock.steady() - given.at < trust else None


def _judge_shown(D: BuildDoc, pages: Path, judge: Judge, by_watch: bool) -> bool | None:
    """Judge the build on screen and keep the answer for the summaries. The caller holds D.mcache_measuring. While a
    build of D runs, the answer given before it stands: the build is about to replace it, and the copy is in motion."""
    given = D.freshness.given(pages.name)
    if given is not None and D.lock.locked():
        return given.outdated
    epoch = D.freshness.epoch
    found = judge(D, pages)
    D.freshness.give(pages.name, found, D.mcache_clock.steady(), by_watch, epoch)
    return found


def shown_outdated(D: BuildDoc, pages: Path, mtime: float, judge: Judge) -> bool:
    """is_outdated for a summary, which has read which pages are on screen and the manuscript's mtime: the answer the
    manuscript watch keeps or one given in the last seconds, else measured now."""
    given = _verdict(D, pages)
    if given is None:
        with D.mcache_measuring:
            given = _verdict(D, pages)  # whoever held the lock may just have judged it
            found = _judge_shown(D, pages, judge, by_watch=False) if given is None else given.outdated
    else:
        found = given.outdated
    return shown_source_newer(D, pages, mtime) > 0 if found is None else found


def watch_outdated(D: BuildDoc, judge: Judge) -> None:
    """The manuscript watch's turn for D once its mtime was measured (watch_src_mtime)."""
    if not D.mcache_measuring.acquire(blocking=False):
        return
    try:
        _judge_shown(D, cur_pages(D), judge, by_watch=True)
    finally:
        D.mcache_measuring.release()
