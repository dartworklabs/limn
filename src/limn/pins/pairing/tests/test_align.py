"""The rules of spec §3 1:1 쌍의 근거 and 묶는 순서, one test each, on blocks made by hand."""

import pytest

from limn.pins.pairing import align_rules
from limn.pins.pairing.align_rules import (
    CONTAIN,
    FLOOR,
    MARGIN,
    OTHER_ENV,
    PAIR_CELLS,
    RANGES_MAX,
    REGION_CELLS,
    align,
    block_score,
    blocks_by_level,
)
from limn.pins.pairing.model import (
    Alignment,
    Block,
    BlockKind,
    Bundle,
    EnvName,
    FileRel,
    HeadingLevel,
    LineNo,
    SourceLine,
)
from limn.pins.pairing.tests.cases import align_texts, doc
from limn.pins.pairing.token_rules import tokens_of, weights


class Doc:
    """Blocks made one after another, each on its own lines of one file."""

    def __init__(self) -> None:
        self.blocks: list[Block] = []

    def add(
        self, kind: BlockKind, *lines: str, level: int | None = None, env: str | None = None, floating: bool = False
    ) -> "Doc":
        lo = (self.blocks[-1].hi + 2) if self.blocks else 1
        self.blocks.append(
            Block(
                FileRel("doc.tex"),
                LineNo(lo),
                LineNo(lo + len(lines) - 1),
                kind,
                None if level is None else HeadingLevel(level),
                None if env is None else EnvName(env),
                floating,
                tuple(SourceLine(x) for x in lines),
            )
        )
        return self

    def para(self, *lines: str) -> "Doc":
        return self.add("para", *lines)

    def head(self, text: str, level: int = 2) -> "Doc":
        return self.add("heading", text, level=level)

    def env(self, name: str, *lines: str, floating: bool = False) -> "Doc":
        return self.add("env", *lines, env=name, floating=floating)


def numbers(lo: int, hi: int) -> str:
    """The numbers lo..hi as one line: tokens of equal weight when each is held once on each side."""
    return " ".join(str(k) for k in range(lo, hi + 1))


def run(source: Doc, translation: Doc) -> Alignment:
    return align(source.blocks, translation.blocks, partial=False)


def shape(alignment: Alignment) -> list[tuple[str, str, tuple[int, ...], tuple[int, ...]]]:
    return [(b.level, b.how, b.source, b.translation) for b in alignment.bundles]


def bundle_with(alignment: Alignment, source_block: int) -> Bundle:
    (found,) = [b for b in alignment.bundles if source_block in b.source]
    return found


def test_the_constants_are_the_specs():
    assert (FLOOR, MARGIN, CONTAIN, OTHER_ENV) == (0.34, 0.10, 0.50, 0.5)
    assert (REGION_CELLS, PAIR_CELLS, RANGES_MAX) == (250_000, 4_000_000, 8)


def test_a_label_printed_once_in_each_document_pairs_blocks_of_one_kind():
    source = Doc().env("equation", "\\begin{equation}\\label{eq:a}", "x", "\\end{equation}").para("가")
    translation = Doc().env("equation", "\\begin{equation}\\label{eq:a}", "y", "\\end{equation}").para("B")
    assert shape(run(source, translation))[0] == ("block", "label", (0,), (0,))
    other_kinds = run(Doc().para("\\label{l:x} 가"), Doc().env("equation", "\\label{l:x} b"))
    assert [b for b in other_kinds.bundles if b.level == "block"] == []


def test_a_label_printed_twice_in_one_document_is_no_evidence():
    source = Doc().env("equation", "\\label{eq:one}", "p").env("equation", "\\label{eq:two}", "q")
    translation = Doc().env("equation", "\\label{eq:one}", "q").env("equation", "\\label{eq:one}", "p")
    assert [b for b in run(source, translation).bundles if b.how == "label"] == []


def test_a_block_linked_by_labels_to_two_blocks_goes_to_a_group():
    source = Doc().para("\\cite{h}").env("align", "\\label{eq:a} \\\\ \\label{eq:b}").para("\\cite{t}")
    translation = (
        Doc().para("\\cite{h}").env("equation", "\\label{eq:a}").env("equation", "\\label{eq:b}").para("\\cite{t}")
    )
    alignment = run(source, translation)
    assert shape(alignment) == [
        ("block", "tokens", (0,), (0,)),
        ("group", "between", (1,), (1, 2)),
        ("block", "tokens", (2,), (3,)),
    ]


def test_a_float_label_pair_is_a_pair_but_no_anchor():
    figure = ("\\begin{figure}", "\\caption{가}\\label{fig:a}", "\\end{figure}")
    source = Doc().env("figure", *figure, floating=True).para("\\cite{p1}").para("\\cite{p2}")
    translation = Doc().para("\\cite{p1}").para("\\cite{p2}").env("figure", *figure, floating=True)
    assert shape(run(source, translation)) == [
        ("block", "tokens", (1,), (0,)),
        ("block", "tokens", (2,), (1,)),
        ("block", "label", (0,), (2,)),
    ]


def test_the_longest_in_order_label_chain_is_the_anchors_and_crossed_pairs_are_set_aside():
    def equations(order: str) -> Doc:
        doc = Doc()
        for name in order:
            doc.env("equation", "\\label{eq:%s}" % name)
        return doc

    alignment = run(equations("abcd"), equations("acbd"))
    assert all(b.how == "label" for b in alignment.bundles)
    ordered, aside = alignment.bundles[:3], alignment.bundles[3:]
    assert [b.source for b in ordered] in ([(0,), (2,), (3,)], [(0,), (1,), (3,)])
    assert sorted(b.source for b in ordered + aside) == [(0,), (1,), (2,), (3,)]
    assert len(aside) == 1


def anchored(doc: Doc) -> Doc:
    """doc with a labelled equation after it, the same in both documents: an anchor that keeps a pad placed after it
    away from the pair before it (a lone block is absorbed only by a pair beside it)."""
    return doc.env("equation", "\\label{eq:anchor}")


def floor_case(total: int, shared: int) -> tuple[Doc, Doc]:
    """A source paragraph holding `total` tokens, a translation paragraph holding `shared` of them, every token of equal
    weight: the rest sit in an environment of the translation after an anchor (an environment never pairs with a
    paragraph, so it is no rival; the anchor keeps it from being absorbed by the pair)."""
    source = anchored(Doc().para(numbers(1, total)))
    translation = anchored(Doc().para(numbers(1, shared))).env("equation", numbers(shared + 1, total))
    return source, translation


def test_a_token_pair_needs_the_floor():
    assert shape(run(*floor_case(100, 33)))[0][:2] == ("group", "between")
    assert shape(run(*floor_case(50, 17)))[0] == ("block", "tokens", (0,), (0,))


def margin_case(rival_from: int, rival_side: str) -> tuple[Doc, Doc]:
    """Block X holds tokens 1..100, its partner Y 1..60 (score 0.60), and a rival Z beside Y holds rival_from..100
    (score (101 - rival_from) / 100). A pad environment makes every token held three times, so all weigh the same."""
    x = numbers(1, 100)
    y = numbers(1, 60)
    z = numbers(rival_from, 100)
    pad = numbers(1, rival_from - 1) + " " + numbers(61, 100)
    full = Doc().para(x).env("equation", pad)
    parts = Doc().para(y).para(z)
    return (full, parts) if rival_side == "translation" else (parts, full)


@pytest.mark.parametrize("side", ["translation", "source"])
def test_a_token_pair_needs_the_margin_over_every_rival_in_the_document(side):
    blocked = run(*margin_case(51, side))
    assert [b for b in blocked.bundles if b.level == "block"] == []
    kept = run(*margin_case(52, side))
    assert [(b.how, b.source, b.translation) for b in kept.bundles if b.level == "block"] == [("tokens", (0,), (0,))]


def test_blocks_of_other_kinds_never_pair():
    cases = [
        (Doc().head("\\section{\\cite{k}}"), Doc().para("\\cite{k}")),
        (Doc().para("\\cite{k}"), Doc().env("equation", "\\cite{k}")),
        (Doc().head("\\section{\\cite{k}}", 2), Doc().head("\\section{\\cite{k}}", 3)),
    ]
    for source, translation in cases:
        a, b = source.blocks[0], translation.blocks[0]
        ta, tb = tokens_of(a), tokens_of(b)
        assert block_score(a, b, ta, tb, weights([ta], [tb])) == 0.0
        assert [x for x in run(source, translation).bundles if x.level == "block"] == []
    item = Doc().add("item", "\\item \\cite{k}")
    assert shape(run(Doc().para("\\cite{k}"), item)) == [("block", "tokens", (0,), (0,))]


def test_two_environments_of_other_names_score_half():
    a = Doc().env("equation", "\\cite{k} 1 2").blocks[0]
    same = Doc().env("equation", "\\cite{k} 1 2").blocks[0]
    other = Doc().env("align", "\\cite{k} 1 2").blocks[0]
    held = tokens_of(a)
    weight = weights([held], [held])
    assert block_score(a, other, held, held, weight) == OTHER_ENV * block_score(a, same, held, held, weight)

    def case(shared: int) -> tuple[Doc, Doc]:
        source = anchored(Doc().env("equation", numbers(1, 100)))
        translation = anchored(Doc().env("align", numbers(1, shared))).para(numbers(shared + 1, 100))
        return source, translation

    assert [b for b in run(*case(60)).bundles if b.how == "tokens"] == []
    assert shape(run(*case(70)))[0] == ("block", "tokens", (0,), (0,))


def sections(*parts: tuple[str, str]) -> Doc:
    """A document of section headings, each followed by one paragraph."""
    doc = Doc()
    for heading, body in parts:
        doc.head(heading).para(body)
    return doc


def test_a_heading_without_a_label_is_scored_by_what_lies_under_it():
    source = sections(("\\section{방법}", "\\cite{m1} $a=b$"), ("\\section{결과}", "\\cite{r1} 42"))
    translation = sections(("\\section{Method}", "\\cite{m1} $a=b$"), ("\\section{Results}", "\\cite{r1} 42"))
    headings = [b for b in run(source, translation).bundles if b.source in ((0,), (2,))]
    assert [(b.level, b.how, b.translation) for b in headings] == [("block", "tokens", (0,)), ("block", "tokens", (2,))]
    unlike = sections(("\\section{Method}", "\\cite{x1}"), ("\\section{Results}", "\\cite{x2}"))
    assert [b for b in run(source, unlike).bundles if b.level == "block"] == []


def test_a_heading_pair_out_of_order_with_the_anchors_is_dropped():
    source = Doc().head("\\section{가}").para("\\cite{a}").env("equation", "\\label{e1}").head("\\section{나}")
    source.para("\\cite{b}")
    translation = Doc().head("\\section{B}").para("\\cite{b}").env("equation", "\\label{e1}").head("\\section{A}")
    translation.para("\\cite{a}")
    alignment = run(source, translation)
    assert [(b.how, b.source, b.translation) for b in alignment.bundles if b.level == "block"] == [
        ("label", (2,), (2,))
    ]


def test_what_lies_between_pairs_is_one_group():
    source = Doc().para("\\cite{a}").para("가").para("나").para("\\cite{b}")
    translation = Doc().para("\\cite{a}").para("X").para("\\cite{b}")
    assert shape(run(source, translation)) == [
        ("block", "tokens", (0,), (0,)),
        ("group", "between", (1, 2), (1,)),
        ("block", "tokens", (3,), (2,)),
    ]
    one = Doc().para("\\cite{a}").para("가").para("\\cite{b}")
    assert shape(run(one, translation))[1] == ("group", "between", (1,), (1,))
    empty = Doc().para("\\cite{a}").para("\\cite{b}")
    assert shape(run(one, empty))[1] == ("group", "between", (1,), ())
    assert shape(run(empty, translation))[1] == ("group", "between", (), (1,))


def test_a_lone_block_beside_a_pair_is_absorbed_when_the_pair_holds_more_than_half_of_it():
    source = Doc().para("\\cite{h}").para("\\cite{a1,a2} $x+y$ 3.14").para("\\cite{t}")
    rest = Doc().para("\\cite{h}").para("\\cite{a1,a2} $x+y$").para("then 3.14 it ends").para("\\cite{t}")
    assert bundle_with(run(source, rest), 1) == Bundle("group", "between", (1,), (1, 2))
    nothing = Doc().para("\\cite{h}").para("\\cite{a1,a2} $x+y$").para("then it ends").para("\\cite{t}")
    assert bundle_with(run(source, nothing), 1) == Bundle("block", "tokens", (1,), (1,))
    half_source = Doc().para("\\cite{h}").para("\\cite{a1,a2} $x+y$ 3.14").para("\\cite{t}").env("equation", "7")
    half = Doc().para("\\cite{h}").para("\\cite{a1,a2} $x+y$").para("3.14 and 7").para("\\cite{t}")
    assert bundle_with(run(half_source, half), 1) == Bundle("block", "tokens", (1,), (1,))


def test_a_region_over_250000_cells_is_a_section():
    def plain(n: int) -> Doc:
        doc = Doc()
        for _ in range(n):
            doc.para("가")
        return doc

    assert shape(run(plain(501), plain(500))) == [("section", "limit", tuple(range(501)), tuple(range(500)))]
    assert [b.level for b in run(plain(500), plain(500)).bundles] == ["group"]


def test_past_4000000_cells_the_rest_is_sections(monkeypatch):
    """Regions of 3 x 3 blocks between label anchors. Each region costs 13: its 9 cells and the 4 scores of its two
    cited blocks against their rivals. With the pair's limit at 30 the first two regions are aligned (26) and the
    third and every later one are sections. The real limit is the spec's 4,000,000."""
    monkeypatch.setattr(align_rules, "PAIR_CELLS", 30)

    def regions(lang: str) -> Doc:
        doc = Doc()
        for k in range(5):
            doc.env("equation", "\\label{eq:%d}" % k)
            doc.para("\\cite{a%d}" % k).para("%s%d" % (lang, k)).para("\\cite{b%d}" % k)
        return doc

    alignment = run(regions("가"), regions("X"))
    levels = [b.level for b in alignment.bundles if b.how != "label"]
    assert levels == ["block", "group", "block", "block", "group", "block", "section", "section", "section"]
    counts = blocks_by_level(alignment)
    assert (counts.block, counts.group, counts.section) == (9, 2, 3)


def test_the_scores_against_rivals_count_against_the_limit(monkeypatch):
    """Regions of one block a side, every block sharing a key with every block of the other document: each region has
    1 cell but reaches 11 blocks from each of its two blocks (10 by the shared key, 1 by its own), 23 in all. With the
    limit at 50 two regions are aligned and the rest are sections, so a document whose blocks share much costs no more
    than the limit."""
    monkeypatch.setattr(align_rules, "PAIR_CELLS", 50)

    def shared(n: int) -> Doc:
        doc = Doc()
        for k in range(n):
            doc.env("equation", "\\label{eq:%d}" % k).para("\\cite{all} \\cite{own%d}" % k)
        return doc

    alignment = run(shared(10), shared(10))
    levels = [b.level for b in alignment.bundles if b.how != "label"]
    assert levels == ["block", "block"] + ["section"] * 8


def test_a_label_written_twice_in_one_block_is_no_evidence():
    """A label counts each time the document writes it, twice in one block too: it is no label evidence. (The key
    is still a token both blocks hold, so the overlap rule may pair them; that is evidence of another kind.)"""
    alignment = align_texts(doc("가\\label{x}\\label{x}"), doc("B\\label{x}"))
    assert [b for b in alignment.bundles if b.how == "label"] == []
    once = align_texts(doc("가\\label{x}"), doc("B\\label{x}"))
    assert [(b.level, b.how) for b in once.bundles] == [("block", "label")]


def test_a_label_reference_or_citation_with_a_space_before_its_brace_is_read():
    """TeX skips the space between a command and its argument: `\\label {a}` writes the label a, so a document that
    writes it twice that way has no label evidence for it; `\\ref {x}` and `\\cite [p. 2] {k}` are read too."""
    twice = align_texts(doc("가 \\label{a} \\label {a}"), doc("one \\label{a}"))
    assert [b for b in twice.bundles if b.how == "label"] == []
    spaced = Block(
        FileRel("a.tex"), LineNo(1), LineNo(1), "para", None, None, False, (SourceLine("\\ref {x} \\cite [p. 2] {k}"),)
    )
    assert {"R:x", "C:k"} <= tokens_of(spaced)
