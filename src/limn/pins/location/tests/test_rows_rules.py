"""Which row of a table each row became when its values were drawn anew (limn.pins.location.rows_rules), held against
tables whose rows carry their identity: no pair is ever another row, and the rows a save only took away or only brought
are all told (docs/adr/0127-a-row-is-told-by-its-name.md)."""

import random
import time
import unittest
from dataclasses import dataclass

from hypothesis import given, settings, strategies as st

from limn.pins.location.cells_rules import frame_of
from limn.pins.location.line_diff import line_diff
from limn.pins.location.rows_rules import same_rows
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
LABELS = ["Load", "Area", "Cost", "Mass"]
# How a manuscript writes a row, and what stands around the rows without being one.
SYNTAX = {
    "latex": ("  {} \\\\", " & ", ["\\begin{tabular}{lrr}", "\\toprule"], ["\\bottomrule", "\\end{tabular}"]),
    "markdown": ("| {} |", " | ", [], []),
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


def saved(rng, syntax, how, columns, first, gone, brought, drawn, *, counted=False, moved=0):
    """A table of 3 to 9 rows named as how says (names_of), first columns before the name and the rest behind it, whose
    every value is drawn anew while its rows change places at will, gone of them leave and brought ones come. drawn makes
    the number behind a value, 0 for the table before and 1 for the one now. counted numbers the rows in front, before and
    now, and moved takes a column of values away (-1) or brings one (1)."""
    count = rng.randint(3, 9)
    names = names_of(rng, how, count + brought)
    row, between, above, below = SYNTAX[syntax]
    place = rng.randrange(len(columns))
    drawn_now = [*columns[:place], *(["integer"] if moved > 0 else []), *columns[place + (moved < 0) :]]
    labels = [LABELS[c] for c in range(len(columns))]
    labels_now = [*labels[:place], *(["Year"] if moved > 0 else []), *labels[place + (moved < 0) :]]
    named_at = first, first + moved if place < first else first

    def line(number, cells, name, run):
        """A row of the table before or of the one now."""
        at = named_at[run]
        return row.format(between.join([*[number] * counted, *cells[:at], *name, *cells[at:]]))

    def table(rows, run):
        """The lines of the rows of these names with values drawn now, and the head above them."""
        head = line("No.", (labels, labels_now)[run], ("Site", "Room")[: len(names[0])], run)
        rule = ["|" + "---|" * (head.count("|") - 1)] if syntax == "markdown" else []
        cells = ([VALUES[column](drawn(rng, run)) for column in (columns, drawn_now)[run]] for _ in rows)
        return [head, *rule][: None if has_head else 0], [
            line(str(at + 1), drawn_cells, name, run)
            for at, (name, drawn_cells) in enumerate(zip(rows, cells, strict=True))
        ]

    old = names[:count]
    new = rng.sample(old, count - min(gone, count - 1)) + names[count:]
    rng.shuffle(new)
    has_head = syntax == "markdown" or rng.random() < 0.5
    start = ["The table lists the sites of the study.", *rng.choice([[""], []]), *above]
    end = [*below, *rng.choice([[""], []]), "The sites were chosen by hand."]
    (head, rows), (head_now, rows_now) = table(old, 0), table(new, 1)
    top = len(start) + len(head)
    places = {top + i: top + new.index(name) if name in new else None for i, name in enumerate(old)}
    return Saved([*start, *head, *rows, *end], [*start, *head_now, *rows_now, *end], places)


def any_number(rng, run):
    """A small number, now and then one the table before had as well."""
    return rng.randint(1, 30)


def another_number(rng, run):
    """A number that the other table holds nowhere: an even one before, an odd one now."""
    return 2 * rng.randint(1, 30) + run


def saved_by_chance(rng):
    """A small table saved with new values, in which much is the same by chance: names of one word, or of one or two words
    and a number, that share their words; kinds that a name could be; numbers from one to four. A column may come or go.
    The names of a table in which their first cells are enough are those cells, and no such table is made; in the others
    the words differ and a name is still there. No word of a name stands in another column when one came or went."""
    how = rng.choice(["word", "pair", "triple"])
    several = [(kind,) for kind in KINDS[:2]] if how == "pair" else [(a, b) for a in WORDS[:2] for b in KINDS[:2]]
    pool = [(word,) for word in KINDS] if how == "word" else [(*words, str(n)) for words in several for n in (1, 2, 3)]
    moved = rng.choice([0, 0, -1, 1])
    kinds = WORDS[:3] if how == "word" and moved else KINDS[1:]
    drawn = {"kind": lambda: rng.choice(kinds), "small": lambda: rng.randint(1, 4), "unit": lambda: rng.randint(5, 60)}
    columns = [rng.choice(sorted(drawn)) for _ in range(rng.randint(2, 3))]
    columns_now = columns[: moved or None] if moved < 0 else [*["small"] * moved, *columns]

    def is_apart(names):
        """Whether the first cells of these names tell them apart without the last."""
        return any(len({name[:size] for name in names}) == len(names) for size in range(1, len(names[0])))

    while True:
        rng.shuffle(pool)
        count = rng.randint(2, min(6, len(pool)))
        old, new = pool[:count], [*rng.sample(pool[:count], rng.randint(1, count)), *pool[count:][: rng.randint(0, 2)]]
        rng.shuffle(new)
        words = {name[:-1] for name in (*old, *new)}
        if how == "word" or (len(words) > 1 and not (is_apart(old) and is_apart(new))):
            break
    texts = [
        [
            "The sites:",
            *(" & ".join([*name, *(str(drawn[c]()) for c in cells)]) + " \\\\" for name in names),
            "By hand.",
        ]
        for names, cells in ((old, columns), (new, columns_now))
    ]
    return Saved(*texts, {i: 1 + new.index(name) if name in new else None for i, name in enumerate(old, 1)})


def told(before, now):
    """same_rows of the two texts, given the lines a diff of them is certain of."""
    diff = line_diff(before, now)
    sure = {SourceLine(i): SourceLine(j) for i in diff.certain if (j := diff.pairs[i]) is not None}
    return same_rows([LineText(line) for line in before], [LineText(line) for line in now], sure)


def rows_told(before, now):
    """Which row each row of these became, by same_rows, when they stand between two lines that stay."""
    texts = (["The sites are these.", *rows, "They were chosen by hand."] for rows in (before, now))
    return {i - 1: j - 1 for i, j in told(*texts).lines.items()}


SEEDS = st.integers(0, 2**32)
TABLES = st.sampled_from(sorted(SYNTAX)), st.sampled_from(["word", "number", "pair"]), st.booleans()


class Tables(unittest.TestCase):
    """A table that is computed again while its rows move, leave and come."""

    @settings(max_examples=400, deadline=None)
    @given(SEEDS, *TABLES, st.lists(st.sampled_from(sorted(VALUES)), min_size=1, max_size=4), st.data())
    def test_no_row_is_taken_for_another(self, seed, syntax, how, counted, columns, data):
        """Whatever the other columns hold, wherever the name stands among them, whether the rows are counted, a column
        comes or goes, and however many rows leave and come in that save: a row that is told is itself, one told gone is
        not there, and what is only heard of a row that starts with its name is true too. A name of two cells starts its
        row, or stands behind its count."""
        first = 0 if how == "pair" else data.draw(st.integers(0, len(columns)))
        gone, brought = data.draw(st.integers(0, 6)), data.draw(st.integers(0, 5))
        others = {"counted": counted, "moved": data.draw(st.integers(-1 if len(columns) > 1 else 0, 1))}
        save = saved(random.Random(seed), syntax, how, columns, first, gone, brought, any_number, **others)
        found = told(save.before, save.now)
        heard = {**found.lines, **dict.fromkeys(found.gone), **(found.perhaps if first == 0 and not counted else {})}
        for i, j in heard.items():
            if i in save.rows:
                self.assertEqual(j, save.rows[i], (save.before[i], save.now))

    @settings(max_examples=1500, deadline=None)
    @given(SEEDS)
    def test_no_row_is_taken_for_another_where_much_is_the_same_by_chance(self, seed):
        """Small tables with few words and small numbers: another column often looks like the name, for two or three rows
        or between two lines that stayed."""
        save = saved_by_chance(random.Random(seed))
        found = told(save.before, save.now)
        for i, j in {**found.lines, **dict.fromkeys(found.gone)}.items():
            self.assertEqual(j, save.rows[i], (save.before[i], save.before, save.now))

    @settings(max_examples=400, deadline=None)
    @given(SEEDS, *TABLES, st.lists(st.sampled_from(sorted({*VALUES} - {"kind"})), min_size=1, max_size=4), st.data())
    def test_every_row_is_told_when_rows_only_left_or_only_came(self, seed, syntax, how, counted, columns, data):
        """All values new, the rows in any order: each row that is still there is told and each other is told gone, when
        the save took rows away or brought some and did not do both. No column but the name says what it said before, as
        words drawn from a few may do; such a column can look like the name."""
        first = 0 if how == "pair" else data.draw(st.integers(0, len(columns)))
        gone, brought = data.draw(st.sampled_from([(0, 0), (1, 0), (4, 0), (0, 1), (0, 5)]))
        others = {"counted": counted, "moved": data.draw(st.integers(-1 if len(columns) > 1 else 0, 1))}
        save = saved(random.Random(seed), syntax, how, columns, first, gone, brought, another_number, **others)
        found = told(save.before, save.now)
        for i, j in save.rows.items():
            self.assertEqual(found.lines.get(i), j, (save.before[i], save.now))
            self.assertEqual(i in found.gone, j is None)


class Rows(unittest.TestCase):
    """What names a row, one case each."""

    def assert_told(self, before, now, expected):
        """same_rows of the two tables, each between two lines that stay, by the place of the row in them."""
        self.assertEqual(rows_told(before, now), expected)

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

    def test_a_word_with_its_number_denies_what_another_column_says(self):
        """Names of a word and a number, too few of them left to be sure: the kinds behind them changed hands, and the rows
        do not go with the kinds."""
        before = ["steel & 4 & red \\\\", "steel & 5 & blue \\\\", "brick & 4 & green \\\\"]
        self.assert_told(before, ["steel & 4 & blue \\\\", "brick & 4 & red \\\\"], {})

    def test_a_number_drawn_anew_beside_the_only_word_there_is_denies_nothing(self):
        """The first two cells of every row are one word and a value; the value of one row is there again by chance. The
        names behind them tell the rows."""
        before = ["steel & 14 & Seoul \\\\", "steel & 27 & Busan \\\\", "steel & 35 & Daegu \\\\"]
        now = ["steel & 27 & Daegu \\\\", "steel & 41 & Seoul \\\\", "steel & 52 & Busan \\\\"]
        self.assert_told(before, now, {0: 1, 1: 2, 2: 0})

    def test_a_column_that_came_in_for_the_names_says_that_they_are_gone(self):
        """No name is left, and where they stood is a column that says the same in every row: the kinds in front do not
        become the names."""
        before = ["red & Seoul \\\\", "blue & Busan \\\\", "green & Daegu \\\\"]
        self.assert_told(before, ["red & ok & Oslo \\\\", "blue & ok & Lyon \\\\", "green & ok & Turin \\\\"], {})

    def test_a_column_stays_in_its_place_when_some_of_it_is_there(self):
        """The sites stand in the first column and the sites they are fed from in another, before and after. More of the
        first are now in the other one, by chance."""
        before = ["Seoul & 1 & Lyon \\\\", "Busan & 2 & Lyon \\\\", "Daegu & 3 & Busan \\\\"]
        now = ["Lyon & 4 & Seoul \\\\", "Daegu & 5 & Lyon \\\\", "Oslo & 6 & Busan \\\\"]
        self.assert_told(before, now, {2: 1})

    def test_what_a_table_says_of_a_row_holds_between_two_lines_too(self):
        """The table tells where the row of brick and 3 is. Between two rows that stayed is another one of brick, whose
        value is a 3."""
        before = ["steel & 2 & 4 \\\\", "brick & 3 & 3 \\\\", "steel & 3 & 3 \\\\"]
        now = ["brick & 3 & 1 \\\\", before[0], "steel & 3 & 1 \\\\", "brick & 2 & 3 \\\\"]
        self.assert_told(before, now, {})

    def test_a_row_of_another_number_is_not_the_row_that_left(self):
        """The first cells name the rows before, and in the table now it takes the number behind them too: the line of brick
        with the same kind and another number is a row of its own."""
        before = ["glass & 2 & red \\\\", "brick & 2 & blue \\\\", "steel & 2 & red \\\\"]
        self.assert_told(before, [before[0], "brick & 1 & blue \\\\", "glass & 1 & green \\\\"], {})

    def test_numbers_that_most_rows_keep_deny_what_another_column_says(self):
        """Rows of one word and a number, every one still there: two kinds behind them changed places, and neither the
        numbers nor the kinds are sure to be the names."""
        before = ["steel & 4 & red \\\\", "steel & 1 & blue \\\\", "steel & 3 & green \\\\"]
        now = ["steel & 4 & red \\\\", "steel & 1 & green \\\\", "steel & 3 & blue \\\\"]
        self.assert_told(before, now, {})

    def test_words_that_part_the_rows_deny_without_the_number_between_them(self):
        """A name of three cells with a number in the middle: the row whose first word is another one now is not the row
        that says the same in the third, though the number may be a value. A number drawn anew denies nothing."""
        before = ["\\toprule", "a & 1 & c & 10 \\\\", "a & 1 & d & 20 \\\\"]
        self.assert_told(before, [before[0], "a & 1 & c & 30 \\\\", "b & 1 & d & 40 \\\\"], {1: 1})
        self.assert_told(before, [before[0], "a & 7 & d & 30 \\\\", "a & 8 & c & 40 \\\\"], {1: 2, 2: 1})

    def test_a_number_that_tells_the_rows_of_a_table_apart_now_is_asked_in_every_table(self):
        """The number behind the material names the rows only since the save brought a second row of steel. A row of
        another number in the next table, with a value alike, is not the row that is gone."""
        before = ["Start", "brick & 5 & 20 \\\\", "steel & 4 & 10 \\\\", "", "wood & 1 & 99 \\\\", "End"]
        now = [before[0], "steel & 5 & 25 \\\\", "steel & 6 & 35 \\\\", before[1], "", "wood & 1 & 98 \\\\"]
        self.assert_told(before, [*now, "steel & 9 & 10 \\\\", "End"], {4: 5})
        # The save the other way round: the numbers told the rows of that table apart before it alone.
        self.assert_told([*now, "steel & 9 & 10 \\\\", "End"], before, {5: 4})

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


class Shapes(unittest.TestCase):
    """The shapes a table of a manuscript has, one case each: the rows are told by their names in it."""

    assert_told = Rows.assert_told

    def test_a_column_that_left_or_came(self):
        """The names stand in another place among the cells now, and are looked for in the column that has them."""
        before = ["Seoul & 1.1 & 2 \\\\", "Busan & 3.1 & 4 \\\\", "Daegu & 5.1 & 6 \\\\"]
        now = ["9 & Busan & 7.1 & 8 \\\\", "7 & Daegu & 9.1 & 5 \\\\", "8 & Seoul & 2.1 & 3 \\\\"]
        self.assert_told(before, now, {0: 2, 1: 0, 2: 1})

    def test_a_word_of_two_columns_tells_nothing_when_a_column_left(self):
        """Models and the ones they were made from. The column of the models goes and so does the last row: the words left
        are those of the other column, and would tell the wrong rows as models."""
        before = ["ConvNeXt & GPT & 7.7 \\\\", "GPT & ViT & 6.5 \\\\", "ViT & ViT & 5.5 \\\\"]
        self.assert_told(before, ["GPT & 3.4 \\\\", "ViT & 1.8 \\\\"], {})

    def test_a_table_with_blank_lines_in_it_is_one(self):
        """Blank lines part the groups of a LaTeX table, and its rows go from one group to another."""
        table = "\\begin{tabular}{ll}", "\\end{tabular}"
        before = [table[0], "Seoul & 1.5 \\\\", "Busan & 2.5 \\\\", "", "Daegu & 3.5 \\\\", table[1]]
        now = [table[0], "Daegu & 4.5 \\\\", "Seoul & 5.5 \\\\", "", "Busan & 6.5 \\\\", table[1]]
        self.assert_told(before, now, {1: 2, 2: 4, 4: 1})

    def test_a_rank_tells_no_row(self):
        """The rows are numbered in their order and sorted anew: 1 is the best of them, whichever that is. Where only the
        number tells the rows apart it does."""
        before = ["1 & Seoul & 9.1 \\\\", "2 & Busan & 8.2 \\\\", "3 & Daegu & 7.3 \\\\"]
        now = ["1 & Daegu & 9.9 \\\\", "2 & Seoul & 8.8 \\\\", "3 & Busan & 7.7 \\\\"]
        self.assert_told(before, now, {0: 1, 1: 2, 2: 0})
        self.assert_told(
            ["%d & heat pump & %d.5 \\\\" % (n, n) for n in (1, 2, 3)],
            ["%d & heat pump & 7.1 \\\\" % n for n in (1, 2, 3)],
            {0: 0, 1: 1, 2: 2},
        )

    def test_a_name_that_is_a_number_may_be_a_value(self):
        """One row of two starts with the word and the number that the other one had: too few to be sure that the number is
        a part of the names, so nothing is told."""
        before = ["steel & 4 & 1.5 \\\\", "steel & 9 & 2.5 \\\\"]
        self.assert_told(before, ["steel & 9 & 7.5 \\\\", "steel & 3 & 8.5 \\\\"], {})

    def test_the_same_word_written_in_two_ways_names_no_row(self):
        """x and $x$ are one name for two rows, so neither row is told by it, and the others are."""
        before = ["x & 1.5 \\\\", "$x$ & 2.5 \\\\", "y & 3.5 \\\\", "z & 4.5 \\\\"]
        now = ["$x$ & 5.5 \\\\", "x & 6.5 \\\\", "z & 7.5 \\\\", "y & 8.5 \\\\"]
        self.assert_told(before, now, {2: 3, 3: 2})

    def test_the_same_word_written_in_two_ways_before_one_number_names_no_row(self):
        """x and $x$ with the same number behind them are one name for two rows: no other column tells which is which."""
        before = ["x & 4 & red \\\\", "$x$ & 4 & blue \\\\", "y & 4 & green \\\\", "y & 5 & yellow \\\\"]
        now = ["x & 4 & blue \\\\", "$x$ & 4 & red \\\\", "y & 4 & yellow \\\\", "y & 5 & green \\\\"]
        self.assert_told(["\\toprule", *before], ["\\toprule", *now], {})

    def test_names_in_greek_letters_and_ordinals(self):
        """A command that writes a letter is a name as a word is, and so is one that starts with an ordinal."""
        self.assert_told(
            ["$\\alpha$ & 1.5 \\\\", "$\\beta$ & 2.5 \\\\"],
            ["$\\beta$ & 3.5 \\\\", "$\\alpha$ & 4.5 \\\\"],
            {0: 1, 1: 0},
        )
        self.assert_told(
            ["2nd floor & 1.5 \\\\", "3rd floor & 2.5 \\\\"],
            ["3rd floor & 3.5 \\\\", "2nd floor & 4.5 \\\\"],
            {0: 1, 1: 0},
        )

    def test_two_tables_with_the_same_names(self):
        """One paragraph holds two tables of the same rows. Each row is told in its own table, and none is told to have
        gone to the other."""
        rows = ["Seoul", "Busan", "Daegu"]

        def table(names, base):
            """A table of these rows, their values counted up from a base."""
            return [
                "\\begin{tabular}{ll}",
                *("%s & %d.5 \\\\" % (name, base + n) for n, name in enumerate(names)),
                "\\end{tabular}",
            ]

        before = [*table(rows, 10), "\\caption{Winter}", *table(rows, 20), "\\caption{Summer}"]
        now = [
            *table(["Busan", "Seoul", "Daegu"], 30),
            "\\caption{Winter}",
            *table(["Daegu", "Busan"], 40),
            "\\caption{Summer}",
        ]
        self.assert_told(before, now, {1: 2, 2: 1, 3: 3, 8: 8, 9: 7})

    def test_a_row_written_on_several_lines(self):
        """The lines with the values of a row go with the line of its name. The names of two rows are still in order, so
        the diff has these lines itself."""

        def row(name, *values):
            """A row with its name on the first line and a value on each below it."""
            return [name, *("  & %s" % value for value in values[:-1]), "  & %s \\\\" % values[-1]]

        before = [*row("Seoul", 1.5, 2.5), *row("Busan", 3.5, 4.5), *row("Daegu", 5.5, 6.5)]
        now = [*row("Daegu", 7.5, 8.5), *row("Seoul", 9.5, 1.25), *row("Busan", 3.25, 4.25)]
        self.assert_told(before, now, {1: 4, 2: 5, 4: 7, 5: 8, 6: 0, 7: 1, 8: 2})

    def test_a_row_with_a_rule_a_colour_or_a_span_before_its_name(self):
        """What stands before the first cell belongs to the table and stays with the place, not with the row."""
        before = ["\\midrule Seoul & 1.5 \\\\", "\\rowcolor{gray!20} Busan & 2.5 \\\\", "Daegu & 3.5 \\\\"]
        now = ["\\midrule Daegu & 4.5 \\\\", "\\rowcolor{gray!20} Seoul & 5.5 \\\\", "Busan & 6.5 \\\\"]
        self.assert_told(before, now, {0: 1, 1: 2, 2: 0})
        span = "\\multirow{%d}{*}{%s} & day & %d.5 \\\\"
        before = [span % (2, "Seoul", 1), " & night & 2.5 \\\\", span % (2, "Busan", 3), " & night & 4.5 \\\\"]
        now = [
            span % (2, "Busan", 5),
            " & night & 6.5 \\\\",
            span % (3, "Seoul", 7),
            " & noon & 8.5 \\\\",
            " & night & 9.5 \\\\",
        ]
        self.assert_told(before, now, {0: 2, 1: 4, 2: 0, 3: 1})

    def test_two_rows_in_one_line_and_an_equation_are_no_rows(self):
        """A line with two rows is neither of them, and what stands before the relation of an equation is no name."""
        self.assert_told(
            ["A & 1.5 \\\\ B & 2.5 \\\\", "C & 3.5 \\\\"], ["B & 4.5 \\\\ C & 5.5 \\\\", "A & 6.5 \\\\"], {}
        )
        self.assert_told(["f(x) &= 2 a \\\\", "g(x) &= 3 b \\\\"], ["g(x) &= 4 a \\\\", "f(x) &= 5 b \\\\"], {})

    def test_a_markdown_table_drawn_wider(self):
        """A longer name makes every line of a Markdown table wider, its rule too."""
        before = ["| Site  | Load |", "|-------|------|", "| Seoul | 1.5  |", "| Busan | 2.5  |"]
        now = [
            "| Site        | Load |",
            "|-------------|------|",
            "| Gyeongju-si | 9.5  |",
            "| Busan       | 3.5  |",
            "| Seoul       | 4.5  |",
        ]
        self.assert_told(before, now, {2: 4, 3: 3})

    def test_a_numbered_line_of_text_is_the_one_with_its_number(self):
        """Case 1 and Case 2 of a list say the same but for their number, and the number is their name."""
        before = ["\\item Case 1: the load was 4.5 kW.", "\\item Case 2: the load was 5.5 kW."]
        self.assert_told(before, ["\\item Case 2: the load was 6.5 kW."], {1: 0})
        self.assert_told(before[:1], ["\\item Case 3: the load was 6.5 kW."], {})


class Renamed(unittest.TestCase):
    """A row whose name is at no line now, while others of its table kept theirs."""

    def renamed(self, before, now):
        """SameRows.renamed of the two tables, each between two lines that stay, by the place of the row in them."""
        texts = (["The sites are these.", *rows, "They were chosen by hand."] for rows in (before, now))
        return {i - 1: {j - 1 for j in at} for i, at in told(*texts).renamed.items()}

    def test_it_may_be_the_row_that_alone_has_something_it_had(self):
        """The name of a row is corrected and its values are drawn anew: the row with its kind, or with a name that reads
        almost the same, may be it, and no other row."""
        before = ["Seoul & steel & 1.5 \\\\", "Busan & brick & 2.5 \\\\", "Daegu & glass & 3.5 \\\\"]
        now = ["Seoul & steel & 4.5 \\\\", "Pusan & brick & 5.5 \\\\", "Daegu & glass & 6.5 \\\\"]
        self.assertEqual(self.renamed(before, now), {1: {1}})
        self.assertEqual(
            self.renamed(["Seoul & 1.5 \\\\", "Gyeongju & 2.5 \\\\"], ["Gyeong-ju & 3.5 \\\\", "Seoul & 4.5 \\\\"]),
            {1: {0}},
        )

    def test_another_number_behind_the_same_word_is_another_name(self):
        """Every row is a Case, so that Case 9 stands there now does not make it the row that was Case 2."""
        rows = ["Case %d & %d.5 \\\\" % (n, n) for n in (1, 2, 3, 4)]
        now = ["Case %d & %d.25 \\\\" % (n, n) for n in (1, 9, 3, 4)]
        self.assertEqual(self.renamed(rows, now), {1: set()})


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

    def test_one_wide_row_among_many_short_ones_costs_what_its_cells_do(self):
        """Ten thousand rows of two cells and one of five thousand: what is read grows with the cells there are, not with
        the widest row times the rows."""
        rows = ["Site %d & %d \\\\" % (n, n) for n in range(10000)]
        before = ["Start.", " & ".join("c%d" % n for n in range(5000)) + " \\\\", *rows, "End."]
        now = ["Start.", " & ".join("c%d" % (n + 1) for n in range(5000)) + " \\\\", *rows, "End."]
        sure = {SourceLine(n): SourceLine(n) for n in range(len(before)) if n != 1}
        texts = [LineText(line) for line in before], [LineText(line) for line in now]
        started = time.process_time()
        same_rows(*texts, sure)
        self.assertLess(time.process_time() - started, cpu_budget(1.0))


if __name__ == "__main__":
    unittest.main()
