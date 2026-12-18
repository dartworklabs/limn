"""What survives translation, how much each thing weighs, and the score of two blocks (spec §3 번역해도 남는 것)."""

import math

from limn.pins.pairing.model import Block, FileRel, LineNo, SourceLine, Token
from limn.pins.pairing.token_rules import held, score, tokens_of, weights


def block(*lines: str) -> Block:
    """A paragraph block of the given lines."""
    return Block(
        FileRel("a.tex"), LineNo(1), LineNo(len(lines)), "para", None, None, False, tuple(SourceLine(x) for x in lines)
    )


def bag(*tokens: str) -> frozenset[Token]:
    """A set of tokens."""
    return frozenset(Token(t) for t in tokens)


def test_what_survives_translation_is_collected():
    found = tokens_of(
        block(
            "\\label{sec:x} See \\ref{fig:a}, \\eqref{eq:c} and \\cref{eq:a,eq:b}.",
            "As \\citep[p.~3]{smith2020, lee2021} and \\textcite{kim2019} show, \\includegraphics[width=2cm]{figs/a.pdf}",
            "\\input{part} with $x + y = 2$ and \\(a\\), \\SI{12.5}{kW} COP 3,000 \\textbf{bold} \\emph{e} \\newterm{z}.",
            "% \\cite{hidden} 77 not read",
        )
    )
    assert {t for t in found if not t.startswith("W:")} == {
        "L:sec:x",
        "R:fig:a",
        "R:eq:c",
        "R:eq:a",
        "R:eq:b",
        "C:smith2020",
        "C:lee2021",
        "C:kim2019",
        "G:figs/a.pdf",
        "G:part",
        "M:x+y=2",
        "M:a",
        "X:SI",
        "X:newterm",
        "N:12.5",
        "N:3,000",
    }
    assert {t for t in found if t.startswith("W:")} == {
        "W:see",
        "W:and",
        "W:as",
        "W:show",
        "W:with",
        "W:kw",
        "W:cop",
        "W:bold",
    }


def test_a_korean_text_keeps_its_latin_terms_and_numbers():
    assert tokens_of(block("공기열원 히트펌프(ASHP)의 COP는 3.2이고 \\cite{han2019} 를 따른다.")) == bag(
        "W:ashp", "W:cop", "N:3.2", "C:han2019"
    )


def test_a_token_only_one_document_has_weighs_nothing():
    weight = weights([bag("C:a", "W:heat")], [bag("C:a", "W:the")])
    assert set(weight) == {"C:a"}


def test_weight_is_log_of_one_plus_blocks_over_holders():
    source = [bag("C:a"), bag("C:a", "N:1"), bag()]
    translation = [bag("C:a", "N:1"), bag()]
    weight = weights(source, translation)
    assert math.isclose(weight[Token("C:a")], math.log(1 + 5 / 3))
    assert math.isclose(weight[Token("N:1")], math.log(1 + 5 / 2))


def test_score_is_the_shared_share_of_weight():
    weight = {Token("A"): 1.0, Token("B"): 2.0, Token("C"): 3.0}
    assert math.isclose(score(bag("A", "B", "X"), bag("B", "C"), weight), 2 / 6)
    assert score(bag("A"), bag("A"), weight) == 1.0
    assert score(bag("X"), bag("X"), weight) == 0.0
    assert score(bag(), bag(), weight) == 0.0


def test_held_leaves_words_out():
    weight = {Token("W:heat"): 5.0, Token("N:3"): 1.0, Token("C:k"): 1.0}
    assert held(bag("W:heat", "N:3", "C:k"), bag("N:3", "W:heat"), weight) == 0.5
    assert held(bag("W:heat"), bag("W:heat"), weight) == 0.0
    assert held(bag("N:3", "C:k"), bag("N:3", "C:k"), weight) == 1.0
