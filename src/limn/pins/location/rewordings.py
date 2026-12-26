"""Whose rewording each new line of an edit is, for the lines of one pin (Rewordings)."""

from bisect import bisect_left
from collections.abc import Sequence
from functools import cached_property
from typing import final

from limn.pins.location.likeness import is_similar, text_kept
from limn.pins.location.line_diff import REWORDING_STEPS, LineDiff

# The most lines, old and new, of a replaced stretch whose new lines are read for the range's text (text_kept).
GROWN_LINES = 1000


@final
class Rewordings:
    """Whose rewording a new line of a replaced stretch is: a line of the pin's range, or one of the lines outside it
    that were replaced in the same save. A table row, a list item or a sentence of one kind keeps half the words of the
    row next to it, so being like the pin's old line is not enough to be it: when a row is deleted and the next one
    edited, or two rows change places and both are edited, the new line is nearer to its own old self (Likeness). The
    answers of one pin share one bound of REWORDING_STEPS, and once it is spent every line is another's, at no cost: the
    search runs under the pin lock."""

    def __init__(self, diff: LineDiff, own: tuple[int, int]) -> None:
        """The diff the pin follows, and the pin's range own (0-based first and last line of prev)."""
        self.own = own
        self._diff = diff
        self._left = REWORDING_STEPS
        self._answers: dict[int, bool] = {}
        self._grown: dict[tuple[int, int, int, int], tuple[int, int] | None] = {}

    def stretch(self, i: int) -> tuple[int, int, int, int]:
        """The unpaired stretch around line i of prev (LineDiff.stretch)."""
        return self._diff.stretch(i)

    @cached_property
    def _alone(self) -> bool:
        """Whether the save replaced no line outside the range: every new line is the range's own."""
        return all(self.own[0] <= k <= self.own[1] for k in self._diff.replaced)

    def of_another(self, i: int, j: int) -> bool:
        """Whether line j of now, in the stretch that replaced line i of the range, is a line outside the range
        reworded, or cannot be told from one (_anothers). True as well once the steps run out."""
        if self._alone:
            return False
        if j not in self._answers:
            self._answers[j] = self._anothers(self.stretch(i), j)
        return self._answers[j] or self._left <= 0

    def came_from_another(self, j: int) -> bool:
        """of_another for a line j of now wherever it stands: a line paired with one of prev is another's when that one
        is outside the range."""
        at = self._diff.origin
        if j in at:
            return not self.own[0] <= at[j] <= self.own[1]
        if self._alone:
            return False
        places = self._diff.places
        n = bisect_left(places, j)
        before = places[n - 1] if n else None
        i = 0 if before is None else at[before] + 1
        if i < len(self._diff.pairs) and self._diff.pairs[i] is None:
            return self.of_another(i, j)
        return self._anothers((i, i - 1, 0 if before is None else before + 1, j), j) or self._left <= 0

    def grown(self, i: int) -> tuple[int, int] | None:
        """The first and last line of now (0-based) that hold the text of the range's lines around line i, when more lines
        replaced them than there were and the range held every line replaced there. With no neighbour among those
        lines, a new one that keeps their words is not a neighbour reworded alike: a paragraph was split, or lines
        arrived beside or inside it (text_kept). None when words do not tell, or one of the two lines is a line of
        another place reworded: the edge is then told by its distance (_start, _end)."""
        stretch = self.stretch(i)
        start, end, first_now, last_now = stretch
        were, are = end - start + 1, last_now - first_now + 1
        if are <= were or start < self.own[0] or end > self.own[1] or were + are > GROWN_LINES:
            return None
        if stretch not in self._grown:
            kept = text_kept(self._diff.prev[start : end + 1], self._diff.now[first_now : last_now + 1])
            span = None if kept is None else (first_now + kept[0], first_now + kept[1])
            self._grown[stretch] = None if span is None or any(self.of_another(i, j) for j in span) else span
        return self._grown[stretch]

    def _anothers(self, stretch: tuple[int, int, int, int], j: int) -> bool:
        """Whether line j of now, in this stretch, is a line outside the range reworded, or cannot be told from one.

        It is when the replaced line nearest to it (Likeness) lies outside the range, unless the two share less than
        half their pieces, or j still says half of what the range's own nearest line says and that one does not: two
        lines joined into one keep the pin of each. In a stretch that lost or gained lines, a line of that stretch as
        near as the range's is enough, since nothing there tells which line went. Otherwise j stands where the range's
        line did and stays the range's, unless one line alone is nearer and has left its own place (_displaced): when
        a table is run again its values fall on a neighbour's old ones now and then, and its rows stand where they
        stood."""
        first, last = self.own
        start, end, first_now, last_now = stretch
        near = self._near(j)
        mine = max((k for k in near if first <= k <= last), key=lambda k: (near[k], -k), default=None)
        own = 0 if mine is None else near[mine]
        top = max((near[k] for k in near if not first <= k <= last), default=0)
        nearest = [k for k in near if near[k] == top and not first <= k <= last] if top >= own else []
        for k in nearest:
            untold = start <= k <= end and end - start != last_now - first_now
            if not untold and (top == own or len(nearest) > 1):
                continue
            if not self._diff.likeness.half(k, j) or (mine is not None and self._diff.likeness.keeps(mine, k, j)):
                continue
            if untold or self._displaced(k):
                return True
        return False

    def _displaced(self, k: int) -> bool:
        """Whether line k of prev has left its place: its stretch was deleted, or the line that stands as far from the
        stretch's start as k did says nothing k said, or is nearer to another replaced line."""
        start, _, first_now, last_now = self.stretch(k)
        place = min(last_now, first_now + (k - start))
        if place < first_now:
            return True
        near = self._near(place)
        return max(near.values(), default=1) > near.get(k, 0)

    def _near(self, j: int) -> dict[int, int]:
        """Likeness.near of line j of now, its steps counted against the bound; nothing once they run out."""
        if self._left > 0:
            self._left -= self._diff.likeness.steps(j)
        return self._diff.likeness.near(j) if self._left > 0 else {}


def replaced_alike(
    prev: Sequence[str],
    now: Sequence[str],
    pairs: Sequence[int | None],
    i: int,
    answer: tuple[int, int],
    rewordings: Rewordings,
) -> bool:
    """Whether unpaired line i of prev was replaced by a line of mostly its words (is_similar) inside answer (0-based
    first and last lines of now): the line of the stretch that replaced it as far from the stretch's start as i was,
    or as far from its end - and not a line outside the range reworded (Rewordings.of_another); or by more lines that
    hold its stretch's text between them (Rewordings.grown). A line left outside the answer vouches for nothing in it - two sentences that differ in their subject keep half their words, and words
    cannot tell a rewording from its neighbour."""
    if pairs[i] is not None:
        return False
    first, last, first_now, last_now = rewordings.stretch(i)
    if last_now < first_now:
        return False
    grown = rewordings.grown(i)
    if grown is not None and answer[0] <= grown[0] and grown[1] <= answer[1]:
        return True
    near = {min(last_now, first_now + (i - first)), max(first_now, last_now - (last - i))}
    return any(
        answer[0] <= j <= answer[1] and is_similar(prev[i], now[j]) and not rewordings.of_another(i, j) for j in near
    )
