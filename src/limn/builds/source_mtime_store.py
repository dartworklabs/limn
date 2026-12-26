"""When a document's manuscript was last saved: the measurement, the memo that a poll reads, the watch that keeps the memo
fresh, and the baseline a build records (docs/handbook/build-sync.md §원고 변화 감지)."""

import contextlib
from pathlib import Path

from limn.builds.build_inputs_queries import NO_INPUTS, build_inputs
from limn.builds.document_store import BuildDoc
from limn.builds.source_list_queries import (
    SRC_MTIME_EXTS,
    TYPST_EXTS,
    KeptFolders,
    SourceListing,
    iter_sources,
    list_sources,
    set_apart,
)
from limn.platform.files import atomic_write
from limn.platform.values import is_num

SRC_MEMO_S = 2.0  # seconds a measured manuscript mtime answers the reads that follow it (src_mtime)
# The manuscript watch (watch_src_mtime, limn.builds.service.BuildRequests.watch_sources). The reasons for the three
# values are in docs/handbook/build-sync.md §원고 변화 감지.
SRC_WATCH_EVERY_S = 1.0  # between the starts of two rounds: how much later than before an edit shows, as a rule
SRC_WATCH_ASKED_S = 15.0  # a document no summary asked about for this long is let go: three polls of one viewer
SRC_WATCH_TRUST_S = 10.0  # a summary answers the watch's value this long after the watch finished it: two polls
NEVER = float("-inf")  # asked-at and watched-at of a document nobody asked about, or the watch does not keep


def expire_src_mtime(D: BuildDoc) -> None:
    """Drop D's 2 second src_mtime memo, so the next read measures now, and make any measurement still in flight drop its
    answer instead of storing it (it was measured against the old build): the epoch counts expiries. A build that puts
    new pages on screen calls this right after it swaps the page pointer, because which recorder file the manuscript is
    measured against has just changed. What the manuscript watch measured is forgotten with it (D.mcache_watched), so
    the first summary after the swap does not answer a value from before it (shown_src_mtime)."""
    with D.mcache_lock:
        D.mcache_epoch += 1
        D.mcache[2] = 0.0
        D.mcache_watched = NEVER


def src_mtime(D: BuildDoc, state_dir: Path, force: bool = False, build: str | None = None) -> float:
    """Max mtime over manuscript/figure extensions under D.src (2-second memo in D.mcache). Build artifacts and the main PDF are excluded (iter_sources).
    A document not built from source measures its main file alone.

    The files another document owns are left out (D.apart) unless build `build` - the one on screen when it is
    None - read them (build_inputs). The memo is keyed by that build as the caller named it, so a read of it is a lock and
    a comparison: the page pointer and the recorder file are looked at only when the memo misses. A build that swaps
    the page pointer expires the memo at once (expire_src_mtime); a measurement that began before that expiry still
    returns what it measured but does not store it, so the first read after the swap is made against the new build. A
    document that sets nothing apart has one answer whatever the build, and one memo key.

    D.build, which the build populates via rsync, is normally under the state folder (i.e. outside D.src), but
    it is also excluded by name so that even the rare layout with the state directory inside the manuscript
    tree doesn't false-positive "manuscript changed" from build artifacts. D.src is included in the memo
    key so that if the manuscript path changes within the same process (tests, or a rare reconfiguration),
    the old path's value is never mistakenly returned for the new path.

    force=True skips the memo and measures now - if write_built_src_mtime() used the 2-second memo value
    as-is when recording the build-start mtime, then editing the manuscript within 2 seconds of the memo
    being filled and immediately rebuilding would wrongly record the pre-edit mtime as "the build start time".

    One measurement of a document runs at a time (D.mcache_measuring). A read that misses the memo waits for the
    measurement under way and then looks at the memo again, so of several misses only one walks the tree; a forced
    read waits too and then always measures. Without that order a measurement that walked the tree before an edit
    could store its answer after one that walked it later, and the memo would go back to the older manuscript.
    The memo and its leaf lock (D.mcache_lock) belong to D; the walk runs outside the leaf lock. While the measurement
    lock is held nothing is taken but leaf locks of D itself (the memo's, the recorder-file memo's): never a build
    lock, a history lock or another document's."""
    key = (str(D.src), None if D.apart.empty else build)
    if not force:
        hit = _memo_hit(D, key)
        if hit is not None:
            return hit
    with D.mcache_measuring:
        if not force:  # whoever held the lock may just have measured what this caller came for
            hit = _memo_hit(D, key)
            if hit is not None:
                return hit
        return _measure(D, state_dir, key, build)


def _memo_hit(D: BuildDoc, key: tuple[str, str | None], watch_now: float | None = None) -> float | None:
    """The value D's src_mtime memo holds under `key` when it may still be answered, else None: it was measured less
    than SRC_MEMO_S seconds ago, or - for a caller that takes the manuscript watch's word and passes watch_now, the
    reading of D's steady clock - the watch finished a measurement of D less than SRC_WATCH_TRUST_S seconds before
    watch_now and no page swap has come since. Takes D.mcache_lock for the look; asks the file system nothing."""
    with D.mcache_lock:
        held, val, measured = D.mcache
        if held != key or not is_num(val) or not is_num(measured):
            return None
        if D.mcache_clock.wall() - measured < SRC_MEMO_S:
            return val
        if watch_now is not None and watch_now - D.mcache_watched < SRC_WATCH_TRUST_S:
            return val
    return None


def _measure(
    D: BuildDoc,
    state_dir: Path,
    key: tuple[str, str | None],
    build: str | None,
    by_watch: bool = False,
    listing: SourceListing | None = None,
) -> float:
    """Measure D's manuscript mtime now, as build `build` saw the manuscript (the one on screen when None), store it in
    the memo under `key` and return it. The caller holds D.mcache_measuring, so no other measurement of D is under
    way. A measurement that an expiry cut across (expire_src_mtime) is returned but not stored: it was made against
    the build that has just left the screen. A document not built from source measures its main file alone; a tree
    that cannot be read measures as 0.0. by_watch marks a measurement of the manuscript watch: when it is stored,
    D.mcache_watched is set to now in the same step, so a value is never marked as the watch's without being in the
    memo. listing, a walk of D's build root already made, takes the place of the walk."""
    with D.mcache_lock:
        epoch = D.mcache_epoch
    reads = build_inputs(D, build) if D.builds_from_source else NO_INPUTS
    newest = _newest_source(D, state_dir, reads) if listing is None else listing.newest(D, reads)
    with D.mcache_lock:
        if D.mcache_epoch == epoch:  # not measured across an expiry: the answer is still about the build on screen
            D.mcache[0], D.mcache[1], D.mcache[2] = key, newest, D.mcache_clock.wall()
            if by_watch:
                D.mcache_watched = D.mcache_clock.steady()
    return newest


def _newest_source(D: BuildDoc, state_dir: Path, reads: frozenset[str]) -> float:
    """The newest mtime of D's manuscript under D.src as a build that read `reads` sees it (iter_sources): of the files
    another document owns, only those of reads count. A document not built from source measures its main file alone;
    a file or tree that cannot be read counts as 0.0."""
    newest = 0.0
    if not D.builds_from_source:  # not built from a tree: that one file is the manuscript
        with contextlib.suppress(OSError):
            newest = D.main.stat().st_mtime
        return newest
    for _rel, e in iter_sources(D, D.src, state_dir, reads):
        with contextlib.suppress(OSError):
            newest = max(newest, e.stat().st_mtime)
    return newest


def src_mtime_reading_none_apart(D: BuildDoc, state_dir: Path) -> tuple[float, dict[str, float]]:
    """src_mtime measured now as if the build had read none of the files another document owns (D.apart), and the mtime
    of each of those files by its path below the build root ('a/b.tex'): what a build starts its baseline from before
    latexmk has said which of them it read. The build then adds those it read - with the mtimes of the scan of its copy
    (newest_read_apart), or with these when the copy could not be scanned. Starting from the build on screen instead
    would keep in the baseline a file that build read and the new one no longer reads, newer than every file of the new
    list, and an edit made before that file's mtime would not show. Neither read from nor stored in the memo: it is no
    build's manuscript. For a document that sets nothing apart it is src_mtime(force=True) and no file."""
    if D.apart.empty or not D.builds_from_source:
        return src_mtime(D, state_dir, force=True), {}
    newest = 0.0
    apart: dict[str, float] = {}
    for rel, e in iter_sources(D, D.src, state_dir, NO_INPUTS, keep_apart=True):
        try:
            mtime = e.stat().st_mtime
        except OSError:
            continue
        if set_apart(D.apart, tuple(rel.split("/")), NO_INPUTS):
            apart[rel] = mtime
        else:
            newest = max(newest, mtime)
    return newest, apart


def shown_src_mtime(D: BuildDoc, state_dir: Path) -> float:
    """D's manuscript mtime for a document summary - what a poll reports - measured against the build on screen.

    For a document built from source this notes that a summary asked (D.mcache_asked), which is what makes the
    manuscript watch measure D (watch_src_mtime). While the watch keeps D - it finished a measurement less than
    SRC_WATCH_TRUST_S seconds ago, no page swap since, and the memo still holds a value for the build on screen - the
    memo's value is the answer and the file system is not asked: it is the latest measurement stored, the watch's or a
    later one. Otherwise, and for every other document, this is src_mtime(D, state_dir): the 2 second memo, else a
    measurement by the caller. So the watch makes the answer cheap and never is what makes it right: without it, or
    behind a watch that has fallen more than the limit behind, a summary measures as it always did.

    A build's baseline and a pick's staleness do not come through here (src_mtime with force, source_newer): they
    do not take a value that may be seconds old."""
    if not D.builds_from_source:
        return src_mtime(D, state_dir)
    now = D.mcache_clock.steady()
    with D.mcache_lock:
        D.mcache_asked = now
    hit = _memo_hit(D, (str(D.src), None), now)
    return src_mtime(D, state_dir) if hit is None else hit


class WatchRound:
    """One round of the manuscript watch over the files: its walks by build root and suffixes, so that the documents of
    one root share a walk (20 documents of a repository would else walk it 20 times a second), each made with what the
    rounds before read of its folders (KeptFolders)."""

    def __init__(self, folders: KeptFolders) -> None:
        """The round begins."""
        folders.next_round()
        self.folders: KeptFolders = folders
        self.listings: dict[tuple[Path, tuple[str, ...]], SourceListing] = {}

    def listing(self, D: BuildDoc, state_dir: Path) -> tuple[SourceListing, bool]:
        """The walk of D's build root for documents of its kind, and whether it was made just now."""
        extensions = TYPST_EXTS if D.uses_typst else SRC_MTIME_EXTS
        known = self.listings.get((D.src, extensions))
        if known is not None:
            return known, False
        made = list_sources(D.src, state_dir, D.mcache_clock.wall(), extensions, self.folders)
        self.listings[D.src, extensions] = made
        return made, True


def watch_src_mtime(D: BuildDoc, state_dir: Path, watch: WatchRound | None = None) -> bool:
    """The manuscript watch's turn for D: measure its manuscript mtime against the build on screen and keep it for
    the summaries (shown_src_mtime). True when it measured.

    Nothing is measured, and the file system is not asked, for a document no summary asked about in the last
    SRC_WATCH_ASKED_S seconds, which is let go - what the watch kept of it is forgotten, so that no summary answers a
    value nobody is refreshing; and for one another thread is measuring right now, which fills the memo itself (the
    watch does not wait: the other documents are due). A document not built from source is never asked about
    (shown_src_mtime does not note it), so the watch has no turn for it. The watch only reads: folder listings,
    stats, and the recorder file of the build on screen.

    watch, the round this turn belongs to, has the walks of LaTeX and Typst documents (WatchRound). One that began before
    D was last measured is not used: it would put an older manuscript in the memo. What was measured then is the watch's
    answer when it is about the build on screen; a pick's, about the build it was made on, is none, and D gets a walk of
    its own. A HWP or Word document is one file and its fonts, looked at without a walk."""
    with D.mcache_lock:
        if D.mcache_clock.steady() - D.mcache_asked >= SRC_WATCH_ASKED_S:
            D.mcache_watched = NEVER
            return False
    key = (str(D.src), None)
    if not D.mcache_measuring.acquire(blocking=False):
        return False
    try:
        listing: SourceListing | None = None
        if watch is not None and not D.numbers_paragraphs:
            listing, fresh = watch.listing(D, state_dir)
            with D.mcache_lock:
                held, _value, measured = D.mcache
                if not fresh and is_num(measured) and listing.began <= measured <= D.mcache_clock.wall():
                    if held == key:
                        # The watch keeps it from when it was measured, not from now: this round may be a long one.
                        D.mcache_watched = D.mcache_clock.steady() - (D.mcache_clock.wall() - measured)
                        return True
                    listing = None
        _measure(D, state_dir, key, None, by_watch=True, listing=listing)
    finally:
        D.mcache_measuring.release()
    return True


def write_built_src_mtime(D: BuildDoc, state_dir: Path, value: float | None = None) -> None:
    """If value is omitted, measures the current src_mtime(force=True) and records it (skipping the 2-second memo).

    The caller (run_tracked) passes the mtime of "the manuscript this build actually compiled" - after
    the pull with --git-pull (a fast-forward can bump the .tex mtime), otherwise the value measured right
    before the copy. This function is only called to commit that value when the build finished ok|ok_errors -
    a failed build still shows the old PDF on screen, so the "manuscript modified" badge must not turn off."""
    try:
        v = src_mtime(D, state_dir, force=True) if value is None else value
        atomic_write(D.dir / "built_src_mtime.txt", "%f" % v)
    except OSError:
        pass
