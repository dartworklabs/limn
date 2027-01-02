"""The in-memory line comparison (limn.platform.line_diff): its answer turns the old text into the new one whatever the two
texts are, it is as short as the reference algorithm's while the texts are small, and a long text of repeated lines
costs a bounded amount of time.

Run: uv run pytest -q src/limn/platform/tests/test_line_diff.py
"""

import random
import time

import pytest

from limn.platform import line_diff
from limn.platform.line_diff import Stretch, changed_stretches


def lines(text: str) -> list[bytes]:
    """One line per character of text."""
    return [character.encode() for character in text]


def applied(old: list[bytes], new: list[bytes], stretches: list[Stretch]) -> list[bytes]:
    """old with every stretch replaced by its lines of new."""
    out: list[bytes] = []
    at = 0
    for stretch in stretches:
        out += old[at : stretch.old_lo] + new[stretch.new_lo : stretch.new_lo + stretch.new_n]
        at = stretch.old_lo + stretch.old_n
    return out + old[at:]


def shortest(old: list[bytes], new: list[bytes]) -> int:
    """The fewest lines taken out and put in that turn old into new: the textbook table, as the slow reference."""
    row = list(range(len(new) + 1))
    for i, one in enumerate(old, 1):
        diagonal, row[0] = row[0], i
        for j, other in enumerate(new, 1):
            diagonal, row[j] = row[j], diagonal if one == other else 1 + min(row[j], row[j - 1])
    return row[-1]


def random_pair(rnd: random.Random, size: int, words: int) -> tuple[list[bytes], list[bytes]]:
    """Two texts of up to size lines out of words different ones."""
    return tuple([b"%d" % rnd.randrange(words) for _ in range(rnd.randrange(size + 1))] for _ in range(2))


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("abc", "abc", []),
        ("", "", []),
        ("", "ab", [Stretch(0, 0, 0, 2)]),
        ("ab", "", [Stretch(0, 2, 0, 0)]),
        ("abc", "aXc", [Stretch(1, 1, 1, 1)]),
        ("abcd", "aXcY", [Stretch(1, 1, 1, 1), Stretch(3, 1, 3, 1)]),
        ("a.b.c", "a.b.N.c", [Stretch(4, 0, 4, 2)]),
        ("a...b", "a..b", [Stretch(3, 1, 3, 0)]),
        ("1a.....b2", "3a.X...b4", [Stretch(0, 1, 0, 1), Stretch(3, 1, 3, 1), Stretch(8, 1, 8, 1)]),
        ("1aX...b2", "3a....b4", [Stretch(0, 1, 0, 1), Stretch(2, 1, 2, 1), Stretch(7, 1, 7, 1)]),
    ],
)
def test_the_stretches_of_a_small_edit(old: str, new: str, expected: list[Stretch]):
    """Equal texts have none; a rewritten line is one stretch, two separate ones are two; a line put in or taken out has
    an empty other side; one line of a run of equal ones that got words is one place."""
    assert changed_stretches(lines(old), lines(new)) == expected


@pytest.mark.parametrize(("steps", "reach_min", "reach_max"), [(1_000_000, 16, 512), (1, 1, 1), (1, 3, 3)])
def test_the_stretches_turn_the_old_text_into_the_new_one(
    monkeypatch: pytest.MonkeyPatch, steps: int, reach_min: int, reach_max: int
):
    """For any two texts, with a line both keep between two stretches and no empty stretch - also when the search gives
    up on the shortest answer after one or three differences."""
    monkeypatch.setattr(line_diff, "STEPS_MAX", steps)
    monkeypatch.setattr(line_diff, "REACH_MIN", reach_min)
    monkeypatch.setattr(line_diff, "REACH_MAX", reach_max)
    rnd = random.Random(20)
    for _ in range(3000):
        old, new = random_pair(rnd, 14, rnd.choice((1, 2, 4, 30)))
        stretches = changed_stretches(old, new)
        assert applied(old, new, stretches) == new
        assert all(s.old_n or s.new_n for s in stretches)
        for one, other in zip(stretches, stretches[1:], strict=False):
            kept = other.old_lo - (one.old_lo + one.old_n)
            assert kept > 0 and kept == other.new_lo - (one.new_lo + one.new_n)


def test_the_answer_is_as_short_as_the_reference():
    """While the search may look for as many differences as it needs, no edit is shorter than its answer."""
    rnd = random.Random(21)
    for _ in range(3000):
        old, new = random_pair(rnd, 12, rnd.choice((1, 2, 3, 6)))
        assert sum(s.old_n + s.new_n for s in changed_stretches(old, new)) == shortest(old, new)


def test_a_long_text_of_repeated_lines_is_compared_in_bounded_time():
    """200,000 lines of a hundred different ones, in another order on each side: nothing to skip and no short answer. The
    bound is a wide one: the search takes a second or two, and minutes without its limit."""
    rnd = random.Random(22)
    old, new = ([b"%d" % rnd.randrange(100) for _ in range(200_000)] for _ in range(2))
    began = time.monotonic()
    stretches = changed_stretches(old, new)
    assert time.monotonic() - began < 60
    assert applied(old, new, stretches) == new
