"""The lines SyncTeX names for a box, and the same lines in a newer or older copy of the file (carry_range,
paired_lines)."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

# Lines of a file farther apart than this, as SyncTeX names them for one box, are two places of it (densest, reaching).
LINE_GAP = 30


def densest(values: list[int], gap: int = LINE_GAP) -> list[int]:
    """Breaks at large gaps and keeps only the densest cluster.

    synctex returns the node *closest* to the query coordinate, so even a point inside the selection
    rectangle can pull in a line from an adjacent float (observed: selecting a single table returned a
    range spanning 740-801)."""
    if not values:
        return values
    groups = [[values[0]]]
    for v in values[1:]:
        if v - groups[-1][-1] <= gap:
            groups[-1].append(v)
        else:
            groups.append([v])
    return max(groups, key=len)


def synctex_range(hits: Sequence[tuple[str, int]]) -> tuple[str, int, int] | None:
    """Choose the file hit by the most sampled PDF points and its densest cluster of source lines.

    None means no point mapped to a source. Callers sample points and run SyncTeX; this function only
    judges its answers. Of files hit by as many points the one hit first, in the order of hits, is chosen: the same
    points get the same file in every run.
    """
    if not hits:
        return None
    best = max(
        dict.fromkeys(file for file, _ in hits), key=lambda file: sum(1 for hit_file, _ in hits if hit_file == file)
    )
    lines = densest(sorted(line for file, line in hits if file == best))
    return best, lines[0], lines[-1]


def reaching(lo: int, hi: int, named: Collection[int]) -> tuple[int, int]:
    """The range lo..hi of a drag's points (synctex_range) with the lines named for what the box prints that stand near
    it, within LINE_GAP of it or of one another. The points of a box can miss the one row of a paragraph or an item at
    its edge, which a word there names (source.named_lines). A line farther off is another place of the page - the
    other column, a footnote - and one range cannot hold both."""
    for line in sorted((k for k in named if k < lo), reverse=True):
        lo = line if lo - line <= LINE_GAP else lo
    for line in sorted(k for k in named if k > hi):
        hi = line if line - hi <= LINE_GAP else hi
    return lo, hi


@dataclass(frozen=True)
class Carried:
    """Where a range of the lines a build read stands in the file now (carry_range): lo..hi, 1-based and inclusive,
    from the first to the last of its lines still there. whole: every line of the range is there and they are still
    next to one another, so lo..hi holds exactly the text the range held."""

    lo: int
    hi: int
    whole: bool


def carry_range(built: Sequence[str], now: Sequence[str], lo: int, hi: int) -> Carried | None:
    """Carry lines lo..hi (1-based, inclusive) of built - a file as a build read it - over to now, the same file as it
    is today, or None when that text no longer stands there.

    SyncTeX numbers the lines of the source its build read. Used on a file edited since, the numbers name whatever
    moved into their place (observed: five lines added above a paragraph put its pin on the two paragraphs before it).
    The two line lists are compared as a line diff: a line of built survives when the diff pairs it with an equal line of
    now, in order, so a repeated line is followed to its own twin. The answer spans the surviving lines of the range,
    first to last. None when the range names no line of built (lo..hi is cut to 1..len(built) first) or when no line
    with text survives: a blank line left behind is not the text that was dragged.

    The lines the two files share at their start and end are paired directly; only the stretch between is handed to
    difflib, whose shortcut for lines repeated all over a long file can miss a pairing but never invents one - a miss
    reads as a line that did not survive."""
    lo, hi = max(1, lo), min(hi, len(built))
    if lo > hi:
        return None
    head, tail = _shared_ends(built, now)
    mid_end = len(built) - tail  # built[head:mid_end] is the stretch the two files do not plainly share
    shift = len(now) - len(built)
    between = _paired_between(built, now, head, tail) if lo - 1 < mid_end and hi > head else {}
    places: list[int] = []
    text = False
    for i in range(lo - 1, hi):
        j = i if i < head else i + shift if i >= mid_end else between.get(i)
        if j is None:
            continue
        places.append(j)
        text = text or bool(built[i].strip())
    if not text:
        return None
    first, last = places[0] + 1, places[-1] + 1
    return Carried(first, last, len(places) == hi - lo + 1 and last - first == hi - lo)


def _shared_ends(built: Sequence[str], now: Sequence[str]) -> tuple[int, int]:
    """How many lines built and now share at their start and, of what is left, at their end."""
    head = 0
    limit = min(len(built), len(now))
    while head < limit and built[head] == now[head]:
        head += 1
    tail = 0
    while tail < limit - head and built[len(built) - 1 - tail] == now[len(now) - 1 - tail]:
        tail += 1
    return head, tail


def _paired_between(built: Sequence[str], now: Sequence[str], head: int, tail: int) -> dict[int, int]:
    """The line diff of the stretch between the shared ends (_shared_ends): for each line of built there (0-based) that
    the diff pairs with an equal line of now, that line's 0-based index in now."""
    paired: dict[int, int] = {}
    matcher = SequenceMatcher(None, built[head : len(built) - tail], now[head : len(now) - tail])
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            paired[head + a + k] = head + b + k
    return paired


def paired_lines(built: Sequence[str], now: Sequence[str]) -> list[int | None]:
    """For every line of built - a file as a build read it - the 0-based index of the line of now, the same file as it
    is today, that the line diff pairs it with, or None for a line that did not survive. The pairing is carry_range's:
    the lines the two files share at their start and end pair directly, the stretch between through difflib."""
    head, tail = _shared_ends(built, now)
    mid_end = len(built) - tail
    shift = len(now) - len(built)
    between = _paired_between(built, now, head, tail)
    return [i if i < head else i + shift if i >= mid_end else between.get(i) for i in range(len(built))]


# The most line comparisons pair_stretches spends on one stretch: lines of built times lines of now.
STRETCH_CELLS = 250_000


def pair_stretches(built: Sequence[str], now: Sequence[str], pairs: Sequence[int | None]) -> list[int | None]:
    """pairs (paired_lines(built, now)) with each run of unpaired lines of built paired again with the run of now
    between the same two pairs. difflib over a whole file leaves a line the file holds often (\\end{equation}, a blank
    line) unpaired unless a match runs through it; within the run it is compared like any line. A run larger than
    STRETCH_CELLS comparisons is left as it was."""
    out = list(pairs)
    i = 0
    while i < len(out):
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j] is None:
            j += 1
        left = out[i - 1] if i > 0 else None
        right = out[j] if j < len(out) else None
        start, stop = 0 if left is None else left + 1, len(now) if right is None else right
        if 0 < (j - i) * (stop - start) <= STRETCH_CELLS:
            matcher = SequenceMatcher(None, built[i:j], now[start:stop], autojunk=False)
            for a, b, size in matcher.get_matching_blocks():
                for k in range(size):
                    out[i + a + k] = start + b + k
        i = j
    return out
