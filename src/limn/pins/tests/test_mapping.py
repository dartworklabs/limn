"""The pure half of the position rules in limn.pins.location: the lines a drag names, the blocks and the range ladder
around them, macros, other files, anchors (PURE_MODULES).

These tests call the modules directly: no server, state directory, files or subprocess - that they stay pure, and
that the float environments come in as an argument (coding rule R5). The one exception is Ladder: the ladder on the
fixture manuscript with the float environments server.py runs with. PinRelPathRule at the end is the rule that
follows a moved manuscript (v0.3.2, docs/adr/0006-relative-pin-paths.md); test_moved_paths.py runs it through the
server.

Run: uv run pytest -q src/limn/pins/tests/test_mapping.py
"""

import ast
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from limn.pins.location import (
    drag_edges,
    line_anchors,
    mark_boxes,
    other_files,
    pick_values,
    range_choice,
    synctex_lines,
    tex_blocks,
    tex_lines,
    tex_macros,
    tex_math,
    tex_words,
)
from limn.pins.location.tex_blocks import find_level

from helpers import TEX, Base, ps
from helpers_cpu import cpu_budget

PURE_MODULES = (
    tex_lines,
    tex_math,
    tex_words,
    tex_blocks,
    drag_edges,
    tex_macros,
    range_choice,
    other_files,
    synctex_lines,
    mark_boxes,
    line_anchors,
    pick_values,
)
PURE_IMPORTS = {
    "__future__",
    "bisect",
    "re",
    "collections.abc",
    "typing",
    "dataclasses",
    "difflib",  # compares two line lists in memory (carry_range); it opens nothing
    "limn.platform.values",
    "limn.platform.text",
    "limn.platform.paragraph_parts",  # names the files read by paragraph; test_lifecycle holds it to the same rule
}

# A table set inside running text (no blank lines around it), so the paragraph and the table differ.
TABLE_DOC = [
    "Intro paragraph line one.",
    "Intro line two.",
    "\\begin{table}",
    "\\begin{tabular}{l}",
    "cell alpha \\\\",
    "\\end{tabular}",
    "\\end{table}",
    "After the table.",
    "More text.",
]


class Purity(unittest.TestCase):
    """The modules must not reach files, processes, the network or the server's globals."""

    def test_imports_only_pure_standard_modules(self):
        """A file, subprocess or HTTP import here would put an effect inside the domain (architecture.md stop signal)."""
        own = {module.__name__ for module in PURE_MODULES}
        for module in PURE_MODULES:
            with self.subTest(module=module.__name__):
                imported = set()
                for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
                    if isinstance(node, ast.Import):
                        imported |= {a.name for a in node.names}
                    elif isinstance(node, ast.ImportFrom):
                        imported.add(node.module or "")
                self.assertLessEqual(imported, PURE_IMPORTS | own)

    def test_does_not_read_server_configuration(self):
        """The old expand_block read C.envs; configuration now arrives as an argument."""
        for module in PURE_MODULES:
            source = Path(module.__file__).read_text(encoding="utf-8")
            self.assertNotIn("C.", source, module.__name__)
            self.assertNotIn("cur_doc(", source, module.__name__)


class SynctexRange(unittest.TestCase):
    """The pure choice among SyncTeX sample hits, before text matching weighs the chosen line range."""

    def test_majority_file_uses_its_densest_line_cluster(self):
        """Hits from another file and a distant outlier cannot stretch the chosen source range."""
        hits = [("main.tex", 740), ("table.tex", 4), ("main.tex", 801), ("main.tex", 742), ("main.tex", 741)]
        self.assertEqual(synctex_lines.synctex_range(hits), ("main.tex", 740, 742))

    def test_files_with_as_many_samples_go_to_the_one_sampled_first(self):
        """Two files hit by as many samples: the first sample's file is chosen, in every run of the server. Which one it
        is must not hang on the order a set of names happens to have, or the same box is answered in one run and
        refused in the next."""
        files = ("main.tex", "main.toc", "table.tex", "notes.tex")
        for first in files:
            for second in files:
                if first != second:
                    with self.subTest(first=first, second=second):
                        hits = [(first, 7), (second, 3), (second, 4), (first, 8)]
                        self.assertEqual(synctex_lines.synctex_range(hits), (first, 7, 8))

    def test_no_mapped_sample_gives_no_range(self):
        """A box whose sample points all miss has no SyncTeX candidate to compare with text matching."""
        self.assertIsNone(synctex_lines.synctex_range([]))

    def test_a_range_reaches_the_lines_named_near_it(self):
        """The lines named for what a box prints join its range from either side while each stands within LINE_GAP lines
        of the last. A line farther off is another place of the page and stays out, and so do those beyond it."""
        near, far = synctex_lines.LINE_GAP, synctex_lines.LINE_GAP + 1
        for named, reached in (
            ((), (100, 110)),
            ((103, 110), (100, 110)),
            ((98, 112), (98, 112)),
            ((100 - near, 110 + near), (100 - near, 110 + near)),
            ((100 - far, 110 + far), (100, 110)),
            ((95, 95 - near, 95 - near - far), (95 - near, 110)),
        ):
            with self.subTest(named=named):
                self.assertEqual(synctex_lines.reaching(100, 110, named), reached)


class AnchorMatching(unittest.TestCase):
    """anchor_holds and anchor_stands match an anchor line by one rule (partial_key), and read offsets by
    anchor_offset."""

    def test_partial_key_is_the_first_40_characters_of_12_or_more(self):
        """A line of 12 characters or more may match by its first 40; a shorter one only whole."""
        self.assertIsNone(line_anchors.partial_key("x" * 11))
        self.assertEqual(line_anchors.partial_key("x" * 12), "x" * 12)
        self.assertEqual(line_anchors.partial_key("y" * 50), "y" * 40)

    def test_anchor_holds_and_anchor_stands_accept_the_same_partial_match(self):
        """A long head inside a longer line holds and stands there; a short one does neither."""
        long_head, short_head = "a" * 45, "short"
        nlines = ["intro", "a" * 40 + " and more", "short line"]
        self.assertTrue(line_anchors.anchor_holds({"head": long_head, "head_off": 0}, 2, nlines))
        self.assertTrue(line_anchors.anchor_stands({"head": long_head, "tail": "intro"}, 2, 1, nlines))
        self.assertFalse(line_anchors.anchor_holds({"head": short_head, "head_off": 0}, 3, nlines))
        self.assertFalse(line_anchors.anchor_stands({"head": short_head, "tail": "intro"}, 3, 1, nlines))

    def test_anchor_offset_accepts_only_an_int_in_0_to_9999(self):
        """A bool, a negative, 10000 or a string reads as 0 - as does a missing offset."""
        self.assertEqual(
            [line_anchors.anchor_offset(v) for v in (3, 9999, 10000, -1, True, "2", None)], [3, 9999, 0, 0, 0, 0, 0]
        )


class FloatEnvironments(unittest.TestCase):
    """expand_block/compute_levels expand a selection only into the environments they are given."""

    def test_selection_expands_to_a_listed_float(self):
        """A cell inside a table expands to the whole table when "table" is a float environment."""
        lo, hi, kind = tex_blocks.expand_block(TABLE_DOC, 5, 5, ("table",))
        self.assertEqual((lo, hi, kind), (3, 7, "float"))

    def test_selection_does_not_expand_to_an_unlisted_environment(self):
        """Without "table" in envs the same cell expands to its paragraph instead."""
        self.assertEqual(tex_blocks.expand_block(TABLE_DOC, 5, 5, ("figure",)), (1, 9, "paragraph"))

    def test_ladder_default_follows_the_given_environments(self):
        """compute_levels passes envs through: the default is the table only when "table" is listed."""
        with_table = tex_blocks.compute_levels(TABLE_DOC, 5, 5, ("table",))
        without = tex_blocks.compute_levels(TABLE_DOC, 5, 5, ("figure",))
        self.assertEqual((with_table["default_level"], with_table["lo"], with_table["hi"]), ("env", 3, 7))
        self.assertEqual((without["default_level"], without["lo"], without["hi"]), ("para", 5, 5))

    def test_an_item_of_a_list_in_a_table_is_the_default_and_not_the_table(self):
        """The rungs above it are the list and the table."""
        lines = [
            "\\begin{table}",
            "\\caption{c}",
            "\\begin{itemize}",
            "\\item one",
            "\\item two",
            "\\end{itemize}",
            "\\end{table}",
        ]
        got = tex_blocks.compute_levels(lines, 4, 4, ("table",))
        self.assertEqual((got["default_level"], got["lo"], got["hi"], got["kind"]), ("para", 4, 4, "paragraph"))
        self.assertEqual(
            [(r["lo"], r["hi"], r.get("env")) for r in got["levels"][1:]], [(3, 6, "itemize"), (1, 7, "table")]
        )

    def test_a_figure_that_another_environment_wraps_by_a_line_is_chosen_as_that_environment(self):
        """The ladder has one rung for the two, and a drag on the picture still means the whole figure."""
        lines = ["\\begin{center}", "\\begin{figure}", "\\includegraphics{a}", "\\caption{c}", "\\end{figure}"]
        got = tex_blocks.compute_levels([*lines, "\\end{center}"], 3, 3, ("figure",))
        self.assertEqual((got["default_level"], got["lo"], got["hi"], got["kind"]), ("env", 1, 6, "float"))


class TraceRange(unittest.TestCase):
    """trace_range: SyncTeX's range and the text's range compete on score; the winner is expanded into the ladder and
    a weak match or two disagreeing paths are flagged. The fixture manuscript, each token on one line (weight 0.5)."""

    lines = TEX.splitlines()
    envs = ("figure", "table")

    @staticmethod
    def weights(*tokens):
        """The weights TokenCache gives tokens that each occur on one line of TEX."""
        return [(t, 0.5) for t in tokens]

    def test_no_path_is_no_range(self):
        """No SyncTeX answer and fewer than two weighed tokens: nothing to trace (the shell answers no_source_here)."""
        self.assertIsNone(range_choice.trace_range([], self.lines, None, self.envs))
        self.assertIsNone(range_choice.trace_range(self.weights("zetaunique"), self.lines, None, self.envs))

    def test_synctex_alone_is_taken_and_never_weak_without_text(self):
        """With no text to weigh (a figure), SyncTeX's range stands with no score, which is no measure and not a 0% match,
        and is not flagged weak."""
        t = range_choice.trace_range([], self.lines, (14, 14), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.raw_hi, t.score, t.weak, t.split), ("synctex", 14, 14, None, False, None))
        self.assertEqual((t.lo, t.hi, t.kind, t.default_level), (12, 16, "float", "env"))

    def test_unprinted_words_cannot_take_a_pick_from_a_macro(self):
        """A macro prints the selected words. A literal copy in skipped source cannot place the drag or score a rung."""
        for hidden in (
            (r"  \iffalse % \fi", r"\ifnum 1=2 \fi", "Saffron koala", r"\fi"),
            (r"\begin{comment}", r"\endinput", "Saffron koala", r"\end{comment}"),
            (r"\endinput % local to this file", "Saffron koala"),
            ("% Saffron koala",),
        ):
            with self.subTest(hidden=hidden):
                lines = (r"\species \genus", "", "Further observations.", "", *hidden)
                picked = range_choice.trace_range(self.weights("Saffron", "koala"), lines, (1, 1), self.envs)
                self.assertEqual((picked.via, picked.raw_lo, picked.score), ("synctex", 1, 0.0))
                self.assertIsNone(range_choice.trace_range(self.weights("Saffron", "koala"), lines, None, self.envs))

    def test_skipped_duplicates_leave_one_visible_line_for_a_word(self):
        """The outer else branch prints, including the text on its opening line."""
        lines = (r"\iffalse", r"\iftrue \else Beyond \fi", r"\else Beyond", r"\fi", "", r"\end{frontmatter}")
        picked = range_choice.trace_range(self.weights("Beyond"), lines, (6, 6), self.envs)
        self.assertEqual((picked.via, picked.raw_lo, picked.raw_hi), ("text", 3, 3))

    def test_a_skipped_neighbour_cannot_give_synctex_a_tie(self):
        """Only the visible occurrence can place the drag, even when the hidden occurrence adjoins the SyncTeX hit."""
        lines = ("Saffron koala", "", "Unrelated.", r"\iffalse Saffron koala \fi")
        picked = range_choice.trace_range(self.weights("Saffron", "koala"), lines, (3, 3), self.envs)
        self.assertEqual((picked.via, picked.raw_lo, picked.score), ("text", 1, 1.0))

    def test_literal_text_and_escaped_percent_stay_visible(self):
        """Directives inside verbatim and printed percent signs cannot hide the rest of the source."""
        lines = (r"\begin{verbatim}", r"\endinput", r"\end{verbatim}", r"\verb|%| at 50\% Saffron koala")
        picked = range_choice.trace_range(self.weights("Saffron", "koala"), lines, None, self.envs)
        self.assertEqual((picked.via, picked.raw_lo, picked.score), ("text", 4, 1.0))

    def test_only_conditional_commands_nest_in_a_false_branch(self):
        """Known and declared conditionals nest in skipped text; lookalike macros do not. An unclosed skip stays visible."""
        lines = (
            r"\newif\ifknown",
            r"\iffalse \iff \ifthenelse \newif\ifunseen \newif\ifknown \fi",
            r"\ifknown \fi \if@flag \fi \ifnum 0=1 \fi",
            r"\fi Visible wombat",
            r"\iffalse",
            "Unclosed wallaby",
        )
        codes = {i: code.strip() for i, code, _ in tex_words.text_candidate_lines(lines)}
        self.assertEqual(codes, {0: lines[0], 3: "Visible wombat", 4: lines[4], 5: lines[5]})
        declared_in_skip = (r"\iffalse\newif\ifunseen\fi", r"\iffalse\ifunseen", "Hidden", r"\fi", "Visible")
        self.assertEqual([code for _, code, _ in tex_words.text_candidate_lines(declared_in_skip)], ["Visible"])
        unclosed_else = (r"\iffalse", "Recovered", r"\else", "Visible")
        self.assertEqual([code for _, code, _ in tex_words.text_candidate_lines(unclosed_else)], list(unclosed_else))

    def test_comment_end_accepts_a_trailing_comment_and_requires_a_close(self):
        """A closed comment disappears, while an unterminated block cannot mask the rest of a file."""
        lines = (
            r"\begin{comment}",
            "Hidden",
            r"  \end{comment}  % note",
            "Visible",
            r"\begin{comment}",
            "Also visible",
        )
        self.assertEqual([code for _, code, _ in tex_words.text_candidate_lines(lines)], list(lines[3:]))

    def test_what_tex_skips_is_told_from_what_only_looks_like_it(self):
        """The lines left to match are the ones TeX reads: an environment that hides its text ends at a line of its own,
        a conditional's operands are no conditionals, an \\iffalse or \\endinput counts at the head of its line outside
        every other conditional, and nothing inside skipped text opens or closes anything but a conditional."""
        for lines, left in (
            ((r"\begin{comment}", r"\end{comment} text", "Hidden", r"\end{comment}", "Visible"), ["Visible"]),
            ((r"\begin{verbatim}", "100% sure", r"\iffalse", r"\end{verbatim}", "Visible"), None),
            (
                (r"\ifx", "", r"\a", r"\iffalse", "Hidden", r"\fi\fi", "Visible"),
                [r"\ifx", "", r"\a", r"\fi", "Visible"],
            ),
            ((r"\ifdefined\x", r"\iffalse", "Hidden", r"\fi\fi", "Visible"), [r"\ifdefined\x", r"\fi", "Visible"]),
            ((r"\ifx\x", r"\iffalse", "Printed", r"\fi", "Visible"), None),
            ((r"Text \iffalse", "Printed", r"\fi", "Visible"), None),
            ((r"\iffalse a\fi\iffalse", "Hidden", r"\fi", "Visible"), ["Visible"]),
            ((r"Text \endinput", "Printed"), None),
            ((r"\ifnum 1=2", r"\endinput", r"\fi", "Printed"), None),
            ((r"\begin{figure}", r"\endinput", r"\end{figure}", "Printed"), None),
            ((r"\end{figure}", r"\begin{figure}", r"\endinput", r"\end{figure}", "Printed"), None),
            ((r"\begin{figure}", r"\end{figure}", r"\endinput", "Hidden"), [r"\begin{figure}", r"\end{figure}"]),
            ((r"\iffalse \begin{comment}", r"\fi", "Visible", r"\end{comment}"), ["Visible", r"\end{comment}"]),
            ((r"\iffalse", r"\endinput", r"\fi", "Visible"), ["Visible"]),
        ):
            with self.subTest(lines=lines):
                codes = [code for _, code, _ in tex_words.text_candidate_lines(lines)]
                self.assertEqual(codes, list(lines) if left is None else left)

    def test_printed_comment_opener_hides_no_prose(self):
        """A comment opener printed inside an argument opens nothing; the directive on its own line still does."""
        for mention in (r"\texttt{\detokenize{\begin{comment}}}", r"Write \texttt{\detokenize{\begin{comment}}} here"):
            with self.subTest(mention=mention):
                lines = (mention, "Visible wombat", r"\begin{comment}", "Hidden duplicate", r"\end{comment}")
                visible = range_choice.trace_range(self.weights("Visible", "wombat"), lines, None, self.envs)
                self.assertEqual((visible.raw_lo, visible.raw_hi), (2, 2))
                self.assertIsNone(range_choice.trace_range(self.weights("Hidden", "duplicate"), lines, None, self.envs))

    def test_comment_opener_after_code_on_its_line_still_hides(self):
        """An opener outside the arguments and options opened on its line runs wherever it stands, in a group or after
        brackets of text too; one in an argument or an option is not run. A closer with none of its kind open on the line
        closes nothing."""
        for head in (
            "Visible text. ",
            r"\vspace{1em}",
            r"\noindent",
            "}",
            r"See \cite[p.~3]{a} ",
            "(0,1] ",
            "On $(0,1]$ and $[2,3)$ we stop. ",
            "[0, 1) ",
            r"text {\em more ",
            r"Use \texttt{\def} and {\em more ",
        ):
            with self.subTest(head=head):
                lines = (head + r"\begin{comment}", "Hidden duplicate", r"\end{comment}", "Tail")
                candidates = list(tex_words.text_candidate_lines(lines))
                self.assertEqual([(i, code) for i, code, _ in candidates], [(0, head), (3, "Tail")])
        for argument in (
            r"\newcommand{\x}{\begin{comment}}",
            r"\foo[\begin{comment}]",
            r"\newcommand{\x}[1][\begin{comment}]{#1}",
            r"For x in (0,1] see \texttt{\begin{comment}}",
            r"} \texttt{\begin{comment}}",
            r"\texttt{a {b} \begin{comment}}",
            r"\foo[a [b] c \begin{comment}]",
            r"\foo {\begin{comment}}",
            r"\def\x#1{\begin{comment}}",
            r"\long\gdef\x(#1,#2){\begin{comment}}",
        ):
            with self.subTest(argument=argument):
                lines = (argument, "Visible wombat", r"\begin{comment}", "Hidden", r"\end{comment}")
                self.assertEqual([i for i, _, _ in tex_words.text_candidate_lines(lines)], [0, 1])

    def test_endinput_respects_conditional_and_environment_depth(self):
        """An endinput guard or an opaque file body cannot remove later manuscript text."""
        for name in ("filecontents", "filecontents*"):
            with self.subTest(name=name):
                lines = (
                    r"\ifdefined\ifx",
                    r"\endinput",
                    r"\fi",
                    r"\begin{document}",
                    r"\endinput",
                    r"\end{document}",
                    rf"\begin{{{name}}}{{out.tex}}",
                    r"\iffalse",
                    r"\endinput",
                    "Hidden copy",
                    rf"\end{{{name}}}",
                    "Visible here",
                    r"\endinput",
                    "Past the end",
                )
                candidates = dict((i, code) for i, code, _ in tex_words.text_candidate_lines(lines))
                self.assertEqual(candidates.get(11), "Visible here")
                self.assertTrue(set(candidates).isdisjoint({6, 7, 8, 9, 10, 12, 13}))

    def test_figure_comment_label_scores_the_synctex_rungs(self):
        """A drawing label recorded in an eligible comment supports the figure pick and its displayed confidence."""
        lines = (r"\begin{figure}", r"\caption{Model} % Detector voltage", r"\end{figure}")
        picked = range_choice.trace_range(self.weights("Detector", "voltage"), lines, (2, 2), self.envs)
        self.assertEqual((picked.via, picked.score, picked.weak), ("synctex", 1.0, False))
        self.assertTrue(all(level["score"] == 1.0 for level in picked.levels))

    def test_commands_resume_on_the_same_line_after_fi_and_endinput(self):
        """False branches can reopen after fi. A leading endinput still prints the remainder of its own line."""
        lines = (r"\iffalse Left.\fi Middle \iffalse Hidden", r"\fi Right", r"\endinput Last words", "Past the end")
        self.assertEqual(
            [code.strip() for _, code, _ in tex_words.text_candidate_lines(lines)], ["Middle", "Right", "Last words"]
        )

    def test_spaced_verb_delimiters_protect_literal_percent(self):
        """Spaces after verb and verb* precede the delimiter; the percent after the literal starts a real comment."""
        for command in (r"\verb", r"\verb*"):
            with self.subTest(command=command):
                line = command + "  |a b%c| Visible words % note"
                self.assertEqual(list(tex_words.text_candidate_lines([line])), [(0, line[: line.rindex("%")], line)])

    def test_skipped_tex_reads_raw_conditionals_even_after_literal_commands(self):
        """Skipped TeX never executes string, verb, or newif. The fi is structural in all three spellings."""
        for closing in (r"\string\fi", r"\verb|\fi|", r"\newif\fi"):
            with self.subTest(closing=closing):
                lines = (r"\iffalse", "Hidden duplicate", closing, "Visible wombat")
                self.assertIsNone(range_choice.trace_range(self.weights("Hidden", "duplicate"), lines, None, self.envs))
                visible = range_choice.trace_range(self.weights("Visible", "wombat"), lines, None, self.envs)
                self.assertEqual(visible.raw_lo, 4)

    def test_ifx_consumes_two_tokens_before_counting_conditionals(self):
        """Conditional names used as ifx operands do not keep a later top-level endinput inside a guard."""
        for comparison in (
            (r"\ifx\foo\undefined",),
            (r"\ifx\ifdraft\undefined",),
            (r"\ifx\undefined % next operand", r"\ifdraft"),
            (r"\ifx A\ifdraft",),
        ):
            with self.subTest(comparison=comparison):
                lines = (r"\newif\ifdraft", *comparison, r"\fi", r"\endinput", "Hidden duplicate")
                self.assertIsNone(range_choice.trace_range(self.weights("Hidden", "duplicate"), lines, None, self.envs))

    def test_a_space_or_the_end_of_the_line_is_an_operand_of_ifx_behind_a_character(self):
        """TeX skips blanks behind a control word alone, so in these the \\ifdraft is no operand: it opens a condition
        that is still open at \\endinput, which therefore ends no file."""
        for comparison in ((r"\ifx A \ifdraft",), (r"\ifx A", r"\ifdraft")):
            with self.subTest(comparison=comparison):
                lines = (r"\newif\ifdraft", *comparison, r"\fi", r"\endinput", "Visible wombat", r"\fi")
                self.assertIsNotNone(
                    range_choice.trace_range(self.weights("Visible", "wombat"), lines, None, self.envs)
                )

    def test_filecontents_needs_a_directive_opener_and_closes_before_trailing_code(self):
        """A literal mention never starts a body, a real closer can carry a suffix, and an unclosed body is uncertain."""
        for name in ("filecontents", "filecontents*"):
            with self.subTest(name=name):
                mention = r"\texttt{\detokenize{\begin{" + name + "}}}"
                opening = rf"\begin{{{name}}}{{example.tex}}"
                lines = (
                    mention,
                    "First visible",
                    opening,
                    "Hidden duplicate",
                    rf"\end{{{name}}}\relax",
                    "Second visible",
                    opening,
                    "Visible at EOF",
                )
                candidates = dict((i, code) for i, code, _ in tex_words.text_candidate_lines(lines))
                self.assertEqual(candidates, {i: lines[i] for i in (0, 1, 5, 6, 7)})

    def test_comment_after_skipped_branch_keeps_the_synctex_figure_pick(self):
        """Only the comment survives the false branch; its label distinguishes the figure from the repeated prose."""
        lines = (
            r"\begin{figure}",
            r"\caption{Model}",
            r"\iffalse discarded\fi % Detector voltage",
            r"\end{figure}",
            "",
            "Detector voltage increased.",
        )
        picked = range_choice.trace_range(self.weights("Detector", "voltage"), lines, (2, 2), self.envs)
        self.assertEqual((picked.via, picked.raw_lo, picked.score, picked.weak), ("synctex", 2, 1.0, False))

    def test_plain_prose_bypasses_control_token_scanning(self):
        """Plain prose needs no TeX tokenization, including a plain percent comment on a Korean source line."""
        lines = ("Plain prose", "한글 본문 % 메모")
        with patch.object(tex_words, "CONTROL_TOKEN_RE", wraps=tex_words.CONTROL_TOKEN_RE) as scanner:
            self.assertEqual(
                list(tex_words.text_candidate_lines(lines)), [(0, lines[0], lines[0]), (1, "한글 본문 ", lines[1])]
            )
            scanner.search.assert_not_called()

    def test_blank_line_supplies_ifx_par_operand(self):
        """A blank input line compares equal to par; a comment-only line supplies no token to that comparison."""
        for blank in ("", " \t "):
            with self.subTest(blank=blank):
                lines = (
                    r"\ifx\par",
                    blank,
                    r"\iffalse",
                    "Hidden duplicate",
                    r"\fi",
                    r"\fi",
                    "Visible wombat",
                    "",
                    "Hidden duplicate",
                )
                picked = range_choice.trace_range(self.weights("Hidden", "duplicate"), lines, None, self.envs)
                self.assertEqual((picked.raw_lo, picked.raw_hi), (9, 9))
        lines = (
            r"\newif\ifdraft",
            r"\ifx\undefined",
            "  % no operand",
            r"\ifdraft",
            r"\fi",
            r"\endinput",
            "Hidden duplicate",
        )
        self.assertIsNone(range_choice.trace_range(self.weights("Hidden", "duplicate"), lines, None, self.envs))

    def test_group_prefix_allows_an_executable_filecontents_opener(self):
        """Group and no-op prefixes execute a file writer; the same opener printed inside an argument cannot do so."""
        begin, end = r"\begin{filecontents*}{outfile.txt}", r"\end{filecontents*}"
        for prefix in (r"\begingroup", "{", r" \relax \bgroup "):
            with self.subTest(prefix=prefix):
                lines = (
                    prefix + begin,
                    "Hidden duplicate",
                    end,
                    r"\endgroup",
                    "Visible wombat",
                    "",
                    "Hidden duplicate",
                )
                picked = range_choice.trace_range(self.weights("Hidden", "duplicate"), lines, None, self.envs)
                self.assertEqual((picked.raw_lo, picked.raw_hi), (7, 7))
        for mention in (r"\texttt{" + begin + "}", r"\detokenize{" + begin + "}", r"\verb|" + begin + "|"):
            with self.subTest(mention=mention):
                lines = (mention, "Visible wombat", end)
                picked = range_choice.trace_range(self.weights("Visible", "wombat"), lines, None, self.envs)
                self.assertEqual(picked.raw_lo, 2)

    def test_one_word_on_one_line_corrects_a_line_without_text(self):
        """A word of the title, which SyncTeX names by \\end{frontmatter}: on one line of the file it is enough there."""
        lines = ("\\title{Beyond the start}", "body", "\\end{frontmatter}") + ("filler",) * 40
        t = range_choice.trace_range([("Beyond", 0.5)], lines, (3, 3), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score), ("text", 1, 1.0))

    def test_one_word_of_what_maketitle_prints_is_found_where_it_is_written(self):
        """\\maketitle prints the title and the authors, which are written above it. One word of them that is on one line
        of the file is enough there, as at \\end{frontmatter}; one that a sentence repeats is not, nor one that only a
        command's name or a label spells, and a picture's line keeps its own words. A \\begin line prints nothing that is
        written elsewhere: TeX puts pages out while it reads one, and a table of another file is named by it."""
        head = ("\\title{Beyond the start}", "\\author{Ada Quill}", "\\begin{document}")
        filler = ("filler",) * 40
        t = range_choice.trace_range([("Quill", 0.5)], (*head, "\\maketitle", *filler), (4, 4), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score), ("text", 2, 1.0))
        for word, line, last in (
            ("Quill", "\\maketitle", "Quill wrote it."),
            ("Quill", "\\includegraphics{plot.pdf} by", "filler"),
            ("chapter", "\\maketitle", "\\chapter*{}"),
            ("Quartz", "\\maketitle", "filler\\label{Quartz}"),
            ("baseline", "\\begin{align}", "The baseline is a constant."),
        ):
            t = range_choice.trace_range([(word, 0.5)], (*head, line, *filler, last), (4, 4), self.envs)
            self.assertEqual((t.via, t.raw_lo), ("synctex", 4), (word, line, last))

    def test_one_word_does_not_overrule_a_line_of_text(self):
        """SyncTeX on a line of text may be on the wrong file: the word found on one line of this file proves nothing, and
        the 0% stays to say so."""
        lines = ("\\caption{Beyond}", "body", "") + ("filler",) * 40 + ("", "some text here", "")
        t = range_choice.trace_range([("Beyond", 0.5)], lines, (45, 45), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score, t.weak), ("synctex", 45, 0.0, True))

    def test_one_word_inside_longer_words_on_many_lines_is_not_one_line(self):
        """`heat` is a whole word on no line, weight 1, and inside `heating` on ten: not one line, so SyncTeX stays."""
        lines = ("heating here",) * 10 + ("\\end{frontmatter}",) + ("filler",) * 40
        t = range_choice.trace_range([("heat", 1.0)], lines, (11, 11), self.envs)
        self.assertEqual((t.via, t.raw_lo), ("synctex", 11))

    def test_the_score_is_of_the_lines_the_pin_shows(self):
        """SyncTeX names a table's cells by its \\end line. The path competes on that line, and the answer says how much of
        the drag is in the table the pin shows."""
        lines = ("\\begin{table}", "rarecell text", "rarecell row", "other row", "\\end{table}", "", "after") + (
            "filler",
        ) * 6
        t = range_choice.trace_range([("rarecell", 0.25)], lines, (5, 5), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.lo, t.hi, t.score), ("synctex", 5, 1, 5, 1.0))
        self.assertEqual({lv["level"]: lv["score"] for lv in t.levels}["raw"], 0.0)

    def test_the_end_line_of_an_environment_stands_for_all_of_it(self):
        """TeX reads a beamer frame whole and sets it at its \\end line, which SyncTeX then names for every word of the
        frame, its title included. Nothing says which paragraph the drag is on, so the default is the frame, for a word
        too common to be weighed as well; a line within the frame still has its paragraph."""
        frame = ("\\begin{frame}{Pump sizing}", "The inlet is warm.", "", "The inlet is wide.", "\\end{frame} % 3")
        lines = (*frame, "", "after") + ("filler",) * 6
        for tw, score in (((), None), ([("inlet", 0.25)], 1.0)):
            t = range_choice.trace_range(tw, lines, (5, 5), self.envs)
            self.assertEqual((t.via, t.raw_lo, t.raw_hi, t.lo, t.hi, t.score), ("synctex", 5, 5, 1, 5, score))
            self.assertEqual(t.default_level, "env")
        t = range_choice.trace_range([("inlet", 0.25)], lines, (2, 2), self.envs)
        self.assertEqual((t.lo, t.hi, t.default_level), (2, 2, "para"))

    def test_the_last_words_of_a_paragraph_are_on_the_line_above_what_ended_it(self):
        """Line 4 of each file is the only one SyncTeX named. The answer is the line above it, comments left out, when that
        line ends with what the drag printed, however common the word. It is none when line 4 holds the word itself,
        when the paragraph ends with other words - the drag is a table's cell, named by the line the page was put out
        at - or when line 4 ends an environment TeX reads whole, which it stands for. Any other \\end line only ended the
        paragraph above it."""
        for three, four, text, answer in (
            ("The pump stays in.", "", "in.\n", 3),
            ("The pump \\textbf{stays in}.\\label{a}", "\\item Next", "Stays in.", 3),
            ("% a note", "", "warm", 2),
            ("The pump stays in.", "\\item It is in use", "in.", None),
            ("The pump stays in.", "", "stays", None),
            ("The pump stays in.", "", "", None),
            ("The pump stays in.", "\\end{quote}", "in.", 3),
            ("\\item The pump stays in.", "\\end{itemize} % pumps", "in.", 3),
            ("The pump stays in.", "\\end{frame}", "in.", None),
            ("pump & in", "\\end{tabularx}", "in", None),
            ("x \\text{in}", "\\end{align*}", "in", None),
            ("put in", "\\end{verbatim}", "in", None),
            ("", "", "warm", None),
        ):
            with self.subTest(three=three, four=four, text=text):
                self.assertEqual(drag_edges.last_words_above(("", "It is warm", three, four), 4, text), answer)

    def test_a_picture_keeps_its_pin_and_has_no_measure(self):
        """A drag over words inside a picture: SyncTeX names its \\includegraphics line. The same words in a sentence elsewhere
        do not take the pin there, and they tell nothing about the place, so there is no score, not a 0% match."""
        lines = (
            "\\begin{figure}",
            "\\includegraphics{a.pdf}",
            "\\caption{the caption}",
            "\\end{figure}",
            "",
            "weekly monthly elsewhere",
        ) + ("filler",) * 6
        t = range_choice.trace_range([("weekly", 1.0), ("monthly", 1.0)], lines, (2, 2), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score, t.weak, t.split), ("synctex", 2, None, False, None))

    def test_a_line_with_a_picture_and_more_is_not_taken_for_the_picture(self):
        """One line holding a caption beside its picture holds text, so a sentence elsewhere can still correct it. A picture
        with options and a trailing comment is still only a picture."""
        rest = ("\\end{figure}", "", "rareone raretwo") + ("filler",) * 6
        mixed = ("\\begin{figure}", "\\includegraphics{a.pdf}\\caption{unrelated}") + rest
        t = range_choice.trace_range([("rareone", 1.0), ("raretwo", 1.0)], mixed, (2, 2), self.envs)
        self.assertEqual((t.via, t.raw_lo), ("text", 5))
        alone = ("\\begin{figure}", "  \\includegraphics[width=2cm]{a.pdf} % the first") + rest
        t = range_choice.trace_range([("rareone", 1.0), ("raretwo", 1.0)], alone, (2, 2), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score), ("synctex", 2, None))

    def test_a_range_of_lines_with_a_picture_is_not_taken_for_the_picture(self):
        """SyncTeX's answer of two lines, a picture and a caption, holds text, so a sentence elsewhere can still correct it."""
        lines = (
            "\\begin{figure}",
            "\\includegraphics{a.pdf}",
            "\\caption{x}",
            "\\end{figure}",
            "",
            "rareone raretwo",
        ) + ("filler",) * 6
        t = range_choice.trace_range([("rareone", 1.0), ("raretwo", 1.0)], lines, (2, 3), self.envs)
        self.assertEqual((t.via, t.raw_lo), ("text", 6))
        self.assertEqual(t.score, 1.0)

    def test_the_better_score_wins_and_synctex_wins_a_tie(self):
        """Text found elsewhere with a higher score wins; the same score keeps SyncTeX."""
        text = range_choice.trace_range(self.weights("seven", "betaunique"), self.lines, (4, 4), self.envs)
        self.assertEqual((text.via, text.raw_lo, text.score), ("text", 8, 1.0))
        tie = range_choice.trace_range(self.weights("seven", "betaunique"), self.lines, (8, 8), self.envs)
        self.assertEqual((tie.via, tie.raw_lo, tie.score), ("synctex", 8, 1.0))

    def test_a_low_score_is_weak_and_not_also_split(self):
        """Below 0.3 with tokens weighed is weak; the disagreement check is then skipped."""
        tw = self.weights("betaunique") + [("qqqqq", 1.0), ("wwwww", 1.0), ("eeeee", 1.0)]
        t = range_choice.trace_range(tw, self.lines, (8, 8), self.envs)
        self.assertEqual((t.via, t.weak, t.split), ("synctex", True, None))
        self.assertLess(t.score, pick_values.WEAK_SCORE)

    def test_close_scores_at_different_places_are_split(self):
        """SyncTeX at line 8 and the text at line 4 score alike: SyncTeX wins the tie and both first lines are named."""
        tw = self.weights("rarewordalpha", "about", "betaunique", "gammaunique")
        t = range_choice.trace_range(tw, self.lines, (8, 8), self.envs)
        self.assertEqual((t.via, t.score, t.lo, t.hi, t.weak, t.split), ("synctex", 0.5, 8, 9, False, (8, 4)))

    def test_paths_expanding_into_one_block_are_not_split(self):
        """The loser's line inside the chosen range is the same place, not a disagreement."""
        tw = self.weights("eight", "gammaunique")
        t = range_choice.trace_range(tw, self.lines, (8, 8), self.envs)
        self.assertEqual((t.lo, t.hi, t.split), (8, 9, None))

    def test_a_text_answer_with_another_place_as_good_is_split(self):
        """The drag's words on two lines apart, SyncTeX naming neither: the text answer takes one (here the first of two
        as near SyncTeX's line) and names the other, as two paths that disagree are named. A name repeated in prose
        leaves neither a sure place."""
        lines = (
            r"\title{Quartz Kestrel}",
            r"\author{Amber Vole}",
            r"\begin{document}",
            r"\maketitle",
            "",
            "As Amber Vole showed, otters swim.",
            "",
            r"\end{document}",
        )
        t = range_choice.trace_range([("Amber", 1 / 3), ("Vole", 1 / 3)], lines, (4, 4), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score, t.weak, t.split), ("text", 2, 1.0, False, (2, 6)))

    def test_a_text_answer_with_a_weaker_place_elsewhere_is_not_split(self):
        """Another line holding fewer of the drag's words (by more than SPLIT_MARGIN) is no rival place."""
        lines = (r"\author{Amber Vole}", r"\begin{document}", r"\maketitle", "", "Amber light.", r"\end{document}")
        t = range_choice.trace_range([("Amber", 1 / 3), ("Vole", 0.5)], lines, (3, 3), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score, t.split), ("text", 1, 1.0, None))

    def test_a_rival_inside_the_answers_range_hides_none_outside(self):
        """The words again inside the answer's paragraph are no other place, and do not hide the one further down."""
        lines = (
            "Quartz Kestrel Sable again.",
            "The sentence continues.",
            "Quartz Kestrel Sable more.",
            "",
            "Other words here.",
            "",
            "Quartz Kestrel Sable.",
        )
        t = range_choice.trace_range([("Quartz", 0.25), ("Kestrel", 0.25), ("Sable", 0.25)], lines, None, self.envs)
        self.assertEqual((t.via, t.raw_lo, t.lo, t.hi, t.split), ("text", 1, 1, 3, (1, 7)))

    def test_a_place_within_the_split_margin_is_named_and_one_beyond_is_not(self):
        """Another line holding the heavier word alone scores 0.9 against the answer's 1.0, inside SPLIT_MARGIN, and is
        named; at 0.85 it is not."""
        lines = ("Quartz Kestrel.", "", "Filler one.", "Filler two.", "", "Quartz alone.", "", "Filler three.")
        for heavy, split in ((0.9, (1, 6)), (0.85, None)):
            with self.subTest(heavy=heavy):
                t = range_choice.trace_range([("Quartz", heavy), ("Kestrel", 1 - heavy)], lines, None, self.envs)
                self.assertEqual((t.via, t.raw_lo, t.score, t.split), ("text", 1, 1.0, split))

    def test_the_words_inside_longer_words_are_no_rival(self):
        """Ambergris Voles holds Amber and Vole only inside longer words: no other place for the author's name."""
        lines = (r"\author{Amber Vole}", r"\begin{document}", r"\maketitle", "", "Ambergris Voles.", r"\end{document}")
        t = range_choice.trace_range([("Amber", 1 / 3), ("Vole", 1 / 3)], lines, (3, 3), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score, t.split), ("text", 1, 1.0, None))

    def test_a_comment_on_synctexs_line_does_not_hide_the_rival(self):
        """SyncTeX's \\maketitle line holds the words only inside longer words of a comment: it still holds none of
        them, so the sentence beside it that lends its score does not hide the author's line."""
        lines = (r"\author{Amber Vole}", "", "", r"\maketitle % Ambergris Voles", "Amber Vole appeared.", "")
        lines += ("Filler paragraph.",) * 40
        t = range_choice.trace_range([("Amber", 1 / 3), ("Vole", 1 / 3)], lines, (4, 4), self.envs)
        self.assertEqual((t.via, t.weak, t.split), ("synctex", False, (4, 1)))

    def test_words_inside_identifiers_with_digits_are_no_rival(self):
        """Sensor2 and Array2 are identifiers, not the words Sensor and Array: no other place for them."""
        lines = ("Sensor2 Array2 are diagnostic identifiers.", "", r"\maketitle", "Sensor Array is calibrated.", "")
        lines += ("Filler paragraph.",) * 40
        t = range_choice.trace_range([("Sensor", 0.5), ("Array", 0.5)], lines, (3, 3), self.envs)
        self.assertEqual((t.via, t.weak, t.split), ("synctex", False, None))

    def test_a_korean_word_after_a_digit_is_still_a_word(self):
        """3차원 holds the word 차원: a Korean word is bounded only by Latin letters, so the heading that writes it is
        the other place SyncTeX's \\maketitle answer, scored by the sentence below, is named with."""
        lines = (r"\maketitle", "3 차원 열전달 모델을 비교한다.", "", "", r"\section{3차원 열전달}", "")
        lines += ("Filler paragraph.",) * 40
        t = range_choice.trace_range([("차원", 0.5), ("열전달", 0.5)], lines, (1, 1), self.envs)
        self.assertEqual((t.via, t.weak, t.split), ("synctex", False, (1, 5)))

    def test_words_inside_identifiers_with_fullwidth_digits_are_no_rival(self):
        """A fullwidth digit (Sensor２) bounds a Latin word as an ASCII one does."""
        lines = ("Sensor２ Array２ are diagnostic identifiers.", "", r"\maketitle", "Sensor Array is calibrated.", "")
        lines += ("Filler paragraph.",) * 40
        t = range_choice.trace_range([("Sensor", 0.5), ("Array", 0.5)], lines, (3, 3), self.envs)
        self.assertEqual((t.via, t.weak, t.split), ("synctex", False, None))

    def test_a_word_left_in_capitals_lets_another_heading_be_named(self):
        """SENSOR stays as printed (the source writes Sensor and sensor), so the other words decide: SyncTeX's heading
        holds them, and so does the heading the drag is on. SyncTeX's line lacks the capitals word, so the other heading,
        as good, is named; with every word on SyncTeX's line nothing is named."""
        lines = (
            r"\section{Sensor Drift During Accelerated Thermal Cycling}",
            "",
            "A sensor was installed in each chamber.",
            "",
            r"\section{Drift During Accelerated Thermal Cycling}",
            "",
        ) + ("Unrelated prose.",) * 60
        words = [("Drift", 1 / 3), ("During", 1 / 3), ("Accelerated", 1 / 3), ("Thermal", 1 / 3), ("Cycling", 1 / 3)]
        t = range_choice.trace_range([("SENSOR", 1.0), *words], lines, (5, 5), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.weak, t.split), ("synctex", 5, False, (5, 1)))
        t = range_choice.trace_range(words, lines, (5, 5), self.envs)
        self.assertEqual((t.via, t.raw_lo, t.score, t.split), ("synctex", 5, 1.0, None))

    def test_a_heading_right_below_the_answer_is_a_place_of_its_own(self):
        """The dragged \\subsection sits right below SyncTeX's \\section, so the two lines hold the words as one run;
        the run is cut at the answer, and the subsection, as good, is named. A subsection right below holding one word
        borrows none from the answer's line and is no place."""
        tail = ("", "A sensor was installed in each chamber.", "") + ("Unrelated prose.",) * 60
        words = [("Drift", 1 / 3), ("During", 1 / 3), ("Accelerated", 1 / 3), ("Thermal", 1 / 3), ("Cycling", 1 / 3)]
        heading = r"\section{Drift During Accelerated Thermal Cycling}"
        for below, split in (
            (r"\subsection{Sensor Drift During Accelerated Thermal Cycling}", (1, 2)),
            (r"\subsection{Drift Methods}", None),
        ):
            with self.subTest(below=below):
                t = range_choice.trace_range([("SENSOR", 1.0), *words], (heading, below, *tail), (1, 1), self.envs)
                self.assertEqual((t.via, t.raw_lo, t.weak, t.split), ("synctex", 1, False, split))

    def test_a_print_commands_entry_has_no_other_place(self):
        """A generated bibliography's print command (by_words=False) lacks a capitals word of the drag, and a sentence
        holds the words: the entry is no file's words, so the sentence is not named."""
        lines = (
            "The NASA reports cover Accelerated Thermal Cycling.",
            "",
            "",
            "",
            r"\printbibliography[title={Accelerated Thermal Cycling}]",
        ) + ("Unrelated prose.",) * 60
        tw = [("Accelerated", 0.5), ("Thermal", 0.5), ("Cycling", 0.5), ("NASA", 0.5)]
        t = range_choice.trace_range(tw, lines, (5, 5), self.envs, by_words=False)
        self.assertEqual((t.via, t.raw_lo, t.weak, t.split), ("synctex", 5, False, None))

    def test_a_word_printed_in_capitals_counts_with_its_spelling(self):
        """AMBER and Amber printed together are two printings of the word the file writes Amber."""
        self.assertEqual(tex_words.printed_words("AMBER Amber", {"AMBER": "Amber"})["Amber"], 2)


class InputsRead(unittest.TestCase):
    """Which files a SyncTeX range that prints no word of its own may have printed from: the preamble's inputs and those
    in the environments around the range, as the names TeX tries."""

    def test_names_are_the_ones_tex_tries_each_once(self):
        """\\input{x} tries x.tex then x, \\include{x} reads x.tex, a name ending in .tex is read as written; a
        repeat, a commented one and a longer command name read nothing new."""
        lines = [
            r"\input{metadata} \input{metadata}",
            r"\include{chapter}",
            r"\input {figures/diagram.tex}",
            r"% \input{ghost}",
            r"\inputencoding{latin1}",
        ]
        self.assertEqual(
            other_files.input_names(lines, [(1, 5)]),
            [("metadata.tex", "metadata"), ("chapter.tex",), ("figures/diagram.tex",)],
        )

    def test_names_by_line_are_each_line_s_names(self):
        """input_names_by_line gives, for each line of the spans that reads a file, what input_names gives for that
        line alone, and input_names over the spans is their union in source order: one scan serves every line."""
        lines = [
            r"\input{metadata} \input{metadata}",
            r"\include{chapter}",
            r"% \input{ghost}",
            r"\iffalse",
            r"\input{hidden}",
            r"\fi",
            r"\typeout{\string\input{example}}",
            r"\input{metadata}",
        ]
        by_line = other_files.input_names_by_line(lines, [(1, 8)])
        self.assertEqual(
            by_line, {1: [("metadata.tex", "metadata")], 2: [("chapter.tex",)], 8: [("metadata.tex", "metadata")]}
        )
        for n in range(1, 9):
            self.assertEqual(by_line.get(n, []), other_files.input_names(lines, [(n, n)]))
        self.assertEqual(other_files.input_names_by_line(lines, [(2, 3)]), {2: [("chapter.tex",)]})
        self.assertEqual(other_files.input_names(lines, [(1, 8)]), [("metadata.tex", "metadata"), ("chapter.tex",)])

    def test_a_command_name_written_out_reads_nothing(self):
        """\\string\\input and \\noexpand\\input write the command's name, as a log message does: TeX opens no file."""
        lines = [
            r"\typeout{Example: \string\input{example}}",
            r"\edef\x{\noexpand\input{later}}",
            r"\typeout{\string \input{spaced}}",
        ]
        self.assertEqual(other_files.input_names(lines, [(1, 3)]), [])

    def test_an_image_line_prints_the_words_of_its_image(self):
        """\\includegraphics prints what its image holds, so it is no line without words of its own; \\maketitle, a
        commented image command and one whose name a log message writes out are."""
        lines = [
            r"\includegraphics{logo.pdf}",
            r"\maketitle % \includegraphics{logo}",
            r"\typeout{\string \includegraphics{logo.pdf}}\maketitle",
        ]
        self.assertFalse(tex_words.prints_no_word(lines, 1, 1))
        self.assertTrue(tex_words.prints_no_word(lines, 2, 3))

    def test_the_spans_are_the_preamble_and_the_environments_around(self):
        """The preamble down to the \\begin{document} line and the outermost of up to three environments around SyncTeX's range;
        the document environment is none of them, so a body line alone is its own span."""
        lines = [
            r"\documentclass{article}",
            r"\input{metadata}",
            r"\begin{document}",
            r"\begin{figure}",
            r"\begin{tikzpicture}",
            r"\input{diagram}",
            r"\end{tikzpicture}",
            r"\end{figure}",
            r"\maketitle",
            r"\end{document}",
        ]
        self.assertEqual(other_files.input_spans(lines, (7, 7)), [(1, 3), (4, 8)])
        self.assertEqual(other_files.input_spans(lines, (9, 9)), [(1, 3), (9, 9)])
        self.assertEqual(other_files.input_spans(lines[3:8], (4, 4)), [(1, 5)])


# ---------------------------------------------------------------- through server.py's wiring
#
# The range ladder on the fixture manuscript with the server's default float environments. These classes load
# server.py (helpers.ps) and drive the module through its bindings; the tests above call the module on its own.


class Ladder(Base):
    """Paragraph range selection stays within its environment and stops at section boundaries."""

    def test_para_stays_inside_env(self):
        lines = TEX.splitlines()
        lad = tex_blocks.compute_levels(lines, 14, 14, ps.APP.C.envs)  # a cell inside the table
        para = find_level(lad["levels"], "para")
        self.assertGreaterEqual(para["lo"], 13)
        self.assertLessEqual(para["hi"], 15)

    def test_para_stops_at_subsection(self):
        lines = TEX.splitlines()
        # the line after the table — the next line is \subsection
        lad = tex_blocks.compute_levels(lines, 17, 17, ps.APP.C.envs)
        para = find_level(lad["levels"], "para")
        self.assertEqual(para["hi"], 17)

    def test_para_stays_inside_the_document_body(self):
        """A paragraph with no blank line between it and \\begin{document} or \\end{document} stops at that line: the
        preamble above (with no blank line, back to \\documentclass) and the \\end line are not the paragraph's."""
        lines = [
            "\\documentclass{article}",
            "\\usepackage{amsmath}",
            "\\begin{document}",
            "First words.",
            "",
            "Last words.",
            "\\end{document}",
        ]
        for line, want in ((4, (4, 4)), (6, (6, 6))):
            with self.subTest(line=line):
                lad = tex_blocks.compute_levels(lines, line, line, ps.APP.C.envs)
                self.assertEqual((lad["default_level"], lad["lo"], lad["hi"]), ("para", *want))
        one = ["\\documentclass{article}", "\\begin{document}", "Only words.", "\\end{document}"]
        lad = tex_blocks.compute_levels(one, 3, 3, ps.APP.C.envs)
        self.assertEqual((lad["lo"], lad["hi"]), (3, 3))
        # a drag SyncTeX puts on the \begin line itself keeps that line
        lad = tex_blocks.compute_levels(one, 2, 3, ps.APP.C.envs)
        self.assertEqual((lad["lo"], lad["hi"]), (2, 3))

    def test_a_document_line_that_holds_text_stays_in_its_paragraph(self):
        """Text sharing a line with \\begin{document} or \\end{document} is the paragraph's: the paragraph keeps that
        line (and still stops there)."""
        lines = [
            "\\documentclass{article}",
            "\\begin{document} First words.",
            "Middle words.",
            "Last words. \\end{document}",
        ]
        lad = tex_blocks.compute_levels(lines, 3, 3, ps.APP.C.envs)
        self.assertEqual((lad["lo"], lad["hi"]), (2, 4))

    def test_a_document_pair_that_is_printed_text_bounds_nothing(self):
        """\\begin{document} and \\end{document} written as text - after other words on the line or a \\verb (even
        an \\end paired with the real \\begin), or in a verbatim block - are no document body, so they hold no
        paragraph in."""
        chapter = [
            "Open with \\verb|\\begin{document}|,",
            "write the text,",
            "and close with \\verb|\\end{document}|.",
        ]
        lad = tex_blocks.compute_levels(chapter, 2, 2, ps.APP.C.envs)
        self.assertEqual((lad["lo"], lad["hi"]), (1, 3))
        shown = [
            "\\documentclass{article}",
            "\\begin{document}",
            "A minimal file:",
            "\\begin{verbatim}",
            "\\begin{document}",
            "Hello",
            "world",
            "\\end{document}",
            "\\end{verbatim}",
            "\\end{document}",
        ]
        lad = tex_blocks.compute_levels(shown, 6, 6, ps.APP.C.envs)
        para = find_level(lad["levels"], "para")
        self.assertEqual((para["lo"], para["hi"]), (5, 8))
        printed_end = [
            "\\documentclass{article}",
            "\\begin{document}",
            "First sentence.",
            "Write \\verb|\\end{document}| here.",
            "Last sentence.",
            "\\end{document}",
        ]
        lad = tex_blocks.compute_levels(printed_end, 3, 3, ps.APP.C.envs)
        para = find_level(lad["levels"], "para")
        self.assertLessEqual(para["lo"], 3)
        self.assertGreaterEqual(para["hi"], 5)
        verb_then_end = [
            "\\documentclass{article}",
            "\\begin{document}",
            "First sentence.",
            "Write \\verb|x| here. \\end{document} % end",
            "Trailing text.",
        ]
        for drag in (3, 4):
            with self.subTest(drag=drag):
                lad = tex_blocks.compute_levels(verb_then_end, drag, drag, ps.APP.C.envs)
                para = find_level(lad["levels"], "para")
                self.assertEqual((para["lo"], para["hi"]), (3, 4))

    def test_the_code_end_of_the_document_skips_verb_text_and_comments(self):
        """end_document_at finds \\end{document} as env_spans reads it (spaces in the braces too), but not in a
        \\verb's text - whatever its delimiter, a % or a star included - nor after the line's comment; in linear
        time."""
        self.assertEqual(tex_blocks.end_document_at("\\end{document}"), 0)
        self.assertEqual(tex_blocks.end_document_at("Close here. \\end{ document }"), 12)
        self.assertEqual(tex_blocks.end_document_at("\\verb|x| then \\end{document} % end"), 14)
        self.assertEqual(tex_blocks.end_document_at("\\% \\end{document}"), 3)
        for line in (
            "Write \\verb|\\end{document}| here.",
            "Write \\verb|\\end{document}%| here.",
            "Write \\verb**\\end{document}* here.",
            "Write \\verb+\\end{document}",
            "Text % \\end{document}",
            "\\end{documents}",
        ):
            with self.subTest(line):
                self.assertEqual(tex_blocks.end_document_at(line), -1)
        long = "\\verb" * 20_000 + "\\end{document}"
        started = time.process_time()
        tex_blocks.end_document_at(long)
        self.assertLess(time.process_time() - started, cpu_budget(1.0))

    def test_an_item_is_the_default_and_its_list_one_rung_up(self):
        """With the float environments `limn serve` runs with, a drag on one item of an itemize or an enumerate
        defaults to that item; the whole list stays the environment rung."""
        for name in ("itemize", "enumerate"):
            with self.subTest(name):
                lines = ["Lead.", "", "\\begin{%s}" % name, "\\item One.", "\\item Two.", "\\end{%s}" % name]
                lad = tex_blocks.compute_levels(lines, 4, 4, ps.APP.C.envs)
                self.assertEqual((lad["default_level"], lad["lo"], lad["hi"], lad["kind"]), ("para", 4, 4, "paragraph"))
                env = find_level(lad["levels"], "env")
                self.assertEqual((env["lo"], env["hi"]), (3, 6))


# ---------------------------------------------------------------- pin_rel_path: a stored pin's file under the current root (v0.3.2, ADR-0006)


class PinRelPathRule(unittest.TestCase):
    """line_anchors.pin_rel_path() picks where a stored line pin's file lives relative to the current root, from facts passed in."""

    def pick(self, file, file_rel=None, under=None, existing=()):
        return line_anchors.pin_rel_path(file, file_rel, under, set(existing).__contains__)

    def test_file_under_the_current_root_wins_even_if_missing(self):
        """The stored absolute path is the surest fact on this machine; a deleted file is not re-guessed elsewhere."""
        self.assertEqual(
            self.pick("/r/sections/x.tex", "sections/y.tex", under="sections/x.tex", existing={"x.tex"}),
            "sections/x.tex",
        )

    def test_a_file_rel_matching_the_file_tail_locates_a_moved_record(self):
        """file_rel is trusted without an existence check when the stored file ends with it (the server writes both)."""
        self.assertEqual(self.pick("/old/paper/sections/x.tex", "sections/x.tex"), "sections/x.tex")
        self.assertEqual(self.pick("/old/paper/x.tex", "x.tex"), "x.tex")

    def test_a_longer_existing_tail_beats_file_rel_when_the_root_was_widened(self):
        """Moved and widened (paper/ -> the repository): 'paper/x.tex' exists, so it wins over file_rel 'x.tex' - even when
        the root also has an unrelated x.tex; a shorter tail never does."""
        self.assertEqual(self.pick("/old/repo/paper/x.tex", "x.tex", existing={"paper/x.tex", "x.tex"}), "paper/x.tex")
        self.assertEqual(self.pick("/old/paper/sections/x.tex", "sections/x.tex", existing={"x.tex"}), "sections/x.tex")

    def test_a_file_rel_that_no_longer_matches_the_file_is_ignored(self):
        """A 0.3.0 relocation changes file but leaves file_rel: the stale file_rel must not win (ADR-0006 §2.2)."""
        self.assertEqual(
            self.pick("/old/paper/sections/y.tex", "sections/x.tex", existing={"sections/x.tex", "sections/y.tex"}),
            "sections/y.tex",
        )
        self.assertIsNone(self.pick("/old/paper/sections/y.tex", "sections/x.tex"))

    def test_unsafe_or_malformed_file_rels_are_ignored(self):
        """Absolute, parent-escaping, empty or non-string file_rel values are never used."""
        for bad in ("/etc/x.tex", "../outside/x.tex", "a/../../x.tex", "", ".", 5, None, ["x.tex"]):
            self.assertIsNone(self.pick("/old/paper/%s" % (bad if isinstance(bad, str) else "q"), bad), repr(bad))

    def test_legacy_records_take_the_longest_existing_tail(self):
        """Without file_rel, the longest tail of the stored path that exists under the root wins (to_source()'s rule)."""
        existing = {"sections/x.tex", "x.tex"}
        self.assertEqual(self.pick("/home/u/paper-a/sections/x.tex", existing=existing), "sections/x.tex")
        self.assertEqual(self.pick("/home/u/paper-a/x.tex", existing=existing), "x.tex")
        self.assertIsNone(self.pick("/home/u/paper-a/sections/z.tex", existing=existing))

    def test_tails_never_contain_parent_parts(self):
        """A stored path with '..' parts cannot produce a candidate that climbs out of the root."""
        self.assertEqual(line_anchors.file_tails("/a/../../etc/x.tex"), ["etc/x.tex", "x.tex"])
        self.assertEqual(line_anchors.file_tails("/p/s/x.tex"), ["p/s/x.tex", "s/x.tex", "x.tex"])
        self.assertEqual(self.pick("/a/../../etc/x.tex", existing={"a/../../etc/x.tex", "../../etc/x.tex"}), None)

    def test_redundant_separators_and_dot_parts_are_normalised(self):
        """'//' and '.' parts do not change the answer: a file_rel written as './sections//x.tex' is 'sections/x.tex'."""
        self.assertEqual(self.pick("/old/paper/sections/x.tex", "./sections//x.tex"), "sections/x.tex")
        self.assertEqual(line_anchors.file_tails("//p/./s//x.tex"), ["p/s/x.tex", "s/x.tex", "x.tex"])

    def test_anchor_holds_only_where_the_head_line_is(self):
        """anchor_holds() checks the head at lo + head_off by an anchor line's matching; a bad offset counts as 0."""
        nlines = ["a", "Sentence number 5 about topic5.", "c"]
        anchor = {"head": "Sentence number 5 about topic5.", "head_off": 1}
        self.assertTrue(line_anchors.anchor_holds(anchor, 1, nlines))
        self.assertFalse(line_anchors.anchor_holds(anchor, 2, nlines))
        self.assertTrue(line_anchors.anchor_holds(dict(anchor, head_off=True), 2, nlines))  # not an int: 0
        self.assertTrue(
            line_anchors.anchor_holds(
                {"head": "Sentence number 5 about topic5. (longer)"},
                2,
                ["x", "Sentence number 5 about topic5. (longer) and more"],
            )
        )
        self.assertFalse(line_anchors.anchor_holds({"head": ""}, 1, nlines))
        self.assertFalse(line_anchors.anchor_holds(anchor, 5, nlines))


class AnchorComments(unittest.TestCase):
    """anchor_of skips whole-line comments by the file's own marker (comment_marker): % for LaTeX, # for Python."""

    PY = ["def draw():", "    # July cell", "    cell = month(7)", "    cell.label('7월')", "    # TODO bigger"]

    def test_the_marker_follows_the_file_suffix(self):
        """# for a .py drawing script; % for LaTeX and every other file, as before."""
        self.assertEqual(line_anchors.comment_marker("/ms/figs/src/B2_calendar.py"), "#")
        for path in ("/ms/main.tex", "/ms/refs.bib", "/ms/figs/src/draw.js", "/ms/notes"):
            self.assertEqual(line_anchors.comment_marker(path), "%", path)

    def test_the_suffix_is_compared_without_regard_to_case(self):
        """.PY and .Py are Python scripts too (#); a name that only contains or ends like .py is not (%)."""
        for path in ("/ms/figs/src/draw.PY", "/ms/figs/src/draw.Py", "draw.pY"):
            self.assertEqual(line_anchors.comment_marker(path), "#", path)
        for path in ("/ms/figs/src/draw.pyc", "/ms/figs/src/draw.py.bak", "/ms/py", "/ms/draw.TEX"):
            self.assertEqual(line_anchors.comment_marker(path), "%", path)

    def test_typst_anchor_skips_comments_and_keeps_commands(self):
        """A Typst command starting with # is manuscript text."""
        lines = ["// preliminary", "#author", "// end"]
        self.assertEqual(line_anchors.comment_marker("report.TYP"), "//")
        self.assertEqual(line_anchors.anchor_of(lines, 1, 3, "//")["head"], "#author")

    def test_python_hash_comments_are_skipped_at_both_ends(self):
        """A range opening and closing on # lines anchors on the code between them, offsets recorded."""
        self.assertEqual(
            line_anchors.anchor_of(self.PY, 2, 5, "#"),
            {"head": "cell = month(7)", "tail": "cell.label('7월')", "head_off": 1, "tail_off": 1},
        )

    def test_latex_keeps_skipping_percent_and_not_hash(self):
        """The default marker is %: a LaTeX line starting with # is text."""
        tex = ["% TODO", "#1 is the first argument", "text"]
        self.assertEqual(
            line_anchors.anchor_of(tex, 1, 3),
            {"head": "#1 is the first argument", "tail": "text", "head_off": 1, "tail_off": 0},
        )

    def test_a_percent_line_in_python_is_code(self):
        """With the # marker a line starting with % is not a comment."""
        self.assertEqual(line_anchors.anchor_of(["    % (a, b)", "x = 1"], 1, 2, "#")["head"], "% (a, b)")

    def test_a_range_of_comments_only_still_anchors_on_them(self):
        """Nothing but comments: the comments themselves are the anchor, as for LaTeX."""
        self.assertEqual(
            line_anchors.anchor_of(["# a", "# b"], 1, 2, "#"),
            {"head": "# a", "tail": "# b", "head_off": 0, "tail_off": 0},
        )


if __name__ == "__main__":
    unittest.main()
