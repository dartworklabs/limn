"""Which entry a drag is on (limn.pins.location.entry_rules): over generated bibliographies whose entries share authors,
years and title words, a drag never answers an entry it is not on. The look-alikes with a case of their own follow.

Run: uv run pytest -q src/limn/pins/location/tests/test_entry_rules.py
"""

import unittest

from hypothesis import given, settings, strategies as st

from limn.pins.location.entry_parse import printed_lines, read_bibliography
from limn.pins.location.entry_rules import (
    entry_of,
    evidence,
    held,
    keyed_entry,
    picked_entry,
    printed_places,
)
from limn.pins.location.entry_values import EntryKey

AUTHORS = ("Ada Kim and Bora Lee", "Ada Kim", "J. Li", "José Müller, Ada Kim, and Bora Lee")
WORDS = ("thermal", "analysis", "of", "heat", "pumps", "cold", "climates", "part", "II", "erratum", "storage", "3")
YEARS = ("2023", "2024")
SIZE, PITCH, LETTER = 10.0, 12.0, 5.0


def bibitem(key, text):
    """One entry of a .bbl."""
    return "\\bibitem{%s}\n%s\n" % (key, text)


def bibliography(texts):
    """The bibliography of texts, keyed k0, k1 and so on."""
    found = read_bibliography("".join(bibitem("k%d" % at, text) for at, text in enumerate(texts)))
    assert found is not None
    return found


def set_lines(text, letters, cut):
    """text broken into lines of at most letters characters; with cut, a word that does not fit is hyphenated."""
    lines, line = [], ""
    for word in text.split():
        while len(line) + len(word) + 1 > letters:
            room = letters - len(line) - 2
            if cut and room >= 2 and len(word) - room >= 2 and word.isalpha():
                line, word = line + " " + word[:room] + "-", word[room:]
            elif not line:
                break
            lines.append(line.strip())
            line = ""
        line += " " + word
    return [*lines, line.strip()]


def typeset(texts, labelled, letters=34, cut=True, top=50.0):
    """The words of a page that prints texts as a list, and each line's owner as (middle height, index): numbered in the
    margin, or its first line hanging out."""
    words, owners, y = [], [], top
    for at, text in enumerate(texts):
        for n, line in enumerate(set_lines(text, letters, cut)):
            x = 70.0 if labelled or n else 50.0
            if labelled and not n:
                words.append(((50.0, y, 62.0, y + SIZE), "[%d]" % (at + 1)))
            for word in line.split():
                words.append(((x, y, x + LETTER * len(word) - 1, y + SIZE), word))
                x += LETTER * (len(word) + 1)
            owners.append((y + SIZE / 2, at))
            y += PITCH
    return printed_lines(words), owners


ENTRIES = st.lists(
    st.builds(
        lambda author, title, volume, pages, year: "%s. %s. Energy, %d:%d, %s." % (author, title, volume, pages, year),
        st.sampled_from(AUTHORS),
        st.lists(st.sampled_from(WORDS), min_size=1, max_size=9).map(" ".join),
        st.integers(1, 40),
        st.integers(1, 9999),
        st.sampled_from(YEARS),
    ),
    min_size=2,
    max_size=8,
)


class NeverAnotherEntry(unittest.TestCase):
    """A wrong entry would be edited in place of the right one."""

    @settings(max_examples=400, deadline=None)
    @given(ENTRIES, st.booleans(), st.booleans(), st.integers(20, 60), st.data())
    def test_a_drag_answers_the_entry_it_is_on_or_nothing(self, texts, labelled, cut, letters, data):
        """A rectangle over one to five lines, drawn loosely: the lines it holds are all of the entry it answers, but for
        lines without a word that tells anything."""
        lines, owners = typeset(texts, labelled, letters, cut)
        first = data.draw(st.integers(0, len(owners) - 1))
        last = data.draw(st.integers(first, min(first + 4, len(owners) - 1)))
        loose = st.floats(-PITCH, PITCH)
        y0 = owners[first][0] + data.draw(loose)
        y1 = max(y0, owners[last][0] + data.draw(loose))
        box = (data.draw(st.floats(40, 200)), y0, data.draw(st.floats(200, 400)), y1)
        got = picked_entry(lines, box, bibliography(texts))
        if got is None:
            return
        told = {(line.box[1] + line.box[3]) / 2 for line in held(lines, box) if evidence([line]).total}
        self.assertEqual({"k%d" % at for y, at in owners if y in told}, {got.key})

    @settings(max_examples=200, deadline=None)
    @given(ENTRIES, st.booleans(), st.data())
    def test_a_mark_stands_on_the_lines_of_its_entry(self, texts, labelled, data):
        """After a rebuild every place answered for an entry covers lines of that entry alone."""
        lines, owners = typeset(texts, labelled)
        at = data.draw(st.integers(0, len(texts) - 1))
        found = bibliography(texts)
        entry = found.entries[EntryKey("k%d" % at)]
        for _x0, y0, _x1, y1 in printed_places(lines, entry, found):
            self.assertEqual({who for y, who in owners if y0 < y < y1}, {at})


class Decides(unittest.TestCase):
    """What is answered and what is left open."""

    def key(self, texts, box=None, labelled=True, first=0, last=None):
        """The key a drag over lines first..last of the list, or box, answers."""
        lines, owners = typeset(texts, labelled)
        last = len(owners) - 1 if last is None else last
        box = box or (40.0, owners[first][0] - 5, 400.0, owners[last][0] + 5)
        got = picked_entry(lines, box, bibliography(texts))
        return got and got.key

    def test_an_entry_dragged_whole_is_answered_among_look_alikes(self):
        """Same authors and year, titles one word apart."""
        texts = [
            "Ada Kim and Bora Lee. Thermal analysis of heat pumps. Energy, 112:4310, 2024.",
            "Ada Kim and Bora Lee. Thermal analysis of heat pumps erratum. Energy, 113:5775, 2024.",
        ]
        rows = len(set_lines(texts[0], 34, True))
        self.assertEqual(self.key(texts, last=rows - 1), "k0")
        self.assertEqual(self.key(texts, first=rows), "k1")

    def test_one_word_answers_by_its_line_and_what_both_hold_does_not(self):
        """A drag inside one word is weighed with the rest of the line; a line two entries print alike tells nothing."""
        texts = ["Ada Kim and Bora Lee. Heat storage review.", "Ada Kim and Bora Lee. Refrigerant leak detection."]
        _lines, owners = typeset(texts, True)
        self.assertEqual(self.key(texts, box=(80.0, owners[-1][0] - 1, 84.0, owners[-1][0] + 1)), "k1")
        self.assertIsNone(self.key(["Ada Kim. Heat pumps.", "Ada Kim. Heat pumps."], last=0))

    def test_the_end_of_an_entry_and_the_next_one_are_two(self):
        """The next entry has a field no style prints that holds the words of the line above it: only its label tells
        that it starts there."""
        texts = ["J. Li. A review of heat pumps in cold climates.", "Ada Kim. Storage tanks."]
        entries = bibliography([texts[0], texts[1] + " Keywords: climates, cold."])
        lines, owners = typeset(texts, True)
        above, own = owners[-2][0], owners[-1][0]
        self.assertIsNone(picked_entry(lines, (40.0, above, 400.0, own), entries))
        got = picked_entry(lines, (40.0, own - 1, 400.0, own + 1), entries)
        self.assertEqual(got and got.key, "k1")

    def test_a_footer_dragged_with_a_long_entry_leaves_it_open(self):
        """The footer's one word is little beside the entry's hundred letters, but the entry does not hold that line."""
        text = (
            "Ada Kim and Bora Lee. Thermal analysis of heat pumps with borehole storage under intermittent operation "
            "in cold climates and humid climates. Energy, 112:4310, 2024."
        )
        lines, owners = typeset([text], True)
        end = owners[-1][0]
        page = [*lines, *printed_lines([((120.0, end + 15, 170.0, end + 25), "Manuscript")])]
        entries = bibliography([text, "J. Li. Leak detection. Energy, 9:77, 2023."])
        got = picked_entry(page, (40.0, 45.0, 400.0, end + 5), entries)
        self.assertEqual(got and got.key, "k0")
        self.assertIsNone(picked_entry(page, (40.0, 45.0, 400.0, end + 30), entries))

    def test_an_entry_of_one_line_and_the_next_are_two(self):
        """Both start at one edge, and the second holds every word of the first: its indented lines tell it starts there."""
        texts = ["J. Li. Thermal. Energy, 2023.", "Ada Kim and Bora Lee. Thermal thermal. Energy, 2023."]
        self.assertIsNone(self.key(texts, labelled=False, last=1))
        self.assertEqual(self.key(texts, labelled=False, first=1), "k1")

    def test_a_box_beside_the_short_first_line_of_an_entry_holds_it(self):
        """Drawn past the end of the line that starts the second entry, the box still holds two entries."""
        texts = ["Ada Kim and Bora Lee. Analysis of energy.", "Bora Lee. Analysis of energy."]
        lines, owners = typeset(texts, False, letters=18, cut=False)
        box = (112.0, owners[1][0], 400.0, owners[-1][0])
        self.assertIsNone(picked_entry(lines, box, bibliography(texts)))

    def test_numbers_alone_are_not_enough(self):
        """A year, a page number and a volume name no entry."""
        lines, _owners = typeset(["2024."], False)
        self.assertIsNone(entry_of(evidence(lines), bibliography(["Ada Kim, 2024.", "Bora Lee, 2023."])))

    def test_an_entry_of_unknown_macros_leaves_a_near_text_open(self):
        """\\grp may print the words that entry lacks, so the look-alike is not certain. A text it holds nothing of is."""
        texts = ["Ada Kim. Heat storage of buildings.", "\\grp. Heat storage of buildings in borehole fields."]
        self.assertIsNone(self.key(texts, last=len(set_lines(texts[0], 34, True)) - 1))
        texts[1] = "\\grp. Refrigerant leak detection."
        self.assertEqual(self.key(texts, last=len(set_lines(texts[0], 34, True)) - 1), "k0")

    def test_keys_that_differ_in_case_alone_name_no_entry(self):
        """BibTeX would have taken them for one."""
        found = read_bibliography(bibitem("Kim", "one") + bibitem("kim", "two") + bibitem("Lee", "three"))
        assert found is not None
        self.assertIsNone(keyed_entry(found, EntryKey("Kim")))
        lee = keyed_entry(found, EntryKey("LEE"))
        self.assertEqual(lee and lee.key, "Lee")

    def test_biber_keys_that_differ_in_case_are_two_entries(self):
        """biber compares the keys letter for letter, so each names its own entry and a third spelling none."""
        record = "\\entry{%s}{article}{}\n\\field{title}{%s}\n\\endentry\n"
        found = read_bibliography("% $ biblatex auxiliary file $\n" + record % ("Kim", "one") + record % ("kim", "two"))
        assert found is not None
        for key, want in (("Kim", "Kim"), ("kim", "kim"), ("KIM", None)):
            entry = keyed_entry(found, EntryKey(key))
            self.assertEqual(entry and entry.key, want)

    def test_a_mark_over_two_columns_is_two_places(self):
        """An entry that goes on at the top of the next column has a box in each."""
        texts = [
            "Ada Kim and Bora Lee. Thermal analysis of refrigerant heat pumps in arid regions of the northern hemisphere. Energy and Buildings, 2024."
        ]
        rows = set_lines(texts[0], 34, True)
        words = []
        for n, row in enumerate(rows):
            x, y = (70.0, 700.0 + PITCH * n) if n < 2 else (330.0, 50.0 + PITCH * (n - 2))
            for word in row.split():
                words.append(((x, y, x + LETTER * len(word) - 1, y + SIZE), word))
                x += LETTER * (len(word) + 1)
        found = bibliography(texts)
        places = printed_places(printed_lines(words), found.entries[EntryKey("k0")], found)
        self.assertEqual(sorted((round(x0), round(y0)) for x0, y0, _x1, _y1 in places), [(70, 700), (330, 50)])
