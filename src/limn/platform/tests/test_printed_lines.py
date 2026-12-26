"""printed_lines: the line each word of a page came from, held against a model of TeX that knows it
(tests/support/helpers_model_tex.py).

The properties are the theorem of docs/adr/0107-lines-by-reading-order.md: whatever a manuscript holds, however often its
words repeat, the line a word is written on is among the lines answered; and a word written once is answered alone.

Run: uv run pytest -q src/limn/platform/tests/test_printed_lines.py
"""

from collections import Counter

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.page_nodes import Node, PageRecord, WordLines
from limn.platform.printed_lines import printed_lines
from limn.platform.synctex_record import page_record
from limn.platform.tex_order import reading_order
from limn.platform.word_matches import APART_WEIGHT_MIN, runs_in, weight_of

from helpers_cpu import within_cpu
from helpers_model_tex import Sheet, Word, Writer

COMMON = ("the", "of", "heat", "loss", "wall", "is", "a", "12", "2026")
WORDS = st.sampled_from(COMMON)
TEXTS = st.lists(st.tuples(WORDS, st.booleans()), min_size=1, max_size=12)
NAMES = (("Figure",), ("Fig.",), ("Extended", "Data", "Fig."))  # what a class prints before a caption's number


@pytest.fixture(scope="module")
def folder(tmp_path_factory: pytest.TempPathFactory):
    """A folder for the one SyncTeX file a test writes anew for each example."""
    return tmp_path_factory.mktemp("record")


def answered(folder, writer: Writer, sheet: Sheet) -> list[tuple[Word, WordLines]]:
    """The page's words, each with where printed_lines says it came from, None never among them."""
    pdf = folder / "main.pdf"
    pdf.with_suffix(".synctex.gz").write_bytes(sheet.synctex())
    record = page_record(pdf, 1)
    assert record is not None
    order = reading_order(record.names, lambda name: writer.source if name.endswith("main.tex") else None)
    came = printed_lines(sheet.words, record, order)
    assert None not in came
    return [(word, at) for word, at in zip(sheet.words, came, strict=True) if at is not None]


@st.composite
def manuscripts(draw: st.DrawFn, unique: bool = False) -> tuple[Writer, Sheet]:
    """A manuscript of paragraphs, footnotes, floats, macros and formulas, and the page TeX puts out of it: some floats and
    the first paragraphs may be on another, and leave their notes here. unique: each word of the text is written once. The references that stand in a row there print less together than what another text
    must hold to be taken for theirs (APART_WEIGHT_MIN): no record tells such a row from that text."""
    counts_from = draw(st.integers(1, 12) | st.integers(2020, 2026))
    writer = Writer(counts_from)  # so that TeX soon counts the 12 or the 2026 that the text writes too
    count = iter(range(10_000))

    def spelled(text: str) -> str:
        """A word as it is written."""
        return (
            f"q{'abcdefghij'[(n := next(count)) % 10]}{'klmnopqrst'[n // 10 % 10]}{'uvwxyz'[n // 100 % 6]}"
            if unique
            else text
        )

    for _ in range(draw(st.integers(1, 4))):
        if draw(st.integers(0, 3)) == 0:
            writer.figure(
                [(spelled(text), breaks) for text, breaks in draw(TEXTS)],
                numbered=draw(st.booleans()),
                name=draw(st.sampled_from(NAMES)),
                appendix=draw(st.sampled_from(("", "D", "SI-"))),
                picture=draw(st.none() | st.lists(WORDS.map(spelled), max_size=3)),
            )
        items = []
        referred = 0.0
        for _ in range(draw(st.integers(1, 40))):
            kind = draw(st.sampled_from(("word",) * 12 + ("ref", "kept", "math", "name", "note", "boxed")))
            named = draw(st.lists(WORDS, min_size=1, max_size=2)) if kind == "name" else ["2026"] * (kind == "ref")
            referred = referred + sum(map(weight_of, named)) if named else 0.0
            if referred >= APART_WEIGHT_MIN:
                kind, referred = "word", 0.0
            if kind == "word":
                items.append(writer.word(spelled(draw(WORDS))))
            elif kind == "name":
                items += writer.name([spelled(text) for text in named])
            elif kind == "note":
                items += [writer.word(spelled(draw(WORDS)))]
                note, *below = [
                    [(spelled(text), breaks) for text, breaks in texts]
                    for texts in draw(st.lists(TEXTS, min_size=1, max_size=2))
                ]
                items.append(writer.note(note, whole=draw(st.booleans()), below=below))
            elif kind == "boxed":
                writer.write("\\mbox{")
                held = [writer.word(spelled(draw(WORDS)))]
                writer.write("}")
                items.append(writer.boxed(held))
            else:
                items += writer.command(kind)
            items.append(writer.space(breaks=draw(st.integers(0, 4)) == 0))
        writer.close(items[:-1])
    writer.floats = [each for each in writer.floats if draw(st.integers(0, 3))]
    writer.text = writer.text[draw(st.integers(0, len(writer.text) - 1)) :]
    strays = draw(st.lists(st.integers(1, writer.line), max_size=5))
    return writer, writer.page(strays, begins=draw(st.booleans()))


@settings(deadline=None, max_examples=150)
@given(made=manuscripts())
def test_the_line_a_word_is_written_on_is_among_those_answered(folder, made):
    """Of a manuscript whose few words stand all over it: no word is answered with lines that leave its own out, and the
    page's number is answered with none."""
    writer, sheet = made
    for word, came in answered(folder, writer, sheet):
        lines = {line for _tag, line in came.at}
        if word.truth:
            assert lines & word.truth, (word, came, writer.source)
        else:
            assert (came.how, lines) == ("page", set())


@settings(deadline=None, max_examples=80)
@given(made=manuscripts(unique=True))
def test_a_word_written_once_is_answered_with_its_line_alone(folder, made):
    """Of a manuscript that writes each word once: that word is answered with its own line, and with no other but those of
    a command that may print any text. Where commands print more than half of a paragraph, a word that stands alone among
    theirs may be theirs too, so it is answered with every line it may be on, and said to be unsure. A picture may print
    one word where a row begins, but none of a text of more."""
    writer, sheet = made
    source = "\n".join(writer.source)
    came_of = answered(folder, writer, sheet)
    printed, written = Counter[int](), Counter[int]()  # what each paragraph's words weigh, and those the source holds
    alone = Counter(came.text for _, came in came_of)
    for word, came in came_of:
        weight = sum(map(weight_of, runs_in(word.text)))
        printed[came.text] += weight
        written[came.text] += weight if word.text in source else 0
    for word, came in came_of:
        if word.text.startswith("q") and word.text in source:
            assert source.count(word.text) == 1
            lines = {line for _tag, line in came.at}
            assert word.truth <= lines, (word, came, writer.source)
            others = [writer.source[line - 1] for line in lines - word.truth]
            if alone[came.text] == 1:
                others = [other for other in others if "includegraphics{" not in other]
            if 2 * written[came.text] < printed[came.text]:
                assert came.how == "between" or not others, (word, came, writer.source)
            else:
                assert all("ref{" in other for other in others), (word, came, writer.source)


def _told(folder, writer: Writer) -> list[tuple[str, frozenset[int], set[int]]]:
    """Each word of the page that a line writes: its text, those lines, and the lines it is told."""
    came = answered(folder, writer, writer.page([]))
    return [(word.text, word.truth, {line for _tag, line in at.at}) for word, at in came if word.truth]


def test_a_number_that_a_command_prints_is_told_its_line_where_the_caption_before_it_holds_the_same(folder):
    """The caption, whose last word is 12, stands in a list of its own, so the 12 that begins the paragraph is \\ref's."""
    writer = Writer(counts_from=12)
    writer.figure([("12", False)], numbered=False)
    writer.close([*writer.command("ref"), writer.space(breaks=True), writer.word("the")])
    assert ("12", {7}, {7}) in _told(folder, writer)


def test_a_word_is_not_told_the_command_of_a_caption_for_the_sake_of_the_number_after_it(folder):
    """Of "a 12", printed after a caption that is 12: the caption tells no more of the number than the \\ref that may print
    it, so the word before it stays where the text has it."""
    writer = Writer(counts_from=12)
    writer.figure([("12", False)], numbered=False)
    writer.close([writer.word("a"), writer.space(breaks=True), *writer.command("ref")])
    assert all(truth & told for _, truth, told in _told(folder, writer))


def test_a_number_printed_twice_is_not_told_one_line_for_both(folder):
    """Of "12 12", \\ref's number and one written on the next line in a box that begins a row: one word of the source does
    not explain both."""
    writer = Writer(counts_from=12)
    row = [
        item for _ in range(10) for item in (writer.word("heat"), writer.space(breaks=True))
    ]  # it leaves no room for the box
    row += [writer.word("is"), writer.space(breaks=True), *writer.command("ref"), writer.space(breaks=True)]
    writer.write("\\mbox{")
    held = [writer.word("12")]
    writer.write("}")
    writer.close([*row, writer.boxed(held)])
    assert all(truth & told for _, truth, told in _told(folder, writer))


@pytest.mark.parametrize("whole", [True, False], ids=["read whole", "read as it is set"])
def test_the_mark_of_a_note_that_equals_the_word_before_it_takes_no_line_from_that_word(folder, whole):
    """Of "the 11 12 12", where the last is the mark of a note that holds a 12 too: the word 12 is told its line."""
    writer = Writer(counts_from=11)
    items = [writer.word("the"), writer.note([("the", False)], whole=whole), writer.space(breaks=True)]
    items += [writer.word("12"), writer.note([("the", True), ("12", False)], whole=whole)]
    writer.close(items)
    assert all(truth & told for _, truth, told in _told(folder, writer))


@pytest.mark.parametrize("whole", [True, False], ids=["read whole", "read as it is set"])
def test_the_second_paragraph_of_a_note_is_told_its_line_though_a_paragraph_holds_the_same(folder, whole):
    """The number is printed with the first paragraph of the note alone, and still the second is of that note."""
    writer = Writer()
    same = [("wall", False), ("heat", False), ("loss", False)]
    items = [item for text, _ in same for item in (writer.word(text), writer.space(breaks=False))]
    items += [writer.word("is"), writer.note([("the", False), ("heat", False)], whole=whole, below=[same])]
    writer.close(items)
    assert all(truth & told for _, truth, told in _told(folder, writer))


def test_the_words_above_a_row_that_may_be_a_note_are_told_their_lines_for_when_it_is_none(folder):
    """Of "2020 of 2021 of", and in the next row, which a box begins, "the the", a \\mbox and what \\nameref prints. A note
    read above that row holds "the the" too, so the row may be the note, and then all that is printed before it was read
    before the note; the row is told both, and so is each word above it."""
    writer = Writer(counts_from=2020)
    row = [item for _ in range(8) for item in (writer.word("loss"), writer.space(breaks=True))]
    row += [writer.word("the"), writer.space(breaks=True), *writer.command("ref"), writer.space(breaks=True)]
    row += [writer.word("of"), writer.note([("the", False), ("the", False)], whole=True), writer.space(breaks=True)]
    row += [writer.word("of"), writer.space(breaks=False)]
    writer.write("\\mbox{")
    held = [writer.word("the")]
    writer.write("}")
    writer.close([*row, writer.boxed(held), writer.space(breaks=True), *writer.name(["the"])])
    told = _told(folder, writer)
    assert [text for text, _, _ in told[9:]] == ["2020", "of", "2021", "of", "the", "the", "2021", "the", "the"]
    assert all(truth & lines for _, truth, lines in told), told


def test_a_row_that_may_be_a_note_is_told_the_paragraph_too_where_a_reference_above_it_prints_a_word(folder):
    """Of "the the 1", and in the next row, which a box begins, "the the", a \\mbox and what \\nameref prints. The note 1
    is "the the". In the paragraph the row may be two words that lines write, and the word of a \\nameref the first above
    it: that is lighter by what that one prints, though none of the row is printed by a command there."""
    writer = Writer()
    row = [item for _ in range(9) for item in (writer.word("loss"), writer.space(breaks=True))]
    row += [*writer.name(["the"]), writer.space(breaks=True)]
    row += [writer.word("the"), writer.note([("the", False)] * 2, whole=True), writer.space(breaks=True)]
    writer.write("\\mbox{")
    held = [writer.word("the")]
    writer.write("}")
    writer.close([*row, writer.boxed(held), writer.space(breaks=True), *writer.name(["the"])])
    told = _told(folder, writer)
    assert [text for text, _, _ in told[9:14]] == ["the", "the", "1", "the", "the"]
    assert all(truth & lines for _, truth, lines in told), told


def test_words_that_references_print_around_one_of_the_same_text_are_told_the_paragraph(folder):
    """Of "a a a", the first and the last printed by \\nameref. A caption that is on another page is "a a a": any of the
    three may be the one that the line writes, and still two of them are a command's."""
    writer = Writer()
    writer.figure([("a", False)] * 3, numbered=False)
    writer.floats = []
    items = [*writer.name(["a"]), writer.space(breaks=False), writer.word("a"), writer.space(breaks=False)]
    writer.close([*items, *writer.name(["a"])])
    assert [(truth, lines) for _, truth, lines in _told(folder, writer)] == [({7}, {5, 7})] * 3


def test_a_caption_of_which_the_page_holds_one_of_two_is_told_both_lines(folder):
    """Two figures have the same caption, and only the second is on this page: nothing on it says which one that is."""
    writer = Writer()
    for _ in range(2):
        writer.figure([("same", False), ("caption", False)])
    writer.floats = writer.floats[1:]
    told = [(truth, lines) for text, truth, lines in _told(folder, writer) if text in ("same", "caption")]
    assert told == [({8}, {5, 8})] * 2


@pytest.mark.parametrize("name", NAMES, ids=" ".join)
@pytest.mark.parametrize("appendix", ["", "D", "SI-"])
def test_a_caption_below_its_picture_is_told_its_own_line_alone(folder, name, appendix):
    """All of it, its name and its number too: TeX set these words apart, and in a picture it sets none. That the text has
    a caption's number elsewhere, and refers to it, changes nothing."""
    writer = Writer(counts_from=3)
    writer.figure([("heat", False), ("of", False), ("3", False)], name=name, appendix=appendix, picture=[])
    writer.close([writer.word("wall"), writer.space(breaks=False), *writer.command("ref")])
    told = [(text, lines) for text, truth, lines in _told(folder, writer) if truth == {6}]
    assert told == [(text, {6}) for text in (*name, f"{appendix}3", "heat", "of", "3")]


def test_the_words_of_a_reference_that_are_those_of_a_caption_are_told_the_line_of_the_reference(folder):
    """The caption is printed once, above them, with its number: these are not its words."""
    writer = Writer()
    writer.figure([("this", False), ("model", False)])
    writer.close(writer.name(["this", "model"]))
    told = [(truth, lines) for _, truth, lines in _told(folder, writer) if truth == {7}]
    assert told == [({7}, {7})] * 2


def test_the_mark_of_a_note_makes_the_words_of_a_reference_beside_it_no_text_of_their_own(folder):
    """Of "the 12 the loss", where 12 is the mark of a note and \\nameref prints the rest: a caption that holds these three
    words is not told for them, though they weigh enough together to be found on their own."""
    writer = Writer(counts_from=12)
    writer.figure([("the", False)], numbered=False)
    writer.close([writer.word("the")])
    writer.figure([("12", False), ("the", False), ("loss", False)], numbered=False)
    writer.close(
        [
            writer.word("the"),
            writer.note([("the", False)], whole=False),
            writer.space(breaks=False),
            *writer.name(["the", "loss"]),
        ]
    )
    assert all(truth & told for _, truth, told in _told(folder, writer))


def test_a_number_that_the_row_begins_with_in_a_box_may_be_the_one_the_source_writes(folder):
    """Of "12 12", one written in the box that the row begins with and \\ref's on the next line: that a box there holds the
    number of an item as a rule is no reason to tell the second the line of the first, and the first the caption above."""
    writer = Writer(counts_from=12)
    writer.figure([("the", False)], numbered=False)
    writer.write("\\mbox{")
    held = [writer.word("12")]
    writer.write("}")
    writer.close([writer.boxed(held), writer.space(breaks=True), *writer.command("ref")])
    assert all(truth & told for _, truth, told in _told(folder, writer))


def test_the_last_number_of_a_note_that_equals_the_notes_own_is_told_its_line(folder):
    """Of the note "12 the 12", the second written: it weighs no less than the marks of the notes before it, which stand
    beside the same word."""
    writer = Writer(counts_from=10)
    items = []
    for text in ("the", "the", "a"):
        items.append(writer.word(text))
        items.append(writer.note([("the", False), ("12", False)] if text == "a" else [("of", False)], whole=True))
        items.append(writer.space(breaks=True))
    writer.close(items[:-1])
    assert all(truth & told for _, truth, told in _told(folder, writer))


def test_a_word_between_far_lines_of_another_file_is_told_that_file_and_quickly():
    """A damaged record may name line 50,000,000. The lines in between are not gone through, and of a text that was copied
    from the manuscript a word that may be on any of so many is not told the manuscript's line."""
    sheet = Node("[", 1, 9, 0.0, 700.0, 600.0, 700.0, 0.0, 0, None)
    row = Node("(", 2, 3, 10.0, 20.0, 200.0, 8.0, 0.0, 1, sheet)
    lines = (1, 1, 1, 1, 1, 50_000_000, 50_000_000)
    row.kids.extend(
        Node("$", 2, line, 10.0 + 30 * at, 20.0, 0.0, 0.0, 0.0, 2 + at, row) for at, line in enumerate(lines)
    )
    sheet.kids.append(row)
    record = PageRecord((sheet, row, *row.kids), {1: "/copy/main.tex", 2: "/copy/main.ent"})
    source = ["\\begin{document}", "outer walls lose much heat", "\\end{document}"]
    order = reading_order(record.names, lambda name: source if name.endswith("main.tex") else None)
    words = [
        Word(12.0 + 30 * at, 12.0, 38.0 + 30 * at, 20.0, text, frozenset())
        for at, text in enumerate(["outer", "walls", "lose", "much", "heat"])
    ]
    with within_cpu(0.6):
        came = printed_lines(words, record, order)
    assert [at is not None and (at.how, at.at) for at in came] == [("written", ((1, 2),))] * 4 + [("read", ((2, 1),))]


def _rows_told(rows, source, other="main.toc", *, late=False) -> list[list[tuple[str, tuple[int, ...]] | None]]:
    """What the words of a page's rows are told, how and the manuscript's lines. A row is (input, line, text) with input 1
    the manuscript and 2 `other`; the page is put out at the manuscript's last line. late: that line is all the rows name."""
    sheet = Node("[", 1, len(source), 0.0, 700.0, 600.0, 700.0, 0.0, 0, None, late)
    nodes, words = [sheet], []
    for tag, line, text in rows:
        depth = 20.0 * len(sheet.kids) + 20
        row = Node("(", tag, line, 10.0, depth, 500.0, 8.0, 0.0, len(nodes), sheet, late)
        sheet.kids.append(row)
        nodes.append(row)
        for at, word in enumerate([*text.split(), None]):
            row.kids.append(Node("$", tag, line, 10.0 + 60 * at, depth, 0.0, 0.0, 0.0, len(nodes), row, late))
            nodes.append(row.kids[-1])
            if word is not None:
                words.append(Word(12.0 + 60 * at, depth - 8, 68.0 + 60 * at, depth, word, frozenset()))
    record = PageRecord(tuple(nodes), {1: "/copy/main.tex", 2: "/copy/" + other})
    came = iter(
        printed_lines(
            words, record, reading_order(record.names, lambda name: source if name.endswith("main.tex") else None)
        )
    )
    return [
        [None if (at := next(came)) is None else (at.how, tuple(line for _tag, line in at.at)) for _ in text.split()]
        for _tag, _line, text in rows
    ]


def test_an_entry_of_the_contents_is_told_the_line_of_its_heading():
    """Its numbers too. An entry that a command no table knows wrote is found where the source holds its words, and one
    whose words stand nowhere is told the line that asks for the contents."""
    source = [
        "\\begin{document}",
        "\\tableofcontents",
        "\\section{Outer walls}",
        "one",
        "\\section{Heat loss}",
        "\\entry{Thermal bridges everywhere around windows}",
        "\\end{document}",
    ]
    rows = [
        (2, 1, "1 Outer walls 3"),
        (2, 2, "2 Heat loss 5"),
        (2, 3, "Thermal bridges everywhere around windows 7"),
        (2, 4, "Something else entirely 8"),
    ]
    told = _rows_told(rows, source)
    assert told == [
        [("listed", (line,))] * len(text.split()) for (_, _, text), line in zip(rows, (3, 5, 6, 2), strict=True)
    ]


@pytest.mark.parametrize(
    "label",
    ["Chapter 3:", "제3장", "Appendix C", "제 3 장", "3", "Chapter IV"],
    ids=lambda label: label.replace(" ", "_"),
)
def test_a_short_entry_of_the_contents_is_told_its_heading_whatever_the_class_calls_it(label):
    """The name and the number that a class prints before a heading are no words of the source, and may hold more letters
    than the heading. An entry that shares one word with a heading beside others that none holds is not of that heading."""
    source = [
        "\\begin{document}",
        "\\tableofcontents",
        "\\chapter{Methods}",
        "\\chapter{기타}",
        "\\end{document}",
    ]
    rows = [(2, 1, label + " Methods 2"), (2, 2, label + " 기타 7"), (2, 3, label + " Other unwritten Methods 8")]
    told = _rows_told(rows, source)
    assert told == [
        [("listed", (line,))] * len(text.split()) for (_, _, text), line in zip(rows, (3, 4, 2), strict=True)
    ]


@pytest.mark.parametrize(
    "heading",
    ["Using a Model", "Very Mild Weather", "Vitamin C Model", "한국의 A 팀", "データ A 表", "模型 A 论"],
    ids=lambda heading: heading.replace(" ", "_"),
)
def test_an_entry_whose_own_words_look_like_a_label_is_told_its_heading(heading):
    """The first words of a heading that a command no table knows wrote may be a word and a letter. They
    are no label of the class, and what is behind them no heading that is that one word."""
    source = [
        "\\begin{document}",
        "\\tableofcontents",
        "\\section{%s}" % heading.split()[-1],
        "\\mysec{%s}" % heading,
        "\\end{document}",
    ]
    assert _rows_told([(2, 1, heading + " 3")], source) == [[("listed", (4,))] * len((heading + " 3").split())]


@pytest.mark.parametrize(
    "entry",
    ["한국의 값 모델", "温度 的 模型", "日本の 新 模型", "What a 模型"],
    ids=lambda entry: entry.replace(" ", "_"),
)
def test_an_entry_whose_words_stand_nowhere_is_told_no_heading_that_is_its_last_word(entry):
    """A letter without capitals is no number of a class, so what stands before it is no label."""
    source = ["\\begin{document}", "\\tableofcontents", "\\section{%s}" % entry.split()[-1], "\\section{\\pkgtitle}"]
    assert _rows_told([(2, 1, entry + " 2")], [*source, "\\end{document}"]) == [[("listed", (2,))] * 4]


@pytest.mark.parametrize("label", ["第 3 章", "第3章"])
def test_a_heading_of_one_chinese_letter_is_found_behind_its_label(label):
    """As a Korean one is."""
    source = ["\\begin{document}", "\\tableofcontents", "\\chapter{论}", "\\end{document}"]
    entry = label + " 论 2"
    assert _rows_told([(2, 1, entry)], source) == [[("listed", (3,))] * len(entry.split())]


@pytest.mark.parametrize("label", ["제 3 장", "제3장"])
def test_an_entry_of_the_contents_is_told_its_heading_where_the_class_prints_it_right_behind_the_label(label):
    """A thesis class leaves no space between the two, so the page has 장본론 for a word. A heading that itself begins with such
    a syllable is found whole."""
    source = [
        "\\begin{document}",
        "\\tableofcontents",
        "\\chapter{본론}",
        "\\chapter{장비}",
        "\\chapter{비교}",
        "\\end{document}",
    ]
    rows = [(2, 1, label + "본론 2"), (2, 2, label + " 장비 7"), (2, 3, label + "없음 8")]
    told = _rows_told(rows, source)
    assert told == [
        [("listed", (line,))] * len(text.split()) for (_, _, text), line in zip(rows, (3, 4, 2), strict=True)
    ]


@pytest.mark.parametrize(
    "label", ["第3章", "第 3 章", "第三章", "3", "图 3"], ids=lambda label: label.replace(" ", "_")
)
def test_an_entry_in_japanese_or_chinese_is_told_its_heading_however_the_page_parts_it(label):
    """The page sets a space beside Latin letters that the source has not, and gives a justified row letter by letter; a
    heading that a command no table knows wrote is found so too. An entry that shares only its end with a heading is not of it."""
    source = [
        "\\begin{document}",
        "\\tableofcontents",
        "\\chapter{PDF文字列用の文字命令}",
        "\\chapter{論}",
        "\\mychapter{表面の温度とLaTeXの測定方法}",
        "\\chapter{命令}",
        "\\end{document}",
    ]
    rows = [
        (2, 1, label + " PDF 文字列用の文 字命令 2"),
        (2, 2, label + " 論 4"),
        (2, 3, label + " 表 面 の 温 度 と LaTeX の測定方法 5"),
        (2, 4, label + " 未知の命令 9"),
    ]
    assert _rows_told(rows, source) == [
        [("listed", (line,))] * len(text.split()) for (_, _, text), line in zip(rows, (3, 4, 5, 2), strict=True)
    ]


def test_a_late_page_in_japanese_is_told_its_lines_where_it_is_given_letter_by_letter():
    """As one whose words the page gives whole: the manuscript holds the letters."""
    source = ["\\begin{document}", "外壁の温度を冬に測定した。", "\\end{document}"]
    assert _rows_told([(1, 3, "外 壁 の 温 度 を 冬 に 測 定 し た")], source, late=True) == [[("written", (2,))] * 12]


def test_an_exponent_that_no_row_holds_leaves_two_matrices_of_a_slide_beside_each_other_in_their_order():
    """TeX reads a slide whole, so its rows name one line, and their order alone tells which of two like matrices a number
    is of. An exponent raised out of every row is no reason to read the slide as the eye does, a row of both at a time."""
    source = [
        "\\begin{frame}",
        "given $x^2$",
        "$1 & 2",
        "3 & 4$",
        "$1 & 5",
        "3 & 6$",
        "\\end{frame}",
        "\\end{document}",
    ]
    sheet = Node("[", 1, 7, 0.0, 700.0, 600.0, 700.0, 0.0, 0, None, True)
    nodes, words = [sheet], [Word(48.0, 2.0, 52.0, 6.0, "2", frozenset({2}))]
    for left, top, texts, lines in (
        (10.0, 30.0, ("given", "x"), (2, 2)),
        (10.0, 60.0, ("1", "2"), (3, 3)),
        (10.0, 80.0, ("3", "4"), (4, 4)),
        (210.0, 60.0, ("1", "5"), (5, 5)),
        (210.0, 80.0, ("3", "6"), (6, 6)),
    ):
        row = Node("(", 1, 7, left, top, 60.0, 8.0, 0.0, len(nodes), sheet, True)
        sheet.kids.append(row)
        nodes.append(row)
        for at, (text, line) in enumerate(zip(texts, lines, strict=True)):
            row.kids.append(Node("$", 1, 7, left + 30 * at, top, 0.0, 0.0, 0.0, len(nodes), row, True))
            nodes.append(row.kids[-1])
            words.append(Word(left + 30 * at + 1, top - 8, left + 30 * at + 28, top, text, frozenset({line})))
    words.sort(key=lambda word: (word.top // 10, word.left))
    words.insert(2, words.pop(0))  # a viewer reads the exponent behind its base
    record = PageRecord(tuple(nodes), {1: "/copy/main.tex"})
    came = printed_lines(words, record, reading_order(record.names, lambda _name: source))
    told = [(word.text, at and {line for _tag, line in at.at}) for word, at in zip(words, came, strict=True)]
    assert told == [(word.text, word.truth) for word in words]


def test_the_labels_of_a_picture_on_a_slide_are_not_told_the_line_of_a_path():
    """A path of TikZ prints nothing but the texts of its nodes. Taken for a command that may print any word, one \\draw
    holds all short labels of a picture at once, side by side, better than the nodes that they are in."""
    nodes = {"H": 5, "K": 6, "5cm": 8, "7cm": 9}
    source = [
        "\\begin{frame}",
        "outer walls lose much heat",
        "\\begin{tikzpicture}",
        "\\draw (0,0) -- (4,0);",
        "\\node[draw] at (1,0) {H};",
        "\\node[draw] at (3,1) {K};",
        "\\fill (2,0) circle (2pt);",
        "\\node at (2,1) {5cm};",
        "\\node at (2,3) {7cm};",
        "\\end{tikzpicture}",
        "thin panes lose much more",
        "\\end{frame}",
    ]
    rows = [(1, 12, "outer walls lose much heat"), (1, 12, " ".join(nodes)), (1, 12, "thin panes lose much more")]
    above, labels, below = _rows_told(rows, source, late=True)
    assert (above, below) == ([("written", (2,))] * 5, [("written", (11,))] * 5)
    assert all(told is not None and line in told[1] for told, line in zip(labels, nodes.values(), strict=True)), labels


def test_a_page_after_the_last_text_is_told_lines_only_where_the_manuscript_holds_it():
    """What \\end{document} puts out may be a text a package kept, which has its line, or another file's, which has none."""
    source = ["\\begin{document}", "outer walls lose much heat in winter", "\\end{document}"]
    assert _rows_told([(1, 3, "outer walls lose much heat")], source, late=True) == [[("written", (2,))] * 5]
    assert _rows_told([(1, 3, "References Smith heat in winter")], source, late=True) == [[None] * 5]


@pytest.mark.parametrize(
    ("space", "written", "line"),
    [(0.0, ("여기서 $k$이", "상수는 이 크다"), 2), (3.5, ("이 $k$", "이 상수는 크다"), 3)],
    ids=["right behind", "after a space"],
)
def test_a_particle_at_the_end_of_its_line_is_told_that_line_though_the_glue_before_it_names_the_next(
    space, written, line
):
    """cjk-ko reads the letter after a Hangul syllable before it puts the glue before that syllable: behind a formula, the
    glue of a particle that ends its line names the next. A glue that is a space is one between two words."""
    source = ["\\begin{document}", *written, "\\end{document}"]
    sheet = Node("[", 1, 4, 0.0, 700.0, 600.0, 700.0, 0.0, 0, None)
    row = Node("(", 1, 4, 10.0, 20.0, 300.0, 8.0, 0.0, 1, sheet)
    sheet.kids.append(row)
    ends = 50.0 + space
    for kind, at, h in (("$", 2, 45.0), ("$", 2, 50.0), ("g", 3, ends), ("g", 3, ends + 14.0), ("g", 3, ends + 44.0)):
        row.kids.append(Node(kind, 1, at, h, 20.0, 0.0, 0.0, 0.0, 2 + len(row.kids), row))
    record = PageRecord((sheet, row, *row.kids), {1: "/copy/main.tex"})
    words = [
        Word(left, 12.0, right, 20.0, text, frozenset())
        for left, right, text in (
            (10.0, 41.0, written[0].split()[0]),
            (45.0, 50.0, "k"),
            (ends, ends + 10.0, "이"),
            (ends + 14.0, ends + 40.0, "상수는"),
        )
    ]
    came = printed_lines(words, record, reading_order(record.names, lambda _name: source))
    assert [at is not None and tuple(number for _tag, number in at.at) for at in came] == [(2,), (2,), (line,), (3,)]
