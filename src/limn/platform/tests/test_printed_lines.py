"""printed_lines: the line each word of a page came from, held against a model of TeX that knows it
(tests/support/helpers_model_tex.py).

The properties are the theorem of docs/adr/0107-lines-by-reading-order.md: whatever a manuscript holds, however often its
words repeat, the line a word is written on is among the lines answered; and a word written once is answered alone.

Run: uv run pytest -q src/limn/platform/tests/test_printed_lines.py
"""

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform.page_nodes import WordLines
from limn.platform.printed_lines import printed_lines
from limn.platform.synctex_record import page_record
from limn.platform.tex_order import reading_order
from tests.support.helpers_model_tex import Sheet, Word, Writer

COMMON = ("the", "of", "heat", "loss", "wall", "is", "a", "12")
WORDS = st.sampled_from(COMMON)
TEXTS = st.lists(st.tuples(WORDS, st.booleans()), min_size=1, max_size=12)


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
    """A manuscript of paragraphs, footnotes, floats, macros and formulas, and the page TeX puts out of it. unique: each
    word of the text is written once."""
    writer = Writer()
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
            writer.figure([(spelled(text), breaks) for text, breaks in draw(TEXTS)])
        items = []
        for _ in range(draw(st.integers(1, 40))):
            kind = draw(st.sampled_from(("word",) * 12 + ("ref", "kept", "math", "note", "boxed")))
            if kind == "word":
                items.append(writer.word(spelled(draw(WORDS))))
            elif kind == "note":
                items += [writer.word(spelled(draw(WORDS)))]
                items.append(
                    writer.note([(spelled(text), breaks) for text, breaks in draw(TEXTS)], whole=draw(st.booleans()))
                )
            elif kind == "boxed":
                writer.write("\\mbox{")
                held = [writer.word(spelled(draw(WORDS)))]
                writer.write("}")
                items.append(writer.boxed(held))
            else:
                items += writer.command(kind)
            items.append(writer.space(breaks=draw(st.integers(0, 4)) == 0))
        writer.close(items[:-1])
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
    """Of a manuscript that writes each word once: that word is answered with one line, its own."""
    writer, sheet = made
    source = "\n".join(writer.source)
    for word, came in answered(folder, writer, sheet):
        if word.text.startswith("q"):
            assert source.count(word.text) == 1
            assert {line for _tag, line in came.at} == word.truth, (word, came, writer.source)


def test_a_number_that_a_command_prints_is_not_told_as_the_same_number_of_the_caption_before_it(folder):
    """The caption, whose last word is 12, is printed elsewhere, so the 12 that begins the paragraph may be \\ref's: it is
    told both lines."""
    writer = Writer(counts_from=12)
    writer.figure([("12", False)])
    writer.close([*writer.command("ref"), writer.space(breaks=True), writer.word("the")])
    came = answered(folder, writer, writer.page([]))
    number = next(at for word, at in came if word.text == "12" and word.truth == {7})
    assert (number.how, [line for _tag, line in number.at]) == ("between", [5, 7])


def test_a_word_is_not_laid_on_the_command_of_the_caption_before_it_for_the_sake_of_a_number(folder):
    """Of "a 12", printed after a caption that is 12: a is written once, and a number weighs no more there than the \\ref
    that may print it."""
    writer = Writer(counts_from=12)
    writer.figure([("12", False)])
    writer.close([writer.word("a"), writer.space(breaks=True), *writer.command("ref")])
    came = answered(folder, writer, writer.page([]))
    assert [(at.how, [line for _tag, line in at.at]) for word, at in came if word.text == "a"] == [("written", [7])]
    assert [8 in {line for _tag, line in at.at} for word, at in came if word.truth == {8}] == [True]
