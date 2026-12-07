"""Where a drag's paragraph ends: SyncTeX's lines that the drag is not on, and the rungs widened from them.

A LuaLaTeX build names the space at the end of a paragraph's last printed line, and the gap below it, by the line that
ended the paragraph - the blank line after it, the next \\item, the \\end of its list, the \\begin of a list that follows.
A drag across that last line came back with that line too, and the paragraph rung widened from it ran on into the next
block: a heading, a figure, the next item, or a list above a heading the drag was on
(docs/handbook/domain.md §범위 사다리). These tests pin the pure rules in limn.pins.location.mapping; the real build
is RealLuaLatex at the end.

Run: uv run pytest -q src/limn/pins/location/tests/test_paragraph_ends.py
"""

import subprocess
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from hypothesis import given, strategies as st

from limn.pins.location import mapping, source

from helpers import needs_tex

ENVS = ("figure", "table", "algorithm", "equation", "align", "itemize", "enumerate", "minipage")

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
    """Whatever the lines and SyncTeX's range: the answer lies inside it and holds at least one line."""
    lo = data.draw(st.integers(1, len(lines)))
    hi = data.draw(st.integers(lo, len(lines)))
    tw = data.draw(st.sampled_from(([], [("Rareword", 0.5)])))
    printed = Counter(data.draw(st.lists(st.sampled_from(("Rareword", "Plain", "words", "here", "item", "Other")))))
    a, b = mapping.drop_closing_lines(tw, printed, lines, lo, hi)
    assert lo <= a <= b <= hi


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


def test_an_environment_that_does_not_hold_the_whole_range_is_no_rung():
    """A range from an item to the heading box below the list: the list does not hold the box, so it is neither a rung
    nor the default - the default would leave out the line the drag ended on."""
    lad = mapping.compute_levels(PROPOSAL, 12, 15, ENVS)
    assert lad["default_level"] == "para"
    assert lad["lo"] <= 12 and lad["hi"] >= 15
    assert all(not lv["level"].startswith("env") for lv in lad["levels"])


NESTED = (
    "\\begin{itemize}",
    "  \\item Outerone opens the outer item.",
    "    \\begin{itemize}",
    "      \\item Innerone is an inner item.",
    "    \\end{itemize}",
    "  \\item Outertwo is the next outer item.",
    "\\end{itemize}",
)


def test_a_range_out_of_an_inner_list_defaults_to_the_outer_list_that_holds_it():
    """A range from an inner item to the outer item after the inner list: the inner list does not hold it, the outer
    one does, so the default is the outer list - not the inner one, which would drop the outer item."""
    lad = mapping.compute_levels(NESTED, 4, 6, ENVS)
    assert (lad["default_level"], lad["lo"], lad["hi"]) == ("env", 1, 7)


def test_a_range_out_of_a_minipage_defaults_to_the_figure_around_it():
    """A range from a minipage to the caption below it, under --float-envs figure,minipage: the minipage does not hold
    it, the figure does, so the figure is the default (review round 1)."""
    lines = (
        "\\begin{figure}",
        "\\centering",
        "\\begin{minipage}{0.4\\textwidth}",
        "\\includegraphics{a.pdf}",
        "\\end{minipage}",
        "\\caption{Captionword here.}",
        "",
        "\\label{fig:a}",
        "\\end{figure}",
    )
    lad = mapping.compute_levels(lines, 4, 6, ("figure", "minipage"))
    assert (lad["default_level"], lad["lo"], lad["hi"]) == ("env", 1, 9)


def test_a_sibling_before_the_range_does_not_hide_the_figure_around_it():
    """Two minipages in a figure; a range from the second to the caption: the first minipage's \\end above the range does
    not stop the search, so the figure is the default (review round 2)."""
    lines = (
        "\\begin{figure}",
        "\\begin{minipage}{.4\\linewidth}",
        "Other panel.",
        "\\end{minipage}",
        "\\begin{minipage}{.4\\linewidth}",
        "\\includegraphics{a.pdf}",
        "\\end{minipage}",
        "\\caption{Captionword here.}",
        "\\end{figure}",
    )
    lad = mapping.compute_levels(lines, 6, 8, ("figure", "minipage"))
    assert (lad["default_level"], lad["lo"], lad["hi"]) == ("env", 1, 9)


def test_the_innermost_environment_holding_the_range_is_the_default():
    """A range inside a minipage of a figure, both configured: the minipage, nearer the drag, is the default; the figure
    stays a rung above it."""
    lines = (
        "\\begin{figure}",
        "\\centering",
        "\\begin{minipage}{.4\\linewidth}",
        "\\includegraphics{a.pdf}",
        "\\end{minipage}",
        "\\caption{Captionword here.}",
        "\\end{figure}",
    )
    lad = mapping.compute_levels(lines, 4, 4, ("figure", "minipage"))
    assert (lad["default_level"], lad["lo"], lad["hi"]) == ("env", 3, 5)


def test_block_expansion_takes_only_an_environment_holding_the_whole_selection():
    """expand_block passes over an environment that closes before the selection ends: out to the outer list that holds
    it, or to the paragraph when none does (an item to the heading box below its list)."""
    assert mapping.expand_block(NESTED, 4, 6, ENVS) == (1, 7, "block")
    assert mapping.expand_block(PROPOSAL, 12, 15, ENVS)[2] == "paragraph"


@given(st.lists(LINE_SHAPES, min_size=1, max_size=14), st.data())
def test_every_rung_holds_the_lines_it_was_widened_from(lines, data):
    """Every rung of the ladder, the default among them, holds every line of the range it was built from - but the
    whole-line comments the paragraph leaves off its ends (rule 1 of the paragraph rung)."""
    lo = data.draw(st.integers(1, len(lines)))
    hi = data.draw(st.integers(lo, len(lines)))
    levels, default, _kind = mapping.rung_ladder(lines, lo, hi, ENVS)
    assert default in levels
    kept = [i for i in range(lo, hi + 1) if not mapping.is_comment(lines[i - 1])]
    for lv in levels:
        assert all(lv["lo"] <= i <= lv["hi"] for i in kept), lv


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
        block: the raw lines are the block's own, and a paragraph's default rung is that paragraph."""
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
                    text = source.region_text(pdf, 1, *box)
                    t = mapping.trace_range(
                        cache.weights(text, lines, ("d", 1, 1)), lines, (sy[1], sy[2]) if sy else None, ENVS
                    )
                    self.assertIsNotNone(t, (sy, text))
                    assert t is not None
                    self.assertEqual((t.raw_lo, t.raw_hi), (first, last), (sy, text))
                    if first_word == "Alphaword":
                        self.assertEqual((t.default_level, t.lo, t.hi), ("para", first, last), (sy, text))
