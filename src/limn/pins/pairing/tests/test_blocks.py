"""Alignment blocks from line facts (spec §3 맞춤 블록): headings, environments, wrappers, list items and paragraphs, each
line in one block at most, blank and comment lines in none."""

import random
import re
import time
from dataclasses import replace

from limn.pins.pairing.block_rules import LIST_ENVS, WRAPPER_ENVS, BlockLines, blocks_of, overlapping
from limn.pins.pairing.model import (
    Block,
    BodyRange,
    EnvName,
    EnvSpan,
    FileRel,
    HeadingLevel,
    LineFact,
    LineNo,
    SourceLine,
    Span,
)

from helpers_cpu import cpu_budget

FILE = FileRel("paper.tex")
LEVELS = {"section": 2, "subsection": 3}


def facts_of(text: str) -> tuple[list[SourceLine], list[LineFact], list[EnvSpan]]:
    """Lines, facts and environment spans of a small text, read by hand: a line is blank, a comment (`%` first), a
    heading (`\\section`, `\\subsection`), an item (`\\item`) or text; environments pair by name."""
    lines = [SourceLine(line) for line in text.split("\n")]
    facts: list[LineFact] = []
    stack: list[tuple[str, int]] = []
    spans: list[EnvSpan] = []
    for n, line in enumerate(lines, 1):
        bare = line.strip()
        heading = re.match(r"\\(section|subsection)\b", bare)
        if not bare:
            facts.append(LineFact("blank"))
        elif bare.startswith("%"):
            facts.append(LineFact("comment"))
            continue
        elif heading:
            facts.append(LineFact("heading", HeadingLevel(LEVELS[heading[1]])))
        elif bare.startswith("\\item"):
            facts.append(LineFact("item"))
        else:
            facts.append(LineFact("text"))
        for m in re.finditer(r"\\(begin|end)\{([^}]*)\}", line):
            if m[1] == "begin":
                stack.append((m[2], n))
            else:
                name, at = stack.pop()
                assert name == m[2]
                spans.append(EnvSpan(LineNo(at), LineNo(n), EnvName(name)))
    return lines, facts, spans


def split(text: str, floats: frozenset[str] = frozenset()) -> tuple[Block, ...]:
    """The blocks of a small text whose whole is the body."""
    lines, facts, spans = facts_of(text)
    body = BodyRange(LineNo(1), LineNo(len(lines)))
    return blocks_of(FILE, lines, facts, spans, body, frozenset(EnvName(f) for f in floats))


def shape(blocks: tuple[Block, ...]) -> list[tuple[str, int, int]]:
    """Each block as (kind, first line, last line)."""
    return [(b.kind, b.lo, b.hi) for b in blocks]


def test_the_named_wrappers_and_lists():
    assert {"document", "abstract", "center", "flushleft", "flushright", "quote", "quotation", "frontmatter"} == set(
        WRAPPER_ENVS
    )
    assert {"itemize", "enumerate", "description"} == set(LIST_ENVS)


def test_a_heading_line_is_a_block_with_its_level():
    blocks = split("\\section{One}\nText under it.\n\\subsection{Two}\\label{s:two}")
    assert shape(blocks) == [("heading", 1, 1), ("para", 2, 2), ("heading", 3, 3)]
    assert [b.level for b in blocks] == [2, None, 3]
    assert blocks[0].lines == ("\\section{One}",)
    assert all(b.file == FILE for b in blocks)


def test_an_environment_is_one_block_from_begin_to_end():
    text = "\n".join(
        [
            "Before.",
            "\\begin{figure}",
            "\\begin{center}",
            "\\includegraphics{a.pdf}",
            "\\end{center}",
            "\\begin{itemize}",
            "\\item inside",
            "\\end{itemize}",
            "",
            "\\section{Not a heading here}",
            "\\end{figure}",
            "After.",
        ]
    )
    blocks = split(text)
    assert shape(blocks) == [("para", 1, 1), ("env", 2, 11), ("para", 12, 12)]
    assert blocks[1].env == "figure"
    assert blocks[1].level is None


def test_a_starred_environment_keeps_its_name_without_the_star():
    (block,) = split("\\begin{equation*}\nx = 1\n\\end{equation*}")
    assert block.env == "equation"


def test_a_wrapper_makes_no_block_and_its_inside_is_split():
    for wrapper in ("abstract", "center", "quote"):
        text = (
            "\\begin{%s}\nFirst paragraph.\n\nSecond paragraph.\n\\begin{equation}\nx\n\\end{equation}\n\\end{%s}"
            % (
                wrapper,
                wrapper,
            )
        )
        assert shape(split(text)) == [("para", 2, 2), ("para", 4, 4), ("env", 5, 7)], wrapper


def test_body_text_on_a_wrapper_or_list_line_is_kept():
    """Text after a wrapper's \\begin or before its \\end on the same line is body text TeX prints, so that line
    belongs to the paragraph or item it starts or ends (PR #605 review: an abstract written on two such lines was no
    block at all). The commands alone, with a list's option, still leave their line out."""
    assert shape(split("\\begin{abstract}First sentence.\nSecond sentence.\\end{abstract}")) == [("para", 1, 2)]
    text = "\\begin{quote}Opening line.\nMore.\n\nLast paragraph\nends here.\\end{quote}\nAfter."
    assert shape(split(text)) == [("para", 1, 2), ("para", 4, 5), ("para", 6, 6)]
    assert shape(split("\\begin{abstract}  \nText.\n\\end{abstract}")) == [("para", 2, 2)]
    text = "\\begin{itemize}\\item first\n\\item second\n\\item third\\end{itemize}"
    assert shape(split(text)) == [("item", 1, 1), ("item", 2, 2), ("item", 3, 3)]
    text = "\\begin{enumerate}[label=(\\alph*)]\n\\item a\ncontinued.\\end{enumerate}"
    assert shape(split(text)) == [("item", 2, 3)]


def test_a_wrapper_written_on_one_line_is_text_of_its_paragraph():
    """It parts nothing: the lines around it and it are one paragraph."""
    assert shape(split("Before.\n\\begin{center}Text.\\end{center}\nAfter.")) == [("para", 1, 3)]


def test_an_item_counts_inside_a_wrapper_in_a_list_and_nowhere_else_in_a_wrapper():
    """Outside a list, \\item on a wrapper's own line is text like the lines beside it."""
    text = "\\begin{itemize}\n\\begin{center}\n\\item a\n\\item b\n\\end{center}\n\\end{itemize}"
    assert shape(split(text)) == [("item", 3, 3), ("item", 4, 4)]
    assert shape(split("\\begin{center}\\item a\nb\n\\end{center}")) == [("para", 1, 2)]
    assert shape(split("\\begin{center}\na\n\\item b\\end{center}")) == [("para", 2, 3)]


def test_the_document_itself_is_no_block():
    """A body that shares its lines with the document's \\begin and \\end is split all the same."""
    assert shape(split("\\begin{document} One.\n\nTwo.\n\\end{document}")) == [("para", 1, 1), ("para", 3, 4)]


def test_only_a_list_takes_options_and_reading_a_file_is_no_body_text():
    """A bracket after a wrapper's \\begin is printed text; a list's option may hold a bracket in braces; a wrapper's
    own line that only reads files stays out of every block, so the file read there is spliced where the line stands
    (PR #605 reviews)."""
    assert shape(split("\\begin{quote}[emphasis added]\n\\end{quote}")) == [("para", 1, 1)]
    text = "\\begin{enumerate}[label={[\\arabic*]}]\n\\item First.\n\\end{enumerate}"
    assert shape(split(text)) == [("item", 2, 2)]
    text = "\\begin{enumerate}[label={[\\arabic*]}]\\item First.\n\\item Second.\n\\end{enumerate}"
    assert shape(split(text)) == [("item", 1, 1), ("item", 2, 2)]
    text = "\\begin{abstract}\\input{abstract_body}\nMore after it.\n\\input{tail}\\end{abstract}"
    assert shape(split(text)) == [("para", 2, 2)]


def test_list_options_end_at_their_own_bracket():
    """A bracket in braces nested to any depth, or escaped, does not end a list's option; two options are both
    options; an option left open is text (PR #605 stop-time review)."""
    text = "\\begin{enumerate}[label={\\textbf{\\arabic*.}}]\n\\item First.\n\\end{enumerate}"
    assert shape(split(text)) == [("item", 2, 2)]
    for options in ("[label={\\textbf{[\\arabic*]}}]", " [a] [b={\\x{]}}] ", "[label=\\]x]", "[a}]"):
        text = "\\begin{itemize}%s\\item First.\n\\item Second.\n\\end{itemize}" % options
        assert shape(split(text)) == [("item", 1, 1), ("item", 2, 2)], options
    text = "\\begin{itemize}[open {x}\n\\item First.\n\\end{itemize}"
    assert shape(split(text)) == [("para", 1, 1), ("item", 2, 2)]


def test_each_item_starts_a_block_and_the_list_lines_belong_to_none():
    text = "\n".join(
        [
            "Lead in.",
            "\\begin{itemize}",
            "\\item first",
            "goes on here",
            "\\item second",
            "\\begin{enumerate}",
            "\\item inner one",
            "\\item inner two",
            "\\end{enumerate}",
            "\\item third",
            "\\end{itemize}",
            "Lead out.",
        ]
    )
    assert shape(split(text)) == [
        ("para", 1, 1),
        ("item", 3, 4),
        ("item", 5, 5),
        ("item", 7, 7),
        ("item", 8, 8),
        ("item", 10, 10),
        ("para", 12, 12),
    ]


def test_a_starred_list_is_a_list():
    assert shape(split("\\begin{itemize*}\n\\item a\n\\item b\n\\end{itemize*}")) == [("item", 2, 2), ("item", 3, 3)]


def test_an_item_outside_a_list_is_text():
    assert shape(split("\\item not in a list")) == [("para", 1, 1)]


def test_the_rest_is_cut_at_blank_lines_and_block_edges():
    text = "\n".join(
        ["One a.", "One b.", "", "Two.", "\\section{H}", "Three.", "\\begin{table}", "t", "\\end{table}", "Four."]
    )
    assert shape(split(text)) == [
        ("para", 1, 2),
        ("para", 4, 4),
        ("heading", 5, 5),
        ("para", 6, 6),
        ("env", 7, 9),
        ("para", 10, 10),
    ]


def test_blank_and_comment_lines_belong_to_no_block():
    text = "\n".join(["% a comment", "", "Text.", "% trailing comment", "", "% between", "", "More.", ""])
    blocks = split(text)
    assert shape(blocks) == [("para", 3, 3), ("para", 8, 8)]


def test_a_comment_line_inside_a_paragraph_does_not_cut_it():
    """Only blank lines and block edges end a paragraph; a block starts and ends on a line that is not a comment."""
    assert shape(split("First line.\n% a sentence taken out\nLast line.\n% after")) == [("para", 1, 3)]


def test_lines_outside_the_body_are_in_no_block():
    lines, facts, spans = facts_of("Preamble text.\nBody one.\n\nBody two.\nAfter the body.")
    blocks = blocks_of(FILE, lines, facts, spans, BodyRange(LineNo(2), LineNo(4)), frozenset())
    assert shape(blocks) == [("para", 2, 2), ("para", 4, 4)]


def test_display_math_after_text_without_a_blank_line_is_its_own_block():
    """The spec's example: a pin widened to L124-L129 over text, an equation and text overlaps three blocks."""
    text = "\n".join(
        ["x"] * 123
        + ["The text before.", "\\begin{equation}", "a = b", "\\label{eq:x}", "\\end{equation}", "the text after."]
    )
    lines, facts, spans = facts_of(text)
    body = BodyRange(LineNo(124), LineNo(len(lines)))
    blocks = blocks_of(FILE, lines, facts, spans, body, frozenset())
    assert shape(blocks) == [("para", 124, 124), ("env", 125, 128), ("para", 129, 129)]
    assert overlapping(BlockLines(blocks), Span(FILE, LineNo(124), LineNo(129))) == (0, 1, 2)
    assert overlapping(BlockLines(blocks), Span(FILE, LineNo(126), LineNo(126))) == (1,)
    assert overlapping(BlockLines(blocks), Span(FileRel("other.tex"), LineNo(124), LineNo(129))) == ()


def test_a_float_block_is_marked_floating():
    text = "\\begin{figure}\nf\n\\end{figure}\n\\begin{table*}\nt\n\\end{table*}\n\\begin{equation}\ne\n\\end{equation}"
    blocks = split(text, floats=frozenset({"figure", "table"}))
    assert [(b.env, b.floating) for b in blocks] == [("figure", True), ("table", True), ("equation", False)]


def generated(rng: random.Random, depth: int = 0) -> list[str]:
    """A random body: paragraphs, blank and comment lines, headings, environments, wrappers and lists, nested."""
    out: list[str] = []
    for _ in range(rng.randint(1, 8)):
        pick = rng.random()
        if pick < 0.25:
            out.append("Some text %d." % rng.randint(0, 9))
        elif pick < 0.4:
            out.append("")
        elif pick < 0.5:
            out.append("% comment")
        elif pick < 0.6:
            out.append("\\section{S}")
        elif pick < 0.7:
            out.append("\\item an item")
        elif depth < 3:
            name = rng.choice(["equation", "figure", "abstract", "quote", "itemize", "enumerate", "table*"])
            inside = generated(rng, depth + 1)
            begin = "\\begin{%s}" % name + ("Head text." if rng.random() < 0.3 else "")
            end = ("Tail text." if rng.random() < 0.3 else "") + "\\end{%s}" % name
            out += [begin, *inside, end]
    return out


def test_no_line_is_in_two_blocks():
    rng = random.Random(7)
    for _ in range(400):
        lines = ["Preamble."] + generated(rng) + ["After."]
        text = "\n".join(lines)
        source_lines, facts, spans = facts_of(text)
        body = BodyRange(LineNo(2), LineNo(len(lines) - 1))
        blocks = blocks_of(FILE, source_lines, facts, spans, body, frozenset({EnvName("figure")}))
        for block in blocks:
            assert body.lo <= block.lo <= block.hi <= body.hi
            assert facts[block.lo - 1].kind not in ("blank", "comment")
            assert facts[block.hi - 1].kind not in ("blank", "comment")
            assert block.lines == tuple(source_lines[block.lo - 1 : block.hi])
        for before, after in zip(blocks, blocks[1:], strict=False):
            assert before.hi < after.lo


def test_the_blocks_of_a_range_are_the_ones_with_a_text_line_in_it():
    """For random bodies and any range, also one past the end: a block counts when one of the range's lines is a text
    line of it, and a block of another file never does."""
    rng = random.Random(11)
    for _ in range(200):
        lines = generated(rng)
        blocks = split("\n".join(lines))
        lo = rng.randint(1, len(lines) + 2)
        hi = lo + rng.randint(0, 6)
        text = {n for n, line in enumerate(lines, 1) if line and not line.startswith("%")}
        expected = [i for i, b in enumerate(blocks) if text & {*range(lo, hi + 1)} & {*range(b.lo, b.hi + 1)}]
        other = tuple(replace(b, file=FileRel("other.tex")) for b in blocks)
        assert list(overlapping(BlockLines(blocks), Span(FILE, LineNo(lo), LineNo(hi)))) == expected
        assert overlapping(BlockLines(other + blocks), Span(FILE, LineNo(lo), LineNo(hi))) == tuple(
            i + len(other) for i in expected
        )


def test_many_ranges_in_a_long_document_are_looked_up_in_time():
    """300 pins in a file of 20,000 paragraphs: only the blocks a range reaches are read, not a line test set up for
    each of them."""
    blocks = split("text\n\n" * 20_000)
    started = time.process_time()  # a busy machine lengthens the wait, not the work
    by_line = BlockLines(blocks)
    found = [overlapping(by_line, Span(FILE, LineNo(n), LineNo(n + 2))) for n in range(1, 40_000, 134)]
    assert time.process_time() - started < cpu_budget(0.9)
    assert found[1] == (67, 68)


def test_a_file_whose_blocks_another_file_splits_is_looked_up_on_both_sides():
    """An input in the middle of a file puts its blocks between the file's own: a range that spans the input line finds
    the blocks before and after it, by their place in reading order, and none of the input's."""
    own = split("before\n\n\n\nafter\n\nlast")
    read = tuple(replace(b, file=FileRel("input.tex")) for b in split("one\n\ntwo"))
    by_line = BlockLines(own[:1] + read + own[1:])
    assert overlapping(by_line, Span(FILE, LineNo(1), LineNo(5))) == (0, 3)
    assert overlapping(by_line, Span(FILE, LineNo(6), LineNo(9))) == (4,)
    assert overlapping(by_line, Span(FileRel("input.tex"), LineNo(2), LineNo(5))) == (2,)


def test_a_range_over_only_blank_or_comment_lines_overlaps_no_block():
    """Spec §3: blank and comment lines are in no block, so a range of them alone overlaps none - also a comment line
    a paragraph keeps whole, or a blank or comment line inside an environment."""
    blocks = split("가\n% note\n나\n\n\\begin{equation}\na\n\n% c\n\\end{equation}")
    assert shape(blocks) == [("para", 1, 3), ("env", 5, 9)]
    assert overlapping(BlockLines(blocks), Span(FILE, LineNo(2), LineNo(2))) == ()
    assert overlapping(BlockLines(blocks), Span(FILE, LineNo(7), LineNo(8))) == ()
    assert overlapping(BlockLines(blocks), Span(FILE, LineNo(2), LineNo(3))) == (0,)
    assert overlapping(BlockLines(blocks), Span(FILE, LineNo(6), LineNo(6))) == (1,)
