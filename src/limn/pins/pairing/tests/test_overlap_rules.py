"""The scores overlap_rules finds are the scores of every two blocks, without those below the bound."""

import random

import pytest

from limn.pins.pairing.model import BlockIndex, Count, Token
from limn.pins.pairing.overlap_rules import Overlaps, Scores, Work
from limn.pins.pairing.tests.cases import score
from limn.pins.pairing.token_rules import weights

LEAST = 0.24


def documents(seed: int) -> tuple[list[frozenset[Token]], list[frozenset[Token]]]:
    """Two documents of up to 14 blocks, each holding up to 6 tokens, some common and some rare."""
    rng = random.Random(seed)

    def one() -> list[frozenset[Token]]:
        return [
            frozenset(Token(f"W:{int(rng.paretovariate(0.6)) % 25}") for _ in range(rng.randint(0, 6)))
            for _ in range(rng.randint(1, 14))
        ]

    return one(), one()


def held(blocks: list[frozenset[Token]]) -> dict[BlockIndex, frozenset[Token]]:
    """The blocks by their index."""
    return {BlockIndex(k): tokens for k, tokens in enumerate(blocks)}


def half_for_odd(i: BlockIndex, j: BlockIndex) -> float:
    """A factor that keeps some pairs whole, halves some and forbids some."""
    return (1.0, 0.5, 1.0, 0.0)[(i + 2 * j) % 4]


@pytest.mark.parametrize("seed", range(60))
def test_no_score_of_the_bound_or_more_is_missed(seed):
    """Every two blocks scored one by one give the same scores, from the source's side and from the translation's, also
    when a document is scored in two parts."""
    source, translation = documents(seed)
    weight = weights(source, translation)
    expected = {
        (i, j): half_for_odd(BlockIndex(i), BlockIndex(j)) * score(a, b, weight)
        for i, a in enumerate(source)
        for j, b in enumerate(translation)
    }
    enough = {at: value for at, value in expected.items() if value >= LEAST}
    overlaps = Overlaps(held(source), held(translation), weight, half_for_odd, LEAST)
    row: Scores = {}
    col: Scores = {}
    work = Work(Count(10**9))
    cut_s, cut_t = len(source) // 2, len(translation) // 3
    parts = (range(cut_s), range(cut_t)), (range(cut_s, len(source)), range(cut_t, len(translation)))
    for part_s, part_t in parts:
        assert overlaps.score([BlockIndex(i) for i in part_s], [BlockIndex(j) for j in part_t], row, col, work)
    assert {(i, j): v for i, js in row.items() for j, v in js.items()} == pytest.approx(enough)
    assert {(i, j): v for j, is_ in col.items() for i, v in is_.items()} == pytest.approx(enough)


def test_scores_that_need_more_work_than_is_left_are_not_begun():
    """Neither side is touched, and the work that was not enough stays for a smaller region."""
    blocks = [frozenset({Token("C:a")}), frozenset({Token("C:b")})]
    overlaps = Overlaps(held(blocks), held(blocks), weights(blocks, blocks), lambda _i, _j: 1.0, LEAST)
    row: Scores = {}
    col: Scores = {}
    assert not overlaps.score([BlockIndex(0)], [BlockIndex(0)], row, col, Work(Count(1)))
    assert (row, col) == ({}, {})
    assert overlaps.score([BlockIndex(0)], [BlockIndex(0)], row, col, Work(Count(11)))
    assert (row, col) == ({0: {0: 1.0}}, {0: {0: 1.0}})
