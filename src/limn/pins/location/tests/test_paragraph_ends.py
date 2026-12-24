"""Where a drag's paragraph ends: SyncTeX's lines that the drag is not on, and the rungs widened from them.

A LuaLaTeX build names the space at the end of a paragraph's last printed line, and the gap below it, by the line that
ended the paragraph - the blank line after it, the next \\item, the \\end of its list, the \\begin of a list that follows.
A drag across that last line came back with that line too, and the paragraph rung widened from it ran on into the next
block: a heading, a figure, the next item, or a list above a heading the drag was on
(docs/handbook/domain.md §범위 사다리). These tests pin the pure rules in limn.pins.location.mapping; the real build
is RealLuaLatex at the end.

Run: uv run pytest -q src/limn/pins/location/tests/test_paragraph_ends.py
"""

import functools
import re
import subprocess
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st

from limn.pins.location import mapping, source

from helpers import needs_tex

ENVS = ("figure", "table", "algorithm", "equation", "align", "itemize", "enumerate", "minipage")

# CPU seconds reference_read took where the CPU budgets of the tests below were set (CPython 3.14): each budget is
# counted in it (cpu_budget), so a slower machine or Python is given longer, and a regression these tests catch there
# costs as many budgets anywhere.
REFERENCE_READ = 0.008


@functools.cache
def reference_read() -> float:
    """CPU seconds this interpreter takes to read 1,200,000 characters one at a time, the work the functions timed below
    do: the least of three reads, so a busy moment counts less. It is read once a test process."""
    text = "ab\\{[ " * 200_000
    best = float("inf")
    for _ in range(3):
        start = time.process_time()
        count = 0
        for char in text:
            if char == "\\":
                count += 1
        best = min(best, time.process_time() - start)
    return best


def cpu_budget(seconds: float) -> float:
    """The CPU seconds a test may take here for one that took well under seconds where the budgets were set: seconds
    times how many times longer reference_read takes here than REFERENCE_READ, and never less than seconds (a test of
    3.10 on a CI runner read 5,000 runs of escaped brackets in 0.56 s against a fixed 0.5 s)."""
    return seconds * max(1.0, reference_read() / REFERENCE_READ)


# A proposal written one sentence per line, with the shapes the drags above went wrong on: a heading macro LaTeX's
# \section rule does not know, a paragraph right before a list, a list, and a heading box right after a list.
PROPOSAL = (
    "\\nrfsubsection{2)}{Plan}",  # 1
    "",  # 2
    "Firstsentence opens the plan.",  # 3
    "Secondsentence follows it.",  # 4
    "Thirdsentence closes it.",  # 5
    "",  # 6
    "\\nrfsubsection{3)}{Budget}",  # 7
    "",  # 8
    "Budgetsentence stands alone.",  # 9
    "\\begin{itemize}",  # 10
    "  \\item Itemone holds one sentence.",  # 11
    "  \\item Itemtwo holds another.",  # 12
    "\\end{itemize}",  # 13
    "",  # 14
    "\\nrfbox{Yearthree milestone}",  # 15
    "",  # 16
    "Closing words follow.",  # 17
)


def weights(*tokens: str) -> list[tuple[str, float]]:
    """The weights TokenCache gives words that each occur on one line of PROPOSAL."""
    return [(t, 0.5) for t in tokens]


def traced(tokens: tuple[str, ...], synctex: tuple[int, int]) -> mapping.Traced:
    """trace_range of a drag whose words are tokens and whose SyncTeX answer is synctex, on PROPOSAL."""
    found = mapping.trace_range(weights(*tokens), PROPOSAL, synctex, ENVS)
    assert found is not None
    return found


def rungs(t: mapping.Traced) -> dict[str, tuple[int, int]]:
    """Every rung of a traced ladder as name -> (lo, hi)."""
    return {lv["level"]: (lv["lo"], lv["hi"]) for lv in t.levels}


# ---------------------------------------------------------------- SyncTeX's range loses the lines the drag is not on


def test_a_drag_on_a_last_line_leaves_out_the_blank_line_that_ended_the_paragraph():
    """SyncTeX answers 5-6 for the last sentence: the blank line 6 goes, and the paragraph stops before the heading."""
    t = traced(("Thirdsentence",), (5, 6))
    assert (t.raw_lo, t.raw_hi) == (5, 5)
    assert (t.default_level, t.lo, t.hi) == ("para", 3, 5)


def test_a_drag_on_a_paragraph_leaves_out_the_list_that_follows_it_in_raw():
    """The \\begin{itemize} that ended the paragraph and the first item, which holds none of the drag's words, go."""
    t = traced(("Budgetsentence",), (9, 11))
    assert (t.raw_lo, t.raw_hi) == (9, 9)


def test_a_drag_on_an_item_leaves_out_the_next_item():
    """The next \\item ended the first item's paragraph; it holds none of the drag's words, so it is not the drag."""
    t = traced(("Itemone",), (11, 12))
    assert (t.raw_lo, t.raw_hi) == (11, 11)


def test_a_drag_on_the_last_item_leaves_out_the_end_of_its_list():
    """The \\end{itemize} that ended the last item has no text of its own."""
    t = traced(("Itemtwo",), (12, 13))
    assert (t.raw_lo, t.raw_hi) == (12, 12)


def test_a_drag_on_a_heading_box_leaves_out_the_list_above_it():
    """SyncTeX answered 12-15 for the heading box 15: the item, the list's end and the blank line above it go, and the
    default is the heading - not the list above it, which held none of the drag (it was saved at 0%)."""
    t = traced(("Yearthree", "milestone"), (12, 15))
    assert (t.raw_lo, t.raw_hi) == (15, 15)
    assert (t.default_level, t.lo, t.hi, t.score) == ("para", 15, 15, 1.0)


def test_end_lines_that_hold_the_drag_stay():
    """A drag over the whole paragraph: both end lines hold its words, so SyncTeX's range stands as it came."""
    t = traced(("Firstsentence", "Thirdsentence"), (3, 5))
    assert (t.raw_lo, t.raw_hi) == (3, 5)


def test_lines_without_text_go_even_with_no_words_to_weigh():
    """With nothing weighed (a picture, words on too many lines) the blank line and the \\end line still go."""
    t = mapping.trace_range([], PROPOSAL, (12, 14), ENVS)
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (12, 12)


def test_a_line_holding_none_of_the_words_stays_when_no_line_holds_them():
    """The words are on another line of the file: the range has no line that holds them, so none is taken for the drag
    and SyncTeX's range is weighed as it came (the text path may still win)."""
    lines = ("\\begin{figure}", "\\includegraphics{a.pdf}", "\\caption{x}", "\\end{figure}", "", "rareone raretwo")
    t = mapping.trace_range([("rareone", 1.0), ("raretwo", 1.0)], lines, (2, 3), ENVS)
    assert t is not None
    assert (t.via, t.raw_lo) == ("text", 6)


def test_a_line_of_common_words_the_drag_printed_stays():
    """The paragraph's second line has only words too common to weigh, but the drag printed them: it is the drag, and
    only the next paragraph's line, whose words the drag never printed, goes."""
    lines = ("Rareword opens here.", "First paragraph line two.", "", "Body other words.")
    printed = Counter(("Rareword", "opens", "here", "First", "paragraph", "line"))
    t = mapping.trace_range([("Rareword", 0.5)], lines, (1, 4), ENVS, printed)
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 2)


def test_the_next_item_goes_with_no_words_weighed():
    """A file too small to weigh any word: the next item still goes, since the drag printed none of its words and the
    first item's words are all printed."""
    printed = Counter(("Itemone", "holds", "sentence"))
    t = mapping.trace_range([], PROPOSAL, (11, 12), ENVS, printed)
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (11, 11)


def test_a_line_whose_printed_word_the_rest_cannot_account_for_stays():
    """A drag over 'Alpha.' and the first word of the next paragraph printed Alpha twice; the first line holds it once,
    so the next paragraph's line is the drag's too, though most of its words were not printed (review round 1)."""
    lines = ("\\noindent Alpha.", "", "\\noindent Alpha finishes the result.")
    t = mapping.trace_range([], lines, (1, 3), ENVS, Counter(("Alpha", "Alpha")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 3)


def test_a_line_drawing_a_picture_stays():
    """A drag over a picture and the text under it printed only the text; the picture's file name is no printed word,
    and the picture is the drag's (review round 1)."""
    lines = ("\\noindent\\includegraphics{diagram.pdf}", "", "\\noindent Captionword.")
    t = mapping.trace_range([("Captionword", 1.0)], lines, (1, 3), ENVS, Counter(("Captionword",)))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 3)


def test_a_key_argument_is_no_printed_word():
    """A reference's key (fig:concept) prints as a number, not as the word concept: the line of common words the drag
    printed is still the drag's, and the next item that it did not print goes."""
    lines = ("\\begin{itemize}", "  \\item See \\ref{fig:concept} here.", "  \\item Another thing.", "\\end{itemize}")
    t = mapping.trace_range([], lines, (2, 3), ENVS, Counter(("here",)))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (2, 2)


def test_a_begin_line_that_prints_the_drags_words_stays():
    """An environment whose opening line prints a title the drag covered: that line is the drag's (review round 1)."""
    lines = ("\\begin{tcolorbox}[title=Resultheading]", "Bodyword.", "\\end{tcolorbox}")
    t = mapping.trace_range([], lines, (1, 2), ENVS, Counter(("Resultheading", "Bodyword")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 2)


def test_a_bare_item_line_goes():
    """An \\item on a line of its own prints only a bullet; as the range's end after the item the drag was on, it goes
    like an \\end line (review round 1)."""
    lines = ("\\begin{itemize}", "\\item Resultword.", "\\item", "Other item text.", "\\end{itemize}")
    t = mapping.trace_range([("Resultword", 1.0)], lines, (2, 3), ENVS, Counter(("Resultword",)))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (2, 2)


def test_a_begin_line_with_options_goes():
    """A figure opened right after the paragraph (no blank line) ends it; its \\begin line with a placement option
    prints nothing, so as the range's end it goes."""
    lines = ("Rareword sentence here.", "\\begin{figure}[t]", "\\includegraphics{a.pdf}", "\\end{figure}")
    t = mapping.trace_range([("Rareword", 1.0)], lines, (1, 2), ENVS, Counter(("Rareword", "sentence", "here")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 1)


def test_a_line_holding_a_weighed_word_stays_though_another_line_holds_it_too():
    """Both lines hold the drag's rare word and the drag printed it once: which one it was on cannot be told, so neither
    goes - losing the line the drag was on is worse than keeping one it was not."""
    lines = ("Rareone opens here.", "Rareone again with other words.")
    t = mapping.trace_range([("Rareone", 1.0)], lines, (1, 2), ENVS, Counter(("Rareone", "opens", "here")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 2)


def test_a_line_of_math_stays():
    """A displayed equation prints no word token but prints: it is never taken for a line without text."""
    lines = ("Rareword before the equation:", "\\[ E = mc^2 \\]", "", "Body other words.")
    t = mapping.trace_range([("Rareword", 1.0)], lines, (1, 2), ENVS, Counter(("Rareword", "before", "equation")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 2)


def test_a_line_of_math_commands_at_the_ranges_last_line_stays():
    """A line in displayed math whose commands print symbols and no word (\\alpha) stays as the range's last line, the
    drag having gone on into the equation: math opened in the range by an environment, \\[ or $$, or above the range,
    a comment line between, or by a $ after an \\href whose URL holds a % that starts no comment, in an argument left
    open on its line (\\myref{$x, which a macro named like a reference may print) or after a \\label key going on below
    (\\label{eq:$x%); an \\end{equation} line below it, and a \\medskip below an equation or \\[ \\] math closed, still
    go (review round 19: a drag on a sentence and the equation below a blank line lost the equation, and the blank line
    kept the paragraph rung from reaching it; two stop-time reviews: reading every such argument as a key to the
    line's end lost the \\alpha below \\myref{$x, and reading none so lost the one below \\label{eq:$x%)."""
    eq = ("Rareword before the equation.", "", "\\begin{equation}", "% a note", "\\alpha", "\\end{equation}")
    printed = {"Rareword": 1, "before": 1, "equation": 1}
    assert trace(eq, (1, 5), [("Rareword", 0.5)], printed) == (1, 5, "para", 1, 6)
    assert trace(eq, (1, 6), [("Rareword", 0.5)], printed) == (1, 5, "para", 1, 6)
    for opens, closes in (("\\[", "\\]"), ("$$", "$$")):
        shown = ("Rareword before:", opens, "  \\alpha", closes, "", "Body other words.")
        assert trace(shown, (1, 3), [("Rareword", 0.5)], {"Rareword": 1, "before": 1}) == (1, 3, "para", 1, 4)
    above = ("\\begin{align}", "  a &= b \\\\", "  c &= d \\\\", "  \\alpha", "\\end{align}", "", "Rareword after.")
    assert trace(above, (3, 4), [], {}) == (3, 4, "env", 1, 5)
    for opens, closes, last in (("\\begin{equation}", "\\end{equation}", 3), ("\\[", "\\]", 4)):
        closed = ("Rareword before:", opens, "  x + y", closes, "\\medskip", "", "Next words.")
        assert trace(closed, (1, 5), [("Rareword", 0.5)], {"Rareword": 1, "before": 1}) == (1, last, "para", 1, 5)
    for link in ("\\href[pdfnewwindow]{https://a.org/%20}", "\\href[page=\\%]{https://a.org/%20}"):
        linked = [f"Rareword at {link}{{site}} where $x =", "  \\alpha", "+ y$ holds."]
        assert mapping.drop_closing_lines([], {"Rareword": 1}, linked, 1, 2) == (1, 2), link
    printing = ["\\def\\myref#1{#1}", "Rareword before \\myref{$x", "  \\alpha", "+ y$} here."]
    assert mapping.drop_closing_lines([], {"Rareword": 1}, printing, 2, 3) == (2, 3)
    for key, rest in (("eq:$x", "y}"), ("eq:$x", "$y}"), ("eq:x", "$y}")):
        labeled = [f"See \\label{{{key}%", f"{rest}, the result holds and $z +", "  \\alpha", "+ w$ here."]
        assert mapping.drop_closing_lines([], {"result": 1}, labeled, 2, 3) == (2, 3), labeled
    for rest in ("y}", "$y}"):
        above = ["See \\label{eq:$x%", rest, "the result holds and $z +", "  \\alpha", "+ w$ here."]
        assert mapping.drop_closing_lines([], {"result": 1}, above, 3, 4) == (3, 4), above


def test_a_key_left_open_holds_the_lines_below_up_to_its_brace():
    """A reference or citation key left open at a line's end (\\label{eq:$x%) holds the lines below up to its }, no
    delimiter in it: an escaped \\} or \\% and a comment go on with the key, a blank line ends it, a { in it ends the
    key's reading so the line reads as holding no key, and the key's text is read in the math open around it
    (stop-time review: the $ on a \\label key's second line opened math, and the \\alpha below lost the math it sat
    in)."""
    key = mapping.KEY_OPEN
    assert mapping.math_spans("See \\label{eq:$x% note", "") == (key, False)
    assert mapping.math_spans("a = \\label{eq:x", "$") == (key + "$", True)
    assert mapping.math_spans("$y% note", key) == (key, False)
    assert mapping.math_spans("% note", key + "$") == (key + "$", False)
    assert mapping.math_spans("  eq:b%", key + "\\end") == (key + "\\end", True)
    assert mapping.math_spans("$y\\}\\%$z}, then $w", key) == ("$", True)
    assert mapping.math_spans("y}, then", key + "$") == ("$", True)
    assert mapping.math_spans("a{b}c}, then $w", key) == ("$", True)
    assert mapping.math_spans("", key + "$") == ("", False)


def test_a_line_of_math_commands_at_the_ranges_first_line_goes():
    """As the range's first line, a line of math commands goes like any line with nothing printable: SyncTeX may name a
    drag on the paragraph or the figure below an equation for the equation's line, and keeping it made the equation
    the default rung and handed the figure's pin to the prose that repeats its words (review round 19)."""
    eq = ("\\begin{equation}", "\\alpha", "\\end{equation}", "")
    printed = {"Rareword": 1, "begins": 1, "here": 1}
    assert trace((*eq, "Rareword begins here."), (2, 5), [("Rareword", 0.5)], printed) == (5, 5, "para", 5, 5)
    figure = (*eq, "\\begin{figure}", "\\includegraphics{plot.pdf}", "\\end{figure}", "", "Calibration converged.")
    tw = [("Calibration", 0.5), ("converged", 0.5)]
    assert trace(figure, (2, 6), tw, {"Calibration": 1, "converged": 1}) == (6, 6, "env", 5, 7)


# ---------------------------------------------------------------- a box around a display or a table of symbols

# The equation the boxes below are drawn around or beside, and what its box prints: no word of four letters.
HEAT = ("\\begin{equation}", "  Q = m c_p (T_{in} - T_{out})", "\\end{equation}")
HEAT_PRINTED = "Q = m cp (Tin \u2212 Tout ) (3)"


def boxed(
    lines: tuple[str, ...],
    synctex: tuple[int, int],
    named: tuple[int, ...],
    printed: str = "",
    *,
    tw: mapping.TokenWeights = (),
) -> mapping.Traced:
    """trace_range for a box that printed printed, whose points SyncTeX puts on the lines of the range synctex and what
    it prints on the lines named."""
    envs = (*ENVS, "gather", "tabular", "tabularx")
    t = mapping.trace_range(tw, lines, synctex, envs, mapping.printed_words(printed), named=named)
    assert t is not None
    return t


def test_a_box_around_a_display_or_table_of_symbols_stays_on_it():
    """SyncTeX names the \\end line for all of a display and for all of a tabularx, whose symbols are no words to weigh.
    A box around one that reaches the white space above or below it comes back with the text there as well: the text
    goes, and the default is the display or the table."""
    for env, rows in (
        ("equation", ["  Q = m c_p (T_{in} - T_{out})"]),
        ("gather*", ["  a = b \\\\", "  c = d"]),
        ("align", ["  \\alpha &= \\beta"]),
        ("tabularx", ["$\\checkmark$ & $\\times$ \\\\", "\\bottomrule"]),
    ):
        lines = ("Rareword before.", "", f"\\begin{{{env}}}", *rows, f"\\end{{{env}}}", "", "\\subsection{Results}", "")
        end = 4 + len(rows)
        for printed in ("", HEAT_PRINTED):
            for synctex in ((end, end + 2), (end, end + 3), (2, end), (1, end + 2)):
                t = boxed((*lines, "Other words."), synctex, (end,), printed)
                assert (t.default_level, t.lo, t.hi) == ("env", 3, end), (env, synctex)


def test_what_prints_nothing_after_an_end_line_leaves_it_the_end_of_its_body():
    """A comment, a \\noindent, a \\label, a \\par, a space or the brace of a group around a table after \\end is no text:
    a box around the display stays on it. Text after \\end is, so the box is answered as when nothing says what line it
    prints."""
    for after in ("", ".", " % the balance", "\\noindent", "\\label{eq:heat}", "\\par", "}", "\\vspace{-1mm}"):
        lines = ("The balance is", *HEAT[:2], HEAT[2] + after, "", "\\subsection{Results}")
        for synctex in ((4, 6), (1, 4)):
            t = boxed(lines, synctex, (4,), HEAT_PRINTED)
            assert (t.lo, t.hi) == (2, 4), (after, synctex)
    lines = ("", *HEAT[:2], HEAT[2] + " so $c_p$ is that of air.", "", "\\subsection{Results}")
    assert boxed(lines, (4, 6), (4,), "cp") == boxed(lines, (4, 6), (), "cp")


def test_a_box_is_on_the_display_whose_lines_are_all_it_prints():
    """Of two displays in SyncTeX's range the box is on the one whose lines SyncTeX names for all that the box prints,
    first or second. When it prints something of both, or of the heading below, no display is taken for the box's, as
    when nothing says what lines it prints. Of nested ones the innermost that has all of the lines is the box's."""
    two = (*HEAT, "", "\\begin{align}", "  a &= b \\\\", "  c &= d", "\\end{align}", "", "\\subsection{Results}")
    for named, display in (((3,), (1, 3)), ((8,), (5, 8)), ((7, 8), (5, 8)), ((3, 8), None), ((8, 10), None)):
        t = boxed(two, (3, 10), named, HEAT_PRINTED)
        if display is None:
            assert t == boxed(two, (3, 10), (), HEAT_PRINTED), named
        else:
            assert (t.lo, t.hi) == display, named
    far = boxed(two, (8, 10), (8, 900), HEAT_PRINTED)  # a line that SyncTeX's range left out
    assert (far.lo, far.hi) == (5, 8)
    matrix = ("\\begin{equation}", "  M =", "\\begin{array}{cc}", "a & b", "\\end{array}", "\\end{equation}")
    for named in ((5,), (5, 6)):
        t = boxed((*matrix, "", "\\subsection{Results}"), (5, 8), named, "M = a b")
        assert (t.lo, t.hi) == (1, 6), named
    cell = (
        "\\begin{tabular}{ll}",
        "$a$ & $b$ \\\\",
        "\\begin{tabular}{l}",
        "$c$ \\\\",
        "\\end{tabular}",
        "& $d$",
        "\\end{tabular}",
    )
    for synctex, named, printed, table in (((2, 9), (2, 5), "a b c", (1, 7)), ((5, 9), (5,), "c", (3, 5))):
        t = boxed((*cell, "", "\\subsection{Results}"), synctex, named, printed)
        assert (t.lo, t.hi) == table, named


def test_a_box_around_the_text_beside_a_display_stays_on_the_text():
    """A box around the end of the line above a display, or the start of the one below, reaches the white space that
    SyncTeX names for the display. It stays on the text whatever it printed: words too common or too short to weigh, a
    citation or a reference, whose text the source does not hold, symbols, or a script without word tokens."""
    for text, printed in (
        ("where results follow and it is so.", "where"),
        ("It is so.", "is"),
        ("The balance is that of \\citet{fan}:", "Fan and Li [2021]"),
        ("It is the balance of \\cref{eq:heat}:", "is eq. (1)"),
        ("It holds for $\\alpha > 0$ here:", "\u03b1 > 0"),
        ("Здесь $c_p$ теплоёмкость, расход $m$ постоянен.", "Здесь cp теплоёмкость, расход m постоянен."),
        ("其中$c_p$为比热容,而$m$为质量流量。", "其中cp为比热容,而m为质量流量。"),
        ("Εδώ $c_p$ είναι η θερμότητα.", "Εδώ cp είναι η θερμότητα."),
        ("이 값 $m$은 그 식 $c_p$의 것임.", "m은"),
    ):
        below = ("Rareword before.", "", *HEAT, "", text)
        t = boxed(below, (5, 7), (7,), printed)
        assert t.lo <= 7 <= t.hi, printed
        above = (text, *HEAT, "", "\\subsection{Results}")
        t = boxed(above, (1, 4), (1,), printed)
        assert t.lo <= 1 <= t.hi, printed


def test_a_line_named_only_for_white_space_is_not_the_drags():
    """SyncTeX names the gap between two printed lines, or the end of a short one, by something else that TeX set near it:
    the picture of a figure at the top of the column, a caption, a paragraph further off. When it names none of what the
    box prints for such a line at the end of its range (named), the answer leaves that line out, and the default is the
    dragged paragraph and not the figure. Without the drag's own lines (named empty) the range stays as it came."""
    lines = (
        "\\begin{figure}[t]",
        "\\includegraphics[width=\\linewidth]{zones}",
        "\\caption{Zones of the test building.}",
        "\\end{figure}",
        "",
        "Valve positions follow the supply temperature of the loop.",
        "",
        "The loop is drained in the spring, and valve seats of the test building are ground.",
        "",
    )
    printed = "Valve positions follow the"
    for synctex, named in (((2, 6), (6,)), ((6, 8), (6,)), ((2, 8), (6,)), ((3, 6), (6,))):
        t = boxed(lines, synctex, named, printed, tw=weights("Valve", "positions"))
        assert (t.via, t.raw_lo, t.raw_hi, t.lo, t.hi) == ("synctex", 6, 6, 6, 6), (synctex, named)
    t = boxed(lines, (2, 6), (), printed, tw=weights("Valve", "positions"))
    assert (t.raw_lo, t.raw_hi) == (2, 6)


def test_a_line_named_for_white_space_stays_when_it_holds_a_dragged_word_no_other_line_does():
    """The points of a box may miss a line it does hold. A word the drag printed that is on that line alone keeps it."""
    lines = ("Pumps start at dawn.", "", "Valves close at noon.")
    for named in ((1,), (3,)):
        t = boxed(lines, (1, 3), named, "Pumps start at dawn. Valves close at noon.", tw=weights("Pumps", "Valves"))
        assert (t.raw_lo, t.raw_hi) == (1, 3), named


def test_a_line_that_repeats_the_words_of_the_lines_named_stays_while_the_drag_printed_it():
    """A line named for white space goes when the lines named print its words, not when the drag printed them once more
    than those do; a line below or above it that is named keeps it, and so does a blank line named, which stands for the
    last word of the paragraph above it."""
    lines = (
        "The tank feeds the pump of the plant.",
        "",
        "The pump feeds the tank.",
        "",
        "Meters of the plant are read twice.",
    )
    above, middle, below = lines[0], lines[2], lines[4]
    for synctex, named, printed in (
        ((1, 3), (1,), f"{above} {middle}"),
        ((1, 3), (3,), f"{above} {middle}"),
        ((1, 5), (1, 5), f"{above} {below}"),
        ((1, 5), (2, 3, 5), f"plant. {middle} {below}"),
    ):
        t = boxed(lines, synctex, named, printed)
        assert (t.raw_lo, t.raw_hi) == synctex, (named, printed)
    t = boxed(lines, (1, 3), (1,), above)
    assert (t.raw_lo, t.raw_hi) == (1, 1)


def test_a_named_line_stays_where_the_lines_named_for_white_space_beyond_it_go():
    """The box ends on the first words of a line whose words recur above, and SyncTeX names the gap below it by the
    picture there. The picture goes; the line named stays, though its other words were not dragged."""
    lines = (
        "The tank feeds the pump of the plant.",
        "The pump returns the water of the tank.",
        "",
        "The tank and the pump stand in the yard.",
        "",
        "\\includegraphics{yard}",
    )
    t = boxed(lines, (1, 6), (1, 2, 4), "of the plant. the water of the tank. The tank", tw=weights("water"))
    assert (t.raw_lo, t.raw_hi) == (1, 4)


def test_a_box_from_a_float_down_over_the_text_defaults_to_all_of_it():
    """A box from a figure down over the paragraphs below it, whose lines SyncTeX names for what the box prints: the
    default holds the paragraphs with the figure, not the figure alone, which has a few of the words. So it does while
    the text adds as much as would place a drag on its own. It is the figure while the text adds less, or while nothing
    says that the box prints a line outside it."""
    lines = (
        "\\begin{figure}[t]",
        "\\includegraphics{loop}\\caption{The pump and its valve.}",
        "\\end{figure}",
        "",
        "Zones are heated from the floor in winter.",
        "",
        "Seats of the building are ground every spring.",
        "",
        "Nothing of this was dragged.",
    )
    words = ("pump", "valve", "Zones", "heated", "floor", "winter", "Seats", "building", "ground", "spring")
    t = boxed(lines, (2, 7), (2, 5, 7), " ".join(words), tw=weights(*words))
    assert (t.raw_lo, t.raw_hi) == (2, 7)
    assert (t.default_level, t.kind, t.lo, t.hi) == ("para", "paragraph", 1, 7)
    assert t.score == 1.0
    t = boxed(lines, (2, 7), (), " ".join(words), tw=weights(*words))
    assert (t.default_level, t.lo, t.hi) == ("env", 1, 3)
    even = ("pump", "valve", "Zones", "heated")
    t = boxed(lines, (2, 5), (2, 5), " ".join(even), tw=weights(*even))
    assert (t.default_level, t.lo, t.hi) == ("para", 1, 5)
    longer = (lines[0], "\\includegraphics{loop}\\caption{The pump, its valve, a motor and the gauge.}", *lines[2:])
    most = ("pump", "valve", "motor", "gauge", "Zones")
    t = boxed(longer, (2, 5), (2, 5), " ".join(most), tw=weights(*most))
    assert (t.default_level, t.lo, t.hi) == ("env", 1, 3)


def test_a_box_around_a_picture_of_symbols_stays_on_it():
    """A box around a picture or an algorithm that prints only symbols, reaching the table or the equation under it, comes
    back with the lines of both. The \\end line below does not take the box, whatever package draws the picture."""
    table = ("\\begin{table}[h]", "\\begin{tabular}{lr}", "Unshady & 90.011 \\\\", "\\end{tabular}", "\\end{table}")
    for env, rows in (
        ("tikzpicture", ("\\node at (0.0,0) {$\\delta$};", "\\node at (1.1,0) {$\\sigma$};")),
        ("circuitikz", ("\\draw (0.0,0) to[R=$R_1$] (2.5,0);", "\\draw (2.5,0) to[C=$C_2$] (2.5,2.5);")),
        ("overpic", ("\\put(10.5,20){$\\alpha$}", "\\put(30.5,40){$\\beta$}")),
        ("algorithmic", ("\\STATE $x \\gets 1.25 y$", "\\STATE $z \\gets x$")),
    ):
        figure = ("\\begin{figure}[h]", f"\\begin{{{env}}}", *rows, f"\\end{{{env}}}", "\\end{figure}", "")
        for under in (table, HEAT):
            lines = (*figure, *under)
            last = lines.index("\\end{tabular}" if under is table else HEAT[2]) + 1
            for named in ((4, 5), (4, 5, last)):
                t = boxed(lines, (4, len(lines)), named, "\u03b1 \u03b2")
                assert (t.lo, t.hi) == (1, 6), (env, under[0], named)


def test_a_box_around_a_display_and_the_text_beside_it_keeps_both():
    """A box that goes on into the text next to a display is on no display alone, though SyncTeX names the display for
    all it prints: a line outside it may print a word token the box printed and the display does not hold. A word both
    hold says nothing of the text: the softmax an equation prints and the paragraph below it explains, or the median of
    its \\median."""
    for text, printed in (
        ("Rareword carries that heat:", "carries that heat:"),
        ("So the heat is, as in \\citet{fan}:", "So the heat is, as in Fan and Li [2021]:"),
        ("다음 식과 같다:", "다음 식과 같다:"),
    ):
        t = boxed((text, *HEAT, "", "\\subsection{Results}"), (1, 4), (4,), f"{printed}\n{HEAT_PRINTED}")
        assert (t.lo, t.hi) == (1, 4), text
    shown = ("\\begin{equation}", "  \\mathrm{Attention}(Q) = \\mathrm{softmax}(Q)", "\\end{equation}", "")
    t = boxed(
        (*shown, "Attention weighs values by a softmax."),
        (3, 5),
        (3,),
        "Attention(Q) = softmax(Q)",
        tw=weights("Attention", "softmax"),
    )
    assert (t.lo, t.hi) == (1, 3)
    middle = ("\\begin{equation}", "  y = \\median_i x_i", "\\end{equation}", "", "Here median is over the batch.")
    t = boxed(middle, (3, 5), (3,), "y = median xi")
    assert (t.lo, t.hi) == (1, 3)


def test_a_box_around_a_display_stays_on_it_beside_a_text_holding_its_letters():
    """The letters of a symbol and its index are printed as one short word, and so is a macro's name of three. The text
    beside the display may hold the same letters as a word of its own; the box around the display is still on it."""
    for shown, printed, text in (
        ("  a_n = b_1 + b_2", "an = b1 + b2 (1)", "This is an index."),
        ("  T_o = T_i", "To = Ti (1)", "To see it, let it be so."),
        ("  \\cop = Q / W", "COP = Q/W (1)", "Its COP is as it is."),
        ("  y = \\max_i x_i", "y = max xi (1)", "Here max is over all."),
    ):
        lines = (text, "", "\\begin{equation}", shown, "\\end{equation}", "", text)
        for synctex in ((5, 7), (1, 5), (1, 7)):
            t = boxed(lines, synctex, (5,), printed)
            assert (t.lo, t.hi) == (3, 5), (shown, synctex)


def test_the_lines_that_draw_a_picture_are_those_of_its_command_or_its_environment():
    """A line with an image command draws a picture, and so does every line from the \\begin to the \\end of a picture's
    environment, also when only one of the two is among the lines asked about or one picture holds another. A comment
    draws nothing, nor does the name of the command."""
    lines = (
        "Text.",
        "\\includegraphics[width=5cm]{photo.png}",
        "% \\includegraphics{photo.png} \\begin{picture}",
        "\\string\\includegraphics draws a picture.",
        "\\begin{tikzpicture}",
        "\\node {\\begin{tikzpicture}\\draw (0,0) -- (1,1);",
        "\\end{tikzpicture}};",
        "\\draw (0,0) -- (1,1);",
        "\\end{tikzpicture}",
        "\\end{figure}",
        "\\begin{picture}(160,60)\\put(0,0){x}\\end{picture}",
        "",
    )
    numbered = dict(enumerate(lines, start=1))
    for lo, hi, drawn in ((1, 12, {2, 5, 6, 7, 8, 9, 11}), (8, 10, {8, 9}), (1, 8, {2, 5, 6, 7, 8}), (3, 4, set())):
        assert mapping.drawing_lines({k: numbered[k] for k in range(lo, hi + 1)}) == drawn, (lo, hi)
    assert mapping.drawing_lines({}) == set()


def test_a_blank_line_and_one_that_opens_an_environment_set_nothing():
    """sets_nothing is so of a blank line, a comment and a line that starts with an environment's \\begin, whatever
    follows it, not of one that ends one, a table's row or a line of text."""
    for line in ("", "   ", "  % a comment", "\\begin{equation}", " \\begin{tabular}{ll} \\toprule"):
        assert mapping.sets_nothing(line), line
    for line in ("\\end{equation}", "$\\alpha$ & 1 \\\\", "Text.", "It is \\begin{math}x\\end{math}."):
        assert not mapping.sets_nothing(line), line


def test_a_line_of_the_body_stands_for_it_before_its_end_line_does():
    """Where SyncTeX names the rows of a table themselves, the raw answer is those rows, without the \\end line and the
    text around the table that the box reached."""
    lines = (
        "Rareword before it.",
        "\\begin{tabular}{ll}",
        "$\\checkmark$ & $\\times$ \\\\",
        "$\\times$ & $\\times$ \\\\",
        "\\end{tabular}",
        "",
        "\\subsection{Results}",
    )
    for synctex, named, raw in (((4, 7), (4, 5), (4, 4)), ((1, 5), (3, 4), (2, 4))):
        t = boxed(lines, synctex, named)
        assert (t.raw_lo, t.raw_hi, t.lo, t.hi) == (*raw, 2, 5), named


def test_the_line_beginning_a_display_is_not_the_displays():
    """A macro that ends the text above a display reads on to its \\begin line, and SyncTeX names that line for what the
    macro printed: a box that prints it is answered as when nothing says what lines it prints."""
    lines = ("So it is by \\ours:", *HEAT, "", "\\subsection{Results}")
    for named in ((2,), (2, 4)):
        assert boxed(lines, (2, 6), named, "[2]:") == boxed(lines, (2, 6), (), "[2]:"), named


def test_a_math_environment_in_a_line_of_text_is_no_display():
    """\\begin{math} sets its symbols in the line of text, so a box that reaches that text from what stands above it is
    not on a display: the line above stays in the answer."""
    lines = (
        "\\begin{verbatim}",
        "a",
        "\\end{verbatim}",
        "for",
        "\\begin{math}",
        "  a = b",
        "\\end{math}",
        "",
        "It is so.",
    )
    t = boxed(lines, (2, 7), (7,), "a")
    assert t.raw_lo <= 2


def test_what_prints_nothing_in_math_or_only_looks_like_math_keeps_no_line():
    """A last line holding in math only what prints nothing visible there (\\displaystyle, \\label{eq:energy},
    \\nonumber), and a \\medskip below text whose $ opens no math - an escaped \\$, a line break's \\\\[2pt], a \\verb's
    text, adjacent formulas $x$$y$ or $x$$$y$$, a URL in braces or between bars, a $ in the comment after a line
    break's \\\\, the \\(y\\) or math environment of an \\mbox inside $...$, the $y$ of a \\text inside $$...$$, a
    reference or citation key, the $ \\string prints - or below a blank line under a stray $, goes as it did before math
    was read, and so does one below a line whose $ a comment holds (after \\string%, in a citation's or an \\href's
    option broken over two lines) or a \\url delimited with *, an \\href's URL after its options or a key or option with
    an escaped character (\\%, \\}) or a \\label key going on below holds; so does a row break with its spacing
    (\\\\[2pt]) or a \\displaybreak below a line of math commands, which stays (review rounds 19 to 24: a row break's [2pt]
    read as printing kept its line and lost the \\alpha above it)."""
    styled = ("Rareword ends here.", "", "\\begin{equation}", "\\displaystyle", "x+y", "\\end{equation}", "")
    assert trace(styled, (1, 4), [("Rareword", 0.5)], {"Rareword": 1, "ends": 1, "here": 1}) == (1, 1, "para", 1, 1)
    for opener in ("\\begin{equation}\\label{eq:energy}", "\\begin{align} \\nonumber % first"):
        labeled = ("Rareword closes the sentence here", opener, "  E = m c^2", "\\end{equation}", "", "Next words.")
        assert trace(labeled, (1, 2), [("Rareword", 0.5)], {"Rareword": 1, "closes": 1}) == (1, 1, "para", 1, 4)
    for line in (
        "Rareword costs \\$5 here.",
        "Rareword then \\\\[2pt] here.",
        "Rareword in \\verb!$! here.",
        "Rareword in \\verb*!$! and $a*b$ here.",
        "Rareword is $x$$y$ here.",
        "Rareword at \\url{https://a.org/$x}.",
        "Rareword at \\url|https://a.org/$x|.",
        "Rareword ends here. \\\\% $",
        "Rareword is $x+\\mbox{\\(y\\)}$ here.",
        "Rareword is $x$$$y$$ here.",
        "Rareword shows $$x = \\text{$y$}$$ here.",
        "Rareword ends here \\label{eq:$x}.",
        "Rareword see \\eqref{a$b} here.",
        "Rareword cites \\citep[p.~3]{a$b} here.",
        "Rareword \\string$ here.",
    ):
        lines = ("Intro words.", line, "\\medskip", "", "Other words here.")
        assert trace(lines, (2, 3), [("Rareword", 0.5)], {"Rareword": 1}) == (2, 2, "para", 1, 3), line
    boxed = ("Intro words.", "Rareword is $x+\\mbox{\\begin{math}y\\end{math}}$ here.", "\\medskip", "", "Other words.")
    assert trace(boxed, (2, 3), [("Rareword", 0.5)], {"Rareword": 1})[:2] == (2, 2)
    for first, second in (
        ("Literal character: \\string% $ is discussed below.", "X denotes the result."),
        ("As shown in \\citep[see % ]{ignored} $", "p.~3]{source}, the result holds."),
        ("The endpoint is \\url*{base}/$metadata*.", "The result holds."),
        ("See \\eqref{eq: % } $", "energy}, the result holds."),
        ("See \\href[pdfnewwindow]{https://a.org/$x%20y}{site}.", "The result holds."),
        ("See \\href[page=2 % ]{x} $", "a]{b}{c}, the result holds."),
        ("See \\href[page=\\%]{https://a.org/$x%20y}{site}.", "The result holds."),
        ("See \\cite[50\\%]{energy$}.", "The result holds."),
        ("See \\eqref{eq\\}$x}.", "The result holds."),
        ("See \\label{eq:$x\\}%", "}, the result holds."),
        ("See \\label{eq:$x", "y}, the result holds."),
        ("See \\cite[50\\%]{energy$x", "y}, the result holds."),
        ("See \\subref{a$b} here.", "The result holds."),
        ("See \\subref{eq\\}$x}.", "The result holds."),
        ("See \\subref{eq: % } $", "energy}, the result holds."),
        ("See \\subref{eq:$x\\}%", "}, the result holds."),
    ):
        assert mapping.drop_closing_lines([], {"result": 1}, [first, second, "\\medskip"], 2, 3) == (2, 2), first
    for brk in ("\\\\[2pt]", "\\\\*[3pt]", "\\\\ [2pt]", "\\displaybreak[1]"):
        aligned = ["\\begin{align*}", "\\alpha", brk, "\\beta", "\\end{align*}"]
        assert mapping.drop_closing_lines([], {}, aligned, 2, 3) == (2, 2), brk
    stray = ("Rareword costs $5.", "", "\\medskip", "Other words here.")
    assert trace(stray, (1, 3), [("Rareword", 0.5)], {"Rareword": 1, "costs": 1})[:2] == (1, 1)


MATH_PARTS = (
    "$",
    "$$",
    "\\[",
    "\\]",
    "\\(",
    "\\)",
    "\\begin{equation}",
    "\\end{equation}",
    "\\begin{math}",
    "\\end{math}",
    "\\alpha",
    "x",
    " ",
    "%",
    "\\\\",
    "\\$",
    "\\label{a}",
    "\\verb!$!",
    "\\url{a$}",
    "\\label{a$}",
    "\\eqref{a$}",
    "\\href[o]{a$}",
    "\\cite[\\%]{a$}",
    "\\label{a",
    "}",
    "{",
    "\\string$",
    "\\\\[2pt]",
    "\\displaybreak",
    "&",
)


@settings(max_examples=400, deadline=None)
@given(st.lists(st.sampled_from(MATH_PARTS), max_size=12))
def test_a_line_holding_nothing_read_all_in_math_holds_nothing_in_math_under_any_closer(parts):
    """math_spans under UNCLOSED reads all of a line as in math: a line it finds nothing printing on holds nothing in
    math whatever math is open at its start, so the check a last line gets before the lines above the range are read
    changes no answer (review round 21: checked as if in a math environment, \\end{math} \\alpha closed math before
    \\alpha, though under an inline $ it closes nothing, and the $ of \\label{eq:$x} opened math under no closer and
    none under UNCLOSED), a key left open above it (KEY_OPEN) included."""
    line = "".join(parts)
    if not mapping.math_spans(line, mapping.UNCLOSED)[1]:
        for math in ("", "$", "$$", "\\]", "\\)", "\\end"):
            for closer in (math, mapping.KEY_OPEN + math):
                assert not mapping.math_spans(line, closer)[1], (line, closer)


def test_no_math_is_read_for_a_paragraph_past_the_reach_and_none_for_a_line_that_cannot_print_in_it():
    """A range whose paragraph begins more than MATH_REACH lines above it reads no math, so a line of math commands at
    its last line goes as it did before math was read: whether the math was opened above the reach, a paragraph of
    command lines that long opens none, or a $$ in the lines read closes a display opened above them. A paragraph that
    begins exactly MATH_REACH lines above is read. 4,000,000 command lines above a range cost well under a second of
    CPU. A last line that would hold nothing in math were all of it in math (a list's \\begin) reads no line above the
    range: 4,000 picks under a paragraph of inline math one line short of the reach cost well under a second too (review
    round 19: reading the paragraph to its first line took 1.9 s, reading math there as possibly open kept a closing
    \\medskip, and reading it for a list's \\begin took 0.7 ms a pick; round 20: reading the lines within the reach
    as if math were closed above them took a closing $$ for an opening one and kept a \\medskip below it)."""
    body = ["  a + b"] * (mapping.MATH_REACH + 500)
    lines = ["Rareword:", "\\[", *body, "  c + d", "  \\alpha", "\\]"]
    k = len(lines) - 1
    assert mapping.drop_closing_lines([], {}, lines, k - 1, k) == (k - 1, k - 1)
    relaxed = ("\\relax",) * (mapping.MATH_REACH + 1)
    lines = (*relaxed, "\\section{Results}", "Rareword ends here.", "\\medskip", "", "Other words.")
    n = len(relaxed) + 2
    printed = {"Rareword": 1, "ends": 1, "here": 1}
    assert trace(lines, (n, n + 1), [("Rareword", 0.5)], printed) == (n, n, "para", n, n + 1)
    tail = ("y$$", "\\section{Results}", "Rareword ends here.", "\\section{Second heading}", "\\medskip", "Following.")
    lines = ("Display follows. $$x", *relaxed, *tail)
    n = len(relaxed) + 4
    assert trace(lines, (n, n + 2), [("Rareword", 0.5)], printed)[:2] == (n, n)
    for extra, kept in ((0, 1), (1, 0)):
        filler = ("\\relax",) * (mapping.MATH_REACH - 1 + extra)
        lines = ("Intro.", "", "\\[", *filler, "\\text{Rareword} + \\alpha", "\\beta", "\\]")
        n = len(lines) - 2
        assert trace(lines, (n, n + 1), [("Rareword", 0.5)], {"Rareword": 1})[:2] == (n, n + kept), extra
    n = 4_000_000
    lines = ["\\relax"] * n + ["Body text.", "\\medskip"]
    start = time.process_time()
    assert mapping.drop_closing_lines([], {"Body": 1, "text": 1}, lines, n + 1, n + 2) == (n + 1, n + 1)
    assert time.process_time() - start < cpu_budget(0.5)
    lines = ["\\relax $x$"] * (mapping.MATH_REACH - 1) + [
        "Rareword ends here.",
        "\\begin{itemize}",
        "\\item Other text.",
    ]
    n = mapping.MATH_REACH
    start = time.process_time()
    for _ in range(4_000):
        assert mapping.drop_closing_lines([], {"Rareword": 1, "ends": 1, "here": 1}, lines, n, n + 1) == (n, n)
    assert time.process_time() - start < cpu_budget(0.5)


def test_a_long_last_line_kept_in_math_is_read_once_while_the_lines_above_it_go():
    """The range's last line, kept in math, is asked about again each time a line goes from the range's top, and what it
    is on its own is read once: a line of 16,000 math commands below 4,000 command lines in an equation stays alone in
    under a second of CPU (review round 20: reading it again for each line above took 1.1 s at a twentieth of the size;
    reading again only whether it is blank or draws a picture took 2.3 s here)."""
    lines = ["\\begin{equation*}"] + ["\\relax"] * 4_000 + [" ".join(["\\alpha"] * 16_000), "\\end{equation*}"]
    start = time.process_time()
    assert mapping.drop_closing_lines([], {}, lines, 1, 4_002) == (4_002, 4_002)
    assert time.process_time() - start < cpu_budget(1.0)


def test_a_one_word_caption_ending_in_a_period_is_printed_text():
    """\\caption{Overview.} prints Overview: a full stop is no file extension, so the caption is no path and its line
    holds the drag's word (review round 2)."""
    lines = ("\\begin{figure}", "\\includegraphics{a.pdf}", "\\caption{Overview.}", "\\end{figure}")
    t = mapping.trace_range([("Overview", 0.5)], lines, (2, 3), ENVS, Counter(("Overview",)))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (2, 3)


def test_an_options_word_does_not_account_for_a_printed_one():
    """[colback=white] may print nothing: it keeps its own line when the drag printed white, but it does not explain
    the white the drag printed on the next paragraph's first word, so that line stays and the opener goes (round 2)."""
    lines = ("\\begin{tcolorbox}[colback=white]", "Rareword here.", "white finishes the result.", "\\end{tcolorbox}")
    t = mapping.trace_range([("Rareword", 0.5)], lines, (1, 3), ENVS, Counter(("Rareword", "here", "white")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (2, 3)


def test_a_word_twice_on_one_line_accounts_for_one_printed_occurrence():
    """The drag printed Alpha twice; the first line holds it twice but may have printed only one of them, so it
    explains one, and the second line, which holds the other, stays (review round 2)."""
    lines = ("\\noindent Rareword Alpha\\hspace{10em}Alpha\\par", "\\noindent Alpha\\hspace{10em}finishes.\\par")
    t = mapping.trace_range([("Rareword", 0.5)], lines, (1, 2), ENVS, Counter(("Rareword", "Alpha", "Alpha")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 2)


def test_every_form_of_a_picture_line_stays():
    """\\includegraphics* and \\includegraphics with a space before its argument draw a picture too (review round 2)."""
    for picture in ("\\includegraphics*{a.pdf}", "\\includegraphics {a.pdf}"):
        lines = ("Captionword.", picture)
        t = mapping.trace_range([("Captionword", 0.5)], lines, (1, 2), ENVS, Counter(("Captionword",)))
        assert t is not None
        assert (t.raw_lo, t.raw_hi) == (1, 2), picture


def test_a_line_of_symbol_math_stays():
    """\\[\\infty\\] prints a symbol and no word: it is math, not a line without text (review round 2)."""
    lines = ("Rareword.", "\\[\\infty\\]")
    t = mapping.trace_range([("Rareword", 0.5)], lines, (1, 2), ENVS, Counter(("Rareword",)))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 2)


def test_a_comment_line_after_the_paragraph_goes():
    """A whole-line comment prints nothing, so as the range's last line it goes like a blank one."""
    lines = ("Rareword opens here.", "% a note to self", "", "Body other words.")
    t = mapping.trace_range([("Rareword", 0.5)], lines, (1, 2), ENVS)
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (1, 1)


def test_a_lone_line_without_text_stays():
    """One line is all SyncTeX said; it is weighed as it is, as \\end{frontmatter} naming a title is."""
    assert mapping.drop_closing_lines([], Counter(), PROPOSAL, 13, 13) == (13, 13)


def test_a_first_line_that_ended_the_paragraph_above_goes():
    """SyncTeX answered 6-9 for a drag on line 9: the blank line 6 that ended the paragraph above goes, with the
    heading and the blank line below it."""
    t = mapping.trace_range([], PROPOSAL, (6, 9), ENVS, Counter(("Budgetsentence", "stands", "alone")))
    assert t is not None
    assert (t.raw_lo, t.raw_hi) == (9, 9)


# A figure, then a paragraph that shares words with what the picture prints.
FIGURE_THEN_PROSE = (
    "\\begin{figure}[h!]",  # 1
    "  \\centering",  # 2
    "  \\includegraphics[width=.6\\linewidth]{pic.pdf}",  # 3
    "  \\caption{Overview of the model.}",  # 4
    "  \\label{fig:model}",  # 5
    "\\end{figure}",  # 6
    "",  # 7
    "Later the encoder and decoder share attention weights.",  # 8
    "",  # 9
    "\\end{document}",  # 10
)
PICTURE_WORDS = ("encoder", "attention", "decoder", "training", "pipeline", "overview")


def test_a_picture_drag_scattered_onto_the_text_below_defaults_to_its_figure():
    """Observed on a LuaLaTeX build: a drag over a picture running into the gap below it came back from the picture line
    to \\end{document}, the paragraph between holding the picture's own words. That paragraph cannot be told from the
    drag and stays, but the default is still the figure the range starts in - not a paragraph from the figure to the
    end of the file."""
    t = mapping.trace_range(weights(*PICTURE_WORDS[:3]), FIGURE_THEN_PROSE, (3, 10), ENVS, Counter(PICTURE_WORDS))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 3, 8)
    assert (t.default_level, t.lo, t.hi) == ("env", 1, 6)


def test_a_picture_line_and_the_end_line_named_with_it_are_a_picture():
    """SyncTeX named the picture line and the figure's \\end line: without the \\end line it is a picture, so the
    paragraph below that repeats the picture's words does not take the pin."""
    lines = (
        "\\begin{figure}[t]",  # 1
        "  \\centering",  # 2
        "  \\includegraphics{pic.pdf}",  # 3
        "\\end{figure}",  # 4
        "",  # 5
        "Later the encoder and decoder share attention weights.",  # 6
    )
    t = mapping.trace_range(weights(*PICTURE_WORDS[:3]), lines, (3, 4), ENVS, Counter(PICTURE_WORDS))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi, t.score) == ("synctex", 3, 3, None)
    assert (t.default_level, t.lo, t.hi) == ("env", 1, 4)


def test_dropping_closing_lines_never_hands_the_pick_to_the_text_path():
    """SyncTeX's range runs from the caption's last line to \\end{figure}; the comment holding the picture's words goes
    with the label and the \\end line. The paths still compete on SyncTeX's range as it came - it ties with the
    paragraph above holding the same words, and the figure keeps the pin."""
    lines = (
        "The encoder and decoder layers share attention here.",  # 1
        "",  # 2
        "\\begin{figure}[t]",  # 3
        "  \\centering",  # 4
        "  \\includegraphics{figures/arch.pdf}",  # 5
        "  \\caption{Overview of the",  # 6
        "    model.}",  # 7
        "  \\label{fig:arch}",  # 8
        "  % encoder decoder attention boxes",  # 9
        "\\end{figure}",  # 10
        "",  # 11
    )
    t = mapping.trace_range(weights(*PICTURE_WORDS[:3]), lines, (7, 10), ENVS, Counter(PICTURE_WORDS[:3]))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 7, 7)
    assert (t.default_level, t.lo, t.hi) == ("env", 3, 10)


def test_a_picture_word_in_the_paragraph_above_does_not_take_that_paragraph_in():
    """A drag over the word encoder inside a picture, which the paragraph above the figure says too: the figure's
    opening lines go, the paragraph above stays out, and the default is the figure (review round 4)."""
    lines = (
        "\\section{Architecture}",  # 1
        "The encoder receives a sequence of frames.",  # 2
        "\\begin{figure}[t]",  # 3
        "  \\centering",  # 4
        "  \\includegraphics{architecture.pdf}",  # 5
        "\\end{figure}",  # 6
        "",  # 7
    )
    t = mapping.trace_range([("encoder", 0.5)], lines, (3, 5), ENVS, Counter(("encoder",)))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 5, 5)
    assert (t.default_level, t.lo, t.hi) == ("env", 3, 6)


def test_a_picture_named_like_the_drag_does_not_beat_the_text_the_drag_is_on():
    """SyncTeX named the figure's \\end line and a paragraph for a drag on line 8, whose words a picture's file name
    (with no extension) repeats: the text path still finds line 8 (review round 4)."""
    lines = (
        "\\begin{figure}[t]",  # 1
        "  \\centering",  # 2
        "  \\includegraphics{architecture}",  # 3
        "\\end{figure}",  # 4
        "The calibration was run twice.",  # 5
        "",  # 6
        "\\begin{minipage}{\\linewidth}",  # 7
        "The architecture balances throughput against latency.",  # 8
        "\\end{minipage}",  # 9
    )
    tw = [("architecture", 1 / 3), ("balances", 0.5), ("throughput", 0.5)]
    t = mapping.trace_range(tw, lines, (4, 5), ENVS, Counter(("architecture", "balances", "throughput")))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi) == ("text", 8, 8)


def test_an_argument_its_command_prints_is_the_lines_printed_text():
    """\\path, \\url and \\texttt print their argument: a line holding only one keeps its place when the drag printed
    its words, though an argument with a slash otherwise reads as a key that prints nothing (review round 4)."""
    cases = (
        (
            ("\\section{Reproduction}", "See the file:", "", "\\noindent\\path{results/benchmark.csv}", ""),
            ("file", "results", "benchmark"),
            (2, 4),
        ),
        (
            ("The code is available at", "\\url{https://example.com/limn/code}.", "", "Next paragraph words here."),
            ("code", "available", "https", "example", "limn", "code"),
            (1, 2),
        ),
        (
            ("The results are written to", "\\texttt{results/benchmark.csv}", "", "\\section{Discussion}"),
            ("results", "written", "results", "benchmark"),
            (1, 2),
        ),
    )
    for lines, printed, kept in cases:
        t = mapping.trace_range([], lines, (kept[0], len(lines)), ENVS, Counter(printed))
        assert t is not None
        assert (t.raw_lo, t.raw_hi) == kept, lines


def test_a_label_named_like_the_printed_words_goes():
    """A \\label key prints nothing, though figures are labelled after what they show: the label line after a caption
    the drag printed goes with the \\end line (review round 5)."""
    lines = (
        "\\begin{figure}[t]",  # 1
        "  \\includegraphics{a.pdf}",  # 2
        "  \\caption{The training pipeline.}",  # 3
        "  \\label{fig:pipeline}",  # 4
        "\\end{figure}",  # 5
        "",  # 6
    )
    for tw in (weights("training"), []):
        assert mapping.drop_closing_lines(tw, Counter(("training", "pipeline")), lines, 3, 6) == (3, 3), tw


# A figure with a two-line caption, a paragraph right after it, and the next figure.
TWO_LINE_CAPTION = (
    "\\begin{figure}[h!]",  # 1
    "  \\centering",  # 2
    "  \\includegraphics[width=.5\\linewidth]{pic.pdf}",  # 3
    "  \\caption{Stages of the training",  # 4
    "    pipeline in detail.}",  # 5
    "  \\label{fig:pipeline}",  # 6
    "\\end{figure}",  # 7
    "The pipeline overview repeats the encoder decoder attention words once more.",  # 8
    "",  # 9
    "\\begin{figure}[h!]",  # 10
    "\\centering",  # 11
    "\\includegraphics[width=.4\\linewidth]{pic.pdf}",  # 12
    "\\end{figure}",  # 13
)


def test_a_line_closing_an_argument_stands_for_the_lines_it_opened_on():
    """A drag over the caption's first line and the paragraph below the figure came back from the caption's second line,
    which SyncTeX names for the whole caption: TeX reads an argument whole before printing it. That line stays though
    none of its own words were printed, and the default is the figure the range starts in - not a paragraph from it to
    the next figure (observed with LuaLaTeX)."""
    printed = Counter(("tages", "training", "repeats", "encod"))
    for tw in (weights("training", "repeats"), []):
        t = mapping.trace_range(tw, TWO_LINE_CAPTION, (5, 12), ENVS, printed)
        assert t is not None
        assert (t.via, t.raw_lo) == ("synctex", 5), tw
        assert (t.default_level, t.lo, t.hi) == ("env", 1, 7), tw


def test_a_line_closing_an_argument_that_draws_a_picture_stays():
    """SyncTeX named the line closing a boxed picture's argument, and the paragraph below: that line is the picture, so
    the drag on it is not handed to the paragraph it never printed."""
    lines = ("\\fbox{%", "  \\includegraphics{pic.pdf}", "}", "", "Next words come here.")
    assert mapping.drop_closing_lines([], Counter(), lines, 3, 5)[0] == 3


def test_the_source_of_a_line_runs_back_to_where_the_groups_it_closes_opened():
    """A line closing an argument stands for the argument's lines; escaped braces, a brace after a line break (\\\\) and
    braces in a comment open or close nothing."""
    caption = ("\\begin{figure}", "\\caption{Stages of the", "pipeline in detail.}")
    assert mapping.source_of(caption, 3) == "\\caption{Stages of the\npipeline in detail.}"
    assert mapping.source_of(caption, 2) == "\\caption{Stages of the"
    assert mapping.source_of(("\\fbox{\\parbox{4cm}{Some", "words}}"), 2) == "\\fbox{\\parbox{4cm}{Some\nwords}}"
    assert mapping.source_of(("The set \\{a,", "b\\} holds."), 2) == "b\\} holds."
    assert (
        mapping.source_of(("Before {", "\\textbf{Row one", "\\\\{\\it two}}"), 3) == "\\textbf{Row one\n\\\\{\\it two}}"
    )
    assert mapping.source_of(("Words {", "inner % {", "close}"), 3) == "Words {\ninner % {\nclose}"
    assert mapping.source_of(("Words {", "more. % }"), 2) == "more. % }"
    note = (
        "\\caption{Calibration of the sensors",
        "under nominal conditions.}\\parbox{\\linewidth}{%",
        "Solid lines.}",
    )
    assert (
        mapping.source_of(note, 2)
        == "\\caption{Calibration of the sensors\nunder nominal conditions.}\\parbox{\\linewidth}{%"
    )


def test_a_caption_closed_where_a_note_opens_is_the_captions_line():
    """The caption's last line closes it and opens a note in the same line: it is still read with the caption, so a drag
    over the caption and the paragraph below keeps the caption's line and defaults to the figure (review round 5)."""
    lines = (
        "\\begin{figure}[t]",  # 1
        "\\centering",  # 2
        "\\includegraphics{results.pdf}",  # 3
        "\\caption{Calibration of the reference sensors",  # 4
        "under nominal conditions.}\\parbox{\\linewidth}{%",  # 5
        "Solid lines indicate nominal values.}",  # 6
        "\\end{figure}",  # 7
        "",  # 8
        "The response stabilizes after five minutes.",  # 9
        "",  # 10
    )
    tw = weights("Calibration", "reference", "response", "stabilizes")
    t = mapping.trace_range(tw, lines, (5, 10), ENVS, Counter(("Calibration", "reference", "response", "stabilizes")))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 5, 9)
    assert (t.default_level, t.lo, t.hi) == ("env", 1, 7)


def test_a_caption_whose_words_the_paragraph_below_repeats_stays():
    """A drag over 'model performance' in a caption and 'measured' in the paragraph below, which says 'model performance'
    too: the caption's line opens the range and holds printed words, so it stays - the paragraph's unselected words do
    not explain it away - and the default is the figure, as on main (review round 5)."""
    lines = (
        "\\begin{figure}[h!]",  # 1
        "\\centering",  # 2
        "\\includegraphics[width=.6\\linewidth]{results.pdf}",  # 3
        "\\caption{Comparison of model performance",  # 4
        "across three independent runs.}",  # 5
        "\\end{figure}",  # 6
        "",  # 7
        "For the validation split, we measured model performance on a held-out dataset.",  # 8
        "",  # 9
    )
    for first in (4, 5):
        tw = [("model", 1 / 3), ("performance", 1 / 3), ("measured", 0.5)]
        t = mapping.trace_range(tw, lines, (first, 9), ENVS, Counter(("model", "performance", "measured")))
        assert t is not None
        assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", first, 8), first
        assert (t.default_level, t.lo, t.hi) == ("env", 1, 6), first


def test_a_blank_line_that_ended_the_paragraph_above_stays_for_its_last_word():
    """A drag over 'more.', a paragraph's last word, came back from the blank line that ended the paragraph to the
    picture line of the [h!] figure below it (a LuaLaTeX build). The blank line stands for that last word, which no line
    of the range holds, so the range starts at that word's line and the pin keeps the sentence, as on main, instead of
    moving to the figure (review round 5). A blank line above no printed word still goes."""
    lines = (
        "\\section{Method}",  # 1
        "The pipeline overview repeats the words once more.",  # 2
        "",  # 3
        "\\begin{figure}[h!]",  # 4
        "\\centering",  # 5
        "\\includegraphics[width=.4\\linewidth]{pic.pdf}",  # 6
        "\\end{figure}",  # 7
    )
    t = mapping.trace_range([], lines, (3, 6), ENVS, Counter(("more",)))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 2, 6)
    assert (t.default_level, t.lo, t.hi) == ("para", 2, 7)
    assert mapping.drop_closing_lines([], Counter(("encoder",)), lines, 3, 6) == (6, 6)


def test_an_end_line_that_ended_the_last_item_stays_for_its_last_word():
    """The same with a list: a drag on the last item's last word came back from \\end{itemize} to the figure below.
    The \\end line stays, so the pin keeps the list holding the item instead of moving to the figure."""
    lines = (
        "\\begin{itemize}",  # 1
        "  \\item First item.",  # 2
        "  \\item The last item ends once more.",  # 3
        "\\end{itemize}",  # 4
        "\\begin{figure}[h!]",  # 5
        "\\centering",  # 6
        "\\includegraphics{pic.pdf}",  # 7
        "\\end{figure}",  # 8
    )
    t = mapping.trace_range([], lines, (4, 7), ENVS, Counter(("more",)))
    assert t is not None
    assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 4, 7)
    assert (t.default_level, t.lo, t.hi) == ("env", 1, 4)


def test_an_option_or_a_single_occurrence_does_not_explain_the_paragraphs_last_word():
    """The paragraph's last word, 'scale', recurs in the figure below only as a graphics option, which prints nothing,
    or once in its caption when the drag printed it twice: neither explains the word away, so the range still starts
    at the paragraph's last line and the pin keeps the sentence (review round 6). TeX skips the spaces after a command
    name, so an option written after a space is still an option (stop-time review)."""
    head = (
        "\\section{Method}",
        "The measurements are shown on a logarithmic scale.",
        "",
        "\\begin{figure}[h!]",
        "\\centering",
    )
    option = (*head, "\\includegraphics[scale=.7]{pic.pdf}", "\\end{figure}")
    spaced = (*head, "\\includegraphics [scale=.7]{pic.pdf}", "\\end{figure}")
    caption = (
        *head,
        "\\includegraphics[width=.4\\linewidth]{pic.pdf}",
        "\\caption{Logarithmic scale.}",
        "\\end{figure}",
    )
    single = Counter(("scale",))
    for lines, synctex, printed in (
        (option, (3, 6), single),
        (spaced, (3, 6), single),
        (caption, (3, 8), Counter(scale=2)),
    ):
        t = mapping.trace_range([], lines, synctex, ENVS, printed)
        assert t is not None
        assert (t.via, t.raw_lo) == ("synctex", 2), lines
        assert (t.default_level, t.lo) == ("para", 2), lines


def test_a_line_printing_nothing_but_options_or_a_line_break_goes():
    """Options chained after a command ([t][2.5cm]) and a line break's spacing (\\\\[2.5pt]) print nothing, so a line of
    only them goes beside a line the drag printed though that line also holds a word the drag did not print."""
    prose = "Calibration converged slowly."
    printed = Counter(("Calibration", "converged"))
    begin = ("\\begin{minipage}[t][2.5cm]{0.4\\linewidth}", prose)
    assert mapping.drop_closing_lines([], printed, begin, 1, 2) == (2, 2)
    spacing = (prose + "\\\\", "\\\\[2.5pt]")
    assert mapping.drop_closing_lines([], printed, spacing, 1, 2) == (1, 1)


def test_a_word_the_drag_printed_twice_on_one_line_does_not_keep_the_line_above_it():
    """The rest of the range can print a word as often as it holds it: a drag on a line holding 'with' twice printed it
    twice there, so the blank line above did not end the paragraph above (which also holds 'with') for the drag and goes,
    and the range stays off that paragraph (a fuzzed case that counting lines got wrong)."""
    lines = ("Calibration converged with the sensor.", "", "Results with results with the encoder.")
    printed = Counter(("Results", "with", "results", "with", "encoder"))
    assert mapping.drop_closing_lines([], printed, lines, 2, 3) == (3, 3)


def test_the_rest_of_the_range_prints_the_argument_its_first_line_closes():
    """The rest of the range prints a two-line caption whole when it holds the caption's closing line, so 'training',
    printed twice, is the caption's and the prose's: \\end{document} under the prose did not end that paragraph for the
    drag and goes (a grid drag over a figure that kept it when only the closing line's own words counted)."""
    lines = (
        "\\begin{figure}[h!]",
        "  \\caption{Stages of the training",
        "    pipeline in detail.}",
        "\\end{figure}",
        "Final prose about the training pipeline.",
        "\\end{document}",
    )
    printed = Counter(["Stages", "training", "pipeline", "detail", "Final", "prose", "about", "training", "pipeline"])
    assert mapping.drop_closing_lines([], printed, lines, 3, 6) == (3, 5)


def test_an_items_label_or_a_citations_note_in_brackets_is_printed_text():
    """\\item[white] and \\cite[white] print what their brackets hold, so it is no option: a line whose label or note the
    drag printed is where the drag begins though the line below repeats the word, and an item's label explains the same
    word on the line above a blank line, which then goes (stop-time review)."""
    printed = Counter(("white", "Calibration", "converged"))
    for first in (
        "\\item[white] Pure tone at the reference level.",
        "Pure tone \\parencite[white]{doe} at the reference level.",
    ):
        below = (first, "Calibration converged under white light.")
        assert mapping.drop_closing_lines([("Calibration", 0.5)], printed, below, 1, 2) == (1, 2), first
    above = (
        "We measured the tone in white.",
        "",
        "\\begin{itemize}",
        "  \\item[white] Pure tone at the reference level.",
    )
    printed = Counter(("white", "Pure", "tone", "reference", "level"))
    assert mapping.drop_closing_lines([], printed, above, 2, 4) == (4, 4)


def trace(lines, synctex, tw, printed):
    """trace_range over lines with SyncTeX's range synctex, as (raw_lo, raw_hi, default_level, lo, hi)."""
    t = mapping.trace_range(tw, lines, synctex, ENVS, Counter(printed))
    assert t is not None
    return t.raw_lo, t.raw_hi, t.default_level, t.lo, t.hi


CONFIG_FIGURE = ("\\begin{figure}[ht]", "\\centering", "\\includegraphics{configuration.pdf}")


def test_a_file_name_a_text_command_prints_in_a_caption_is_the_captions_word():
    """\\caption{\\texttt{config.yaml}} prints the file name, so the caption the drag began on stays and the default is
    the figure (review round 7)."""
    lines = (*CONFIG_FIGURE, "\\caption{\\texttt{config.yaml}}", "\\end{figure}", "", "Calibration converged.", "")
    tw = [("config", 1.0), ("yaml", 1.0), ("Calibration", 1.0), ("converged", 1.0)]
    printed = ("config", "yaml", "Calibration", "converged")
    assert trace((*lines, "\\section{Discussion}"), (4, 8), tw, printed) == (4, 7, "env", 1, 5)


def test_the_body_of_a_run_in_heading_ended_its_paragraph():
    """A run-in \\paragraph{...} is followed by its paragraph's body on the same line: the blank line under it ended
    that paragraph for its last word, and the range starts at the heading's line (review round 7)."""
    lines = (
        "\\paragraph{Display conventions.} Measurements are shown on a logarithmic scale.",
        "",
        "\\begin{figure}[h!]",
        "\\centering",
        "\\includegraphics[width=.7\\linewidth]{response.pdf}",
        "\\end{figure}",
    )
    assert trace(lines, (2, 5), [], ("scale",)) == (1, 5, "para", 1, 6)


@pytest.mark.parametrize("command", [r"\paragraph", r"\subparagraph*"])
def test_a_run_in_heading_pick_includes_the_heading_when_synctex_names_the_body(command):
    """TeX prints the title with the body below it, but the title's words come from its own source line."""
    lines = (r"\begin{document}", f"{command}{{Velvet Ibex}}", "Cinnamon otter whiskers.", r"\end{document}")
    picked = mapping.trace_range(weights("Velvet", "Ibex"), lines, (3, 3), ENVS, Counter(("Velvet", "Ibex")))
    assert picked is not None
    assert (picked.raw_lo, picked.raw_hi) == (2, 2)
    assert picked.lo <= 2 <= picked.hi
    assert picked.split is None


def test_a_pick_on_the_body_immediately_below_a_run_in_heading_stays_on_the_body():
    """The heading's presence should not move a drag on body words off the line that prints them."""
    lines = (r"\begin{document}", r"\paragraph{Velvet Ibex}", "Cinnamon otter whiskers.", r"\end{document}")
    picked = mapping.trace_range(weights("Cinnamon", "otter"), lines, (3, 3), ENVS, Counter(("Cinnamon", "otter")))
    assert picked is not None
    assert (picked.via, picked.lo, picked.hi) == ("synctex", 3, 3)


def test_a_tied_display_pick_keeps_the_synctex_range():
    """SyncTeX can name a display by its closing line, and that line selects the full environment."""
    lines = (r"\begin{align}", r"d &= \text{cobalt wren}", r"\end{align}")
    picked = mapping.trace_range(weights("cobalt", "wren"), lines, (3, 3), ENVS, Counter(("cobalt", "wren")))
    assert picked is not None
    assert (picked.via, picked.raw_lo, picked.raw_hi, picked.default_level) == ("synctex", 3, 3, "env")


def test_a_bracket_after_a_command_that_takes_no_option_is_printed_text():
    """{\\small [scale]} prints its bracket, with or without the space, because a size declaration takes no option, so
    the line holding it accounts for the drag's word and the paragraph above stays out (review round 7)."""
    for note in ("{\\small [scale]}", "{\\small[scale]}"):
        lines = (
            "The horizontal axis uses a logarithmic scale.",
            "",
            f"{note} is the field name used by the configuration parser.",
        )
        assert trace(lines, (2, 3), [], ("scale", "field", "name", "used")) == (3, 3, "para", 3, 3), note


def test_an_option_reaches_across_one_line_end_but_not_a_blank_line():
    """TeX skips spaces and one line end before a command's option, so an option on the next line and a citation key
    after a spaced note print nothing; a blank line ends the paragraph, so a bracket after one is printed text."""
    assert "scale" not in mapping.own_words(mapping.strip_options("\\includegraphics\n  [scale=.7]{pic.pdf}"))
    assert "smith" not in mapping.own_words(mapping.strip_options("as in \\cite [p.~3]{smith2020}"))
    after_blank = mapping.strip_options("The last row ends here.\\\\\n\n[scale] is the field name.")
    assert mapping.own_words(after_blank).get("scale") == 1


FIGURE_HEAD = ("\\begin{figure}[ht]", "\\centering", "\\includegraphics{response.pdf}")


def test_a_short_caption_after_a_space_or_with_nested_groups_explains_no_word():
    """A short caption written after a space (\\caption [Logarithmic scale]), with groups nested in it
    ([{\\emph{Logarithmic scale}}]) or on the line after a comment (\\caption%) prints only in the list of figures, so it
    does not explain away the paragraph's last word and the range starts at that paragraph (review rounds 8, 9). A
    bracket starting a line may print for the line holding it, so the \\end line below that one stays."""
    prose = ("The normalized measurements are shown on a logarithmic scale.", "")
    caption = "{Distribution of normalized measurements.}"
    for short, kept in (
        (("\\caption [Logarithmic scale]" + caption,), 0),
        (("\\caption[{\\emph{Logarithmic scale}}]" + caption,), 0),
        (("\\caption%", "[Logarithmic scale]" + caption), 1),
    ):
        lines = (*prose, *FIGURE_HEAD, *short, "\\end{figure}")
        end = len(lines)
        assert trace(lines, (2, end), [], ("scale", "Distribution")) == (1, end - 1 + kept, "para", 1, end), short


def test_an_escaped_brace_in_a_short_caption_opens_no_group():
    """\\{ prints a brace and opens no group, so [{Configuration blocks using \\texttt{\\{}}] and [Configuration blocks
    using \\{] are still the short caption, which explains no word of the paragraph above (review round 9)."""
    for short in ("[{Configuration blocks using \\texttt{\\{}}]", "[Configuration blocks using \\{]"):
        lines = (
            "The parser uses braces to delimit configuration blocks.",
            "",
            *FIGURE_HEAD,
            "\\caption" + short + "{Distribution of parse times.}",
            "\\end{figure}",
        )
        assert trace(lines, (2, 7), [], ("blocks", "Distribution")) == (1, 6, "para", 1, 7), short


def test_a_delimiter_an_arrows_label_or_a_second_bracket_after_a_line_break_prints():
    """\\left [ and \\left[ open a printed interval, an extensible arrow prints its bracket under it, and a line break
    \\\\[1ex] takes one option, so the bracket after it prints: the first line holding the drag's words stays though the
    line below repeats them (review rounds 9, 10)."""
    lines = (
        "The transition is \\(A\\xrightarrow[\\text{heat transfer}]{k} B\\).",
        "",
        "This agrees with the predicted heat transfer.",
        "",
        "\\section{Discussion}",
    )
    printed = {"heat": 1, "transfer": 1, "agrees": 1, "with": 1}
    assert trace(lines, (1, 4), [("agrees", 1.0)], printed) == (1, 3, "para", 1, 3)
    for first in (
        "Stable solutions satisfy \\(x\\in\\left [\\text{lower bound},\\text{upper bound}\\right]\\).",
        "Stable solutions satisfy \\(x\\in\\left[\\text{lower bound},\\text{upper bound}\\right]\\).",
        "Stable solutions satisfy the following constraint.\\\\[1ex] [lower bound]",
    ):
        lines = (first, "", "This agrees with the analytical lower bound.", "", "\\section{Discussion}")
        printed = {"lower": 1, "bound": 1, "agrees": 1, "with": 1}
        assert trace(lines, (1, 4), [("agrees", 1.0)], printed) == (1, 3, "para", 1, 3), first


def test_a_text_command_glued_to_a_word_prints_one_word():
    """Open\\texttt{FOAM} prints OpenFOAM, one word, so the caption accounts for none of the two OpenFOAMs the drag
    printed and stays, as do \\textsf{Open}\\texttt{FOAM} and \\textbf{\\emph{Open}}\\texttt{FOAM} (review rounds 8-10); a
    command's name before or inside a text command takes in no letter of what it prints beside
    (\\centering\\texttt{pipeline}, \\emph{see \\S}tests)."""
    for caption in (
        "\\caption{Open\\texttt{FOAM} simulation.}",
        "\\caption{\\textsf{Open}\\texttt{FOAM} simulation.}",
        "\\caption{\\textbf{\\emph{Open}}\\texttt{FOAM} simulation.}",
    ):
        lines = (
            *FIGURE_HEAD,
            caption,
            "\\end{figure}",
            "",
            "OpenFOAM agrees with the reference.",
            "",
            "\\section{Discussion}",
        )
        assert trace(lines, (4, 8), [("agrees", 1.0)], {"OpenFOAM": 2, "agrees": 1}) == (4, 7, "env", 1, 5), caption
    assert mapping.own_words("\\centering\\texttt{pipeline}").get("pipeline") == 1
    assert mapping.own_words("\\emph{see \\S}tests").get("tests") == 1


def test_what_citetext_prints_is_text():
    """\\citetext{personal communication} prints its argument as written, an identifier with a colon in it too, so the
    line holding it keeps the drag's first occurrence and the range starts there (review rounds 8, 9); a line printing
    nothing else is the drag's when the drag printed it, so the line after it goes."""
    for first, again, printed in (
        (
            "The vendor supplied the drawings \\citetext{personal communication}.",
            "We tested communication between the controllers.",
            {"communication": 2, "tested": 1},
        ),
        (
            "The preprint \\citetext{arXiv:2401.12345} gives implementation details.",
            "We tested the implementation from arXiv:2401.12345.",
            {"arXiv": 2, "2401.12345": 2, "tested": 1},
        ),
    ):
        lines = (first, "", again, "", "\\section{Discussion}")
        assert trace(lines, (1, 4), [("tested", 1.0)], printed) == (1, 3, "para", 1, 3), first
    # natbib sets \citetext's argument in the citation's parentheses, so it never runs into the word before it.
    lines = (
        "The simulation uses OpenFOAM\\citetext{Weller et~al., 1998}.",
        "",
        "OpenFOAM agrees with the reference.",
        "",
        "\\section{Discussion}",
    )
    printed = {"OpenFOAM": 2, "Weller": 1, "agrees": 1}
    assert trace(lines, (1, 4), [("agrees", 1.0)], printed) == (1, 3, "para", 1, 3)
    note = ("\\citetext{personal communication}", "Other remarks follow here.")
    assert mapping.drop_closing_lines([], Counter(("personal", "communication")), note, 1, 2) == (1, 1)


def test_a_bibliography_entrys_label_and_key_explain_no_word():
    """\\bibitem's key never prints, and its label prints nothing in natbib's author-year style, so neither explains
    away the 'IPCC' that ended the paragraph above and the range starts at that paragraph (review round 8). The label
    may print for its own line, so the \\end line after it stays."""
    for item, end in (("\\bibitem[IPCC(2021)]{report}", 5), ("\\bibitem{IPCC}", 4)):
        lines = (
            "The uncertainty estimates were obtained from the IPCC.",
            "",
            "\\begin{thebibliography}{9}",
            item + " Intergovernmental Panel on Climate Change.",
            "\\end{thebibliography}",
        )
        assert trace(lines, (2, 5), [], ("IPCC", "Intergovernmental")) == (1, end, "para", 1, 5), item


def test_a_bibliography_label_keeps_the_entry_it_heads():
    """LaTeX's standard style prints \\bibitem[ASHRAE]'s label, so the entry the drag began on stays though its note
    below repeats the word: a label that may print keeps its own line (review round 9). It never accounts for another
    line's word, so a note line repeating it stays too."""
    lines = (
        "\\begin{thebibliography}{99}",
        "\\bibitem[ASHRAE]{ashrae} Handbook of Fundamentals.",
        "",
        "Published by ASHRAE.",
        "",
        "\\end{thebibliography}",
    )
    assert trace(lines, (2, 5), [("Published", 1.0)], {"ASHRAE": 1, "Published": 1}) == (2, 4, "para", 2, 4)
    note = ("\\bibitem[ASHRAE]{ashrae} Handbook of Fundamentals.", "Reprinted by ASHRAE.")
    assert mapping.drop_closing_lines([], Counter(("ASHRAE", "Handbook", "Fundamentals")), note, 1, 2) == (1, 2)


def test_a_label_or_a_bracket_starting_a_line_may_print_and_accounts_for_no_word():
    """What may print nothing - a bibliography label, a bracket starting a line, which may be the option of a command on
    the line above (\\includegraphics / [scale=.7]{a.pdf}) - is no word another line can be explained by, while the line
    holding it may print it."""
    for text, word in (("\\bibitem[ASHRAE]{ashrae} Handbook.", "ASHRAE"), ("  [scale=.7]{response.pdf}", "scale")):
        assert word not in mapping.sure_words(text), text
        assert word in mapping.own_words(mapping.strip_options(text)), text


def test_a_label_or_an_option_wrapped_over_two_lines_accounts_for_no_word():
    """A bibliography label or a short caption broken over two lines is read a line at a time as well: neither half
    accounts for a word another line holds - the open bracket to the line's end, after its command or at the line's start,
    and the line's start to a bracket closing one opened above - so the entry the drag ended on stays (review rounds 10,
    11)."""
    lines = (
        "\\begin{thebibliography}{99}",
        "\\bibitem[International Standards Organization",
        "  (2021)]{iso} Methods for energy audits.",
        "",
        "\\bibitem[Doe(2024)]{doe} Standards for evaluating residential buildings.",
        "\\end{thebibliography}",
    )
    assert trace(lines, (2, 5), [("Methods", 1.0)], {"Methods": 1, "Standards": 1}) == (2, 5, "para", 2, 5)
    lines = (
        "\\begin{thebibliography}{99}",
        "\\bibitem[Brown(2019)]{brown} Auditing practices.",
        "",
        "\\bibitem",
        "  [International Standards Organization",
        "   (2021)]{iso} Methods for energy audits.",
        "",
        "\\bibitem[Doe(2024)]{doe} Standards for evaluating residential buildings.",
        "\\end{thebibliography}",
    )
    tw = [("Auditing", 0.5), ("Methods", 0.5)]
    printed = {"Auditing": 1, "practices": 1, "Methods": 1, "energy": 1, "audits": 1, "Standards": 1}
    assert trace(lines, (2, 8), tw, printed) == (2, 8, "para", 2, 8)
    for text, above, word in (
        ("\\caption[Logarithmic", "", "Logarithmic"),
        ("  [International Standards Organization", "\\bibitem", "Standards"),
        ("  scale]{Distribution of normalized measurements.}", "\\caption[Logarithmic", "scale"),
        ("\\bibitem[International Standards Organization", "", "Standards"),
    ):
        assert word not in mapping.sure_words(text, above), text
        assert word in mapping.own_words(mapping.strip_options(text)), text
    sure = mapping.sure_words("  scale]{Distribution of normalized measurements.}", "\\caption[Logarithmic")
    assert sure.get("Distribution") == 1


def test_the_line_above_a_kept_blank_line_keeps_the_default_on_the_drag():
    """The line above a kept blank first line is taken in for the paragraph it ended, and it may only add a line: where
    it closes a figure, the figure is no default, as it leaves out the paragraph below, and the paragraph rung holding
    both is, as on main (review rounds 10, 11). [Baseline] may be an option carried over from above, so the caption looks
    like where the drag's 'Baseline' ended; 'repeatability' is the caption's alone and the drag took it."""
    lines = (
        *FIGURE_HEAD,
        "\\caption{Baseline results.}\\end{figure}",
        "",
        "[Baseline] denotes the reference configuration.",
        "",
        "\\section{Discussion}",
    )
    assert trace(lines, (5, 7), [("denotes", 1.0)], {"Baseline": 1, "denotes": 1}) == (4, 7, "para", 1, 7)
    lines = (
        "\\begin{figure}[H]",
        "\\centering",
        "\\includegraphics{response.pdf}",
        "\\caption{Measured repeatability.}\\end{figure}",
        "",
        "Calibration follows the manufacturer's protocol.",
        "",
        "\\section{Discussion}",
    )
    printed = {"repeatability": 1, "Calibration": 1, "follows": 1, "manufacturer": 1, "protocol": 1}
    assert trace(lines, (5, 7), [("Calibration", 1.0)], printed) == (4, 6, "para", 1, 6)
    found = mapping.trace_range([("Calibration", 1.0)], lines, (5, 7), ENVS, Counter(printed))
    assert found is not None and found.kind == "paragraph"


def test_every_key_of_a_multiple_citation_and_a_subfigure_reference_prints_nothing():
    """\\parencites{smith}{repeatability} names two keys, after notes for the whole group or not - a note may hold a
    group with parentheses in it - and \\subref{repeatability} one; none prints, so none explains away the paragraph's
    last word (review rounds 8-10)."""
    prose = ("The samples were tested for repeatability.", "")
    for cite in (
        "\\parencites{smith}{repeatability}",
        "\\parencites(see)()[p.~3]{smith}{repeatability}",
        "\\parencites(see Appendix~A {(online supplement)})(){smith}{repeatability}",
        "in panel \\subref{repeatability}",
    ):
        lines = (*prose, *FIGURE_HEAD, f"\\caption{{Distribution of measurements {cite}.}}", "\\end{figure}")
        assert trace(lines, (2, 7), [], ("repeatability", "Distribution")) == (1, 6, "para", 1, 7), cite


def test_a_multiple_citations_note_prints_the_groups_in_it():
    """A note for a whole group of citations prints, a formatting group in it included, so the line holding it keeps
    the drag's first OpenFOAM and the range starts there (review round 10)."""
    lines = (
        "For comparison, consult \\parencites(on {\\itshape OpenFOAM})(){smith}{jones}.",
        "",
        "OpenFOAM agrees with the reference.",
        "",
        "\\section{Discussion}",
    )
    assert trace(lines, (1, 4), [("agrees", 1.0)], {"OpenFOAM": 2, "agrees": 1}) == (1, 3, "para", 1, 3)


def test_a_key_in_a_citations_note_prints_nothing_and_the_notes_brackets_hold():
    """A reference in a multiple citation's note names a key as well (\\ref{repeatability}), and a note keeps the brackets
    its text commands guard ([see \\emph{the \\texttt{[CLS]} token}]), so neither lets a key print: the paragraph below
    keeps the drag's word (review round 11), and a line printing only the drag's words beside such a key stays."""
    lines = (
        "Compare the measurements \\parencites(see Section~\\ref{repeatability})(){smith}{jones}.",
        "",
        "The repeatability estimate is shown separately.",
    )
    printed = {"measurements": 1, "Section": 1, "repeatability": 1}
    assert trace(lines, (1, 3), [("measurements", 1.0)], printed) == (1, 3, "para", 1, 3)
    lines = (
        "Compare the measurements \\parencite[see \\emph{the \\texttt{[CLS]} token}]{classification}.",
        "",
        "The classification estimate is shown separately.",
    )
    printed = {"measurements": 1, "token": 1, "classification": 1}
    assert trace(lines, (1, 3), [("measurements", 1.0)], printed) == (1, 3, "para", 1, 3)
    # Nor does the key make the line foreign to the drag: printing only the drag's words, it may be the drag's, and stays.
    lines = ("Measured results are here.", "Measured \\parencites(see \\ref{repeatability})(){smith}{jones}.")
    printed = {"Measured": 1, "results": 1, "here": 1}
    assert trace(lines, (1, 2), [("results", 1.0)], printed) == (1, 2, "para", 1, 2)


def test_a_half_open_interval_closes_no_bracket_opened_above():
    """\\(x\\in(0,1]\\) closes an interval in math, not a bracket the line above opened, so its line prints 'domain' for
    sure and the run-in paragraph above the blank line stays out (review round 11)."""
    lines = (
        "\\paragraph{Physical domain.} The physical domain is divided into cells.",
        "",
        "The computational domain is \\(x\\in(0,1]\\).",
        "Grid spacing varies near the wall.",
    )
    tw = [("computational", 0.7), ("spacing", 0.3)]
    printed = {"computational": 1, "domain": 1, "Grid": 1, "spacing": 1, "varies": 1, "near": 1, "wall": 1}
    assert trace(lines, (2, 4), tw, printed) == (3, 4, "para", 3, 4)


def test_a_bracket_at_a_lines_start_closes_one_only_where_the_line_above_left_one_open():
    """A short title broken over two lines (\\section[Short / Calibration $x$]{Overview}) may print nothing, math closed
    before the bracket ending it or not, so its 'Calibration' accounts for no word below and the paragraph the drag
    printed it from stays (review round 12). Below a line that leaves no bracket open, a bracket at a line's start is
    printed text, after math (\\(x\\) lie in (0,1].) or in it ($x\\in(0,\\$1]$), so that line's words account for the
    drag's and neither the paragraph above the blank line nor the heading below comes in (review round 13)."""
    for close in ("Calibration $x$]{Overview}", "Calibration \\(x\\)]{Overview}"):
        assert "Calibration" not in mapping.sure_words(close, "\\section[Short"), close
        assert "Calibration" in mapping.sure_words(close), close
        lines = ("\\section[Short", close, "", "\\noindent Calibration remains stable.")
        raw_lo, raw_hi, _level, lo, hi = trace(lines, (2, 4), [], {"Overview": 1, "Calibration": 1})
        assert (raw_lo, raw_hi) == (2, 4) and lo <= 2 and hi >= 4, close
    assert "cost" not in mapping.sure_words("cost $\\$5$]{Overview}", "\\caption[Total")
    assert "cases" not in mapping.sure_words("$(0,1]$ cases]{Overview}", "\\caption[Interval")
    # In a text of several lines, each line is read below the one before it.
    assert "cases" not in mapping.sure_words("\\caption[Interval\n$(0,1]$ cases]{Overview}")
    # The lines a blank line's paragraph is counted against are read below the line above them: the entry's label may
    # not print 'Organization', so the blank line after it stays for it.
    lines = (
        "\\bibitem[International Standards",
        "  Organization]{iso} Methods for audits.",
        "",
        "\\bibitem[Doe]{doe} Other entries.",
    )
    assert trace(lines, (2, 3), [("Methods", 1.0)], {"Organization": 1, "Methods": 1}) == (2, 3, "para", 1, 3)
    lines = ("Results from yesterday.", "", "Results \\(x\\) lie in (0,1].")
    assert trace(lines, (2, 3), [], {"Results": 1}) == (3, 3, "para", 3, 3)
    lines = ("Results $x\\in(0,\\$1]$.", "\\section{Results summary}")
    assert trace(lines, (1, 2), [], {"Results": 1}) == (1, 1, "para", 1, 1)


def test_a_bracket_in_braces_or_a_comment_line_between_leaves_a_broken_option_open():
    """A ] in a group in braces closes no option, on the first half ({A]}, {A [b] c}, {Calibration [draft]}) or the
    second ({X] Calibration}), nor does an escaped \\] or a brace escaped out of its group (\\}); a line that is only a
    comment between the halves leaves it open. So the broken short title accounts for no word of the paragraph the drag
    printed, which stays (review round 14, the stop-time review, and round 12's known limit)."""
    printed = {"Title": 1, "Calibration": 1}
    lines = ("\\section[Brief {A]}", "Calibration]{Title}", "", "\\noindent Calibration continues.")
    assert trace(lines, (2, 4), [], printed) == (2, 4, "para", 2, 4)
    lines = ("\\section[Short {A [b] c}", "Calibration]{Title}", "", "Calibration remains stable.")
    assert trace(lines, (1, 4), [], printed) == (2, 4, "para", 2, 4)
    lines = ("\\section[Brief", "% continuation", "Calibration]{Title}", "", "\\noindent Calibration continues.")
    assert trace(lines, (3, 5), [], printed) == (3, 5, "para", 3, 5)
    assert "Calibration" not in mapping.sure_words("\\section[Brief\n  % continuation\nCalibration]{Title}")
    lines = ("Calibration.", "", "\\section[Short", "{X] Calibration}]{Title}")
    assert trace(lines, (2, 4), [], printed) == (1, 4, "para", 1, 4)
    lines = (
        "\\noindent Introduction.\\section",
        "[Short {Calibration [draft]}",
        "]{Overview}",
        "",
        "\\noindent Calibration remains stable.",
    )
    assert trace(lines, (1, 5), [], {"Introduction": 1, "Overview": 1, "Calibration": 1}) == (1, 5, "para", 1, 5)
    for above in ("\\section[Short \\]", "\\section[a {b \\} c] d}"):
        assert "Calibration" not in mapping.sure_words("Calibration]{Title}", above), above
    assert "Calibration" not in mapping.sure_words("{b \\} c] Calibration}]{Title}", "\\section[Short")
    # A bracket in the comment of the line above opens nothing.
    assert "Calibration" in mapping.sure_words("Calibration]{Title}", "Overview. % \\section[Short")
    # A brace escaped inside a group leaves the group's own } to close it, so the ] after that closes the option.
    assert "Calibration" in mapping.sure_words("Calibration]{Title}", "\\section[a {b \\{ c} d] e")
    # The first bracket left open starts the half, though another opens after it.
    assert "Calibration" not in mapping.sure_words("\\cite[see Calibration \\emph[x")
    # A blank line, unlike a comment, ends what a bracket at a line's start left open: the line below prints.
    assert "Results" in mapping.sure_words("[Note: as before\n\nResults lie in (0,1].")


def test_a_bracket_after_a_command_that_takes_no_option_or_an_escaped_one_is_printed_text():
    """After \\noindent or \\enspace (NO_OPTION) a bracket prints, broken over two lines or nested four deep, and so does
    the line after displayed math's escaped \\[, so their words account for the drag's and the heading below goes
    (review round 14)."""
    lines = ("\\noindent [Earlier\\newline", "Calibration \\(x\\)].", "\\section{Calibration appendix}")
    assert trace(lines, (2, 3), [], {"Calibration": 1}) == (2, 2, "para", 1, 2)
    lines = ("\\noindent\\enspace[{{{{Calibration}}}}].", "\\section{Calibration appendix}")
    assert trace(lines, (1, 2), [], {"Calibration": 1}) == (1, 1, "para", 1, 1)
    assert "Calibration" in mapping.sure_words("Calibration] \\]", "Here\\\\\\[ x \\in (0,")


def test_a_long_line_of_brackets_and_braces_is_read_in_linear_time():
    """A line above of 20,000 openers closed at its end, 20,000 unmatched braces, or 20,000 groups each holding a ]
    is read for a bracket left open in well under a second of CPU (review round 14: the search rescanned the line from
    each opener, 6.5 s for 16,000)."""
    for above in (
        "\\section[{" + "\\a [" * 20_000 + "}]{Heading}",
        "\\section[" + "\\a [" * 20_000 + "]",
        "\\section[" + "{" * 20_000 + "x]",
        "\\section[" + "{]}" * 20_000,
    ):
        start = time.process_time()  # the CPU it took: a backtracking search has no count to read
        assert mapping.sure_words("Body.", above) == {"Body": 1}
        assert time.process_time() - start < cpu_budget(0.5)


def test_a_block_of_comment_lines_is_read_once_for_the_lines_below_it():
    """Each line of a block of 20,000 comment lines is read below the line above the block (lines_above), found in one
    pass, and a range over 200 comment lines under a line of 12,500 openers reads that line once, each in well under a
    second of CPU (stop-time review of commit 15: every line of the range walked back over the block, 2.2 s for 4,000;
    review round 22: a lighter walk back took 0.5 s for 5,000 lines, the budget, and takes 7.6 s for 20,000)."""
    lines = ["\\section[Short", *["% note"] * 20_000, "Body."]
    start = time.process_time()
    found = mapping.lines_above(lines, 1, len(lines))
    assert time.process_time() - start < cpu_budget(0.5)
    assert found == [0, *[1] * (len(lines) - 1)]
    assert mapping.lines_above(("A.", "% c", "B.", "C."), 2, 4) == [1, 1, 3]
    lines = ["\\section[" + "\\a [" * 12_500 + "]", *["% note"] * 200, "Body text here."]
    start = time.process_time()
    assert trace(lines, (2, 202), [], {"Body": 1}) == (202, 202, "para", 202, 202)
    assert time.process_time() - start < cpu_budget(0.5)


def test_a_long_line_above_with_no_bracket_is_searched_for_one_and_not_read_further():
    """A line above of 10,000,000 spaces, 3,000,000 groups in braces or 700,000 brackets in prose, with no bracket an
    option or label opens, costs a search for one in well under a second of CPU (review round 15: open_half paired the
    line's braces and read it character by character before looking for one, 1.1 s for the groups); escaped reads the
    run of backslashes before a character."""
    for above in (" " * 10_000_000, "{a}" * 3_000_000, "errors [range] " * 700_000):
        start = time.process_time()
        assert mapping.sure_words("Body.", above) == {"Body": 1}
        assert time.process_time() - start < cpu_budget(0.5)
    assert mapping.escaped("a\\]", 2)
    assert not mapping.escaped("a\\\\]", 3)
    assert not mapping.escaped("]", 0)


def test_a_files_first_line_is_read_below_no_line():
    """The first line of a file has no line above it, so a ] on it closes nothing a line left open, though the file's
    last line leaves a bracket open: its word is printed for sure and accounts for the heading's, which goes."""
    lines = ["Calibration] stable.", "\\section*{Calibration Foreign}", "", "Body text.", "\\section[Open"]
    assert trace(lines, (1, 2), [], {"Calibration": 1, "stable": 1}) == (1, 1, "para", 1, 1)


def test_a_pick_reads_no_line_above_the_range_it_does_not_need_and_no_opener_past_the_one_it_finds():
    """A one-line range under a group's first line reads no block of 4,000,000 comment lines above that group, and a
    line whose first opener stays open reads none of 5,000 runs of escaped brackets after it, each in well under a
    second of CPU (review round 16: commit 16 found the line above every line a range line is named for, and read every
    opener's escape, 0.4 s for 2,000 runs)."""
    n = 4_000_000
    lines = ["% note"] * n + ["\\textbf{", "Body text.}"]
    start = time.process_time()
    assert mapping.drop_closing_lines([], {"Body": 1}, lines, n + 2, n + 2) == (n + 2, n + 2)
    assert time.process_time() - start < cpu_budget(0.5)
    line = "\\section[{\\detokenize{" + ("\\" * 1001 + "[") * 5_000 + "}}"
    start = time.process_time()
    assert mapping.open_half(line) == 0
    assert time.process_time() - start < cpu_budget(0.5)


def test_a_group_opened_above_the_range_is_read_below_the_line_above_it():
    """A range line that closes a group opened above the range is read from the group's first line, and whether that
    line starts with the second half of a broken bracket is read from the line above it (or the line above a comment
    between them), not from a line of the range: Beta] stays the bracket's, so the rest of the range does not surely
    print Beta and the blank line under the group ended its paragraph for it."""
    lines = ["\\nrfbox[Alpha", "Beta] {Gamma", "Delta.}", "", "Next para here."]
    assert trace(lines, (3, 4), [], {"Delta": 1, "Beta": 1}) == (3, 4, "para", 1, 4)
    lines = ["\\nrfbox[Alpha", "% note", "Beta] {Gamma", "Delta.}", "", "Next para here."]
    assert trace(lines, (4, 5), [], {"Delta": 1, "Beta": 1}) == (4, 5, "para", 1, 5)


def slow_open_half(line: str) -> int:
    """open_half read directly, for the property below: each opener's bracket (OPENER_RE) against every ] after it,
    a character escaped where an odd run of backslashes comes right before it, and each { between them matched by
    counting forward. Quadratic in the line's length or worse."""

    def escaped(at: int) -> bool:
        run = 0
        while at - run > 0 and line[at - run - 1] == "\\":
            run += 1
        return run % 2 == 1

    def closes(start: int) -> int:
        depth, i = 0, start
        while i < len(line):
            if line[i] == "\\":
                i += 2
                continue
            depth += {"{": 1, "}": -1}.get(line[i], 0)
            if depth == 0:
                return i
            i += 1
        return -1

    for opener in mapping.OPENER_RE.finditer(line):
        bracket = opener.end() - 1
        if escaped(bracket):
            continue
        if not any(
            line[q] == "]"
            and not escaped(q)
            and not any(line[s] == "{" and not escaped(s) and closes(s) > q for s in range(bracket + 1, q))
            for q in range(bracket + 1, len(line))
        ):
            return opener.start()
    return -1


@settings(max_examples=500)
@given(
    st.lists(st.sampled_from(("\\section", "\\noindent", "\\\\", "\\", "{", "}", "[", "]", " ", "a")), max_size=16).map(
        "".join
    )
)
@example("\\section[{\\}]")
@example("\\section[a\\section[")
@example("\\section[{]}")
@example("\\\\\\[a")
def test_open_half_finds_the_first_bracket_no_later_bracket_closes(line):
    """open_half equals slow_open_half on any line of commands, backslashes, braces, brackets and text."""
    assert mapping.open_half(line) == slow_open_half(line)


# How the second half of a broken option was read before braces protected a ] in it.
BRACE_FREE_CLOSE_RE = re.compile(
    r"^(?:[^\[\]\\\n$]|\\[^(\[\n]|\$(?:[^$\\\n]|\\[^\n])*\$|\\\((?:[^\\\n]|\\[^)\n])*\\\))*\]"
)


@settings(max_examples=500)
@given(st.lists(st.sampled_from(("\\", "\\(", "\\)", "$", "(", ")", "[", "]", " ", "a")), max_size=16).map("".join))
@example("[]")
@example("$(]$]")
@example("\\(]\\)]")
@example("\\[]")
@example("$a]")
@example("\\]]")
def test_close_half_reads_a_line_without_braces_as_the_bracket_pattern_did(line):
    """On a line with no braces, close_half ends where BRACE_FREE_CLOSE_RE's match does: math closed on the line and
    escapes skipped, a bracket, displayed math or math left open before any ] meaning none."""
    match = BRACE_FREE_CLOSE_RE.match(line)
    assert mapping.close_half(line) == (match.end() - 1 if match else -1)


def test_a_citation_key_behind_a_note_nested_deeper_than_an_option_is_read_prints_nothing():
    """A note with groups nested four deep (\\cite[see {\\emph{\\textbf{\\textit{note}}}}]{Calibration}) is read whole, so
    its key accounts for no word of the paragraph below (review round 12). Keys are read once, before text commands are
    unwrapped, so a reference \\let takes as its operand leaves the group after it text (review round 13)."""
    lines = (
        "\\noindent Results \\cite[see {\\emph{\\textbf{\\textit{note}}}}]{Calibration}\\\\",
        "Overview.",
        "",
        "\\noindent Calibration remains stable.",
    )
    assert trace(lines, (1, 4), [], {"Results": 1, "Overview": 1, "Calibration": 1}) == (1, 4, "para", 1, 4)
    lines = ("\\let\\saved\\ref\\label{a}{Results}.", "\\section{Results summary}")
    assert trace(lines, (1, 2), [], {"Results": 1}) == (1, 1, "para", 1, 1)


def test_a_heading_title_with_nested_groups_ended_no_paragraph():
    """\\section{Calibration with \\mbox{\\texttt{config.yaml}}} is a heading, groups nested in its title or not, and so
    is one with a short title after a space, so the blank line under it ended no paragraph and the range stays in the
    figure (review round 8)."""
    for heading in (
        "\\section{Calibration with \\mbox{\\texttt{config.yaml}}}",
        "\\section [Calibration]{Calibration}",
    ):
        lines = (heading, "", *FIGURE_HEAD, "\\end{figure}")
        assert trace(lines, (2, 5), [], ("Calibration",)) == (5, 5, "env", 3, 6), heading


def test_a_file_name_in_nested_groups_is_no_word():
    """\\includegraphics{\\detokenize{figures/response draft.pdf}} names a file, groups nested in it or not, so its
    'response' does not take the range to the picture above the figure, which the drag's picture keeps to, as it does
    below any other picture (review round 8)."""
    lines = ("\\includegraphics{\\detokenize{figures/response draft.pdf}}", "", *FIGURE_HEAD, "\\end{figure}")
    assert trace(lines, (2, 5), [], ("response",)) == (5, 5, "env", 3, 6)


def test_an_items_label_the_drag_began_on_stays():
    """\\item[repeatability] prints its label: the item the drag began on stays though the prose below repeats the
    word, and the default is the list as on main (review round 7)."""
    lines = (
        "\\begin{itemize}",
        "\\item[repeatability] Run the same measurement with a fresh sensor.",
        "\\end{itemize}",
        "",
        "We assess repeatability separately.",
        "",
        "\\section{Discussion}",
    )
    assert trace(lines, (2, 6), [("assess", 1.0)], ("repeatability", "assess")) == (2, 5, "env", 1, 3)


def test_a_short_caption_explains_no_word_above_a_blank_line():
    """\\caption[Logarithmic scale]{...} prints its short title only in the list of figures, so the blank line under
    it did not end a paragraph for the drag's word and goes (review round 7)."""
    lines = (
        "\\begin{figure}[ht]",
        "\\centering",
        "\\includegraphics{overview.pdf}",
        "\\caption[Logarithmic scale]{Overview of the apparatus.}",
        "",
        "\\includegraphics[scale=.7]{response.pdf}",
        "\\caption{Amplifier response.}",
        "\\end{figure}",
    )
    assert trace(lines, (5, 6), [], ("scale",)) == (6, 6, "env", 1, 8)


def test_a_braced_option_or_a_bare_label_key_explains_no_printed_word():
    """An option holding a braced bracket ([Errors on a {[scale]}]) and a label or citation key spelled as a word
    (\\label{scale}, \\cite{scale}) print nothing, so none explains the 'scale' the drag printed at the end of the
    paragraph above the figure: the blank line under that paragraph stays and the range starts at it (review round
    7)."""
    head = ("The measurements are shown on a logarithmic scale.", "", "\\begin{figure}[h!]", "\\centering")
    for caption in (
        "\\caption[Errors on a {[scale]}]{Distribution of normalized measurements.}",
        "\\caption{Distribution of normalized measurements.}\\label{scale}",
        "\\caption{Distribution of normalized measurements \\cite{scale}.}",
    ):
        lines = (*head, "\\includegraphics{response.pdf}", caption, "\\end{figure}")
        assert trace(lines, (2, 7), [], ("scale", "Distribution")) == (1, 6, "para", 1, 7), caption


def test_a_citation_key_after_its_note_prints_nothing():
    """\\cite[p.~3]{smith} prints its note but not its key, so a line of the drag's words with such a citation is the
    drag's and the line above it that the drag never printed goes."""
    lines = ("Other words come first.", "Results agree \\cite[p.~3]{smith}.")
    assert mapping.drop_closing_lines([], Counter(("Results", "agree")), lines, 1, 2) == (2, 2)


def test_a_caption_with_a_run_in_label_or_brackets_keeps_its_line():
    """A caption's printed words in \\textbf{Baseline:} or in literal brackets are neither a key nor an option: the
    caption opening the range holds the drag's word, so it stays though the paragraph below may repeat the word, and
    the default is the figure as on main (review round 6)."""
    for caption, prose, printed in (
        (
            "\\caption{\\textbf{Baseline:} Results across five independent runs.}",
            "Calibration converged.",
            ("Baseline", "Calibration", "converged"),
        ),
        (
            "\\caption{Distribution of errors [interquartile range].}",
            "A wider spread increases the range.",
            ("range", "wider", "spread", "increases"),
        ),
    ):
        lines = (
            "\\begin{figure}[h!]",
            "\\centering",
            "\\includegraphics{results.pdf}",
            caption,
            "\\end{figure}",
            "",
            prose,
            "",
            "\\section{Discussion}",
        )
        t = mapping.trace_range([], lines, (4, 8), ENVS, Counter(printed))
        assert t is not None
        assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 4, 7), caption
        assert (t.default_level, t.lo, t.hi) == ("env", 1, 5), caption


def test_a_blank_line_below_a_heading_ended_no_paragraph():
    """A heading is no paragraph, so the blank line after it ended none: a drag over a picture whose word the heading
    says came back from that blank line to the picture line, and the blank line goes (review round 6). A title holding
    a group (\\emph{...}) is the heading's too."""
    for heading in ("\\section{Calibration}", "\\section{The \\emph{Calibration} step}"):
        lines = (
            heading,
            "",
            "\\begin{figure}[h!]",
            "\\centering",
            "\\includegraphics[scale=.7]{pic.pdf}",
            "\\end{figure}",
        )
        t = mapping.trace_range([], lines, (2, 5), ENVS, Counter(("Calibration",)))
        assert t is not None
        assert (t.via, t.raw_lo, t.raw_hi) == ("synctex", 5, 5), heading
        assert (t.default_level, t.lo, t.hi) == ("env", 3, 6), heading


def test_a_file_name_is_no_word_and_a_picture_line_with_words_takes_the_range():
    """A picture's file name prints nothing, however it is spelled, so a blank first line below a picture whose file
    name is the word the drag printed goes (review round 4); a line drawing an inline picture in its prose ended its
    paragraph like any line, so a blank first line below it that is kept hands the range to it (review round 7)."""
    for graphic in ("\\includegraphics{architecture}", "\\includegraphics[width=.5\\linewidth]{architecture}"):
        picture = (graphic, "", "Next words come here.")
        assert mapping.drop_closing_lines([], Counter(("architecture",)), picture, 2, 3) == (3, 3), graphic
    icon = (
        "The \\raisebox{-2pt}{\\includegraphics{icon.pdf}} encoder has its own architecture.",
        "",
        "Next words come here.",
    )
    assert mapping.drop_closing_lines([], Counter(("architecture",)), icon, 2, 3) == (1, 3)


LINE_SHAPES = st.sampled_from(
    (
        "",
        "% a comment",
        "Plain words here.",
        "Rareword sentence.",
        "\\begin{itemize}",
        "\\end{itemize}",
        "  \\item Rareword item.",
        "  \\item Other item.",
        "\\nrfbox{Heading words}",
    )
)


@given(st.lists(LINE_SHAPES, min_size=1, max_size=14), st.data())
def test_the_range_only_narrows_and_keeps_a_line(lines, data):
    """Whatever the lines and SyncTeX's range: the answer holds at least one line and lies inside the range, but for
    the line just above a blank first line, which it takes in only when that line holds a word the drag printed."""
    lo = data.draw(st.integers(1, len(lines)))
    hi = data.draw(st.integers(lo, len(lines)))
    tw = data.draw(st.sampled_from(([], [("Rareword", 0.5)])))
    printed = Counter(data.draw(st.lists(st.sampled_from(("Rareword", "Plain", "words", "here", "item", "Other")))))
    a, b = mapping.drop_closing_lines(tw, printed, lines, lo, hi)
    assert lo - 1 <= a <= b <= hi
    if a < lo:
        assert not lines[lo - 1].strip()
        assert any(w in mapping.own_words(lines[a - 1]) for w in printed)


# ---------------------------------------------------------------- The rungs widened from a range


def test_a_blank_line_at_the_end_of_a_range_is_where_its_paragraph_stops():
    """A range that ends on a blank line (lines the person chose) does not run on past it into the heading."""
    para = mapping.find_level(mapping.compute_levels(PROPOSAL, 3, 6, ENVS)["levels"], "para")
    assert para is not None
    assert (para["lo"], para["hi"]) == (3, 6)


def test_a_lone_blank_line_is_not_widened_into_the_paragraphs_on_both_sides():
    """A blank line between a paragraph and a heading is its own boundary in both directions."""
    para = mapping.find_level(mapping.compute_levels(PROPOSAL, 6, 6, ENVS)["levels"], "para")
    assert para is not None
    assert (para["lo"], para["hi"]) == (6, 6)


@given(
    separator=st.sampled_from([r"\par", r"\newpage", r"\clearpage", r"\cleardoublepage"]),
    left=st.integers(1, 8),
    right=st.integers(1, 8),
)
def test_explicit_break_limits_expansion_but_keeps_a_drag_across_it(separator, left, right):
    """A command alone separates paragraphs of any length unless the selected lines span it."""
    lines = ["First page."] * left + ["  " + separator + " % break"] + ["Second page."] * right
    for lo, hi, expected in [
        (left, left, (1, left)),
        (left + 2, left + 2, (left + 2, len(lines))),
        (left, left + 2, (1, len(lines))),
    ]:
        pick = mapping.compute_levels(lines, lo, hi, ENVS)
        assert (pick["lo"], pick["hi"]) == expected


@pytest.mark.parametrize("ending", [r"\par", r"\newpage", r"\par % note"])
def test_a_trailing_break_keeps_its_text_in_the_preceding_paragraph(ending):
    """The line ending a paragraph belongs with the text above, even with no intervening blank line."""
    lines = ["Opening words", "and last words." + ending, "New paragraph", "continues here."]
    for line, expected in enumerate([(1, 2), (1, 2), (3, 4), (3, 4)], 1):
        pick = mapping.compute_levels(lines, line, line, ENVS)
        assert (pick["lo"], pick["hi"]) == expected


@pytest.mark.parametrize("text", [r"Words % \newpage", r"Words\\par", r"\parindent", r"\verb|\par|", r"\string\par"])
def test_a_literal_break_does_not_split_a_paragraph(text):
    """Only a whole executed control word can separate the quoted examples from their surrounding prose."""
    lines = ["Before", text, "after."]
    pick = mapping.compute_levels(lines, 3, 3, ENVS)
    assert (pick["lo"], pick["hi"]) == (1, 3)


def test_page_commands_printed_verbatim_are_part_of_the_example():
    """A page command printed as code does not split the code block's paragraph."""
    lines = [r"\begin{verbatim}", "Before", r"\newpage", "After", r"\end{verbatim}"]
    pick = mapping.compute_levels(lines, 4, 4, ENVS)
    assert (pick["lo"], pick["hi"]) == (2, 4)


# ---------------------------------------------------------------- A drag on one item of a list

# A numbered list in a box: a first item wrapped onto a second source line with a list of its own, and a labelled
# second item of two paragraphs. The box holds one more line, so it is a rung of its own.
NESTED_LIST = (
    "Lead paragraph.",  # 1
    "",  # 2
    "\\begin{minipage}{\\linewidth}",  # 3
    "\\small",  # 4
    "\\begin{enumerate}",  # 5
    "  \\item Firstitem starts here",  # 6
    "    and wraps onto this line.",  # 7
    "    \\begin{itemize}",  # 8
    "      \\item Innerone sits inside.",  # 9
    "      \\item Innertwo sits inside.",  # 10
    "    \\end{itemize}",  # 11
    "  \\item[(b)] Seconditem has a label.",  # 12
    "",  # 13
    "    Its second paragraph.",  # 14
    "\\end{enumerate}",  # 15
    "\\end{minipage}",  # 16
)


def ladder(
    lines: tuple[str, ...], lo: int, hi: int, envs: tuple[str, ...] = ENVS
) -> tuple[str, dict[str, tuple[int, int]]]:
    """The default rung's name and every rung as name -> (lo, hi) of the ladder over lo..hi."""
    rungs_, default, _kind = mapping.rung_ladder(lines, lo, hi, envs)
    return default["level"], {lv["level"]: (lv["lo"], lv["hi"]) for lv in rungs_}


def test_a_drag_on_an_item_defaults_to_that_item():
    """The first item, not the whole list: the list is the environment rung one step above it."""
    t = traced(("Itemone",), (11, 12))
    assert (t.default_level, t.lo, t.hi, t.kind) == ("para", 11, 11, "paragraph")
    assert rungs(t)["env"] == (10, 13)


def test_an_item_runs_from_its_item_line_to_the_next_items():
    """An item's wrapped second line takes in its \\item line above and stops before the list that starts below it,
    as a paragraph right before a list does; an \\item of that inner list heads no item of the outer one. The box and
    the outer list stay rungs above."""
    default, rungs_ = ladder(NESTED_LIST, 7, 7)
    assert default == "para"
    assert (rungs_["para"], rungs_["env"], rungs_["env2"]) == ((6, 7), (5, 15), (3, 16))
    # A drag onto the inner list's \begin line is on that list too: the item runs on past it to the next \item of
    # the outer list's own.
    assert ladder(NESTED_LIST, 7, 8)[1]["para"] == (6, 11)


def test_an_item_inside_an_inner_list_is_its_own_rung():
    """An item of the inner list defaults to itself, under the inner list, the outer list and the box."""
    default, rungs_ = ladder(NESTED_LIST, 10, 10)
    assert default == "para"
    assert (rungs_["para"], rungs_["env"], rungs_["env2"], rungs_["env3"]) == ((10, 10), (8, 11), (5, 15), (3, 16))


def test_a_paragraph_of_an_item_stops_at_its_blank_lines():
    """An item of two paragraphs: each paragraph is the paragraph rung, as anywhere, and the label does not widen it."""
    assert ladder(NESTED_LIST, 12, 12)[1]["para"] == (12, 12)
    assert ladder(NESTED_LIST, 14, 14)[1]["para"] == (14, 14)


def test_a_drag_over_two_items_takes_both_whole_and_no_third():
    """A drag from the first item's wrapped line onto the second's \\item line runs from the first's \\item line to the
    second's wrapped line, and stops before the third item."""
    lines = (
        "\\begin{itemize}",  # 1
        "  \\item Oneword starts",  # 2
        "    and goes on.",  # 3
        "  \\item Twoword starts",  # 4
        "    and goes on.",  # 5
        "  \\item Threeword.",  # 6
        "\\end{itemize}",  # 7
    )
    assert ladder(lines, 3, 4) == ("para", {"raw": (3, 4), "para": (2, 5), "env": (1, 7)})
    assert ladder(NESTED_LIST, 7, 12)[1]["para"] == (6, 12)


def test_a_box_around_a_list_does_not_take_the_default_from_its_item():
    """The box is a float environment and the list is not, but the list between it and the drag is nearer: the item is
    the default."""
    default, rungs_ = ladder(NESTED_LIST, 14, 14, ("minipage",))
    assert (default, rungs_["env2"]) == ("para", (3, 16))


def test_an_item_written_in_verbatim_is_text_and_takes_no_default():
    """A line that starts with \\item inside a verbatim block prints as it is written and heads no item: a drag on it
    gets the ladder it had before items were read - the block's paragraph, and the float box around it as the
    default."""
    lines = (
        "\\begin{minipage}{\\linewidth}",
        "Example:",
        "\\begin{verbatim}",
        "\\item one",
        "\\item two",
        "\\end{verbatim}",
        "\\end{minipage}",
    )
    assert ladder(lines, 4, 4) == ("env2", {"raw": (4, 4), "para": (4, 5), "env": (3, 6), "env2": (1, 7)})


# ---------------------------------------------------------------- A paragraph right before a list


def test_a_paragraph_right_before_a_list_defaults_to_itself():
    """A paragraph with a list on its next line, no blank line between: LaTeX ends the paragraph where the list
    begins, and a drag on it defaults to the paragraph alone, not to the paragraph and the list."""
    assert ladder(PROPOSAL, 9, 9) == ("para", {"para": (9, 9)})


def test_a_paragraph_of_lines_right_before_a_list_keeps_all_its_lines():
    """The paragraph rung still runs up to the paragraph's first line and down to the line before the list's \\begin,
    a description list's labelled items being a list too."""
    lines = (
        "Leadone opens the paragraph",  # 1
        "Leadtwo goes on",  # 2
        "and Leadthree ends it:",  # 3
        "\\begin{description}",  # 4
        "  \\item[Term] Oneword.",  # 5
        "\\end{description}",  # 6
    )
    assert ladder(lines, 2, 2) == ("para", {"raw": (2, 2), "para": (1, 3)})


@pytest.mark.parametrize(
    ("lines", "drag", "para"),
    (
        pytest.param(
            (
                "Leadword puts a box in the text",  # 1
                "\\begin{minipage}{.4\\linewidth}",  # 2
                "\\begin{itemize}",  # 3
                "\\item Boxedword.",  # 4
                "\\end{itemize}",  # 5
                "\\end{minipage}",  # 6
                "and goes on.",  # 7
            ),
            (1, 1),
            (1, 7),
            id="list in a box",
        ),
        pytest.param(
            (
                "Leadword puts a box in the text",  # 1
                "\\begin{minipage}{.4\\linewidth}",  # 2
                "\\begin{itemize}",  # 3
                "\\item Boxedword.",  # 4
                "\\end{itemize}",  # 5
                "\\end{minipage}",  # 6
                "and goes on.",  # 7
            ),
            (7, 7),
            (1, 7),
            id="text after a list in a box",
        ),
        pytest.param(
            (
                "Leadword puts a box in the text",  # 1
                "\\begin{minipage}{.4\\linewidth}\\begin{itemize}",  # 2
                "\\item Boxedword.",  # 3
                "\\end{itemize}",  # 4
                "\\end{minipage}",  # 5
                "and goes on.",  # 6
            ),
            (1, 1),
            (1, 6),
            id="box and list opened on one line",
        ),
        pytest.param(
            (
                "Leadword puts a box in the text",  # 1
                "\\begin{minipage}{.4\\linewidth}\\begin{itemize}",  # 2
                "\\item Boxedword.",  # 3
                "\\end{itemize}\\end{minipage}",  # 4
                "and goes on.",  # 5
            ),
            (5, 5),
            (1, 5),
            id="text after a box and list closed on one line",
        ),
        pytest.param(
            (
                "Introduction:",  # 1
                "\\begin{itemize}",  # 2
                "\\item Firstword.",  # 3
                "\\begin{enumerate}",  # 4
                "\\item Nestedword.",  # 5
                "\\end{enumerate}",  # 6
                "\\item Secondword.",  # 7
                "\\end{itemize}",  # 8
            ),
            (1, 3),
            (1, 8),
            id="list in a list the drag starts outside",
        ),
        pytest.param(
            (
                "Leadword puts a box in the text",  # 1
                "\\parbox{.4\\linewidth}{%",  # 2
                "\\begin{itemize}",  # 3
                "\\item Boxedword.",  # 4
                "\\end{itemize}",  # 5
                "} and goes on.",  # 6
            ),
            (1, 1),
            (1, 6),
            id="list in a command's argument",
        ),
        pytest.param(
            (
                "{\\itshape Earlier paragraph.",  # 1
                "",  # 2
                "Leadword ends a group",  # 3
                "} and opens a note\\footnote{%",  # 4
                "\\begin{itemize}",  # 5
                "\\item Notedword.",  # 6
                "\\end{itemize}",  # 7
                "}",  # 8
            ),
            (3, 3),
            (3, 8),
            id="list in an argument opened where a group from above closes",
        ),
        pytest.param(
            (
                "Leadword introduces",  # 1
                "\\begin{itemize}",  # 2
                "\\item Firstword.",  # 3
                "\\end{itemize}\\begin{itemize}\\item Secondword.\\end{itemize}",  # 4
                "and goes on.",  # 5
            ),
            (1, 1),
            (1, 5),
            id="list closed on a line another list opens",
        ),
        pytest.param(
            (
                "Leadword introduces",  # 1
                "\\begin{itemize}\\item Firstword.\\end{itemize}\\begin{itemize}",  # 2
                "\\item Secondword.",  # 3
                "\\end{itemize}",  # 4
                "and goes on.",  # 5
            ),
            (1, 1),
            (1, 5),
            id="list opened on a line another list closes",
        ),
        pytest.param(
            (
                "Leadword \\begin{minipage}{.4\\linewidth}",  # 1
                "\\begin{itemize}",  # 2
                "\\item Boxedword.",  # 3
                "\\end{itemize}",  # 4
                "\\end{minipage} and goes on.",  # 5
            ),
            (1, 1),
            (1, 5),
            id="list in a box that opens after the drag's words",
        ),
        pytest.param(
            (
                "Leadword introduces",  # 1
                "\\begin{equation}",  # 2
                "x = y",  # 3
                "\\end{equation}\\begin{itemize}",  # 4
                "\\item Oneword.",  # 5
                "\\end{itemize}",  # 6
            ),
            (1, 1),
            (1, 6),
            id="list opened on a line it shares",
        ),
        pytest.param(
            (
                "Choose",  # 1
                "\\begin{inparaenum}",  # 2
                "\\item coffee,",  # 3
                "\\item tea,",  # 4
                "\\end{inparaenum}",  # 5
                "or neither.",  # 6
            ),
            (1, 1),
            (1, 6),
            id="list set inline",
        ),
        pytest.param(
            (
                "Choose",  # 1
                "\\begin{inparaenum}",  # 2
                "\\item coffee,",  # 3
                "\\item tea,",  # 4
                "\\end{inparaenum}",  # 5
                "or neither.",  # 6
            ),
            (6, 6),
            (1, 6),
            id="text after a list set inline",
        ),
        pytest.param(
            (
                "Leadword puts a box in the text",  # 1
                "\\parbox{.4\\linewidth}{%",  # 2
                "\\begin{itemize}",  # 3
                "\\item Boxedword.",  # 4
                "\\end{itemize}",  # 5
                "} and goes on.",  # 6
            ),
            (6, 6),
            (1, 6),
            id="text after a list in a command's argument",
        ),
        pytest.param(
            (
                "Leadword.",  # 1
                "\\begin{itemize}",  # 2
                "\\item Oneword.",  # 3
                "\\end{itemize} Given \\begin{equation}",  # 4
                "x = y",  # 5
                "\\end{equation}",  # 6
                "the result follows.",  # 7
            ),
            (7, 7),
            (1, 7),
            id="text after a list closed on a line it shares",
        ),
        pytest.param(
            (
                "\\begin{verbatim}",  # 1
                "Example:",  # 2
                "\\begin{itemize}",  # 3
                "\\item Printedword.",  # 4
                "\\end{itemize}",  # 5
                "\\end{verbatim}",  # 6
            ),
            (2, 2),
            (2, 5),
            id="list a verbatim block prints",
        ),
        pytest.param(
            (
                "\\begin{verbatim}",  # 1
                "Example:",  # 2
                "\\begin{itemize}",  # 3
                "\\item Printedword.",  # 4
                "\\end{itemize}",  # 5
                "and after it.",  # 6
                "\\end{verbatim}",  # 7
            ),
            (6, 6),
            (2, 6),
            id="text after a list a verbatim block prints",
        ),
        pytest.param(
            (
                "Leadword \\begin{minipage}{.4\\linewidth}",  # 1
                "\\begin{itemize}",  # 2
                "\\item Boxedword.",  # 3
                "\\end{itemize}",  # 4
                "\\end{minipage} and goes on.",  # 5
            ),
            (5, 5),
            (1, 5),
            id="text after a list in a box closed on the drag's line",
        ),
        pytest.param(
            (
                "\\begin{minipage}{.8\\linewidth} Outer text \\parbox{.4\\linewidth}{%",  # 1
                "\\begin{itemize}",  # 2
                "\\item Boxedword.",  # 3
                "\\end{itemize}",  # 4
                "} continues the outer paragraph",  # 5
                "and ends here.",  # 6
                "\\end{minipage}",  # 7
            ),
            (6, 6),
            (2, 6),
            id="text after a list in an argument opened above the paragraph",
        ),
    ),
)
def test_a_list_that_is_part_of_something_else_does_not_end_the_paragraph(lines, drag, para):
    """A list ends the paragraph before it, and starts the one after it, only where it stands on lines of its own in
    that text and is not set inline: one inside a box set in the text (also when both open on one line, or the box
    opens after the drag's words or closes before them), inside a list the drag starts outside, inside a command's
    argument (also one opened where a group from above closes, or above the paragraph that closes it), or printed by
    a verbatim block is part of it, and so is one that opens or closes on a line it shares, or shares a line with
    another list's \\begin or \\end. The paragraph rung is read under whichever name it merged into (a box the drag's
    line opens is the same range)."""
    levels, _default, _kind = mapping.rung_ladder(lines, *drag, ENVS)
    rung = mapping.find_level(levels, "para")
    assert rung is not None and (rung["lo"], rung["hi"]) == para


def test_text_right_after_a_list_defaults_to_itself():
    """Text on the line after a list's \\end, no blank line between, prints as a new paragraph: a drag on it defaults
    to that text alone, not to the paragraph above, the list and the text."""
    lines = (
        "Leadword opens the paragraph:",  # 1
        "\\begin{itemize}",  # 2
        "  \\item Oneword.",  # 3
        "\\end{itemize}",  # 4
        "Afterword goes on",  # 5
        "and Lastword ends it.",  # 6
    )
    assert ladder(lines, 5, 5) == ("para", {"raw": (5, 5), "para": (5, 6)})


def test_an_items_text_after_its_inner_list_is_its_own_paragraph():
    """Inside an item, the text after a list nested in it starts a paragraph of its own too; the outer list stays
    the rung above."""
    lines = (
        "\\begin{enumerate}",  # 1
        "  \\item Firstitem opens",  # 2
        "  \\begin{itemize}",  # 3
        "    \\item Innerword.",  # 4
        "  \\end{itemize}",  # 5
        "  Tailword closes the item.",  # 6
        "  \\item Seconditem.",  # 7
        "\\end{enumerate}",  # 8
    )
    default, rungs_ = ladder(lines, 6, 6)
    assert default == "para"
    assert (rungs_["para"], rungs_["env"]) == ((6, 6), (1, 8))


def test_an_environment_that_is_not_a_list_stays_in_the_paragraph():
    """An equation inside a paragraph, and a verbatim block whose lines start with \\item, are no list: the paragraph
    rung keeps them, from a drag above them or below them, as before."""
    equation = ("Leadword introduces", "\\begin{equation}", "x = y", "\\end{equation}", "and goes on.")
    assert ladder(equation, 1, 1)[1]["para"] == (1, 5)
    assert ladder(equation, 5, 5)[1]["para"] == (1, 5)
    listing = ("Example:", "\\begin{verbatim}", "\\item one", "\\end{verbatim}", "and after it.")
    assert ladder(listing, 1, 1)[1]["para"] == ladder(listing, 5, 5)[1]["para"] == (1, 5)


def test_a_drag_from_a_lists_end_line_still_defaults_to_the_list():
    """A range that starts on the list's \\end line is on no item (the last item's last word kept that line), so the
    list, a float environment, stays the default, as test_an_end_line_that_ended_the_last_item_stays_for_its_last_word
    traces."""
    default, rungs_ = ladder(PROPOSAL, 13, 15)
    assert (default, rungs_[default]) == ("env", (10, 13))


@st.composite
def item_lists(draw: st.DrawFn) -> tuple[list[str], dict[tuple[int, int], list[int]]]:
    """A paragraph, an itemize of one to three items and a paragraph: each item one to three lines, some with a second
    paragraph after a blank line, some with an itemize of their own. Returns the lines and, for each list, its
    \\begin and \\end lines -> the lines of its own \\item."""
    lines = ["Lead paragraph."]
    lists: dict[tuple[int, int], list[int]] = {}

    def items(depth: int) -> None:
        """Append one itemize, nested inside an item when depth is 1."""
        begin = len(lines) + 1
        lines.append("\\begin{itemize}")
        heads = []
        for _ in range(draw(st.integers(1, 3))):
            heads.append(len(lines) + 1)
            lines.append("\\item Itemword %d." % len(lines))
            lines.extend("goes on." for _ in range(draw(st.integers(0, 2))))
            if draw(st.booleans()):
                lines.extend(("", "Another paragraph."))
            if depth == 0 and draw(st.booleans()):
                items(1)
        lines.append("\\end{itemize}")
        lists[(begin, len(lines))] = heads

    items(0)
    lines.append("Closing paragraph.")
    return lines, lists


@given(item_lists(), st.data())
def test_a_drag_inside_a_list_defaults_to_the_items_it_is_on(doc, data):
    """Whatever the items: a drag whose ends lie in one list, on its own items' lines, defaults to the paragraph rung,
    which holds the drag, stays inside the list, starts no higher than the item the drag starts in and takes in no
    \\item of that list the drag is not on."""
    lines, lists = doc
    (begin, end), heads = data.draw(st.sampled_from(sorted(lists.items())))
    inner = [(a, b) for a, b in lists if begin < a and b < end]
    own = [k for k in range(begin + 1, end) if not any(a <= k <= b for a, b in inner)]
    lo, hi = sorted((data.draw(st.sampled_from(own)), data.draw(st.sampled_from(own))))
    default, rungs_ = ladder(tuple(lines), lo, hi)
    para_lo, para_hi = rungs_["para"]
    assert default == "para"
    assert begin < para_lo <= lo <= hi <= para_hi < end
    assert para_lo >= max(k for k in heads if k <= lo)
    assert all(lo <= k <= hi for k in heads if para_lo < k <= para_hi)


# ---------------------------------------------------------------- A real LuaLaTeX build


LUA_DOC = r"""\documentclass{article}
\begin{document}
\thispagestyle{empty}
\section{Intro}

Alphaword opens the first paragraph with a sentence long enough to wrap onto a second printed line of the page.
Betaword continues it with a second sentence that also runs on for a while so the paragraph spans lines.
Gammaword closes the paragraph here.
\subsection{Next heading deltaword}

Epsilonword starts the paragraph that introduces a list and keeps going long enough to wrap onto another line.
Zetaword ends it with these words:
\begin{itemize}
  \item Etaword is the first item, written long enough that it wraps onto a second printed line of the page.
  \item Thetaword is the second item, also long enough to wrap onto a second printed line of the page here.
  \item Iotaword is the third item.
\end{itemize}

Kappaword is a closing paragraph.
\end{document}
"""


class RealLuaLatex(unittest.TestCase):
    """Drags on a LuaLaTeX build, traced the way a pick traces them (SyncTeX's sampled grid, pdftotext's words).

    LuaTeX's SyncTeX names points of a drag by lines that hold none of it (the paragraph's closing line, even
    \\end{document}); the range a drag over a paragraph or an item traces to must stay that paragraph or that item."""

    # A block's first printed word -> its source lines, and the first word printed after it (None: the page's last block).
    BLOCKS = {
        "Alphaword": ((6, 8), "Next"),
        "Epsilonword": ((11, 12), "Etaword"),
        "Etaword": ((14, 14), "Thetaword"),
        "Thetaword": ((15, 15), "Iotaword"),
        "Kappaword": ((19, 19), None),
    }

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_drag_over_a_block_traces_to_the_blocks_lines(self):
        """A drag from a block's first printed line to its last, running past the text to the right edge of the text
        block: the raw lines are the block's own, a paragraph's default rung is that paragraph - the one right before
        the list too, without the list - and an item's is that item, under the whole list."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "d.tex").write_text(LUA_DOC, encoding="utf-8")
            subprocess.run(
                ["lualatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "d.tex"],
                cwd=folder,
                check=True,
                capture_output=True,
                timeout=300,
            )
            pdf, lines = folder / "d.pdf", LUA_DOC.splitlines()
            printed = subprocess.run(
                ["pdftotext", "-bbox", "-f", "1", "-l", "1", str(pdf), "-"], capture_output=True, text=True, check=True
            ).stdout
            words = [
                (float(a), float(b), float(c), float(d), w) for a, b, c, d, w in source.WORD_BOX_RE.findall(printed)
            ]
            right = max(x1 for _x0, _y0, x1, _y1, _w in words)
            cache = source.TokenCache()
            for first_word, ((first, last), next_word) in self.BLOCKS.items():
                with self.subTest(first_word):
                    top = next(y0 for _x0, y0, _x1, _y1, w in words if w == first_word)
                    stop = next((y0 for _x0, y0, _x1, _y1, w in words if w == next_word), float("inf"))
                    bottom = max(y1 for _x0, y0, _x1, y1, _w in words if top <= y0 < stop - 1.0)
                    box = (130.0, top - 0.5, right + 2.0, bottom + 0.5)
                    sy = source.by_synctex(pdf, 1, *box)
                    text = source.region_text(pdf, 1, *box, source.PageWordsCache())
                    t = mapping.trace_range(
                        cache.weights(text, lines, ("d", 1, 1)), lines, (sy[1], sy[2]) if sy else None, ENVS
                    )
                    self.assertIsNotNone(t, (sy, text))
                    assert t is not None
                    self.assertEqual((t.raw_lo, t.raw_hi), (first, last), (sy, text))
                    if first_word in ("Alphaword", "Epsilonword"):
                        self.assertEqual((t.default_level, t.lo, t.hi), ("para", first, last), (sy, text))
                    if first_word in ("Etaword", "Thetaword"):
                        self.assertEqual((t.default_level, t.lo, t.hi), ("para", first, last), (sy, text))
                        self.assertEqual(rungs(t)["env"], (13, 17), (sy, text))

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_an_items_mark_stays_below_the_text_above_it(self):
        """Each item of LUA_DOC's list, and the list's items together, draws a mark from its own first printed line
        (above that line's foot, below the last printed line of the text above it) to its own last (within 4 pt of that
        line's foot, above the first word printed after it). `synctex view` answers each later \\item line with the
        last printed line of the item before it too, and drawn as it comes an item's mark would cover that line.

        The items together are lines 14-16, the lines the list's own range 13-17 asks (its \\begin and \\end are not
        asked, source.environment_delimiters), so both ranges are answered with the same boxes. They are asked as a
        range of their own because 13-17 draws those boxes only while they make at most ENV_BOX_LIMIT pieces, the limit
        of a whole environment's mark, and how many pieces this list makes depends on the TeX build: measured, TeX Live
        2026's LuaTeX prints the three items as one piece and TeX Live 2022's as three, which leaves 13-17 unmarked
        there on main as well, while 14-16 keeps the three pieces."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "d.tex").write_text(LUA_DOC, encoding="utf-8")
            subprocess.run(
                ["lualatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "d.tex"],
                cwd=folder,
                check=True,
                capture_output=True,
                timeout=300,
            )
            pdf, lines = folder / "d.pdf", LUA_DOC.splitlines()
            printed = subprocess.run(
                ["pdftotext", "-bbox", "-f", "1", "-l", "1", str(pdf), "-"], capture_output=True, text=True, check=True
            ).stdout
            size = re.search(r'<page width="([\d.]+)" height="([\d.]+)"', printed)
            assert size is not None
            page = (float(size.group(1)), float(size.group(2)))
            words = [
                (float(a), float(b), float(c), float(d), w) for a, b, c, d, w in source.WORD_BOX_RE.findall(printed)
            ]
            for (lo, hi), first_word, word_above, word_after in (
                ((14, 14), "Etaword", "Zetaword", "Thetaword"),
                ((15, 15), "Thetaword", "Etaword", "Iotaword"),
                ((16, 16), "Iotaword", "Thetaword", "Kappaword"),
                ((14, 16), "Etaword", "Zetaword", "Kappaword"),
            ):
                with self.subTest(lo=lo, hi=hi):
                    top, bottom = next((y0, y1) for _x0, y0, _x1, y1, w in words if w == first_word)
                    start = next(y0 for _x0, y0, _x1, _y1, w in words if w == word_above)
                    above = max(y1 for _x0, y0, _x1, y1, _w in words if start <= y0 < top - 1.0)
                    after = next(y0 for _x0, y0, _x1, _y1, w in words if w == word_after)
                    foot = max(y1 for _x0, y0, _x1, y1, _w in words if top <= y0 < after - 1.0)
                    pieces = source.boxes_for_range(
                        pdf, str(folder / "d.tex"), None, lines, lo, hi, (page,), mapping.BOX_LIMIT
                    )
                    self.assertTrue(pieces)
                    first = min(y for _page, (_x, y, _w, _h) in pieces) * page[1]
                    self.assertGreater(first, above, pieces)
                    self.assertLess(first, bottom, pieces)
                    last = max(y + h for _page, (_x, y, _w, h) in pieces) * page[1]
                    self.assertGreater(last, foot - 4.0, pieces)
                    self.assertLess(last, after, pieces)

    @staticmethod
    def built_figure_doc(folder: Path) -> tuple[Path, list[str], list[tuple[float, float, float, float, str]]]:
        """Build FIGURE_DOC (with its picture PICTURE_DOC) in folder with LuaLaTeX: its PDF, its source lines and the
        boxes pdftotext gives page 1's words, as (x0, y0, x1, y1, word)."""
        (folder / "pic.tex").write_text(PICTURE_DOC, encoding="utf-8")
        (folder / "d.tex").write_text(FIGURE_DOC, encoding="utf-8")
        for name in ("pic.tex", "d.tex"):
            subprocess.run(
                ["lualatex", "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", name],
                cwd=folder,
                check=True,
                capture_output=True,
                timeout=300,
            )
        pdf = folder / "d.pdf"
        printed = subprocess.run(
            ["pdftotext", "-bbox", "-f", "1", "-l", "1", str(pdf), "-"], capture_output=True, text=True, check=True
        ).stdout
        words = [(float(a), float(b), float(c), float(d), w) for a, b, c, d, w in source.WORD_BOX_RE.findall(printed)]
        return pdf, FIGURE_DOC.splitlines(), words

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_drag_from_a_caption_into_the_paragraph_below_defaults_to_its_figure(self):
        """A drag over the first words of a two-line caption and the paragraph printed right below the figure comes
        back from the caption's second line, which SyncTeX names for the whole caption, to the next figure's picture
        line: the default is the figure the drag starts in, not a paragraph from it to the next figure."""
        with tempfile.TemporaryDirectory() as tmp:
            pdf, lines, words = self.built_figure_doc(Path(tmp))
            stages = next(box for box in words if box[4] == "Stages")
            repeats = next(box for box in words if box[4] == "repeats")
            cache = source.TokenCache()
            for right in (stages[2] + 10.0, repeats[2] + 2.0):
                with self.subTest(right=right):
                    box = (stages[0] + 2.0, stages[1] - 2.0, right, repeats[3] + 2.0)
                    sy = source.by_synctex(pdf, 1, *box)
                    text = source.region_text(pdf, 1, *box, source.PageWordsCache())
                    t = mapping.trace_range(
                        cache.weights(text, lines, ("d", 1, 1)),
                        lines,
                        (sy[1], sy[2]) if sy else None,
                        ENVS,
                        mapping.printed_words(text),
                    )
                    self.assertIsNotNone(t, (sy, text))
                    assert t is not None
                    self.assertEqual((t.default_level, t.lo, t.hi), ("env", 17, 24), (sy, text))

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_drag_over_a_picture_defaults_to_its_figure(self):
        """A drag over a picture whose words recur in the paragraphs below, from the picture's top to the caption's:
        running into the gap above the caption it comes back from the picture line to \\end{document}, and the default
        is still the figure, not a paragraph from the figure to the end of the file."""
        with tempfile.TemporaryDirectory() as tmp:
            pdf, lines, words = self.built_figure_doc(Path(tmp))
            caption = next(y0 for _x0, y0, _x1, _y1, w in words if w == "Figure")
            # The picture's own first word: the one above the caption, below the opening paragraph.
            top = max(y0 for _x0, y0, _x1, _y1, w in words if w == "encoder" and y0 < caption)
            cache = source.TokenCache()
            for bottom in (caption - 2.0, caption, caption + 4.0):
                for x0, x1 in ((140.0, 470.0), (200.0, 420.0)):
                    with self.subTest(bottom=bottom, x0=x0):
                        box = (x0, top - 2.0, x1, bottom)
                        sy = source.by_synctex(pdf, 1, *box)
                        text = source.region_text(pdf, 1, *box, source.PageWordsCache())
                        t = mapping.trace_range(
                            cache.weights(text, lines, ("d", 1, 1)),
                            lines,
                            (sy[1], sy[2]) if sy else None,
                            ENVS,
                            mapping.printed_words(text),
                        )
                        self.assertIsNotNone(t, (sy, text))
                        assert t is not None
                        self.assertEqual((t.default_level, t.lo, t.hi), ("env", 8, 13), (sy, text))


class RealDisplays(unittest.TestCase):
    """Boxes around displays and tables of symbols and the text beside them, traced through a real build."""

    def build(self, text: str, engine: str = "pdflatex") -> None:
        """The PDF of a document (self.pdf) in a folder of the test, its source lines (self.lines) and fresh caches."""
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "d.tex").write_text(text, encoding="utf-8")
        for _ in range(2):  # the second run prints a reference's number
            subprocess.run(
                [engine, "-no-shell-escape", "-synctex=1", "-interaction=nonstopmode", "d.tex"],
                cwd=folder,
                check=True,
                capture_output=True,
                timeout=300,
            )
        self.pdf, self.lines = folder / "d.pdf", text.splitlines()
        self.cache, self.page_words = source.TokenCache(), source.PageWordsCache()

    def answer(self, page: int, box: tuple[float, float, float, float]) -> mapping.Traced:
        """trace_range of a box on a page, asked as a pick asks it: SyncTeX's range and points, and pdftotext's words."""
        answers: source.PointAnswers = {}
        sy = source.by_synctex(self.pdf, page, *box, answers=answers)
        assert sy is not None
        text = source.region_text(self.pdf, page, *box, self.page_words)
        held = source.held_words(self.page_words.read(self.pdf, page, None), *box)
        named = source.named_lines(self.pdf, page, answers, sy[0], dict(enumerate(self.lines, 1)), held, (sy[1], sy[2]))
        key = ("d", 1, 1)
        t = mapping.trace_range(
            self.cache.weights(text, self.lines, key),
            self.lines,
            mapping.reaching(sy[1], sy[2], named),
            (*ENVS, "gather"),
            mapping.printed_words(text, self.cache.spellings(text, self.lines, key)),
            named=named,
        )
        assert t is not None
        return t

    def around(self, page: int, over: str, under: str) -> tuple[source.PageWord, source.PageWord, list[float]]:
        """The first printed word over and the first printed word under on a page, and the box (left, top, right, bottom)
        around the ink between their lines."""
        words = self.page_words.read(self.pdf, page, None)
        above, below = (next(w for w in words if w.text == text) for text in (over, under))
        ink = [w for w in words if w.top > above.bottom - 1.0 and w.bottom < below.top + 1.0]
        corners = [min(w.left for w in ink), min(w.top for w in ink), max(w.right for w in ink)]
        return above, below, [*corners, max(w.bottom for w in ink)]

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_box_reaching_into_the_space_beside_it_stays_on_what_it_is_around(self):
        """The boxes of check_boxes on a pdfLaTeX build."""
        self.build(BODY_DOC)
        self.check_boxes()

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_box_reaching_into_the_space_beside_it_stays_on_what_it_is_around_in_lualatex(self):
        """The boxes of check_boxes on a LuaLaTeX build, whose SyncTeX names the white space under the text above a
        display by the display's \\end line, from the foot of the text on. It names most of an align or a gather by
        \\begin{document}, so a box around one is not asked."""
        self.build(BODY_DOC, "lualatex")
        self.check_boxes(unasked=("Two", "Six"))

    def check_boxes(self, unasked: tuple[str, ...] = ()) -> None:
        """Three kinds of box over each page of BODY_DOC: around the display or table and some of the white space above
        and below it, whose answer holds that body's lines and none of the text or display beside it; around the word
        next to the body and up to all of the white space between them, whose answer holds that word's line; and from
        the word above the body to the right edge of the body and down to its middle or foot, whose answer holds the
        line of the word, though the points of the box may miss it. The boxes on a display named in unasked are left
        out, not those on the text beside it."""
        for number, (name, tallest, over_it, under_it) in enumerate(BODY_PAGES, start=1):
            above, below, (left, top, right, bottom) = self.around(number, over_it[0], under_it[0])
            over, under = top - above.bottom, below.top - bottom
            first, last = (self.lines.index("%% %s %s" % (edge, name)) + 1 for edge in ("begin", "end"))
            reaches = ((0.0, 0.0), (0.0, 0.45), (0.45, 0.0), (0.3, 0.3), (0.45, 0.45), (tallest, 0.0))
            for up, down in () if name in unasked else reaches:
                with self.subTest(name=name, up=up, down=down):
                    t = self.answer(number, (left, top - over * up, right, bottom + under * down))
                    self.assertTrue(first < t.lo <= t.hi < last, (t.lo, t.hi, t.raw_lo, t.raw_hi))
            for share in (0.0, 0.4, 0.8, 1.0):
                with self.subTest(name=name, share=share):
                    t = self.answer(number, (above.left, above.top, above.right, above.bottom + over * share))
                    line = next(k for k, text in enumerate(self.lines, start=1) if over_it[1] in text)
                    self.assertTrue(t.lo <= line <= t.hi, (t.lo, t.hi, t.raw_lo, t.raw_hi))
                    t = self.answer(number, (below.left, below.top - under * share, below.right, below.bottom))
                    line = next(k for k, text in enumerate(self.lines, start=1) if under_it[1] in text)
                    self.assertTrue(t.lo <= line <= t.hi, (t.lo, t.hi, t.raw_lo, t.raw_hi))
            for foot in () if name in unasked else ((top + bottom) / 2, bottom):
                with self.subTest(name=name, foot=foot):
                    t = self.answer(number, (above.left, above.top - 1.0, right, foot))
                    line = next(k for k, text in enumerate(self.lines, start=1) if over_it[1] in text)
                    self.assertTrue(t.lo <= line <= t.hi, (t.lo, t.hi, t.raw_lo, t.raw_hi))

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_box_around_a_line_of_text_is_not_on_the_figure_of_the_column_beside_it(self):
        """The boxes of check_columns on a pdfLaTeX build, whose SyncTeX names the gaps between the lines of the right
        column by the picture in the left one."""
        self.build(COLUMNS_DOC)
        self.check_columns()

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_box_around_a_line_of_text_is_not_on_the_figure_of_the_column_beside_it_in_lualatex(self):
        """The boxes of check_columns on a LuaLaTeX build."""
        self.build(COLUMNS_DOC, "lualatex")
        self.check_columns()

    def check_columns(self) -> None:
        """A box around each printed line of the right column of COLUMNS_DOC's first page, drawn four points larger than
        the line as a hand draws it: the answer is the line's paragraph and none of the figure."""
        rows: dict[int, list[source.PageWord]] = {}
        for word in self.page_words.read(self.pdf, 1, None):
            if word.left > 306 and word.text.rstrip(".").lower() in COLUMN_WORDS:
                rows.setdefault(round(word.bottom), []).append(word)
        self.assertGreater(len(rows), 20)
        for foot, row in sorted(rows.items()):
            with self.subTest(foot=foot, text=row[0].text):
                left, right = min(w.left for w in row) - 4, max(w.right for w in row) + 4
                t = self.answer(1, (left, min(w.top for w in row) - 4, right, max(w.bottom for w in row) + 4))
                self.assertGreaterEqual(t.lo, 12, (t.raw_lo, t.raw_hi))

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_box_from_a_paragraph_over_the_block_below_it_holds_the_block(self):
        """The boxes of check_whole_blocks on a pdfLaTeX build."""
        self.build(WHOLE_BLOCKS_DOC)
        self.check_whole_blocks()

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_box_from_a_paragraph_over_the_block_below_it_holds_the_block_in_lualatex(self):
        """The boxes of check_whole_blocks on a LuaLaTeX build."""
        self.build(WHOLE_BLOCKS_DOC, "lualatex")
        self.check_whole_blocks()

    def check_whole_blocks(self) -> None:
        """A box from the first word of each paragraph of WHOLE_BLOCKS_DOC to the foot of the block below it is answered
        with both, though the paragraph holds every word the block prints and SyncTeX names the block by its \\end line
        alone; one around the paragraph is answered without the block."""
        for number, name, block in ((1, "One", "verbatim"), (2, "Two", "plan")):
            first = next(k for k, line in enumerate(self.lines, start=1) if line.startswith(name + "Start."))
            last = self.lines.index("\\end{%s}" % block) + 1
            words = self.page_words.read(self.pdf, number, None)
            start, below = (next(w for w in words if w.text == name + edge) for edge in ("Start.", "End."))
            ink = [w for w in words if start.top - 1.0 < w.top and w.bottom < below.top + 1.0]
            text = [w for w in ink if w.bottom < start.top + 26.0]
            for pad in (1.0, 3.0):
                for held, lo, hi in ((ink, first, last - 1), (text, first, first + 1)):
                    with self.subTest(block=block, pad=pad, hi=hi):
                        left, right = min(w.left for w in held) - pad, max(w.right for w in held) + pad
                        t = self.answer(number, (left, start.top - pad, right, max(w.bottom for w in held) + pad))
                        self.assertEqual(t.lo, lo, (t.raw_lo, t.raw_hi))
                        self.assertTrue(hi <= t.hi <= (last if held is ink else hi + 1), (t.hi, t.raw_lo, t.raw_hi))

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_box_stays_on_its_display_when_an_equation_of_the_next_page_put_the_page_out(self):
        """SyncTeX names the blank places of BREAK_DOC's first page, among them the space around the symbols of its
        display, by the \\end line of the equation that no longer fitted on it: the box around the display is answered
        with the display, not with that equation or with all from the one to the other."""
        self.build(BREAK_DOC)
        above, below, (left, top, right, bottom) = self.around(1, "Above.", "Below")
        first = self.lines.index("\\begin{gather}") + 1
        for share in (0.0, 0.3, 0.45):
            with self.subTest(share=share):
                box = (left, top - (top - above.bottom) * share, right, bottom + (below.top - bottom) * share)
                t = self.answer(1, box)
                self.assertEqual((t.lo, t.hi), (first, first + 3))

    @needs_tex("pdflatex", "synctex", "pdftotext")
    def test_a_box_around_two_things_side_by_side_or_a_picture_and_a_display_is_on_both(self):
        """The boxes of check_neighbours on a pdfLaTeX build."""
        self.build(NEIGHBOURS_DOC)
        self.check_neighbours(0.4)

    @needs_tex("lualatex", "synctex", "pdftotext")
    def test_a_box_around_two_things_side_by_side_or_a_picture_and_a_display_is_on_both_in_lualatex(self):
        """The boxes of check_neighbours on a LuaLaTeX build, whose SyncTeX names more of the white space above an equation
        by the text there."""
        self.build(NEIGHBOURS_DOC, "lualatex")
        self.check_neighbours(0.2)

    def check_neighbours(self, share: float) -> None:
        """Boxes over the pages of NEIGHBOURS_DOC. One as wide as the text around a picture without a word and the
        equation under it is on both, as is one around two small tables side by side, though most of its points are
        beside them; one around the equation or a table alone is on that. The equation of the last page prints letters
        that are words of the text beside it, and the box around it and share of the white space beside it is on it."""
        lines_of = {
            name: (self.lines.index(f"% begin {name}") + 2, self.lines.index(f"% end {name}"))
            for name in ("picture", "sum", "left", "right", "index")
        }
        above, below, (_, _, _, foot) = self.around(1, "AboveOne.", "BelowOne")
        words = self.page_words.read(self.pdf, 1, None)
        sign = next(w for w in words if w.text == "=")
        with self.subTest("a picture and the equation under it"):
            t = self.answer(1, (126.0, above.bottom + 4.0, 486.0, foot + 2.0))
            self.assertLessEqual(t.raw_lo, lines_of["picture"][1])
            self.assertGreaterEqual(t.raw_hi, lines_of["sum"][0])
        with self.subTest("the equation alone"):
            t = self.answer(1, (200.0, sign.top - 3.0, 486.0, foot + 2.0))
            self.assertEqual((t.lo, t.hi), lines_of["sum"])
        above, below, (left, top, right, bottom) = self.around(2, "AboveTwo.", "BelowTwo")
        middle = next(w for w in self.page_words.read(self.pdf, 2, None) if w.text == "\u03b3").left - 12.0
        for reach in (0.0, 60.0, 130.0):
            with self.subTest("two tables", reach=reach):
                t = self.answer(2, (left - reach, top - 1.0, right + reach, bottom + 1.0))
                self.assertLessEqual(t.raw_lo, lines_of["left"][1])
                self.assertGreaterEqual(t.raw_hi, lines_of["right"][0])
        for name, box in (("left", (left, middle)), ("right", (middle, right))):
            with self.subTest(name):
                t = self.answer(2, (box[0] - 2.0, top - 1.0, box[1] + 2.0, bottom + 1.0))
                self.assertTrue(lines_of[name][0] <= t.lo <= t.hi <= lines_of[name][1], (t.lo, t.hi))
        above, below, (_, top, _, bottom) = self.around(3, "AboveThree.", "An")
        for reach in (0.0, share):
            with self.subTest("an equation of short words", reach=reach):
                box = (240.0, top - (top - above.bottom) * reach, 486.0, bottom + (below.top - bottom) * reach)
                t = self.answer(3, box)
                self.assertEqual((t.lo, t.hi), lines_of["index"])


# A picture without a word over an equation, two small tables side by side, and an equation whose symbols print letters
# that are words of the text around it (a_n).
NEIGHBOURS_DOC = r"""\documentclass[11pt]{article}
\usepackage{amsmath}
\begin{document}
The sentence before the picture carries AboveOne.

\begin{center}
% begin picture
\begin{picture}(160,60)
\put(0,0){\framebox(160,60){}}
\end{picture}
% end picture
\end{center}
% begin sum
\begin{equation}
  p = q + r
\end{equation}
% end sum

\subsection{BelowOne}
\clearpage
The sentence before the tables carries AboveTwo.

\begin{center}
% begin left
\begin{tabular}{cc}
$\alpha$ & 1 \\
$\beta$ & 2 \\
\end{tabular}
% end left
\qquad
% begin right
\begin{tabular}{cc}
$\gamma$ & 3 \\
$\delta$ & 4 \\
\end{tabular}
% end right
\end{center}

\subsection{BelowTwo}
\clearpage
It is an ideal sequence, bounded by the sum of its terms, AboveThree.
% begin index
\begin{equation}
  a_n = b_1 + b_2
\end{equation}
% end index
An index is an integer here, as on an earlier page.
\end{document}
"""

# A page with a display and room for a line more, and an equation that goes to the next page.
BREAK_DOC = r"""\documentclass[11pt]{article}
\usepackage{amsmath}
\begin{document}
The sentence before the equations carries Above.
\begin{gather}
  a = b + c \\
  d = e + f
\end{gather}
Below it the text goes on for a line.
\vspace{0.9\textheight}

Then it is so by the balance of heat:
\begin{equation}
  x = y + z
\end{equation}
\end{document}
"""

# The pages of BODY_DOC: the name its body stands under, the share of the white space above it that the tallest box takes,
# and the printed word above and below it with the text the source writes it by.
BODY_PAGES = (
    ("One", 0.7, ("AboveOne.", "AboveOne."), ("BelowOne", "BelowOne")),
    ("Two", 0.7, ("AboveTwo.", "AboveTwo."), ("BelowTwo", "BelowTwo")),
    ("Three", 0.7, ("AboveThree.", "AboveThree."), ("BelowThree", "BelowThree")),
    ("Four", 0.7, ("AboveFour.", "AboveFour."), ("BelowFour", "BelowFour")),
    ("Five", 0.9, ("AboveFive.", "AboveFive."), ("BelowFive", "BelowFive")),
    ("Six", 0.7, ("[Fan(2021)]", "\\cite{fan}"), ("(8),", "\\eqref{eq:above}")),
    ("Seven", 0.7, ("\u03b1:", "$\\alpha$:"), ("BelowSeven", "BelowSeven")),
)

# A display or table of symbols a page, each between a sentence and a heading or paragraph with white space between. On
# the fifth page another display is above it, on the sixth a citation and a reference stand next to it, and on the last a
# lone symbol ends the sentence above it.
BODY_DOC = r"""\documentclass[11pt]{article}
\usepackage{amsmath,amssymb,booktabs,tabularx}
\begin{document}
The sentence before the equation carries AboveOne.

% begin One
\begin{equation}
  Q = m\, c_p \left( T_{\mathrm{in}} - T_{\mathrm{out}} \right)
\end{equation}
% end One

\subsection{BelowOne}
\clearpage
The sentence before the equations carries AboveTwo.

% begin Two
\begin{gather}
  a = b + c \\
  d = e + f
\end{gather}
% end Two

\subsection{BelowTwo}
\clearpage
The sentence before the table carries AboveThree.

\medskip
% begin Three
\begin{tabularx}{\columnwidth}{XXr}
\toprule
$\checkmark$ & $\times$ & $\checkmark$ \\
\midrule
$\times$ & $\checkmark$ & $\checkmark$ \\
\bottomrule
\end{tabularx}
% end Three

\subsection{BelowThree}
\clearpage
The sentence before the table carries AboveFour.

\medskip
% begin Four
\begin{tabularx}{\columnwidth}{XXr}
$\checkmark$ & $\times$ & $\checkmark$ \\
$\times$ & $\checkmark$ & $\checkmark$ \\
\end{tabularx}
% end Four

\medskip
BelowFour and what follows explain how the methods differ in practice.
\clearpage
The sentence before the equation is this.
\begin{align}
  x &= y + z \\
  u &= v \text{ AboveFive.}
\end{align}
% begin Five
\begin{equation}
  Q = m\, c_p \left( T_{\mathrm{in}} - T_{\mathrm{out}} \right)
\end{equation}
% end Five
BelowFive and what follows explain how the methods differ in practice.
\clearpage
\noindent\cite{fan} gives the balance of heat:
% begin Six
\begin{align}
  x &= y + z \\
  u &= v \label{eq:above}
\end{align}
% end Six
\eqref{eq:above}, and what follows explain how the methods differ in practice.
\clearpage
The heat that is given to the air is then that of the balance of $\alpha$:
% begin Seven
\begin{equation}
  Q = m\, c_p \left( T_{\mathrm{in}} - T_{\mathrm{out}} \right)
\end{equation}
% end Seven
BelowSeven and what follows explain how the methods differ in practice.
\clearpage
\begin{thebibliography}{9}
\bibitem[Fan(2021)]{fan} A source.
\end{thebibliography}
\end{document}
"""

# A figure in the left column of a page (lines 6-10) and two paragraphs of one long line each, under it and in the right
# column beside it (lines 12 and 14).
COLUMN_WORDS = ("amber", "basalt", "cedar", "delta", "ember", "fjord", "garnet", "harbor", "indigo", "juniper", "kelp")
COLUMN_TEXTS = [
    " ".join(" ".join(COLUMN_WORDS[(k * 7 + i * 4) % 11] for i in range(14)).capitalize() + "." for k in part)
    for part in (range(30), range(40, 70))
]
COLUMNS_DOC = r"""\documentclass[10pt,twocolumn]{article}
\usepackage{graphicx}
\begin{document}
\section{Zones}

\begin{figure}[ht]
  \centering
  \includegraphics[width=0.7\linewidth,height=42mm]{example-image-a}
  \caption{Outline of the test building.}
\end{figure}

%s

%s
\end{document}
""" % tuple(COLUMN_TEXTS)

# Paragraphs that say the words of the block below them, which TeX reads whole and SyncTeX names by its \end line: a
# listing, and a drawing in an environment the author defined.
WHOLE_BLOCKS_DOC = r"""\documentclass{article}
\usepackage{tikz}
\NewDocumentEnvironment{plan}{+b}{\begin{center}\begin{tikzpicture}#1\end{tikzpicture}\end{center}}{}
\begin{document}
OneStart. The function load reads the file and returns the table, which train then uses
to fit the model that the last line gives back.

\begin{verbatim}
table = load(file)
model = train(table)
\end{verbatim}

OneEnd. What follows is another paragraph about the season.
\clearpage
TwoStart. The supply tank feeds the heating pump, and the return meter reads what the pump
gives back to the tank.

\begin{plan}
  \node[draw] (a) {supply tank};
  \node[draw] (b) at (4,0) {heating pump};
\end{plan}

TwoEnd. What follows is another paragraph about the season.
\end{document}
"""

# The picture FIGURE_DOC draws: a diagram whose words recur in the document's paragraphs.
PICTURE_DOC = r"""\documentclass{article}
\usepackage[paperwidth=8cm,paperheight=4cm,margin=3mm]{geometry}
\pagestyle{empty}
\begin{document}
\centering
\fbox{encoder} $\rightarrow$ \fbox{attention} $\rightarrow$ \fbox{decoder}\par
\vspace{1em}
training pipeline overview\par
\end{document}
"""

# Three figures placed here, between paragraphs that repeat the picture's words (the first figure is lines 8-13).
FIGURE_DOC = r"""\documentclass{article}
\usepackage{graphicx}
\begin{document}
\section{Method}
The encoder reads the input and the decoder writes the output through attention.
The training pipeline gives an overview of every stage.

\begin{figure}[h!]
  \centering
  \includegraphics[width=.6\linewidth]{pic.pdf}
  \caption{Overview of the model.}
  \label{fig:encoder}
\end{figure}

Later the encoder and decoder share attention weights during training.

\begin{figure}[h!]
  \centering
  % encoder attention decoder sketch
  \includegraphics[width=.5\linewidth]{pic.pdf}
  \caption{Stages of the training
    pipeline in detail.}
  \label{fig:pipeline}
\end{figure}
The pipeline overview repeats the encoder decoder attention words once more.

\begin{figure}[h!]
\centering
\includegraphics[width=.4\linewidth]{pic.pdf}
\end{figure}

Final prose about the decoder and attention and training pipeline overview.
\end{document}
"""
