"""The open pin that results when its manuscript was edited (resync): its lines followed through the edit
(followed_lines.follow_by_diff), else by its anchor (anchor_search.find_anchor), else lost."""

from collections.abc import Callable, Mapping, Sequence
from typing import Literal

from limn.pins.location.anchor_search import Found, anchor_text, find_anchor, no_weights
from limn.pins.location.followed_lines import follow_by_diff, reflowed
from limn.pins.location.line_anchors import anchor_holds, anchor_of, anchor_stands, comment_marker
from limn.pins.location.line_diff import SETTLE_CELLS, EarlierCount, Passage, Previous
from limn.pins.location.tex_lines import norm
from limn.pins.location.tex_words import TokenWeights
from limn.pins.model import LineSpan, OpenPin, Record
from limn.pins.suggestion import suggestion_of
from limn.pins.thread import rev_after
from limn.platform.paragraph_parts import holds_paragraphs


def _applied(text: str, nlines: Sequence[str], span: LineSpan, prev: Previous) -> tuple[int, int] | None:
    """Where the suggested text of a pin at span stands in the file as read now (nlines, norm()-ed) once the edit was
    made as it was suggested, as a 1-based range; None when it does not say. prev is the version the pin was last
    matched on, with its lines at span.

    The author wrote these lines to stand in the place of the pin's, so where they stand whole is the pin's place
    however few words they share with the lines they replaced. That holds only of a text that this edit put in. It must
    stand at one place, as it is or wrapped anew (reflowed), between the nearest lines the diff paired above and below
    the range; where else the file says it - a heading or a table's cell often does - tells nothing. No line of the range
    may be paired with one beside it, also where the file says that line elsewhere too, as cells of a table do: then the
    text was written next to the pin's lines, not for them. And where
    prev says the text already - in the middle of a line or over other lines too - it must be all that stands between
    those two: the pin's lines may hold it, and parting or filling them leaves it on lines of its own beside the rest of
    them. What is not told here the diff judges. An empty text deletes the lines and leaves nothing to follow."""
    block = [norm(line) for line in text.split("\n")]
    joined = " ".join(block)
    if not any(block) or joined not in prev.passage_now:
        return None
    pairs = prev.diff.pairs
    above = max((pair for pair in pairs[: span.lo - 1] if pair is not None), default=-1)
    below = min((pair for pair in pairs[span.hi :] if pair is not None), default=len(nlines))
    between = nlines[above + 1 : below]
    place = _standing(block, between) or reflowed(block, Passage(between))
    if place is None or place == "ambiguous":
        return None
    first, last = above + place[0], above + place[1]
    beside = any((pair := pairs[i]) is not None and not first <= pair <= last for i in range(span.lo - 1, span.hi))
    alone = not any(nlines[above + 1 : first]) and not any(nlines[last + 1 : below])
    return (first + 1, last + 1) if not beside and (alone or joined not in prev.passage) else None


def _standing(block: Sequence[str], nlines: Sequence[str]) -> tuple[int, int] | Literal["ambiguous"] | None:
    """The 1-based range of nlines where the block (norm()-ed lines) stands whole, line by line; None when nowhere,
    "ambiguous" when at several places or when telling would take over SETTLE_CELLS comparisons."""
    size = len(block)
    starts = [start for start in range(len(nlines) - size + 1) if nlines[start] == block[0]]
    if len(starts) * size > SETTLE_CELLS:
        return "ambiguous"
    places = [start for start in starts if all(nlines[start + i] == line for i, line in enumerate(block))]
    if len(places) > 1:
        return "ambiguous"
    return (places[0] + 1, places[0] + size) if places else None


def _recounted(
    pin: OpenPin,
    span: LineSpan,
    anchor: Mapping[str, object],
    lines: Sequence[str],
    nlines: Sequence[str],
    path: str,
    earlier: EarlierCount,
) -> OpenPin | None:
    """The pin with today's numbers when it holds an earlier release's: the file is the version it was synced at, its
    anchor does not stand at lo..hi by today's count and does by the earlier one. None otherwise, for a lost pin too.

    The text did not move, so sync stays as it was: the mark is as exact as before. rev grows when the range has other
    numbers, as for any change of them. A pin whose anchor stands at lo..hi by both counts (the file repeats those
    lines exactly as far apart as the counts differ) cannot be told from one numbered today and is left alone."""
    if not earlier.lines or pin.core.stale or anchor_stands(anchor, span.lo, span.hi, nlines):
        return None
    if not anchor_stands(anchor, span.lo, span.hi, earlier.nlines) or span.hi > len(earlier.lines):
        return None
    out = dict(pin.record)
    lo, hi = earlier.today(span.lo, span.hi)
    out["lo"], out["hi"] = lo, hi
    out["anchor"] = anchor_of(lines, lo, hi, comment_marker(path)) or anchor
    if (lo, hi) != (span.lo, span.hi):
        out["rev"] = rev_after(pin.core.rev)
    return OpenPin.from_record(out)


def resync(
    pin: OpenPin,
    span: LineSpan,
    lines: Sequence[str],
    nlines: Sequence[str],
    mtime: float,
    path: str,
    prev: Previous | None = None,
    weigh: Callable[[str], TokenWeights] = no_weights,
    earlier: EarlierCount | None = None,
    *,
    rel: str | None = None,
    renamed: bool = False,
    stood: Previous | None = None,
) -> OpenPin | None:
    """Open line pin `pin`, placed at span (its core.place), re-matched against its file as read now - the file at
    path (where the pin's file is found today, ADR-0006), its lines, their normalised form nlines and its mtime.
    Returns the pin re-matched (its record keeps the stored field order, new fields last) or None when nothing
    changes. A synced_at that is missing or null counts as 0 (never synced).

    - A legacy pin saved without an anchor gets one from its current lines, once (skipping the comment lines of that
      file's kind, limn.pins.location.line_anchors.comment_marker) - never from a file the record does not name (path differs
      from the stored file: it may be a guess).
    - A pin that selected only blank lines (empty anchor) has nothing to follow.
    - When the file still has the time synced_at the pin is left alone - unless path is another file than the stored
      one (a moved checkout: synced_at was measured on the old file) and the anchor no longer holds at lo, or the pin
      was numbered by an earlier release's count of the file's lines (earlier, the same file by that count): then it
      gets today's numbers of the same text (_recounted).
    - Otherwise prev - the file's lines as the pin was last matched on them, when the caller kept them, diffed
      against lines (Previous) - is followed if the pin is not lost, the record is not moved and its anchor stands in
      prev at lo..hi: to the pin's own suggested edit when that was put in as it was suggested (_applied), else by the
      diff (follow_by_diff). The anchor is then taken again from the lines it follows to. A lost pin is
      back where the diff from stood - the version it stood on last, when that is known - finds its text unchanged
      (_returned). Without such a copy, or when a lost pin's text is not back, the anchor is looked up (find_anchor), with the words of the pin's quote weighed by weigh only for a pin placed by a pick (via): an edit
      of lo/hi drops via and keeps a quote of the old place. An anchor not found is looked up once more by the count of
      an earlier release (earlier), whose lines may be pieces of today's. The anchor is taken again there only on an
      exact match (Found.exact). Moved lines or a lost anchor bump rev; a re-match on a moved record writes path into
      `file`, and rel, the same file below the manuscript root, into a stored `file_rel`, so lines, synced_at and file
      describe one file again. `file_rel` is never added here.

    renamed says that path is the file the pin's file became (sync_all): prev is then the text the old file had, it is
    followed although the paths differ, the new file name alone bumps rev, and `name` becomes the new file's. A pin that lost
    its file (lose_file) and has it again is matched like one that was never lost: its lines were right in the text the
    file had."""
    moved = path != span.file  # measured on another file than the stored one (ADR-0006)
    anchor = pin.core.anchor
    back = bool(pin.core.stale) and pin.core.synced_at is None  # marked by lose_file, and the file is there again
    if anchor is None:  # backfill a legacy pin saved without an anchor, once
        if moved:
            return None  # never from a file the record does not name (it may be a guess)
        out = dict(_found_again(pin) if back else pin.record)
        out["anchor"] = anchor_of(lines, span.lo, span.hi, comment_marker(span.file))
        out["synced_at"] = mtime
        return OpenPin.from_record(out)
    if not anchor:  # a pin that selected only blank lines has no anchor to follow
        return OpenPin.from_record({**_found_again(pin), "synced_at": mtime}) if back and not moved else None
    synced_at = pin.core.synced_at if pin.core.synced_at is not None else 0
    same = synced_at >= mtime and anchor_holds(anchor, span.lo, nlines) if moved else synced_at == mtime
    if same and not renamed:
        return None if earlier is None else _recounted(pin, span, anchor, lines, nlines, path, earlier)
    out = dict(pin.record)
    stale = bool(pin.core.stale) and not back
    copy = prev if (renamed or not moved) and not stale and prev is not None else None
    if copy is not None and not anchor_stands(anchor, span.lo, span.hi, copy.lines):
        copy = None
    returned = None
    if stale and not moved and stood is not None and anchor_stands(anchor, span.lo, span.hi, stood.lines):
        returned = _returned(stood, span, lines, nlines)
    suggested = suggestion_of(pin.record.get("suggest"))
    applied = None if suggested is None or copy is None else _applied(suggested.text, nlines, span, copy)
    if returned is not None:
        found = returned
    elif applied is not None:
        found = Found(applied[0], applied[1], True)
    elif copy is not None:
        carried = follow_by_diff(copy.lines, lines, span.lo, span.hi, copy.diff, paragraphs=holds_paragraphs(path))
        found = None if carried is None else Found(carried[0], carried[1], True)
    else:
        quote = anchor_text(pin.record.get("quote"))
        words = weigh(quote) if quote and pin.core.via else ()
        found = find_anchor(anchor, span.lo, span.hi, nlines, lines, words, stale)
        if found is None and earlier is not None and earlier.lines:
            then = find_anchor(anchor, span.lo, span.hi, earlier.nlines, earlier.lines, words, stale)
            found = None if then is None else Found(*earlier.today(then.lo, then.hi), then.exact)
    if found is None:
        out["stale"], out["sync"] = True, "lost"
        after = (span.lo, span.hi, True)
    else:
        out["sync"] = "ok" if (found.lo, found.hi) == (span.lo, span.hi) else "moved %+d" % (found.lo - span.lo)
        out["lo"], out["hi"] = found.lo, found.hi
        out.pop("stale", None)
        if found.exact:
            out["anchor"] = anchor_of(lines, found.lo, found.hi, comment_marker(path)) or anchor
        after = (found.lo, found.hi, False)
    if renamed or after != (span.lo, span.hi, bool(pin.core.stale)):
        out["rev"] = rev_after(pin.core.rev)
    if moved:
        out["file"] = path  # the new numbers describe this file
        if rel is not None and "file_rel" in out:
            out["file_rel"] = rel
    if renamed:
        out["name"] = path.rpartition("/")[2]  # what a card shows
    out["synced_at"] = mtime
    return OpenPin.from_record(out)


def _returned(stood: Previous, span: LineSpan, lines: Sequence[str], nlines: Sequence[str]) -> Found | None:
    """Where the text of a lost pin is again in the file as read now (lines, and nlines, the same norm()-ed), None when it
    is not. stood is the version the pin stood on last, at span.

    The diff from that version tells which lines are the pin's among lines like them, as it would have had the text
    never gone. The pin has been lost since, so nothing but its whole text as it was brings it back: a block that begins
    and ends alike may have come in its place. The files are not compared while the text stands at fewer places than it
    did: it is not back."""
    was = [norm(line) for line in stood.lines[span.lo - 1 : span.hi]]
    if not stood.as_often(was):
        return None
    place = follow_by_diff(stood.lines, lines, span.lo, span.hi, stood.diff)
    return Found(*place, True) if place is not None and list(nlines[place[0] - 1 : place[1]]) == was else None


def settle(
    pin: OpenPin, was: LineSpan, path: str, rel: str, lo: int, hi: int, lines: Sequence[str], mtime: float
) -> OpenPin:
    """pin, placed at was, on lines lo..hi of the file at path (rel below the manuscript root), read as lines at mtime, where
    its text went from another file: found, by a change of place like any (sync, rev), with the anchor taken from there.
    A stored `file_rel` becomes rel; none is added. Pure."""
    out = dict(pin.record)
    out.pop("stale", None)
    out["file"], out["name"], out["lo"], out["hi"] = path, path.rpartition("/")[2], lo, hi
    if "file_rel" in out:
        out["file_rel"] = rel
    out["anchor"] = anchor_of(lines, lo, hi, comment_marker(path))
    out["sync"] = "ok" if lo == was.lo else "moved %+d" % (lo - was.lo)
    out["synced_at"], out["rev"] = mtime, rev_after(pin.core.rev)
    return OpenPin.from_record(out)


def lose_file(pin: OpenPin) -> OpenPin | None:
    """pin, whose file is gone and was not found anywhere else, marked as lost where it was: stale and sync "lost", like a
    pin whose text is gone from its file, with rev bumped. synced_at goes, since the pin is matched on no file: that is
    how resync knows the pin when the file is back, and why it then takes the lines at their word. None for a pin that is
    lost already. Pure."""
    if pin.core.stale:
        return None
    out = dict(pin.record)
    out.pop("synced_at", None)
    out["stale"], out["sync"] = True, "lost"
    out["rev"] = rev_after(pin.core.rev)
    return OpenPin.from_record(out)


def _found_again(pin: OpenPin) -> Record:
    """The record of a pin lose_file marked, without the mark and with rev bumped: its file is back."""
    out = dict(pin.record)
    out.pop("stale", None)
    out.pop("sync", None)
    out["rev"] = rev_after(pin.core.rev)
    return out
