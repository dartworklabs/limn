"""Made-up material for the paragraph alignment tests: tiny source/translation pairs with the pairing a person holds
true written down, and the one-sided changes of a translation.

Every text here is invented for the test it serves. A case's truth maps a block of the source to the block of the
translation that says the same thing, by position in each document's block sequence; a one-to-one pair the alignment
makes outside that map joins two blocks that are not each other's translation.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

from limn.pins.application import latex_parser
from limn.pins.pairing.align_rules import align, kind_factor
from limn.pins.pairing.block_rules import FLOAT_ENVS
from limn.pins.pairing.model import Alignment, Block, Token
from limn.pins.pairing.reading_service import ReadDoc, read_document

PARSER = latex_parser()

HEAD = "\\documentclass{article}\n\\begin{document}\n"
TAIL = "\n\\end{document}\n"
FIG = "\\begin{figure}\n\\includegraphics{%s}\n\\caption{%s}\\label{%s}\n\\end{figure}"
EQ = "\\begin{equation}\\label{%s}\n%s\n\\end{equation}"


def score(a: frozenset[Token], b: frozenset[Token], weight: Mapping[Token, float]) -> float:
    """The share of the weight two blocks hold between them that both hold; 0 when they hold no weight."""
    union = sum(weight.get(token, 0.0) for token in a | b)
    if not union:
        return 0.0
    return sum(weight.get(token, 0.0) for token in a & b) / union


def block_score(
    a: Block, b: Block, a_tokens: frozenset[Token], b_tokens: frozenset[Token], weight: Mapping[Token, float]
) -> float:
    """The score of two blocks scored by a_tokens and b_tokens (a heading by under, another block by what it holds)."""
    factor = kind_factor(a, b)
    return factor * score(a_tokens, b_tokens, weight) if factor else 0.0


def doc(*blocks: str) -> str:
    """A one-file document whose body holds the given blocks in order, a blank line between two of them."""
    return HEAD + "\n\n".join(blocks) + TAIL


@dataclass(frozen=True)
class Case:
    """A source text, its translation, and the one-to-one pairs a person holds true (block index to block index)."""

    source: str
    translation: str
    truth: Mapping[int, int]


CASES: Mapping[str, Case] = {
    "two unevidenced paragraphs swapped": Case(
        doc(
            "\\section{가}\\label{s:a}",
            "첫째 문단은 배경을 말한다.",
            "둘째 문단은 한계를 말한다.",
            "\\section{나}\\label{s:b}",
        ),
        doc(
            "\\section{A}\\label{s:a}",
            "The second paragraph states the limits.",
            "The first paragraph gives the background.",
            "\\section{B}\\label{s:b}",
        ),
        {0: 0, 3: 3},
    ),
    "one paragraph dropped and another added": Case(
        doc("문단 가는 \\cite{k1} 을 따른다.", "문단 나는 번역에서 빠졌다.", "문단 다는 \\cite{k3} 을 따른다."),
        doc(
            "Paragraph A follows \\cite{k1}.",
            "A new remark only the translation has.",
            "Paragraph C follows \\cite{k3}.",
        ),
        {0: 0, 2: 2},
    ),
    "sections of one level in another order": Case(
        doc(
            "\\section{방법}",
            "방법은 \\cite{m1} 과 식 $a=b$ 를 쓴다.",
            "\\section{실험}",
            "실험은 \\cite{e1} 과 값 42 를 쓴다.",
        ),
        doc(
            "\\section{Experiments}",
            "The experiments use \\cite{e1} and the value 42.",
            "\\section{Method}",
            "The method uses \\cite{m1} and $a=b$.",
        ),
        {0: 2, 1: 3, 2: 0, 3: 1},
    ),
    "two paragraphs with the same keys swapped": Case(
        doc(
            "결과는 \\cite{smith2020} 과 그림~\\ref{fig:result} 에서 10\\% 다.",
            "한계도 \\cite{smith2020} 과 그림~\\ref{fig:result} 의 10\\% 에 있다.",
        ),
        doc(
            "The limit also lies in the 10\\% of \\cite{smith2020} and Fig.~\\ref{fig:result}.",
            "The result is 10\\% in \\cite{smith2020} and Fig.~\\ref{fig:result}.",
        ),
        {0: 1, 1: 0},
    ),
    "two labelled figures in another order": Case(
        doc(
            FIG % ("a.pdf", "가", "fig:a"),
            "두 그림 사이의 문단은 \\cite{mid} 를 따른다.",
            FIG % ("b.pdf", "나", "fig:b"),
        ),
        doc(
            FIG % ("b.pdf", "B", "fig:b"),
            "The paragraph between the figures follows \\cite{mid}.",
            FIG % ("a.pdf", "A", "fig:a"),
        ),
        {0: 2, 1: 1, 2: 0},
    ),
    "one label printed twice": Case(
        doc(EQ % ("eq:one", "a=1"), EQ % ("eq:two", "b=2")),
        doc(EQ % ("eq:one", "b=2"), EQ % ("eq:one", "a=1")),
        {0: 1},
    ),
    "a block with two labels split in two": Case(
        doc(
            "머리 문단은 \\cite{h1} 이다.",
            "\\begin{align}\nu &= v + w \\label{eq:first} \\\\\nx &= y - z \\label{eq:second}\n\\end{align}",
            "꼬리 문단은 \\cite{t1} 이다.",
        ),
        doc(
            "The head follows \\cite{h1}.",
            EQ % ("eq:first", "u = v + w"),
            EQ % ("eq:second", "x = y - z"),
            "The tail follows \\cite{t1}.",
        ),
        {0: 0, 2: 3},
    ),
}


@dataclass(frozen=True)
class Half:
    """A paragraph the translation splits in two, and the bundle the split must end in: one group of the source
    paragraph and both halves, or a one-to-one pair of the source paragraph and one half (the pair says where the
    translation is, but short of the whole of it)."""

    case: Case
    level: Literal["block", "group"]
    source: tuple[int, ...]
    translation: tuple[int, ...]


HALVES: Mapping[str, Half] = {
    "the rest holds what the source holds": Half(
        Case(
            doc(
                "머리 문단은 \\cite{h1} 이다.",
                "이 문단은 \\cite{a1,a2} 와 식 $x+y$ 를 쓰고 이어서 값 3.14 로 결론을 말한다.",
                "꼬리 문단은 \\cite{t1} 이다.",
            ),
            doc(
                "The head follows \\cite{h1}.",
                "This paragraph uses \\cite{a1,a2} and $x+y$.",
                "It then states the conclusion with the value 3.14.",
                "The tail follows \\cite{t1}.",
            ),
            {0: 0, 2: 3},
        ),
        "group",
        (1,),
        (1, 2),
    ),
    "the rest holds nothing": Half(
        Case(
            doc(
                "머리 문단은 \\cite{h1} 이다.",
                "이 문단은 \\cite{a1,a2} 와 식 $x+y$ 와 값 3.14 를 쓰고 이어서 결론을 말한다.",
                "꼬리 문단은 \\cite{t1} 이다.",
            ),
            doc(
                "The head follows \\cite{h1}.",
                "This paragraph uses \\cite{a1,a2}, $x+y$ and 3.14.",
                "It then states the conclusion.",
                "The tail follows \\cite{t1}.",
            ),
            {0: 0, 2: 3},
        ),
        "block",
        (1,),
        (1,),
    ),
}


@lru_cache(maxsize=256)
def blocks_of_text(text: str) -> tuple[Block, ...]:
    """The alignment blocks of a one-file document given as text, split as the server splits a manuscript file."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "paper"
        state = Path(folder) / "state"
        root.mkdir()
        state.mkdir()
        main = root / "main.tex"
        main.write_text(text, encoding="utf-8")
        read = read_document(main, root, state, FLOAT_ENVS, PARSER)
    assert isinstance(read, ReadDoc), read
    return read.blocks


def align_texts(source: str, translation: str) -> Alignment:
    """The alignment of two one-file documents given as text: each split into blocks as the server splits a
    manuscript file, then aligned by the production rule."""
    return align(blocks_of_text(source), blocks_of_text(translation), partial=False)


def block_pairs(alignment: Alignment) -> set[tuple[int, int]]:
    """The one-to-one pairs of an alignment, as (source block index, translation block index)."""
    return {(b.source[0], b.translation[0]) for b in alignment.bundles if b.level == "block"}


NEW_PARAGRAPH = "A paragraph that only the translation has, with no key, number or symbol of its own."
PERTURBATIONS = ("drop", "split", "merge", "swap", "insert")


def perturbations(text: str) -> Iterator[tuple[str, str]]:
    """Every one-sided change of a one-file document, as (name, changed text): each single-line paragraph longer
    than 200 characters is in turn dropped, split in two at a sentence end near its middle, merged with the paragraph
    after it, swapped with the paragraph after it, and followed by a new paragraph. A change that does not apply to a
    paragraph (no sentence end to split at, no paragraph right after it) is left out."""
    lines = text.splitlines()
    blocks = blocks_of_text(text)
    for at, block in enumerate(blocks):
        if block.kind != "para" or block.lo != block.hi or len(lines[block.lo - 1]) <= 200:
            continue
        after = blocks[at + 1] if at + 1 < len(blocks) else None
        follows = after is not None and after.kind == "para"
        before, line, rest = lines[: block.lo - 1], lines[block.lo - 1], lines[block.hi :]
        yield "drop", "\n".join(before + rest)
        cuts = [m.end() for m in re.finditer(r"\. (?=[A-Z])", line)]
        if cuts:
            cut = cuts[len(cuts) // 2]
            yield "split", "\n".join([*before, line[:cut].rstrip(), "", line[cut:], *rest])
        if follows and after is not None and after.lo == block.hi + 2:
            yield "merge", "\n".join(lines[: block.hi] + lines[block.hi + 1 :])
        if follows and after is not None:
            between, tail = lines[block.hi : after.lo - 1], lines[after.hi :]
            yield "swap", "\n".join([*before, *lines[after.lo - 1 : after.hi], *between, line, *tail])
        yield "insert", "\n".join([*lines[: block.hi], "", NEW_PARAGRAPH, *rest])
