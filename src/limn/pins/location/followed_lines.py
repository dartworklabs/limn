"""Where the lines of a range are after an edit (follow_by_diff): by the lines that stayed, by the words that are surely the
same, by the names of a table's rows, and by the place of a paragraph written anew. None where nothing proves a place
(ADR-0064, ADR-0110, ADR-0127, ADR-0128)."""

from bisect import bisect_left, bisect_right
from collections.abc import Collection, Sequence
from typing import Literal

from limn.pins.location.likeness import is_similar, words_of_line
from limn.pins.location.line_diff import SETTLE_CELLS, LineDiff, Passage, are_neighbours, line_counts, line_diff
from limn.pins.location.rewordings import Rewordings, replaced_alike
from limn.pins.location.tex_lines import norm

# A full rewrap must carry at least two distinct words: a single label or command is too weak.
REFLOW_MIN_WORDS = 2
# How far outside a range a run of paired lines may reach for a line that occurs once.
RUN_REACH = 2
# The most new lines between a range and a line of its own that are read before the range takes that line in (_with_own).
OWN_REACH = 100


def follow_by_diff(
    prev: Sequence[str],
    now: Sequence[str],
    lo: int,
    hi: int,
    diff: LineDiff | None = None,
    *,
    paragraphs: bool = False,
) -> tuple[int, int] | None:
    """Where lines lo..hi (1-based, inclusive) of prev - the file as the pin was last matched on it - are in now, or None:
    the pin is lost. Rows whose values alone changed are told by their names (_by_names, ADR-0127). Any other range the
    diff of whole lines answers for (_by_lines); where it cannot vouch for an answer, the words that are sure to have been
    kept do (_by_words, ADR-0110). An answer that the names speak against is none (_says_otherwise).

    A range of several lines is widened to those of its lines that the answer leaves out (_with_own).

    paragraphs says that a line is a paragraph of a HWP or Word document. There a line is a thing, not a piece of a
    figure or an equation: one that alone was written anew between lines that stayed is still the pinned one, whatever
    it says now (_written_anew).

    diff is line_diff(prev, now) when the caller already has it: a sync reads it once for all the pins of a file."""
    if not 1 <= lo <= hi <= len(prev):
        return None
    diff = line_diff(prev, now) if diff is None else diff
    place = _followed(prev, now, lo, hi, diff)
    if lo < hi:
        return _with_own(diff, lo - 1, hi - 1, place, paragraphs)
    return _written_anew(diff, lo - 1) if place is None and paragraphs else place


def _followed(prev: Sequence[str], now: Sequence[str], lo: int, hi: int, diff: LineDiff) -> tuple[int, int] | None:
    """The answer of follow_by_diff by names, the diff of lines or words, before the range's own lines are counted."""
    named = _by_names(diff, lo - 1, hi - 1)
    if named is not None and not _is_beside_new(diff, named):
        return named
    place = _by_lines(prev, now, lo, hi, diff) or _by_words(diff, lo - 1, hi - 1)
    if place is None or _says_otherwise(diff, lo - 1, hi - 1, place):
        return named
    # A row that was parted into two lines is on both, and its name on the first.
    return place if named is None or place[0] <= named[0] <= named[1] <= place[1] else named


def _by_words(diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """The 1-based range the previous lines first..last (0-based) are on by their words, when the diff of whole lines does
    not tell; None when the words do not either, or an end of the answer is a line outside the range reworded."""
    place = diff.stretches.carried(first, last)
    if place is None:
        return None
    rewordings = Rewordings(diff, (first, last))
    return None if any(rewordings.came_from_another(j) for j in place) else (place[0] + 1, place[1] + 1)


def _by_names(diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """The 1-based range the previous lines first..last (0-based) are on, told by names (LineDiff.named), those that left
    the file (LineDiff.left) set aside. Where every line of them has one, in whatever order they stand now, as in a table
    that was sorted anew; else from the first to the last, when these have one. None when the diff kept both ends, which
    answers better, or when the lines there are not the range's alone: a named line of it stands elsewhere, or another
    line there, named or reworded."""
    if diff.pairs[first] is not None and diff.pairs[last] is not None:
        return None
    if diff.named.keys().isdisjoint(range(first, last + 1)):
        return None
    rows = [i for i in range(first, last + 1) if diff.prev[i].strip() and i not in diff.left]
    places = [diff.named.get(i) for i in rows]
    known = [j for j in places if j is not None]
    if not rows or places[0] is None or places[-1] is None:
        return None
    top, bottom = min(known), max(known)
    if len(known) < len(places) and (top, bottom) != (places[0], places[-1]):
        return None
    if any(not first <= diff.named_from.get(j, first) <= last for j in range(top, bottom + 1)):
        return None
    if bottom - top > last - first or len(known) < len(places):
        rewordings = Rewordings(diff, (first, last))
        brought = (j for j in range(top, bottom + 1) if j not in diff.named_from and diff.now[j].strip())
        if any(rewordings.came_from_another(j) for j in brought):
            return None
    return top + 1, bottom + 1


def _written_anew(diff: LineDiff, i: int) -> tuple[int, int] | None:
    """The 1-based place of previous line i (0-based), without a pair, when its text alone was replaced between two lines
    that stayed (LineDiff.put_for). None when the text there is a line of another place, moved or reworded, or when the
    pinned text itself went elsewhere."""
    j = diff.put_for(i) if diff.pairs[i] is None else None
    if j is None:
        return None
    return None if Rewordings(diff, (i, i)).came_from_another(j) else (j + 1, j + 1)


def _with_own(
    diff: LineDiff, first: int, last: int, place: tuple[int, int] | None, paragraphs: bool
) -> tuple[int, int] | None:
    """The 1-based range place, where the previous lines first..last (0-based) were followed to, widened to the lines
    beside it that are the range's own: their text stood nowhere else before and stands no more often now. Rows that
    change places, and a row or a copy put in among them, pair one end of a table with a line inside it. A line is
    taken in only when nothing stands between it and the range but lines of the range and new ones (_strangers), and no
    more of these than lines that are won: a line that went into another paragraph does not bring that along.

    A lost range (place None) is where its lines are when all of them stand, in whatever order, with nothing of another
    between them and no more new lines than its own."""
    block = diff.before.lines[first : last + 1]
    own: set[int] = set()
    for text in filter(None, dict.fromkeys(block)):
        there, before = diff.after.spots.get(text, ()), diff.before.spots[text]
        only = len(there) <= len(before) and first <= before[0] and before[-1] <= last
        if only and (place is not None or len(there) == len(before)):
            own.update(there)
        elif place is None:
            return None
    rewordings = Rewordings(diff, (first, last))
    is_parted = paragraphs or "" in block
    if place is None:
        if not own:
            return None
        top, bottom = min(own), max(own)
        strangers = _strangers(diff, rewordings, set(range(top, bottom + 1)) - own, is_parted)
        return None if strangers is None or strangers > len(own) else (top + 1, bottom + 1)
    top, bottom = place[0] - 1, place[1] - 1
    above = _reach(diff, rewordings, top, sorted((j for j in own if j < top), reverse=True), is_parted)
    return above + 1, _reach(diff, rewordings, bottom, sorted(j for j in own if j > bottom), is_parted) + 1


def _reach(diff: LineDiff, rewordings: "Rewordings", edge: int, own: Sequence[int], is_parted: bool) -> int:
    """The line of now (0-based) that the range whose end is at edge goes to, by the lines of its own beyond it, the nearest
    first (_with_own)."""
    reached, at, strangers = edge, edge, 0
    for won, j in enumerate(own, 1):
        crossed = _strangers(diff, rewordings, range(min(at, j) + 1, max(at, j)), is_parted)
        if crossed is None:
            break
        at, strangers = j, strangers + crossed
        if strangers <= won:
            reached = j
    return reached


def _strangers(diff: LineDiff, rewordings: "Rewordings", places: Collection[int], is_parted: bool) -> int | None:
    """How many of these lines of now (0-based) are new, or one more copy of a line of the range of rewordings. None when
    one of them was a line outside the range: paired, named, of a text that stood outside only, or reworded; when one is
    blank, which ends the paragraph or the table, and another is a stranger, unless is_parted: the range has such a line
    itself, or an empty paragraph ends nothing; and for more than OWN_REACH new lines: the search runs under the pin
    lock."""
    first, last = rewordings.own
    new, copies, is_over = 0, 0, False
    for j in places:
        was = diff.origin.get(j, diff.named_from.get(j))
        text = diff.after.lines[j]
        is_over = is_over or (not text and not is_parted)
        if was is not None or not text:
            if not first <= (first if was is None else was) <= last:
                return None
        elif text in diff.before.spots:
            spots = diff.before.spots[text]
            if bisect_left(spots, first) == bisect_right(spots, last):
                return None
            copies += 1
        else:
            new += 1
            if new > OWN_REACH or rewordings.came_from_another(j):
                return None
    return None if is_over and new + copies else new + copies


def _is_beside_new(diff: LineDiff, place: tuple[int, int]) -> bool:
    """Whether the line above or below this 1-based range came in the save and no name tells what it was."""
    around = (j for j in (place[0] - 2, place[1]) if 0 <= j < len(diff.now) and diff.now[j].strip())
    return any(j not in diff.origin and j not in diff.named_from for j in around)


def _says_otherwise(diff: LineDiff, first: int, last: int, place: tuple[int, int]) -> bool:
    """Whether a name, also one that is not sure (LineDiff.heard), tells that the 1-based range place is not where the
    previous lines first..last (0-based) are: it ends on a line that was another one outside the range. Where the diff did
    not keep both ends itself, also when any line in it was, or when one of the range's own stands outside it, or when
    the name of every row in the range is gone and nothing that only these rows had is there (LineDiff.renamed)."""
    top, bottom = place[0] - 1, place[1] - 1
    if (top, bottom) == (diff.pairs[first], diff.pairs[last]) and diff.once[first] and diff.once[last]:
        return False
    rows = [i for i in range(first, last + 1) if diff.prev[i].strip()]
    if rows and all(i in diff.renamed and not any(top <= j <= bottom for j in diff.renamed[i]) for i in rows):
        return True
    if diff.pairs[first] is not None and diff.pairs[last] is not None:
        ends, own = [top, bottom], range(0)
    else:
        ends, own = range(top, bottom + 1), range(first, last + 1)
    return any(not first <= diff.heard_from.get(j, first) <= last for j in ends) or any(
        not top <= diff.heard.get(i, top) <= bottom for i in own
    )


def _by_lines(
    prev: Sequence[str],
    now: Sequence[str],
    lo: int,
    hi: int,
    diff: LineDiff | None = None,
) -> tuple[int, int] | None:
    """Where lines lo..hi (1-based, inclusive) of prev - the file as the pin was last matched on it - are in now, or
    None when the line diff cannot vouch for an answer: the pin is lost.

    The diff (line_diff) pairs each line with an equal line, in order. When an edge has no pair, line wrapping alone
    can account for the changed range if its passage is unique in both versions and stays between the same neighbours
    (reflowed). When no line of the range is paired, its whole text found at one place is a moved block if that text
    holds a line that occurs once in prev (_moved). Otherwise the range's first and
    last lines go to their pairs; an unpaired one goes to the first (or last) line of the range still there when its
    stretch was deleted, and, when the stretch was replaced, to the line as far from the range's paired lines as it was
    - lines that arrived beyond the range's edge stay outside it - unless the line as far from the stretch's other end
    keeps most of its words, or the line it would go to is a line outside the range reworded, not one of the range's
    (Rewordings.of_another): lost (_edge_in_doubt). When the answer holds two copies of the range's lines, the range
    goes where its lines stand whole, or is lost (_settled). The answer counts only when it holds something of the
    range's own (LineDiff.kept: a line that occurs once, paired with a line that occurs once now): (1) the pair of such
    a line, (2) a line of mostly the same words that replaced a line occurring once and is no line outside the range
    reworded, or (3) the diff's own answer, every line of the range paired and each one's run of paired neighbours,
    reaching at most RUN_REACH lines past the range, holding such a line, or (4) the diff's own answer, every line of
    the range between two such lines with nothing changed from one to the other (LineDiff.is_enclosed). A figure replaced
    in place pairs only its structure lines, which every figure holds, and is lost, unless its whole text stands at one
    other place: two figures that changed places (_moved). The caller can share line_diff(prev, now) across a file's
    pins."""
    if not 1 <= lo <= hi <= len(prev):
        return None
    diff = line_diff(prev, now) if diff is None else diff
    if diff.pairs[lo - 1] is None or diff.pairs[hi - 1] is None:
        block = [norm(line) for line in prev[lo - 1 : hi]]
        reflow = reflowed(block, diff.after)
        if reflow == "ambiguous":
            return None
        if reflow is not None:
            # A line paired outside the old range bounds this edit. A copy beyond it, or one already present
            # with different wrapping in the previous version, cannot vouch for the pin.
            start, end = reflow
            if any(pair is not None and pair >= start - 1 for pair in diff.pairs[: lo - 1]) or any(
                pair is not None and pair < end for pair in diff.pairs[hi:]
            ):
                return None
            before, text = diff.before.text, " ".join(block)
            return reflow if before.find(text, before.find(text) + 1) < 0 else None
    paired = any(pair is not None for pair in diff.pairs[lo - 1 : hi])
    if not paired and (moved := _moved(diff, lo - 1, hi - 1)) is not None:
        return moved
    carried = _carried(prev, now, diff, lo - 1, hi - 1)
    return _moved(diff, lo - 1, hi - 1) if carried is None and paired else carried


def reflowed(block: list[str], passage: Passage) -> tuple[int, int] | Literal["ambiguous"] | None:
    """The 1-based complete lines of passage holding the same text as block (norm()-ed lines) with different line breaks.
    Joining with one space preserves blank lines as paragraph barriers. A duplicate, including an overlapping copy, must
    not fall through to a weaker partial match. Substrings of larger lines cannot replace a whole range."""
    if not block or any(not line for line in block):
        return None
    text = " ".join(block)
    start = passage.text.find(text)
    if start < 0 or len(words_of_line(text)) < REFLOW_MIN_WORDS:
        return None
    if passage.text.find(text, start + 1) >= 0:
        return "ambiguous"
    stop = start + len(text)
    first = bisect_left(passage.starts, start)
    last = bisect_left(passage.starts, stop) - 1
    if first == len(passage.starts) or passage.starts[first] != start:
        return None
    if passage.starts[last] + len(passage.lines[last]) != stop:
        return None
    candidate = list(passage.lines[first : last + 1])
    # A new break can turn inline text into a source comment or expose words previously in a comment.
    if candidate == block or any("%" in t or "//" in t or t.startswith("#") for t in block + candidate):
        return None
    return first + 1, last + 1


def _carried(prev: Sequence[str], now: Sequence[str], diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """The 1-based range prev[first..last] (0-based) is carried to by the diff, when the place holds a line of the
    range's own: what vouches for a place is checked on the place the range goes to, not on the span the diff gave
    before _settled chose between two copies."""
    pairs = diff.pairs
    rewordings = Rewordings(diff, (first, last))
    start, end = _start(prev, now, pairs, rewordings), _end(prev, now, pairs, rewordings)
    if start is None or end is None or end < start:
        return None
    settled = _settled(prev, now, pairs, (first, last), (start, end))
    if settled is None:
        return None
    s, e = settled
    lines = range(first, last + 1)
    trusted = any(diff.kept(i) and (pair := pairs[i]) is not None and s <= pair <= e for i in lines) or any(
        diff.once[i] and replaced_alike(prev, now, pairs, i, settled, rewordings) for i in lines
    )
    if not trusted and settled == (start, end) and all(pairs[i] is not None for i in lines):
        trusted = all(map(diff.is_enclosed, lines)) or _runs_anchored(diff, first, last)
    return (s + 1, e + 1) if trusted else None


def _settled(
    prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], old: tuple[int, int], new: tuple[int, int]
) -> tuple[int, int] | None:
    """new, the diff's ends (0-based in now) of the range old (0-based in prev), unless the lines between them hold
    one of the range's own lines more often than the range itself does. Then the place where the range's lines stand
    whole, at the shift of one of its paired lines, must match more of them than any other such place and more than
    half, else None (None too when finding it would take over SETTLE_CELLS comparisons); the range goes there when it
    misses fewer of them than new takes in lines that are not the range's, and keeps new otherwise. Equal lines pair
    in order, so two copies of a block - one inserted right before or after the range, a copy pasted beside it, a
    block moved in after the range's last line - can pair the range's first lines with one copy and its last with the
    other, and the range would take in both; a line added inside the range that it already holds (a second
    \\midrule) is not two copies, and the whole block that skips it misses more lines than the one line new takes
    in."""
    first, last = old
    start, end = new
    own = line_counts(prev[first : last + 1])
    there = line_counts(now[start : end + 1])
    if all(there.get(t, 0) <= n for t, n in own.items()):
        return new
    size = last - first + 1
    paired = [pair - i for i in range(first, last + 1) if (pair := pairs[i]) is not None]
    shifts = set(paired)
    if size * len(shifts) > SETTLE_CELLS:
        return None
    scored = sorted(
        (
            (_matched(prev, now, old, shift), shift)
            for shift in shifts
            if first + shift >= 0 and last + shift < len(now)
        ),
        reverse=True,
    )
    if not scored:
        return None
    best, shift = scored[0]
    if 2 * best <= size or (len(scored) > 1 and scored[1][0] == best):
        return None
    if size - best >= (end - start + 1) - len(paired):  # the diff's ends are off by no more lines
        return new
    return first + shift, last + shift


def _matched(prev: Sequence[str], now: Sequence[str], old: tuple[int, int], shift: int) -> int:
    """How many lines of prev[old] (0-based, inclusive) stand as they are in now, shift lines away."""
    return sum(1 for j in range(old[0], old[1] + 1) if now[j + shift] == prev[j])


def _start(prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], rewordings: Rewordings) -> int | None:
    """The line of now (0-based) the range's first line i goes to: its pair, the first line of the range still there
    when its stretch was deleted, or the line of the stretch that replaced it as far from the stretch's end - from the
    range's paired lines after it - as i was: lines that arrived above the range stay outside it. When the stretch
    gained lines and was the range's alone, the first line that holds its text (Rewordings.grown). None when the line
    as far from the stretch's start keeps most of i's words, or the line i goes to is a neighbour's (_edge_in_doubt)."""
    i, last = rewordings.own
    pair = pairs[i]
    if pair is not None:
        return pair
    start, end, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return next((p for p in pairs[i : last + 1] if p is not None), None)
    if (grown := rewordings.grown(i)) is not None:
        return grown[0]
    usual = max(first_now, last_now - (end - i))
    return None if _edge_in_doubt(prev, now, i, usual, min(last_now, first_now + (i - start)), rewordings) else usual


def _end(prev: Sequence[str], now: Sequence[str], pairs: Sequence[int | None], rewordings: Rewordings) -> int | None:
    """The line of now (0-based) the range's last line i goes to, as _start does from the other end: the last line that
    holds the range's text, as far from the stretch's start as i was, or None when the line as far from its end may be i reworded, or the line i goes to is a
    neighbour's (_edge_in_doubt)."""
    first, i = rewordings.own
    pair = pairs[i]
    if pair is not None:
        return pair
    start, end, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return next((p for p in reversed(pairs[first : i + 1]) if p is not None), None)
    if (grown := rewordings.grown(i)) is not None:
        return grown[1]
    usual = min(last_now, first_now + (i - start))
    return None if _edge_in_doubt(prev, now, i, usual, max(first_now, last_now - (end - i)), rewordings) else usual


def _edge_in_doubt(
    prev: Sequence[str], now: Sequence[str], i: int, usual: int, other: int, rewordings: Rewordings
) -> bool:
    """Whether the range's edge line i of prev, replaced by other lines, may not be usual, the line of now as far from
    the range's paired lines as i was. In a stretch that changed length, other - as far from its other end - keeps
    most of i's words (is_similar): i was either reworded with lines added on the range's side of it, or a neighbour was
    reworded into its words - two sentences that differ in their subject keep half their words - and words cannot tell
    which, nor which of the two is i when usual keeps them too. In any stretch, usual is a line outside the range
    reworded (Rewordings.of_another): i was deleted, or the two changed places."""
    return (usual != other and is_similar(prev[i], now[other])) or rewordings.of_another(i, usual)


def _runs_anchored(diff: LineDiff, first: int, last: int) -> bool:
    """Whether every line of the range first..last (0-based, all paired) sits in a run of lines paired next to one
    another that holds a line the diff kept (LineDiff.kept), a run reaching at most RUN_REACH lines past either end of
    the range. One pass numbers the runs, so a long run of one repeated line is not walked again for each of its
    lines."""
    pairs = diff.pairs
    floor, ceiling = max(0, first - RUN_REACH), min(len(pairs) - 1, last + RUN_REACH)
    run: list[int] = []  # the run number of each line from floor
    held: list[bool] = []  # whether each run holds a line the diff kept
    for k in range(floor, ceiling + 1):
        if k > floor and are_neighbours(pairs, k - 1, k):
            held[-1] = held[-1] or diff.kept(k)
        else:
            held.append(diff.kept(k))
        run.append(len(held) - 1)
    return all(held[run[i - floor]] for i in range(first, last + 1))


def _moved(diff: LineDiff, first: int, last: int) -> tuple[int, int] | None:
    """Where the range first..last (0-based) of the previous lines went as a whole: the one place of now where its text
    stands, line by line (norm()-ed), as a 1-based range. None when
    it stands nowhere or at several places.

    The text must hold a line that occurs once among the previous lines, so that it stood nowhere else before: a line
    every figure holds (\\centering) found elsewhere is another block's. The block is looked for only where that line now
    stands, and not at all (None) when checking those places would take over SETTLE_CELLS comparisons: the search runs
    under the pin lock."""
    if not any(diff.once[first : last + 1]):
        return None
    old, fresh = diff.before.lines[first : last + 1], diff.after.lines
    key = next(i for i in range(first, last + 1) if diff.once[i]) - first
    n = len(old)
    starts = [j - key for j in diff.after.spots.get(old[key], ()) if key <= j <= len(fresh) - n + key]
    if len(starts) * n > SETTLE_CELLS:
        return None
    hits = [s for s in starts if all(fresh[j] == old[j - s] for j in range(s, s + n))]
    return (hits[0] + 1, hits[0] + n) if len(hits) == 1 else None
