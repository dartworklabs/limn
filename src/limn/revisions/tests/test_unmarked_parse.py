"""What a comparison takes whole and what it says of it: limn.revisions.listing_parse, which finds the listings of a document and
hides the ones inside a line, and limn.revisions.unmarked_parse, which names the changes latexdiff's output holds without a
mark. Both only read bytes; the comparisons they serve are built in test_revisions.py.

Run: uv run pytest src/limn/revisions/tests/test_unmarked_parse.py
"""

import re
import unittest

from limn.revisions.listing_parse import (
    INLINE,
    hide_inline_listings,
    hide_lengths,
    short_verb_characters,
    show_hidden,
    verbatim_environments,
    verbatim_setting,
)
from limn.revisions.unmarked_parse import unmarked_text

from helpers_cpu import within_cpu


class Listings(unittest.TestCase):
    """The names and the short forms a document gives its listings."""

    def test_only_the_listings_a_document_uses_are_named(self):
        """Well-known environments and ones a source defines count when some source opens them; latexdiff's own, and an
        environment that sets running text, never do."""
        for uses, defines, want in (
            (rb"\begin{minted}{c}", b"", (b"minted",)),
            (rb"\begin{Verbatim*}", b"", (b"Verbatim*",)),
            (rb"\begin{verbatim}\begin{lstlisting}\begin{comment}\begin{quote}", b"", ()),
            (b"no listing", rb"\lstnewenvironment{code}{}{}", ()),
            (rb"\begin{code}", rb"\lstnewenvironment{code}{}{}", (b"code",)),
            (rb"\begin{code}", rb"\DefineVerbatimEnvironment{code}{Verbatim}{}", (b"code",)),
            (rb"\begin{code}", rb"\newtcblisting[auto counter]{code}{}", (b"code",)),
            (rb"\begin{ccode}\begin{ccode*}", rb"\newminted{c}{}", (b"ccode", b"ccode*")),
            (rb"\begin{mine}", rb"\newminted[mine]{c}{}", (b"mine",)),
            (
                rb"\begin{code}",
                rb"\newenvironment{code}{\VerbatimEnvironment\begin{minted}{c}}{\end{minted}}",
                (b"code", b"minted"),
            ),
            (rb"\begin{note}", rb"\newenvironment{note}{\begin{quote}}{\end{quote}}", ()),
        ):
            with self.subTest(uses=uses, defines=defines):
                self.assertEqual(verbatim_environments([defines, uses]), want)

    def test_the_setting_is_a_list_of_regular_expressions(self):
        """A star is a letter of the name; without names latexdiff is told nothing."""
        self.assertEqual(verbatim_setting([b"code", b"code*"]), ",VERBATIMENV=code;code[*]")
        self.assertEqual(verbatim_setting([]), "")

    def test_a_listing_inside_a_line_is_hidden_and_comes_back_byte_for_byte(self):
        """\\Verb, \\mintinline and a short form the document makes are hidden; \\verb, which latexdiff knows, and a bar that
        is no short form are not."""
        short = short_verb_characters([rb"\MakeShortVerb{\|}", rb"\lstMakeShortInline[language=C]!"])
        self.assertEqual(short, b"!|")
        for data, characters, hidden in (
            (b"a |x_{y}| b", b"|", 1),
            (b"a |x| b |y| c", b"|", 2),
            (b"a |x| b", b"", 0),
            (rb"\Verb|a\b| \mintinline{c}{int a} \mintinline[x=1]{c}+a{+ \verb|a|", b"", 3),
            (b"open | bar\nand | bar", b"|", 0),
        ):
            with self.subTest(data=data):
                got = hide_inline_listings(data, characters)
                self.assertEqual(got.count(INLINE), hidden)
                self.assertEqual(show_hidden(got), data)

    def test_a_length_of_plain_tex_is_hidden_whole(self):
        """The number, its unit and what it may grow and shrink by; not a word that only starts like it."""
        for data, left in (
            (rb"a\vskip0.3cm b", b"a b"),
            (rb"\hskip -1.5 em plus 2pt minus .5pt x", b" x"),
            (rb"\kern\parindent x", b" x"),
            (rb"\vskip 1em plus one", b" plus one"),
            (rb"\vskipped 3 cm \hskip word", rb"\vskipped 3 cm \hskip word"),
        ):
            with self.subTest(data=data):
                got = hide_lengths(data)
                self.assertEqual(re.sub(rb"\\LimnLength\{[0-9a-f]+\}", b"", got), left)
                self.assertEqual(show_hidden(got), data)

    def test_blanks_without_end_behind_a_command_cost_one_pass(self):
        """A line of blanks behind a command that takes a length or a letter is read once, not once for each way to deal
        the blanks out among the places that may hold some."""
        blanks = b" " * 3000
        for command in (rb"\vskip", rb"\vskip-", rb"\vskip1pt plus", rb"\MakeShortVerb", rb"\lstMakeShortInline[a]"):
            with self.subTest(command=command), within_cpu(0.1):
                self.assertEqual(show_hidden(hide_lengths(command + blanks + b"word")), command + blanks + b"word")
                self.assertEqual(short_verb_characters([command + blanks + b"word"]), b"")

    def test_options_that_never_close_cost_one_pass(self):
        """An option list is looked for in the few hundred bytes behind its command, not in the rest of the line behind
        every one of them."""
        with within_cpu(0.5):
            self.assertEqual(short_verb_characters([rb"\lstMakeShortInline[" * 5000]), b"")
            self.assertEqual(verbatim_environments([rb"\newverbatim[" * 5000]), ())


class UnmarkedText(unittest.TestCase):
    """The names that are said for a piece of latexdiff's output."""

    def test_commands_and_listings_that_were_replaced_whole_are_named(self):
        """New words between the marks and old words in latexdiff's comments; not what has a mark inside, is no word of the
        page, or stands in a formula or a table, which every comparison's note speaks of."""
        for diff, want in (
            (r"\DIFaddbegin \hl{new words} \DIFaddend", ["\\hl"]),
            ("\\DIFdelbegin %DIFDELCMD < \\todo[inline]{old words}%%%\n\\DIFdelend", ["\\todo"]),
            (r"\DIFaddbegin \hl{new} \DIFadd{and} \hl{more} \DIFaddend", ["\\hl"]),
            (r"\DIFaddbegin \epigraph{A \emph{b} word}{Author} \DIFaddend", ["\\epigraph"]),
            (r"\DIFaddbeginFL \note{word} \DIFaddendFL", ["\\note"]),
            ("\\DIFaddbegin \\begin{code}\n\\x{word}\n\\end{code} \\DIFaddend", ["code"]),
            ("%DIFDELCMD < \\begin{code}%DIFDELCMD < \n%DIFDELCMD < old\n%DIFDELCMD < \\end{code}\n", ["code"]),
            (r"\DIFaddbegin %s{ab} \DIFaddend" % INLINE.decode(), ["\\verb"]),
            (r"\DIFaddbegin \section{\DIFadd{New words}} \DIFadd{text} \DIFaddend", []),
            (r"\DIFaddbegin \label{sec:word} \cite{word} \vspace{two} \DIFaddend", []),
            (r"\DIFaddbegin \begin{tabular}{ll} \hl{word} & b \end{tabular} $\mathrm{word}$ \DIFaddend", []),
            (r"same \hl{old words} here", []),
            (r"\DIFaddbegin \href{http://a.example}{\DIFadd{link}} \DIFaddend", []),
            (r"\DIFaddbegin \href{http://a.example}{\DIFadd{link}\DIFaddend } more", []),
            (r"\DIFaddbegin \foo{12} \DIFaddend", []),
        ):
            with self.subTest(diff=diff):
                self.assertEqual(unmarked_text(diff.encode(), [b"code"]), want)

    def test_the_words_of_a_deck_that_have_no_mark_are_named(self):
        """latexdiff replaces a command with slides in its call (\\only<2>) and the title of a slide or a block whole."""
        for diff, want in (
            (r"\DIFaddbegin \DIFadd{Same. }\only<2>{Then a word} \DIFaddend", ["\\only"]),
            (r"\DIFaddbegin \uncover<2->{word} \alert<+->{word} \DIFaddend", ["\\uncover", "\\alert"]),
            ("\\DIFaddbegin \\begin{frame}{A new title}\n\\DIFadd{Text}\\DIFaddend", ["\\begin{frame}"]),
            ("\\DIFaddbegin \\begin{frame}<1->[fragile]{A title}\n\\DIFaddend", ["\\begin{frame}"]),
            ("%DIFDELCMD < \\begin{block}<2->{Old title}\n%DIFDELCMD < %%%\n", ["\\begin{block}"]),
            ("\\DIFaddbegin \\begin{frame}[fragile]\n\\only<2>{\\DIFadd{word}}\\DIFaddend", []),
            ("\\DIFaddbegin \\begin{itemize}\n\\item<2-> \\DIFadd{word}\n\\end{itemize}\\DIFaddend", []),
        ):
            with self.subTest(diff=diff):
                self.assertEqual(unmarked_text(diff.encode(), [b"code"]), want)

    def test_a_torn_source_costs_one_pass(self):
        """Openers that never close, a repository's to write in any number, are read once and not once for each."""
        for piece in (
            "\\a{word",
            "\\begin{tabular}",
            "$",
            "\\a[",
            "\\a<",
            "\\begin{frame}{word",
            "{",
            "\\DIFaddbegin \\a{",
        ):
            with self.subTest(piece=piece), within_cpu(10):
                unmarked_text(("\\DIFaddbegin " + piece * 60000 + " \\DIFaddend").encode(), [b"code"])
