"""Which row of a table each row became when its values were drawn anew (limn.pins.location.rows_rules), held against
tables whose rows carry their identity: no pair is ever another row, and the rows a save only took away or only brought
are all told (docs/adr/0127-a-row-is-told-by-its-name.md)."""

import random
import time
import unittest
from dataclasses import dataclass

from hypothesis import given, settings, strategies as st

from limn.pins.location.position import line_diff
from limn.pins.location.rows_rules import cells_of, frame_of, same_rows
from limn.pins.location.words_rules import LineText
from limn.platform.text import SourceLine

from helpers_cpu import cpu_budget

WORDS = [
    "Seoul",
    "Busan",
    "Daegu",
    "Jeju",
    "Sydney",
    "Pohang",
    "Cairo",
    "Suwon",
    "Nagoya",
    "Lyon",
    "Porto",
    "Turin",
    "Oslo",
    "Quito",
    "Lagos",
    "Delhi",
]
KINDS = ["steel", "brick", "glass", "timber"]
# How a manuscript writes a row, and what stands around the rows without being one.
SYNTAX = {
    "latex": ("  {} \\\\", " & ", ["\\begin{tabular}{lrr}", "\\toprule"], ["\\bottomrule", "\\end{tabular}"]),
    "markdown": ("| {} |", " | ", ["| Site | Load | Area |", "|---|---|---|"], []),
    "typst": ("  [{}],", "], [", ["#table(", "  columns: 3,"], [")"]),
}
# The values of a column, each made from a number that is drawn anew whenever the table is computed again.
VALUES = {
    "decimal": lambda n: "%.1f" % (n / 10),
    "integer": lambda n: str(n),
    "spread": lambda n: "$%.2f \\pm 0.10$" % (n / 7),
    "unit": lambda n: "%d kW" % n,
    "size": lambda n: "%dM" % n,
    "kind": lambda n: KINDS[n % len(KINDS)],
}


def names_of(rng, how, count):
    """count names, no two the same: a word each, a number behind one word, or two words, each of which another name
    has too."""
    words = rng.sample(WORDS, len(WORDS))
    if how == "word":
        return [(word,) for word in words[:count]]
    if how == "number":
        return [("Case %d" % n,) for n in rng.sample(range(1, 40), count)]
    one, other, *rest = [(a, b) for b in words[2:9] for a in words[:2]]
    return [one, other, *rng.sample(rest, count - 2)]


@dataclass(frozen=True)
class Saved:
    """One save of a manuscript with a table in it: the lines before and now, and where each row before is now."""

    before: list[str]
    now: list[str]
    rows: dict[int, int | None]


def saved(rng, syntax, how, columns, first, gone, brought, drawn):
    """A table of 3 to 9 rows named as how says (names_of), first columns before the name and the rest behind it, whose
    every value is drawn anew while its rows change places at will, gone of them leave and brought ones come. drawn makes
    the number behind a value, 0 for the table before and 1 for the one now."""
    count = rng.randint(3, 9)
    names = names_of(rng, how, count + brought)
    row, between, above, below = SYNTAX[syntax]

    def written(name, run):
        """The row of that name with values drawn now."""
        cells = [VALUES[column](drawn(rng, run)) for column in columns]
        return row.format(between.join([*cells[:first], *name, *cells[first:]]))

    old = names[:count]
    new = rng.sample(old, count - min(gone, count - 1)) + names[count:]
    rng.shuffle(new)
    head = ["The table lists the sites of the study.", *rng.choice([[""], []]), *above]
    tail = [*below, *rng.choice([[""], []]), "The sites were chosen by hand."]
    before, now = ([*head, *(written(name, run) for name in rows), *tail] for run, rows in enumerate((old, new)))
    places = {len(head) + i: len(head) + new.index(name) if name in new else None for i, name in enumerate(old)}
    return Saved(before, now, places)


def any_number(rng, run):
    """A small number, now and then one the table before had as well."""
    return rng.randint(1, 30)


def another_number(rng, run):
    """A number that the other table holds nowhere: an even one before, an odd one now."""
    return 2 * rng.randint(1, 30) + run


def told(before, now):
    """same_rows of the two texts, given the lines a diff of them is certain of."""
    diff = line_diff(before, now)
    sure = {SourceLine(i): SourceLine(j) for i in diff.certain if (j := diff.pairs[i]) is not None}
    return same_rows([LineText(line) for line in before], [LineText(line) for line in now], sure)


SEEDS = st.integers(0, 2**32)
TABLES = st.sampled_from(sorted(SYNTAX)), st.sampled_from(["word", "number", "pair"])


class Tables(unittest.TestCase):
    """A table that is computed again while its rows move, leave and come."""

    @settings(max_examples=400, deadline=None)
    @given(SEEDS, *TABLES, st.lists(st.sampled_from(sorted(VALUES)), min_size=1, max_size=4), st.data())
    def test_no_row_is_taken_for_another(self, seed, syntax, how, columns, data):
        """Whatever the other columns hold, wherever the name stands among them, and however many rows leave and come in
        that save: a row that is told is itself, one told gone is not there, and what is only heard of a row that starts
        with its name is true too. A name of two cells starts its row."""
        first = 0 if how == "pair" else data.draw(st.integers(0, len(columns)))
        gone, brought = data.draw(st.integers(0, 6)), data.draw(st.integers(0, 5))
        save = saved(random.Random(seed), syntax, how, columns, first, gone, brought, any_number)
        found = told(save.before, save.now)
        heard = {**found.lines, **dict.fromkeys(found.gone), **(found.perhaps if first == 0 else {})}
        for i, j in heard.items():
            if i in save.rows:
                self.assertEqual(j, save.rows[i], (save.before[i], save.now))

    @settings(max_examples=400, deadline=None)
    @given(SEEDS, *TABLES, st.lists(st.sampled_from(sorted({*VALUES} - {"kind"})), min_size=1, max_size=4), st.data())
    def test_every_row_is_told_when_rows_only_left_or_only_came(self, seed, syntax, how, columns, data):
        """All values new, the rows in any order: each row that is still there is told and each other is told gone, when
        the save took rows away or brought some and did not do both. No column but the name says what it said before, as
        words drawn from a few may do; such a column can look like the name."""
        first = 0 if how == "pair" else data.draw(st.integers(0, len(columns)))
        gone, brought = data.draw(st.sampled_from([(0, 0), (1, 0), (4, 0), (0, 1), (0, 5)]))
        save = saved(random.Random(seed), syntax, how, columns, first, gone, brought, another_number)
        found = told(save.before, save.now)
        for i, j in save.rows.items():
            self.assertEqual(found.lines.get(i), j, (save.before[i], save.now))
            self.assertEqual(i in found.gone, j is None)


class Rows(unittest.TestCase):
    """What names a row, one case each."""

    def assert_told(self, before, now, expected):
        """same_rows of the two tables, each between two lines that stay, by the place of the row in them."""
        texts = (["The sites are these.", *rows, "They were chosen by hand."] for rows in (before, now))
        self.assertEqual({i - 1: j - 1 for i, j in told(*texts).lines.items()}, expected)

    def test_a_row_of_another_name_is_not_the_row_that_stood_there(self):
        """One row stands for another and all that both say is what every such row says."""
        self.assert_told(["Seoul & heat pump & 1.4 \\\\"], ["Daegu & heat pump & 7.5 \\\\"], {})
        self.assert_told(["heat pump & Seoul & 1.4 \\\\"], ["heat pump & Daegu & 7.5 \\\\"], {})

    def test_a_kind_drawn_anew_does_not_take_a_row_from_its_name(self):
        """Three kinds of three rows change hands with the values: they say one thing and the names another, so no row
        is told by either, not the first by its kind."""
        before = ["Seoul & steel & 1 \\\\", "Busan & brick & 2 \\\\", "Daegu & glass & 3 \\\\"]
        now = ["Seoul & brick & 4 \\\\", "Busan & steel & 5 \\\\", "Daegu & glass & 6 \\\\"]
        self.assert_told(before, now, {2: 2})

    def test_half_a_name_that_no_other_row_nearby_has_is_no_name(self):
        """Names of two cells, and a row that did not change below: above it the first cell of one row is in one line
        only, but not in the whole table. The table says that row is gone, and it is not the line with half its name."""
        before = ["Daegu & Busan & 1 \\\\", "Sydney & Busan & 2 \\\\", "Daegu & Suwon & 3 \\\\"]
        self.assert_told(before, ["Sydney & Turin & 4 \\\\", before[2]], {})

    def test_a_row_that_went_to_another_table_is_told_by_all_its_words(self):
        """Two tables with a blank line between them exchange a row each. A row is told when every word in it came
        along, and not when only its name did: the other table may have had a row of that name to come."""
        before = [
            "Oslo & steel & 1 \\\\",
            "Seoul & brick & 2 \\\\",
            "",
            "Busan & glass & 3 \\\\",
            "Lyon & steel & 4 \\\\",
        ]
        now = [before[0], "Busan & glass & 5 \\\\", "", "Seoul & brick & 6 \\\\", before[4]]
        self.assert_told(before, now, {1: 3, 3: 1})
        now[3] = "Seoul & timber & 6 \\\\"
        self.assert_told(before, now, {3: 1})

    def test_a_name_written_once_for_several_rows_is_theirs_too(self):
        """Rows under a name that only the first of them writes are told by it and their second cell."""
        before = ["Seoul & day & 1 \\\\", " & night & 2 \\\\", "Busan & day & 3 \\\\", " & night & 4 \\\\"]
        now = ["Busan & day & 7 \\\\", " & night & 8 \\\\", "Seoul & day & 5 \\\\", " & night & 6 \\\\"]
        self.assert_told(before, now, {0: 2, 1: 3, 2: 0, 3: 1})

    def test_the_best_value_in_bold_belongs_to_no_name(self):
        """Bold, an underline and a colour move from one row to another, also onto the name's own number."""
        before = ["\\textbf{Case 1} & \\textbf{9.1} \\\\", "Case 2 & \\underline{8.0} \\\\"]
        now = ["\\textbf{Case 2} & {\\bf 9.7} \\\\", "Case 1 & \\cellcolor{red!20} 8.8 \\\\"]
        self.assert_told(
            before[1:] * 1 + ["Case 3 & 1.0 \\\\"], ["Case 3 & 2.0 \\\\", "Case 2 & \\textbf{4.0} \\\\"], {0: 1, 1: 0}
        )
        self.assertEqual(frame_of(LineText(before[0].split(" & ")[1])), frame_of(LineText("9.1 \\\\")))
        self.assertNotEqual(frame_of(LineText(now[0])), frame_of(LineText(now[1])))

    def test_rows_of_bare_numbers_are_told_in_their_order_only(self):
        """The first column of a table of measurements names its rows while it stands in its order; numbers in another
        order are values that happen to be the same."""
        before = ["%d & %.1f \\\\" % row for row in ((10, 1.1), (20, 2.2), (30, 3.3), (40, 4.4))]
        now = ["%d & %.1f \\\\" % row for row in ((10, 5.1), (30, 6.2), (40, 7.3))]
        self.assert_told(before, now, {0: 0, 2: 1, 3: 2})
        self.assert_told(before, ["%d & %.1f \\\\" % row for row in ((30, 5.1), (10, 6.2), (40, 7.3))], {})

    def test_a_line_of_text_is_told_by_all_it_says_but_its_values(self):
        """A sentence whose number is new is itself, as long as no other line there says the same."""
        before = ["The load was 47.5 kW in winter.", "The load was 12.0 kW in summer."]
        now = ["The load was 11.3 kW in summer.", "The load was 48.1 kW in winter."]
        self.assert_told(before, now, {0: 1, 1: 0})
        same = ["The load was %d kW." % load for load in (4, 5)]
        self.assert_told(same, ["The load was 6 kW."], {})


class Texts(unittest.TestCase):
    """Cells and frames, as the three languages write them."""

    def test_cells(self):
        """A row is parted where its language parts it; a sentence and an escaped mark part nothing."""
        rows = {
            "  Seoul & 3.4 \\\\ \\hline": ["Seoul ", " 3.4 "],
            "| Seoul | 3.4 |": [" Seoul ", " 3.4 "],
            "  [Seoul], [3.4],": ["Seoul", "3.4"],
            "Seoul \\& Busan had 3.4 kW.": [],
            "The load was 3.4 kW.": [],
        }
        for line, cells in rows.items():
            with self.subTest(line=line):
                self.assertEqual(list(cells_of(LineText(line))), cells)

    def test_a_number_in_a_name_is_no_value(self):
        """What a new computation leaves alone stays in the frame: numbers of a name, a date, a label, a version."""
        for name in ("ResNet-50", "fig1", "2024-05-01", "tab:3", "v1.2", "3rd"):
            with self.subTest(name=name):
                self.assertEqual(frame_of(LineText(name)).values, ())
        self.assertEqual(frame_of(LineText("$-3.4 \\pm 0.2$ and 1,200")).values, ("-3.4", "0.2", "1,200"))


class Cost(unittest.TestCase):
    """The pin lock is held meanwhile."""

    def test_a_long_manuscript_is_read_at_once(self):
        """One line changes in each of six thousand paragraphs: what every place needs is read once."""
        before = [line for n in range(6000) for line in ("Paragraph %d opens here." % n, "It cost %d won." % n, "")]
        now = [line.replace("won", "euro") if n % 2 else line for n, line in enumerate(before)]
        sure = {SourceLine(n): SourceLine(n) for n, line in enumerate(before) if line and line == now[n]}
        texts = [LineText(line) for line in before], [LineText(line) for line in now]
        started = time.process_time()
        self.assertEqual(len(same_rows(*texts, sure).lines), 0)
        self.assertLess(time.process_time() - started, cpu_budget(1.0))


if __name__ == "__main__":
    unittest.main()
