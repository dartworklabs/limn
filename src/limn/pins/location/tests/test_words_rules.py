"""Where the words of a range are after an edit (limn.pins.location.words_rules): which words are sure, held against every
longest common subsequence written out one by one, and what a range of lines is carried by."""

import time
import unittest
from itertools import combinations

from hypothesis import given, strategies as st

from limn.pins.location.words_rules import LineText, SureStretch, WordText, sure_words
from limn.platform.text import SourceLine

from helpers_cpu import cpu_budget


def every_longest(old, new):
    """Every longest common subsequence of the two, each as the pairs of places it keeps: the slow definition."""
    for size in range(min(len(old), len(new)), -1, -1):
        found = [
            dict(zip(there, here, strict=True))
            for there in combinations(range(len(old)), size)
            for here in combinations(range(len(new)), size)
            if all(old[i] == new[j] for i, j in zip(there, here, strict=True))
        ]
        if found:
            return found
    return [{}]


def carried(old, new, first, last):
    """SureStretch.carried for lines first..last (from 0) of old, as plain numbers."""
    stretch = SureStretch([LineText(line) for line in old], [LineText(line) for line in new])
    return stretch.carried(SourceLine(first), SourceLine(last))


class SureWords(unittest.TestCase):
    """sure_words: the one place a word can be, over all the ways to line two texts up."""

    @given(st.lists(st.sampled_from("abc"), max_size=6), st.lists(st.sampled_from("abc"), max_size=6))
    def test_a_word_is_sure_when_every_longest_subsequence_puts_it_in_one_place(self, old, new):
        """The pairs alone at their rank are, word by word, what writing out every longest common subsequence says."""
        ways = every_longest(old, new)
        places = [{way.get(i) for way in ways} for i in range(len(old))]
        expected = [next(iter(at)) if len(at) == 1 else None for at in places]
        self.assertEqual(sure_words([WordText(w) for w in old], [WordText(w) for w in new]), expected)

    def test_a_word_beside_its_copy_is_sure_of_nothing(self):
        """Either of the two may be the one that was there; the word before them is not in doubt."""
        self.assertEqual(sure_words([WordText("a"), WordText("b")], [WordText(w) for w in "abb"]), [0, None])


class Carried(unittest.TestCase):
    """SureStretch.carried: the lines that hold a range's sure words, and None when a neighbour may be meant."""

    def test_a_reworded_line_is_carried_past_a_line_that_arrived(self):
        """The words say which of the two new lines the old one is, though the line count changed."""
        old = ["Насосы переносят тепло из холодного источника."]
        new = ["Котлы сжигают газ.", "Насосы переносят тепло из очень холодного источника."]
        self.assertEqual(carried(old, new, 0, 0), (1, 1))

    def test_rows_that_swap_their_figures_carry_nothing(self):
        """Two rows alike but for the name, and the names gone: no word tells which row is which."""
        old = ["Oak & panel & 12 & 30", "Elm & panel & 14 & 31"]
        new = ["Ash & panel & 14 & 31", "Fir & panel & 12 & 30"]
        self.assertIsNone(carried(old, new, 0, 0))

    def test_a_line_written_anew_is_not_carried(self):
        """A few words that every text has are no proof that this is the pinned text."""
        old = ["The pump carries heat from the river to the house in winter."]
        new = ["The boiler burns gas and the owner pays for it in spring."]
        self.assertIsNone(carried(old, new, 0, 0))

    def test_a_line_that_says_nothing_needs_a_neighbour_that_stayed(self):
        """The end of a proof is every proof's end: the reworded line above it tells which one it is, and without one it
        is lost."""
        old = ["Hence the bound holds for all n.", "\\end{proof}"]
        self.assertEqual(carried(old, ["Hence the bound holds for every n.", "\\end{proof}"], 1, 1), (1, 1))
        new = ["Boilers burn gas.", "\\end{proof}", "Wind drives turbines."]
        self.assertIsNone(carried([*old, "Solar panels are black."], new, 1, 1))

    def test_a_short_title_written_out_or_in_other_letters_is_carried(self):
        """A title of two words keeps both in a longer one, between neighbours that stayed; capitals say nothing. The tag
        that names it for a link holds its words and is not it."""
        old = ["Linear Maps"]
        self.assertEqual(carried(old, ["Linear maps"], 0, 0), (0, 0))
        self.assertEqual(carried(old, ["An introduction to linear maps"], 0, 0), (0, 0))
        self.assertIsNone(carried(old, ['<a id="linear-maps"></a>', "Matrices"], 0, 0))

    def test_a_line_split_over_two_is_carried_to_both(self):
        """Each half holds its own share of the words."""
        old = ["Heat pumps carry heat from a cold source to a warm room."]
        self.assertEqual(carried(old, ["Heat pumps carry heat", "from a cold source to a warm room."], 0, 0), (0, 1))

    def test_a_neighbour_written_alike_that_arrives_is_not_taken_for_a_half(self):
        """Both new lines hold words the old line says once: one of them is another sentence."""
        old = ["Winter heating demand rose"]
        self.assertIsNone(carried(old, ["Winter heating demand increased", "Summer heating demand rose"], 0, 0))

    def test_a_long_line_is_read_once_through(self):
        """A line of a hundred thousand characters - data pasted into the manuscript - in which every other sign opens
        what nothing closes, or every word is a label: it is read under the pin lock, so in the time its length takes."""
        for piece in ("a[", "\\input[", "\\label{a} b ", "<a =", "\\begin{"):
            line = "<a " + "=" * 50_000 + piece * (50_000 // len(piece))
            with self.subTest(piece):
                started = time.process_time()
                SureStretch([LineText(line)], [LineText("a")])
                self.assertLess(time.process_time() - started, cpu_budget(1.0))


if __name__ == "__main__":
    unittest.main()
