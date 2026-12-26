"""Which blocks of two documents share enough to pair, or to stand in a pair's way, found without scoring every two.

The score of two blocks is the share of the weight they hold between them that both hold (token_rules.score). A pair needs
a score of a floor, and a rival only counts within a margin of it, so no score below floor - margin (least) decides
anything. Two blocks that reach least share at least that share of each one's own weight. With every block's tokens in
one order, the rarest first, such two blocks therefore have a token in common among their rare ones: the tokens before
the point from which the rest weigh less than that share (_rare). Only blocks that meet there are scored, so the tokens
half of a book holds cost nothing, and the scores left out are exactly those below least.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, MutableMapping, Sequence
from typing import TypeAlias

from limn.pins.pairing.model import BlockIndex, Count, Token

# Scores of one block against the blocks of the other document it shares enough with: block -> other -> score.
Scores: TypeAlias = MutableMapping[BlockIndex, MutableMapping[BlockIndex, float]]
Held: TypeAlias = Mapping[BlockIndex, frozenset[Token]]

SCORE_WORK = 8  # what one score costs beside the tokens it looks up, in units of Work
_SLACK = 1e-6  # what least is lowered by, so that no score a float's rounding puts at it is left out


class Work:
    """The work one alignment may still do. A step asks for all it needs before it starts."""

    def __init__(self, most: Count) -> None:
        """A budget of most units: a block met by a rare token, a token looked up for a score, and SCORE_WORK for each
        score."""
        self._left: int = most

    def take(self, units: Count) -> bool:
        """Whether units are left; they are spent only when they are."""
        if units > self._left:
            return False
        self._left -= units
        return True


class _Side:
    """The blocks of one document: what each holds of the weighed tokens, how much that weighs, its rare tokens, and
    the blocks each token is rare in."""

    def __init__(self, held: Held, weight: Mapping[Token, float], least: float) -> None:
        self.tokens: dict[BlockIndex, frozenset[Token]] = {}
        self.total: dict[BlockIndex, float] = {}
        self.rare: dict[BlockIndex, Sequence[Token]] = {}
        self.where: dict[Token, list[BlockIndex]] = {}
        for block, all_tokens in held.items():
            tokens = sorted((t for t in all_tokens if t in weight), key=lambda t: (-weight[t], t))
            self.tokens[block] = frozenset(tokens)
            self.total[block] = sum(weight[t] for t in tokens)
            self.rare[block] = _rare(tokens, weight, least * self.total[block])
            for token in self.rare[block]:
                self.where.setdefault(token, []).append(block)

    def meets(self, blocks: Sequence[BlockIndex], other: _Side) -> int:
        """How many times blocks meet a block of the other document by a rare token of both."""
        return sum(len(other.where.get(token, ())) for block in blocks for token in self.rare[block])

    def met(self, block: BlockIndex, other: _Side) -> frozenset[BlockIndex]:
        """The blocks of the other document that block meets."""
        return frozenset(k for token in self.rare[block] for k in other.where.get(token, ()))


def _rare(tokens: Sequence[Token], weight: Mapping[Token, float], share: float) -> Sequence[Token]:
    """The shortest head of tokens after which the rest weigh less than share."""
    rest = 0.0
    for k in range(len(tokens) - 1, -1, -1):
        rest += weight[tokens[k]]
        if rest >= share:
            return tokens[: k + 1]
    return tokens


class Overlaps:
    """The scores of blocks of two documents, each scored by the tokens source and translation give for it. factor is
    what the score of two blocks is multiplied by (0 to 1; 0: the two never pair)."""

    def __init__(
        self,
        source: Held,
        translation: Held,
        weight: Mapping[Token, float],
        factor: Callable[[BlockIndex, BlockIndex], float],
        least: float,
    ) -> None:
        """Index the blocks of both documents by their rare tokens."""
        self._weight: Mapping[Token, float] = weight
        self._factor: Callable[[BlockIndex, BlockIndex], float] = factor
        self._least: float = least - _SLACK
        self._source: _Side = _Side(source, weight, self._least)
        self._translation: _Side = _Side(translation, weight, self._least)

    def score(
        self, blocks_s: Sequence[BlockIndex], blocks_t: Sequence[BlockIndex], row: Scores, col: Scores, work: Work
    ) -> bool:
        """Put into row the scores of the source blocks blocks_s against the whole translation, and into col those of
        blocks_t against the whole source: every score of least or more. False, with neither touched, when work does
        not hold what that takes. A block that is not of this family is passed over."""
        own_s = [i for i in blocks_s if i in self._source.tokens]
        own_t = [j for j in blocks_t if j in self._translation.tokens]
        met = self._source.meets(own_s, self._translation) + self._translation.meets(own_t, self._source)
        if not work.take(Count(met)):
            return False
        scored = frozenset(own_s)
        met_s = {i: self._source.met(i, self._translation) for i in own_s}
        met_t = {j: self._translation.met(j, self._source) - scored for j in own_t}
        looked = sum(self._looked(i, j) for i, others in met_s.items() for j in others)
        looked += sum(self._looked(i, j) for j, others in met_t.items() for i in others)
        if not work.take(Count(looked)):
            return False
        for j in own_t:
            col[j] = {}
        for i, others in met_s.items():
            row[i] = self._found({j: self._value(i, j) for j in others})
            for j, value in row[i].items():
                if j in col:
                    col[j][i] = value
        for j, others in met_t.items():
            col[j].update(self._found({i: self._value(i, j) for i in others}))
        return True

    def _looked(self, i: BlockIndex, j: BlockIndex) -> int:
        """The work of the score of source block i and translation block j."""
        return SCORE_WORK + min(len(self._source.tokens[i]), len(self._translation.tokens[j]))

    def _value(self, i: BlockIndex, j: BlockIndex) -> float:
        """The score of source block i and translation block j."""
        factor = self._factor(i, j)
        if factor == 0.0:
            return 0.0
        a, b = self._source.tokens[i], self._translation.tokens[j]
        both = sum(self._weight[token] for token in a & b)
        union = self._source.total[i] + self._translation.total[j] - both
        return factor * both / union if union > 0 else 0.0

    def _found(self, scores: dict[BlockIndex, float]) -> dict[BlockIndex, float]:
        """scores without those too low to decide anything."""
        return {other: value for other, value in scores.items() if value >= self._least}
