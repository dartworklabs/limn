"""The stretches of lines that differ between two versions of a text, found in memory and in bounded time.

git compares two files or two stored objects. A caller that has neither - the paragraphs of a HWP or Word document, which
are worked out from a binary file - would have to write both texts to a folder first. difflib's time grows with the
square of the times both texts hold one line, such as an empty paragraph, unless it is told to skip such lines, and
then it leaves them unpaired. This follows Myers' greedy algorithm, the one git uses, and stops looking for the
shortest answer when that would take too long.
"""

from collections.abc import Sequence
from typing import NamedTuple

STEPS_MAX = 1_000_000  # about a second on a slow machine
REACH_MIN = 16  # differences one round of the search follows however long the texts are ...
REACH_MAX = 512  # ... and however short: a round remembers a number for every pair of them


class Stretch(NamedTuple):
    """old[old_lo : old_lo + old_n] became new[new_lo : new_lo + new_n], counted from 0. One of the two lengths may be 0:
    lines were put in or taken out at that place."""

    old_lo: int
    old_n: int
    new_lo: int
    new_n: int


def changed_stretches(old: Sequence[bytes], new: Sequence[bytes]) -> list[Stretch]:
    """The stretches that differ, in order, with at least one equal line between two of them. The lines outside them are
    equal one for one, so putting each new stretch in the place of its old one turns old into new."""
    head = _shared(old, new)
    tail = _shared(old[head:][::-1], new[head:][::-1])
    stretches: list[Stretch] = []
    at_old, at_new = head, head
    for i, j in [*_pairs(old, new, head, tail), (len(old) - tail, len(new) - tail)]:
        if i > at_old or j > at_new:
            stretches.append(Stretch(at_old, i - at_old, at_new, j - at_new))
        at_old, at_new = i + 1, j + 1
    return _joined(old, new, stretches)


def _joined(old: Sequence[bytes], new: Sequence[bytes], stretches: list[Stretch]) -> list[Stretch]:
    """The same answer with a stretch that only takes lines out, or only puts lines in, moved up to the stretch before it
    where the lines between allow that. One empty line of ten that got words is then one place and not two: the words
    put in, and an empty line taken out at the end of the ten."""
    joined: list[Stretch] = []
    for stretch in stretches:
        if joined and (stretch.old_n == 0 or stretch.new_n == 0):
            last = joined[-1]
            text, at, count = (
                (old, stretch.old_lo, stretch.old_n) if stretch.old_n else (new, stretch.new_lo, stretch.new_n)
            )
            between = stretch.old_lo - (last.old_lo + last.old_n)
            if all(text[at - step] == text[at + count - step] for step in range(1, between + 1)):
                joined[-1] = Stretch(last.old_lo, last.old_n + stretch.old_n, last.new_lo, last.new_n + stretch.new_n)
                continue
        joined.append(stretch)
    return joined


def _shared(left: Sequence[bytes], right: Sequence[bytes]) -> int:
    """How many lines the two texts share at their start."""
    count = 0
    for one, other in zip(left, right, strict=False):
        if one != other:
            break
        count += 1
    return count


def _pairs(old: Sequence[bytes], new: Sequence[bytes], head: int, tail: int) -> list[tuple[int, int]]:
    """The equal lines paired between the shared ends, as (index in old, index in new), both rising. A line that only one
    side holds pairs with nothing, so it is left out before the search: what an edit rewrote costs nothing."""
    middle_old, middle_new = range(head, len(old) - tail), range(head, len(new) - tail)
    both = {old[i] for i in middle_old} & {new[j] for j in middle_new}
    names = {line: name for name, line in enumerate(both)}
    from_old = [i for i in middle_old if old[i] in both]
    from_new = [j for j in middle_new if new[j] in both]
    left, right = [names[old[i]] for i in from_old], [names[new[j]] for j in from_new]
    reach = min(REACH_MAX, max(REACH_MIN, 2 * STEPS_MAX // max(1, len(left) + len(right))))
    pairs: list[tuple[int, int]] = []
    at_left, at_right = 0, 0
    while at_left < len(left) and at_right < len(right):
        found, over_left, over_right = _round(left, right, at_left, at_right, reach)
        pairs += [(from_old[at_left + x], from_new[at_right + y]) for x, y in found]
        at_left, at_right = at_left + over_left, at_right + over_right
    return pairs


def _round(
    left: list[int], right: list[int], at_left: int, at_right: int, reach: int
) -> tuple[list[tuple[int, int]], int, int]:
    """One round of the search from left[at_left] and right[at_right], from which its answer counts: the pairs on its path
    and how many lines of each side the path has gone over. The path is the one with the fewest differences to the end of
    both lists. When that takes more than reach differences it is the one that got farthest with reach of them, and the
    next round goes on from there: so every round goes over at least reach lines, in at most reach * reach / 2 steps."""
    n, m = len(left) - at_left, len(right) - at_right
    before: dict[int, int] = {1: 0}  # diagonal (x - y) -> the farthest x a path of one difference fewer has on it
    rounds: list[dict[int, int]] = []
    for differences in range(reach + 1):
        rounds.append(before)
        now: dict[int, int] = {}
        for diagonal in range(-differences, differences + 1, 2):
            x, _ = _enter(before, diagonal, n, m)
            if x < 0:
                continue
            y = x - diagonal
            while x < n and y < m and left[at_left + x] == right[at_right + y]:
                x, y = x + 1, y + 1
            now[diagonal] = x
            if x == n and y == m:
                return _walk_back(rounds, x, y, n, m), n, m
        before = now
    diagonal = max(before, key=lambda k: 2 * before[k] - k)
    x, y = before[diagonal], before[diagonal] - diagonal
    return _walk_back(rounds, x, y, n, m), x, y


def _enter(before: dict[int, int], diagonal: int, n: int, m: int) -> tuple[int, bool]:
    """Where a path with one more difference comes onto diagonal, and whether it does so by a line put in (one step down
    from the diagonal above) and not by one taken out (one step across from the diagonal below). x is -1 when both
    steps leave the n by m lines."""
    down = before.get(diagonal + 1, -1)
    if down - diagonal > m:
        down = -1
    across = before.get(diagonal - 1, -2) + 1
    if across > n:
        across = -1
    return (down, True) if down >= across else (across, False)


def _walk_back(rounds: list[dict[int, int]], x: int, y: int, n: int, m: int) -> list[tuple[int, int]]:
    """The equal lines on the path that ends at (x, y) after the last of rounds, first to last."""
    pairs: list[tuple[int, int]] = []
    for before in reversed(rounds):
        diagonal = x - y
        start, down = _enter(before, diagonal, n, m)
        while x > start:
            x, y = x - 1, y - 1
            pairs.append((x, y))
        x, y = (x, y - 1) if down else (x - 1, y)
    pairs.reverse()
    return pairs
