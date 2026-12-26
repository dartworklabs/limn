"""Reading a .bbl, the words of a page and a .bib (limn.pins.location.entry_parse): the two forms of a .bbl, where an
entry of a .bib ends, and that no text a manuscript can hold raises or takes time that grows faster than its length.

Run: uv run pytest -q src/limn/pins/location/tests/test_entry_parse.py
"""

import time
import unittest

from hypothesis import given, settings, strategies as st

from limn.pins.location.entry_parse import entry_key, entry_lines, printed_lines, read_bibliography, tokens
from limn.pins.location.entry_values import BiberKeys, BibtexKeys, EntryKey

KIM = EntryKey("Kim2024")


def joined(text, key="Kim2024"):
    """The text of one entry of a .bbl as it is compared."""
    found = read_bibliography(text)
    assert found is not None
    return found.entries[EntryKey(key)].text


class Tokens(unittest.TestCase):
    """The one form print and source are compared in."""

    def test_accents_ligatures_case_and_unicode_form_do_not_matter(self):
        """A font's ligature, a composed or a loose accent, and letters no decomposition takes apart."""
        for text in ("Eﬃcient Müller", "efficient Mu\u0308ller", "EFFICIENT M\u00a8uller"):
            with self.subTest(text=text):
                self.assertEqual(tokens(text), ["efficient", "muller"])
        self.assertEqual(tokens("Łukasik Østergaard"), ["lukasik", "ostergaard"])

    def test_hangul_is_compared_by_syllable(self):
        """Composed and decomposed Hangul are one text, and stay syllables."""
        self.assertEqual(tokens("한글"), tokens("\u1112\u1161\u11ab\u1100\u1173\u11af"))
        self.assertEqual(tokens("한글"), ["한글"])

    def test_a_year_is_parted_from_the_letter_behind_it(self):
        """biblatex prints 2024a for the year 2024."""
        self.assertEqual(tokens("2024a"), ["2024", "a"])


class ReadBibliography(unittest.TestCase):
    """The entries of a .bbl."""

    def test_bibitems_with_every_kind_of_label(self):
        """No label, natbib's label with braces and brackets in it, a key on the next line; each up to the next one."""
        text = (
            "\\begin{thebibliography}{3}\n\\bibitem{Plain}\nOne words.\n"
            "\\bibitem[{Kim and Lee(2024)}]{Kim2024}\nTwo {\\em words}.\n"
            "\\bibitem[Kim et~al.(2020)Kim, {[x]} Lee]%\n        {Long2020}\nThree words.\n"
            "\\end{thebibliography}\nafter\n"
        )
        found = read_bibliography(text)
        assert found is not None
        self.assertEqual(found.keys, BibtexKeys())
        self.assertEqual(list(found.entries), ["Plain", "Kim2024", "Long2020"])
        self.assertEqual(found.entries[EntryKey("Kim2024")].lines, (4, 5))
        self.assertIn("twowords", joined(text))
        self.assertNotIn("threewords", joined(text))
        self.assertNotIn("after", joined(text, "Long2020"))

    def test_tex_accents_and_commands_leave_the_words(self):
        """An accent joins its word in every way it is written, a known command prints nothing of its own."""
        for accent in ('M{\\"u}ller', 'M\\"uller', 'M\\"{u}ller', "M{\\u u}ller"):
            with self.subTest(accent=accent):
                text = "\\bibitem{Kim2024}\n%s \\newblock {\\em Energy}, \\url{x.org}.\n" % accent
                self.assertIn("muller", joined(text))
                found = read_bibliography(text)
                assert found is not None
                self.assertFalse(found.entries[KIM].macros)

    def test_a_letter_written_as_a_command_is_that_letter(self):
        """A letter no accent makes has a command of its own, which the page prints as the letter."""
        for name, printed in (("S{\\o}rensen", "Sørensen"), ("Stra{\\ss}e", "Straße"), ("{\\L}ukasik", "Łukasik")):
            with self.subTest(name=name):
                self.assertIn("".join(tokens(printed)), joined("\\bibitem{Kim2024}\n%s.\n" % name))

    def test_a_bibitem_that_cannot_be_read_is_left_out_and_the_others_stay(self):
        """One behind the end of the list, one whose brace closes nothing and one without a key are no entries."""
        for broken in (
            "\\end{thebibliography}\n\\bibitem{Late}\nafter\n",
            "\\bibitem}{Kim}\nThe {\\em {big}} one.\n",
            "\\bibitem{ }\nx\n",
        ):
            with self.subTest(broken=broken):
                found = read_bibliography("\\bibitem{Kim2024}\nTwo words.\n" + broken)
                assert found is not None
                self.assertEqual(list(found.entries), [KIM])

    def test_a_command_of_the_manuscript_is_marked(self):
        """What \\mycite prints is not in the .bbl, so the entry's words are not all known."""
        found = read_bibliography("\\bibitem{Kim2024}\n\\mygroup, Energy.\n")
        assert found is not None
        self.assertTrue(found.entries[KIM].macros)

    def test_biblatex_records(self):
        """The fields and names of a record, without its hashes, sort keys and unprinted fields."""
        text = (
            "% $ biblatex auxiliary file $\n\\entry{Kim2024}{article}{}\n"
            "  \\name{author}{1}{}{{{hash=0abc12}{family={Kim},given={Ada}}}}\n"
            "  \\strng{namehash}{feedface}\n  \\field{sortinit}{K}\n  \\field{abstract}{secret summary}\n"
            "  \\field{title}{Heat pumps}\n\\endentry\n"
        )
        found = read_bibliography(text)
        assert found is not None
        self.assertEqual(found.keys, BiberKeys())
        self.assertIn("heatpumps", joined(text))
        for hidden in ("0abc12", "feedface", "secret"):
            self.assertNotIn(hidden, joined(text))

    def test_a_key_with_two_texts_is_marked(self):
        """biblatex writes an entry once per sorted list. Where the texts differ, either may be the printed one."""
        entry = "\\entry{Kim2024}{article}{}\n\\field{title}{%s}\n\\endentry\n"
        same = read_bibliography("% $ biblatex $\n" + entry % "Heat" * 2)
        two = read_bibliography("% $ biblatex $\n" + entry % "Heat" + entry % "Cold")
        assert same is not None
        assert two is not None
        self.assertEqual((same.entries[KIM].macros, two.entries[KIM].macros), (False, True))

    def test_a_text_without_entries_is_no_bibliography(self):
        """An empty file, another file, entries cut off before their key, and more entries than are read."""
        for text in ("", "\\relax", "\\bibitem", "\\bibitem[a]{", "\\bibitem{}x", "\\bibitem{a}x\n" * 20_001):
            with self.subTest(text=text[:20]):
                self.assertIsNone(read_bibliography(text))


class EntryLines(unittest.TestCase):
    """Where an entry of a .bib stands."""

    def lines(self, text, key="Kim2024", keys=None):
        """The line ranges of key in text."""
        return entry_lines(text, EntryKey(key), keys or BibtexKeys())

    def test_braces_and_quotes_end_an_entry_where_bibtex_does(self):
        """An @, a closing brace in a quoted value, a quote in a braced one and a { behind a quote end nothing."""
        for value in ('"a } b" # {x}', '{a " b}', "{a@article{b, c}}", '"a {"} b"', "{{a}\n{b}}"):
            with self.subTest(value=value):
                text = "%% note\n@article{Kim2024,\n  title = %s,\n  year = 2024\n}\n@book{Next,\n}\n" % value
                end = 5 + value.count("\n")
                self.assertEqual(self.lines(text), [(2, end)])
                self.assertEqual(self.lines(text, "Next"), [(end + 1, end + 2)])

    def test_every_way_an_entry_is_opened(self):
        """Upper case, blanks and lines before the brace and the key, and round brackets."""
        for opening in ("@ARTICLE{Kim2024,", "@article {Kim2024 ,", "@article\n{\nKim2024,", "@article(Kim2024,"):
            with self.subTest(opening=opening):
                close = ")" if "(" in opening else "}"
                text = "\n%s year={(1)}\n%s\n" % (opening, close)
                self.assertEqual(self.lines(text), [(2, 3 + opening.count("\n"))])

    def test_blocks_that_are_no_entries_are_passed_over(self):
        """@string, @preamble and @comment hold no entry, whatever stands in them."""
        text = '@string{Kim2024 = "x"}\n@comment{@article{Kim2024,\n}}\n@preamble{"\\newcommand{\\x}{1}"}\n@article{Kim2024,\n}\n'
        self.assertEqual(self.lines(text), [(5, 6)])

    def test_keys_are_matched_as_the_program_does(self):
        """BibTeX ignores letter case, biber does not; a longer key is another key."""
        text = "@article{kim2024,\n}\n@article{Kim2024b,\n}\n"
        self.assertEqual(self.lines(text), [(1, 2)])
        self.assertEqual(self.lines(text, keys=BiberKeys()), [])

    def test_every_entry_of_the_key_is_answered(self):
        """Two of them are for the caller to refuse."""
        self.assertEqual(self.lines("@article{Kim2024,}\n@book{KIM2024,}\n"), [(1, 1), (2, 2)])

    def test_an_unbalanced_file_answers_for_what_stands_before(self):
        """An entry that never closes has no last line, and hides the rest."""
        self.assertEqual(self.lines("@book{a,}\n@article{Kim2024,\n title={x\n"), [])
        self.assertEqual(self.lines("@article{Kim2024,}\n@book{a, {\n"), [(1, 1)])

    def test_the_key_on_a_line(self):
        """The entry that starts on the line, its key there or below; none for another line, a block, or an entry that
        shares its first line."""
        lines = ["@article{Kim2024,", "}", "@string{a = 1}", "@book{", "Lee,", "} @misc{Late,", "}", "@a{b,}@c{d,}"]
        got = [entry_key(lines, n) for n in range(10)]
        self.assertEqual(got, [None, "Kim2024", None, None, "Lee", None, None, None, None, None])


class PrintedLines(unittest.TestCase):
    """The words of a page as lines of print."""

    def test_columns_labels_and_raised_words(self):
        """Two columns are two lines, a label far from its text is one with it and leaves no token, a raised word
        stays in its line."""
        words = [
            ((50.0, 100.0, 60.0, 110.0), "[1]"),
            ((90.0, 100.0, 120.0, 110.0), "Heat"),
            ((122.0, 96.0, 126.0, 103.0), "2"),
            ((300.0, 100.0, 330.0, 110.0), "Cold"),
        ]
        got = printed_lines(words)
        self.assertEqual([line.tokens for line in got], [("heat", "2"), ("cold",)])
        self.assertEqual(got[0].box, (50.0, 96.0, 126.0, 110.0))


HOSTILE = st.text(alphabet=st.sampled_from('\\{}[]()"@,=%~ \n\tab1é\u0301\u1112'), max_size=300)
FRAGMENTS = st.lists(
    st.sampled_from(
        ["\\bibitem", "[", "]", "{", "}", "a", "\n", "\\", "\\entry{a}", "\\endentry\n", "% $ biblatex\n", "@a{", '"']
    ),
    max_size=60,
).map("".join)


class AnyText(unittest.TestCase):
    """The .bbl and the .bib are the manuscript's: any text can stand in them."""

    @settings(max_examples=200, deadline=None)
    @given(HOSTILE | FRAGMENTS)
    def test_no_text_raises_and_lines_stay_in_the_file(self, text):
        """Every entry of a .bbl and every range of a .bib lies within the text's lines, first before last."""
        count = text.count("\n") + 1
        found = read_bibliography(text)
        for entry in found.entries.values() if found else ():
            self.assertTrue(1 <= entry.lines[0] <= entry.lines[1] <= count)
        for lo, hi in entry_lines(text, EntryKey("a"), BibtexKeys()):
            self.assertTrue(1 <= lo <= hi <= count)
            self.assertIn("@", text.split("\n")[lo - 1])

    def test_time_grows_with_length_alone(self):
        """2 MiB of what each pattern repeats on is read in seconds. Time that grew with the square would be hours."""
        size = 2 << 20
        started = time.perf_counter()
        for piece in ("\\bibitem[", "\\bibitem[\n", "\\bibitem{", "\\", "{", " ", "\n", "\u0301", "hash=", "\\a \t"):
            head = "\\bibitem{a}" if len(piece) < 3 else ""
            read_bibliography(head + piece * (size // len(piece)))
            read_bibliography("% $ biblatex\n\\entry{a}\n" + piece * (size // len(piece)) + "\n\\endentry")
        for piece in ("@", "@ ", "@a", "@a{", '@a{"', "@a(", "@a" + " " * 64, "@comment{", "}"):
            entry_lines(piece * (size // len(piece)), EntryKey("a"), BibtexKeys())
        for text in ("[", "[1]"):
            printed_lines([((float(i), 0.0, i + 1.0, 10.0), text) for i in range(50_000)])
            printed_lines([((0.0, float(i), 5.0, i + 9.0), text) for i in range(50_000)])
        self.assertLess(time.perf_counter() - started, 60)
