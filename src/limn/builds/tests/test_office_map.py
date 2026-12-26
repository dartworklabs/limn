"""limn.builds.office_parse and hwp_layout_parse - the line map of a HWP or Word document.

The layouts are written here in the form rhwp and pdftohtml give them; the container tests (test_office_container.py)
run the real programs. What matters most is the property at the end of the HWP part: a mark never names a paragraph
that does not hold the printed text.

Run: uv run pytest -q src/limn/builds/tests/test_office_map.py
"""

import contextlib
import json
import re
import time
import unicodedata

import pytest
from hypothesis import example, given, settings, strategies as st

from limn.builds import typst_parse
from limn.builds.hwp_layout_parse import Letters, map_hwp, page_sections
from limn.builds.office_parse import (
    MapResult,
    belongs,
    coloured_pieces,
    encode_map,
    key_of,
    label_in,
    map_word,
)
from limn.builds.typst_parse import Mark
from limn.platform.docx_colours import colour_of
from limn.platform.paragraph_parts import Caption, Cell, Inside, Paragraph, Place
from limn.platform.paragraphs import read_paragraphs

from helpers_cpu import cpu_budget
from helpers_office import Footnote, Para, Table, TextBox, docx, hwp

WIDE, TALL = 800.0, 1000.0


def node(kind, *children, box=(0, 0, WIDE, TALL), **more):
    """A node of rhwp's layout tree."""
    return {"type": kind, "bbox": dict(zip("xywh", box, strict=True)), "children": list(children), **more}


def line(text, pi=None, *, y=100.0, **more):
    """A printed line of one run; pi is the paragraph's number, None when the layout names none."""
    run = node("TextRun", box=(80, y, 400, 20), text=text)
    return node("TextLine", run, box=(80, y, 640, 20), **({} if pi is None else {"pi": pi}), **more)


def page(*nodes):
    """A page of the layout as the bytes of its file."""
    return json.dumps(node("Page", *nodes)).encode()


def mapped(sections, *pages, starts=None):
    """The map of a HWP file with these sections, printed as these pages."""
    paragraphs = read_paragraphs("a.hwp", hwp(*sections))
    return map_hwp("a.hwp", paragraphs, starts or [0] * len(pages), pages), [p.text for p in paragraphs]


def placed(result):
    """(page, paragraph) of every mark."""
    return [(mark.page, mark.line) for mark in result.marks]


# ---------------------------------------------------------------- comparing text


@pytest.mark.parametrize(
    ("printed", "paragraph", "same"),
    [
        ("둘째 줄,", "첫 줄과 둘째  줄, 끝", True),  # spaces and punctuation differ between programs
        ("1. 서론", "서론", True),  # the program printed the number
        ("가. 서론", "결론", False),
        ("a", "b", False),
        ("·", "·", True),  # a text without a letter is compared as it is
        ("·", "-", False),
        (".", "문장이 끝난다.", True),  # printed as a piece of its own, beside the letters
        (".", "문장이 안 끝난다", False),
        ("2. METHODS AND DATA", "Methods and data", True),  # the style prints capitals, the file keeps what was typed
        ("STRASSE", "Straße", True),
        (
            "the o\ufb03ce reads the \ufb01le again",
            "The office reads the file again",
            True,
        ),  # a font's ligatures are read as characters
        # letters written in parts are printed whole
        ("각각 나눠 적은 글자도 같은 글이다", unicodedata.normalize("NFD", "각각 나눠 적은 글자도 같은 글이다"), True),
        ("RESULTS", "Methods", False),
    ],
)
def test_a_line_belongs_to_a_paragraph_that_holds_its_text(printed, paragraph, same):
    """Letters and digits decide, apart from a number printed in front."""
    assert belongs(key_of(printed), key_of(paragraph)) is same


@pytest.mark.parametrize(
    "signs",
    ["\u0300\u0316", "\u0f71\u0f72\u0f74", "\u0f73", "\uff9e\u0316"],
    ids=["accents", "Tibetan vowels", "two vowels in one sign", "a sound mark that is a letter"],
)
def test_a_long_row_of_combining_signs_is_read_in_one_pass(signs):
    """A run nobody sees can hold them, a hundred thousand in some hundred bytes, and the server waits meanwhile."""
    began = time.process_time()
    assert belongs(key_of("x"), key_of("x" + signs * (120_000 // len(signs))))
    assert time.process_time() - began < cpu_budget(1.8)


@pytest.mark.parametrize("count", [29, 30, 31, 95])
def test_a_long_row_of_signs_reads_as_it_is(count):
    """What keeps a long row readable in one pass leaves nothing in the text, such as a leader of dots."""
    assert key_of("." * count).plain.solid == "." * count
    assert key_of("장 %s 12" % ("." * count)).plain.solid == "장%s12" % ("." * count)


@given(text=st.text("e\u0301ﬁ™㈜①1\u0644\u0650\u0627가\u1100\u1161. ", min_size=1, max_size=12), data=st.data())
def test_any_part_of_a_paragraph_belongs_to_it(text, data):
    """Wherever a line or a change of font cuts it: between a letter and its accent, two letters that are printed as
    one, or the parts of a syllable."""
    start = data.draw(st.integers(0, len(text) - 1))
    part = text[start : data.draw(st.integers(start + 1, len(text)))]
    assert not part.strip() or belongs(key_of(part), key_of(text))


def test_a_short_line_is_not_cut_down_until_it_fits():
    """Passing over a printed number leaves at least two characters: one alone would fit almost any paragraph."""
    assert not belongs(key_of("12가"), key_of("가나다"))
    assert belongs(key_of("12가나"), key_of("가나다"))


# ---------------------------------------------------------------- HWP


def test_a_line_of_the_body_gets_the_paragraph_its_place_names():
    """The same text in two paragraphs is told apart by the place, and the box is in fractions of the page."""
    result, _ = mapped([["같은 글", "다른 글", "같은 글"]], page(line("같은 글", 0, y=100), line("같은 글", 2, y=300)))
    assert result.marks == [Mark("a.hwp", 1, 1, (0.1, 0.1, 0.5, 0.02)), Mark("a.hwp", 3, 1, (0.1, 0.3, 0.5, 0.02))]
    assert (result.found, result.missed) == (2, 0)


def test_a_line_whose_text_is_not_in_the_paragraph_it_names_gets_no_mark():
    """Two programs that count differently leave the line without a paragraph, never on a wrong one."""
    result, _ = mapped([["하나", "둘"]], page(line("둘", 0)))
    assert (result.marks, result.missed) == ([], 1)


def test_a_table_cell_is_found_by_row_and_column_and_a_nested_table_below_it():
    """Cells hold paragraphs of their own, and the row and column name them."""
    inner = Table([[["안쪽"], ["안쪽"]]])
    table = Table([[["값"], ["값"]], [["값"], [Para(("값",), (inner,))]]])
    body = [Para(("표 앞",), (table,)), "값"]
    cells = [
        node("Cell", line("값", 0), row=0, col=1),
        node(
            "Cell",
            line("값", 0),
            node("Table", node("Cell", line("안쪽", 0), row=0, col=1), pi=0, ci=0),
            row=1,
            col=1,
        ),
    ]
    result, texts = mapped([body], page(node("Table", *cells, pi=0, ci=0)))
    assert texts == ["표 앞", "값", "값", "값", "값", "안쪽", "안쪽", "값"]
    assert placed(result) == [(1, 3), (1, 5), (1, 7)]


def test_a_table_is_found_in_the_cell_that_the_layout_leaves_out():
    """rhwp does not draw a table of one cell that only holds another table, and gives the inner table its numbers."""
    inner = Table([[["값"], ["값"]], [["값"], ["글"]]])
    body = [Para(("앞",), (Table([[["제목", Para(("",), (inner,)), "값"]]]),))]
    cells = [node("Cell", line("값", 0, y=100 + 40 * n), row=n, col=1 - n) for n in range(2)]
    result, texts = mapped([body], page(node("Cell", node("Table", *cells, pi=0, ci=0), row=0, col=0)))
    assert texts == ["앞", "제목", "", "값", "값", "값", "글", "값"]
    assert (placed(result), result.missed) == ([(1, 5), (1, 6)], 0)


def test_a_line_right_in_the_cell_without_its_table_is_never_a_paragraph_of_the_body():
    """The number it gives counts the paragraphs of the cell, and the body has paragraphs of that number as well."""
    body = [Para(("값",), (Table([[["값"]]]),))]
    result, _ = mapped([body], page(node("Cell", line("값", 0), row=0, col=0)))
    assert (result.marks, result.missed) == ([], 1)


def test_the_caption_of_a_table_in_a_cell_is_looked_for_in_that_cell():
    """The layout gives such a caption the numbers of the outer table and counts its lines, not its paragraphs."""
    texts, places = ["앞", "안 그림", "둘째 문단", "안 그림"], [()]
    cell = Inside(0, Cell(0, 0), 3)
    places += [(cell, Inside(0, Caption(), 0)), (cell, Inside(0, Caption(), 1))]
    places += [(Inside(0, Cell(0, 1), 0), Inside(0, Caption(), 0))]
    paragraphs = [Paragraph(text, Place(0, 0, steps)) for text, steps in zip(texts, places, strict=True)]
    owner = {"paraIdx": 0, "controlIdx": 0, "captionOrdinal": 0}
    lines = [line(text, 0, y=100 + 40 * n, captionOwner=owner) for n, text in enumerate(texts[1:3])]
    result = map_hwp("a.hwp", paragraphs, [0], [page(node("Table", node("Cell", *lines, row=0, col=0), pi=0, ci=0))])
    assert (placed(result), result.missed) == ([(1, 2), (1, 3)], 0)


def test_the_caption_of_a_table_in_the_body_is_told_from_the_same_words_beside_it():
    """The caption hangs on the paragraph and the control its owner numbers name, so an equal body paragraph and an equal
    caption of another paragraph do not count. Without those numbers the words alone decide, and they fit all four."""
    places = [
        Place(0, 0),
        Place(0, 1),
        Place(0, 1, (Inside(0, Caption(), 0),)),
        Place(0, 2, (Inside(0, Caption(), 0),)),
    ]
    paragraphs = [Paragraph("표 제목", place) for place in places]
    for owner, found in (({"paraIdx": 1, "controlIdx": 0}, [(1, 3)]), ({"paraIdx": "1", "controlIdx": 0}, [])):
        result = map_hwp("a.hwp", paragraphs, [0], [page(line("표 제목", 0, captionOwner=owner))])
        assert (placed(result), result.missed) == (found, 1 - len(found))


def test_a_control_counted_differently_still_leads_to_the_one_cell_that_fits():
    """rhwp numbers some controls the reader does not count, so the control's number alone never decides."""
    first, second = Table([[["사과"]]]), Table([[["배"]]])
    result, _ = mapped(
        [[Para(("앞",), (first, second))]], page(node("Table", node("Cell", line("배", 0), row=0, col=0), pi=0, ci=5))
    )
    assert placed(result) == [(1, 3)]
    twins = Table([[["사과"]]]), Table([[["사과"]]])
    result, _ = mapped(
        [[Para(("앞",), twins)]], page(node("Table", node("Cell", line("사과", 0), row=0, col=0), pi=0, ci=5))
    )
    assert (result.marks, result.missed) == ([], 1)


@pytest.mark.parametrize("holder", ["TextBox", "FootnoteArea"])
def test_a_box_or_a_note_is_found_by_its_text_only_when_one_paragraph_fits(holder):
    """The layout does not say where these are anchored: the text must single one out, and the body does not count."""
    control = TextBox if holder == "TextBox" else Footnote
    body = [Para(("본문",), (control(["상자 글"]),)), "상자 글", Para(("끝",), (control(["둘"]), control(["둘"])))]
    result, texts = mapped([body], page(node(holder, line("상자 글", 0), line("둘", 0, y=200))))
    assert texts[1] == "상자 글"
    assert (placed(result), result.missed) == ([(1, 2)], 1)


@pytest.mark.parametrize(
    "said",
    [["①", "1", "②", "2", "③", "3"], ["Input", "INPUT", "Model", "MODEL", "Output", "OUTPUT"], ["ﬁle", "file"]],
    ids=["numbers in circles", "capitals", "a joined letter"],
)
def test_boxes_that_differ_in_the_form_of_their_letters_alone_are_told_apart(said):
    """rhwp prints them as the file has them, so each line is that of the one that is written so."""
    lines = [node("TextBox", line(text, 0, y=20.0 * n)) for n, text in enumerate(said * 2)]
    result, texts = mapped([[Para(("",), tuple(TextBox([text]) for text in said))]], page(*lines))
    assert result.fits and result.missed == 0
    assert [texts[mark.line - 1] for mark in result.marks] == said * 2


def test_a_box_is_found_in_another_form_only_when_none_is_written_so():
    """A heading in the capitals of its style is the one box that reads so. A number two boxes hold belongs to neither,
    and not to the third that only looks like it."""
    boxes = Para(("",), tuple(TextBox([text]) for text in ("Methods", "12 월", "12 일", "½")))
    lines = [node("TextBox", line(text, 0, y=20.0 * n)) for n, text in enumerate(("METHODS", "12", "½"))]
    result, texts = mapped([[boxes]], page(*lines))
    found = {round(mark.rect[1] * TALL / 20): texts[mark.line - 1] for mark in result.marks}
    assert (found, result.missed) == ({0: "Methods", 2: "½"}, 1)


def test_a_table_in_a_text_box_is_found_by_its_text():
    """Inside a box the numbers of the layout count from the box, so they are not followed."""
    box = TextBox([Para(("상자",), (Table([[["칸"]]]),))])
    tree = node("TextBox", node("Table", node("Cell", line("칸", 0), row=0, col=0), pi=0, ci=0))
    result, _ = mapped([[Para(("칸",), (box,))]], page(tree))
    assert placed(result) == [(1, 3)]
    beside = [Para(("앞",), (Table([[["칸"]]]), box))]  # the body's own table has the numbers the box's table gives
    result, texts = mapped([beside], page(tree))
    assert (texts, placed(result)) == (["앞", "칸", "상자", "칸"], [(1, 4)])


def test_a_box_is_found_by_all_its_lines_together():
    """Each line alone fits another box as well, and the number of a paragraph in the box is not known to be that of
    another."""
    boxes = (TextBox(["보기", "하나", "둘"]), TextBox(["보기", "둘", "하나"]), TextBox(["보기", "둘"]))
    lines = [line("보기", 0, y=100), line("둘", 1, y=120), line("하나", 2, y=140)]
    result, texts = mapped([[Para(("본문",), boxes)]], page(node("TextBox", *lines)))
    assert texts[4:7] == ["보기", "둘", "하나"]
    assert (placed(result), result.missed) == ([(1, 5), (1, 6), (1, 7)], 0)


@pytest.mark.parametrize("holder", ["TextBox", "FootnoteArea"])
def test_a_box_or_a_note_that_reads_as_another_is_the_one_that_hangs_on_a_paragraph_of_its_page(holder):
    """Forms repeat the same box on every page, and a book is quoted again and again."""
    control = TextBox if holder == "TextBox" else Footnote
    body = [Para((text,), (control(["같은 글"]),)) for text in ("하나", "둘", "셋")]
    pages = [
        page(line(text, n), node(holder, line("같은 글", 0, y=900))) for n, text in enumerate(("하나", "둘", "셋"))
    ]
    result, _ = mapped([body], *pages)
    assert (placed(result), result.missed) == ([(1, 1), (1, 2), (2, 3), (2, 4), (3, 5), (3, 6)], 0)


def test_the_paragraphs_of_a_page_that_two_sections_share_say_nothing_about_a_box():
    """Both count their paragraphs from the beginning, so the numbers of the one would point into the other."""
    body = [Para((text,), (TextBox(["같은 글"]),)) for text in ("하나", "둘")]
    result, _ = mapped(
        [body, ["셋"]], page(line("둘", 1), line("셋", 0), node("TextBox", line("같은 글", 0))), page(), starts=[0, 1]
    )
    assert (placed(result), result.missed) == ([(1, 3), (1, 5)], 1)


def test_the_boxes_between_two_that_are_known_are_those_the_file_has_there():
    """A document made from a PDF has a box for every word, and most words come again."""
    words = ["농가", "에", "서", "는", "농가", "에", "맞는", "농가", "에"]
    body = [Para(("",), tuple(TextBox([word]) for word in words))]
    result, texts = mapped([body], page(*[node("TextBox", line(w, 0, y=30.0 * n)) for n, w in enumerate(words)]))
    assert (placed(result), result.missed) == ([(1, 2 + n) for n in range(len(words))], 0)
    assert texts[1:] == words


@pytest.mark.parametrize("words", [2000, 7], ids=["words of their own", "words that come again"])
def test_a_document_with_a_box_for_every_word_is_read_in_a_moment(words):
    """Comparing each printed box with each of the file took half a minute for ten pages, and the build has an end."""
    said = ["말%04d" % (n * 7919 % words) for n in range(2000)]
    body = [Para(("",), tuple(TextBox([word]) for word in said))]
    paragraphs = read_paragraphs("a.hwp", hwp(body))
    drawn = page(*[node("TextBox", line(word, 0, y=n * 0.45)) for n, word in enumerate(said)])
    began = time.process_time()
    result = map_hwp("a.hwp", paragraphs, [0], [drawn])
    assert time.process_time() - began < cpu_budget(4)
    assert [mark.line for mark in result.marks] == [2 + n for n in range(2000)]


@settings(max_examples=400)
@given(
    texts=st.lists(st.text("ab1①ﬁi.·가 ", max_size=4), max_size=8),
    printed=st.text("ab1①ﬁi.·가 ", min_size=1, max_size=6),
)
@example(texts=["", "a"], printed="1a")
def test_the_letters_leave_out_no_paragraph_that_holds_a_line(texts, printed):
    """A line is compared with those alone that Letters gives, so one it leaves out would be a line without a place."""
    letters = Letters()
    keys = [key_of(text) for text in texts]
    for index, key in enumerate(keys):
        letters.add(index, key)
    said = key_of(printed)
    held = {
        index
        for index, key in enumerate(keys)
        for form in zip(said, key, strict=True)
        for placed in (True, False)
        if label_in(*form, placed=placed) is not None
    }
    given_out = list(letters.holders(said))
    assert held <= set(given_out) and given_out == sorted(given_out)


def test_boxes_that_are_not_printed_as_the_file_has_them_are_not_told_apart():
    """One more or one less than the file has there, or another order: then nothing says which is which."""
    body = [Para(("",), tuple(TextBox([word]) for word in ("앞", "글", "글", "뒤")))]
    for words in (["앞", "글", "뒤"], ["앞", "글", "글", "글", "뒤"], ["뒤", "글", "글", "앞"]):
        result, _ = mapped([body], page(*[node("TextBox", line(w, 0, y=30.0 * n)) for n, w in enumerate(words)]))
        assert result.missed == words.count("글")


def test_a_box_that_prints_only_a_part_of_one_in_the_file_does_not_decide_for_it():
    """A box is on one page, all of it: a printed one with less text in it is more likely another."""
    boxes = (TextBox(["2023 결산"]), TextBox(["", "결산"]))
    result, texts = mapped([[Para(("",), boxes)]], page(node("TextBox", line("결산", 0))))
    assert [texts[mark.line - 1] for mark in result.marks] == ["결산"]


def test_the_notes_at_the_end_are_counted_on_behind_the_paragraphs_of_the_body():
    """rhwp prints them as lines of the body whose numbers begin where the body's end; exam papers put the answers
    there."""
    notes = (Footnote(["답 ①", "풀이"], at_end=True), Footnote(["아래 글"]), Footnote(["답 ①"], at_end=True))
    lines = [line("문제", 0), *(line(text, n) for n, text in enumerate(("1) 답 ①", "풀이", "2) 답 ①", "답 ①"), 2))]
    result, texts = mapped([[Para(("문제",), notes), "끝"]], page(*lines))
    assert texts == ["문제", "답 ①", "풀이", "아래 글", "답 ①", "끝"]
    assert (placed(result), result.missed) == ([(1, 1), (1, 2), (1, 3), (1, 5)], 1)


def test_a_line_of_a_note_says_which_paragraph_of_the_note_it_is():
    """rhwp counts the paragraphs of a footnote down from a large number."""
    first = (1 << 64) - 2001
    notes = (Footnote(["가. 같은 말", "나. 다른 말"]), Footnote(["다. 또 다른 말", "같은 말"]))
    lines = [line("같은 말", first - 1), line("다른 말", first - 1, y=200)]
    result, _ = mapped([[Para(("본문",), notes)]], page(node("FootnoteArea", lines[0]), node("FootnoteArea", lines[1])))
    assert (placed(result), result.missed) == ([(1, 5), (1, 3)], 0)


def test_the_text_of_a_master_page_is_neither_marked_nor_counted():
    """It is printed on every page and has no paragraph, as a header has none."""
    result, _ = mapped(
        [["하나"]], page(line("하나", 0), *[line("대외비", (1 << 64) - 1, y=300.0 + n) for n in range(9)])
    )
    assert (placed(result), result.missed) == ([(1, 1)], 0)


def test_a_letter_alone_is_not_the_number_of_an_empty_paragraph():
    """A number or a letter with a full stop is; a letter is a text that stands somewhere else."""
    result, _ = mapped([["", "", ""]], page(line("S", 0), line("가.", 1), line("3", 2)))
    assert (placed(result), result.missed) == ([(1, 2), (1, 3)], 1)


def test_the_next_line_of_a_box_follows_the_line_before_it():
    """A few characters fit several boxes; right below a line of the same paragraph they are its end."""
    body = [Para(("본문",), (TextBox(["길게 이어지는 글이다."]), TextBox(["다른 글이다."])))]
    inside = [line("길게 이어지는", y=100), line("글이다.", y=120)]
    result, _ = mapped([body], page(node("TextBox", *inside)))
    assert placed(result) == [(1, 2), (1, 2)]
    alone, _ = mapped([body], page(node("TextBox", inside[1])))
    assert (alone.marks, alone.missed) == ([], 1)
    apart, _ = mapped([body], page(node("TextBox", inside[0]), line("본문", 0), node("TextBox", inside[1])))
    assert (placed(apart), apart.missed) == ([(1, 2), (1, 1)], 1)


def test_a_note_that_is_printed_to_its_end_gets_no_more_lines():
    """The next note can say what the one before it says somewhere."""
    notes = [Para(("본문",), (Footnote(["같은 책, 12쪽"]), Footnote(["같은 책"])))]
    result, _ = mapped([notes], page(node("Footnote", line("1) 같은 책, 12쪽", y=900), line("2) 같은 책", y=920))))
    assert (placed(result), result.missed) == ([(1, 2), (1, 3)], 0)


def test_a_note_goes_on_only_where_its_last_line_ended():
    """A line that repeats words from earlier in the note is the next note."""
    long = "같은 책을 보라. 그 밖의 문헌은 부록에 있다."
    notes = [Para(("본문",), (Footnote([long]), Footnote(["같은 책을 보라."])))]
    first, second = "같은 책을 보라. 그 밖의", "문헌은 부록에 있다."
    result, _ = mapped([notes], page(node("Footnote", line(first), line(second), line("같은 책을 보라."))))
    assert placed(result) == [(1, 2), (1, 2), (1, 3)]


def test_a_line_that_two_notes_hold_belongs_to_the_one_that_is_not_printed_yet():
    """The note above has nothing left to print."""
    notes = [Para(("본문",), (Footnote(["같은 책을 보라."]), Footnote(["같은 책을 보라. 그리고 더 있다."])))]
    result, _ = mapped([notes], page(node("Footnote", line("같은 책을 보라."), line("2) 같은 책을"))))
    assert placed(result) == [(1, 2), (1, 3)]


def test_a_note_that_goes_on_from_the_page_before_keeps_its_lines():
    """Its first line here can repeat words from its beginning, so how far it is printed is not known."""
    notes = [Para(("본문",), (Footnote(["반복 말. 하나. 반복 말. 둘째 글"]), Footnote(["둘째 글도 있다."])))]
    result, _ = mapped([notes], page(node("Footnote", line("반복 말."), line("둘째 글"))))
    assert placed(result) == [(1, 2), (1, 2)]


def test_notes_that_repeat_a_part_of_the_one_above_are_not_given_to_it():
    """The one above is printed to its end, and the two below read the same."""
    notes = [Para(("본문",), (Footnote(["김철수, 위의 책, 12쪽"]), Footnote(["위의 책"]), Footnote(["위의 책"])))]
    printed = [line("1) 김철수, 위의 책, 12쪽"), line("2) 위의 책"), line("3) 위의 책")]
    result, _ = mapped([notes], page(node("Footnote", *printed)))
    assert (placed(result), result.missed) == ([(1, 2)], 2)


def test_a_line_that_ends_in_the_text_of_another_box_is_not_that_box():
    """What stands in front of a paragraph's own text must look as a label does, so words in front of it do not. A line
    that is part of one paragraph as it stands is that one's, whatever another is with a label."""
    body = [Para(("본문",), (TextBox(["자료 분석 보고서작성"]), TextBox(["분석"]), TextBox(["조항"])))]
    result, _ = mapped([body], page(node("TextBox", line("자료 분석")), node("TextBox", line("다른 조항", y=200))))
    assert (placed(result), result.missed) == ([(1, 2)], 1)
    notes = [Para(("본문",), (Footnote(["미주입니다."]), Footnote(["둘째 각주입니다."]), Footnote(["니다."])))]
    result, _ = mapped([notes], page(node("Footnote", line("1) 미주입니다."), line("ii) 둘째 각주입니다.", y=200))))
    assert (placed(result), result.missed) == ([(1, 2), (1, 3)], 0)


@pytest.mark.parametrize(
    ("text", "said"),
    [("1", "ⅱ. 1"), ("f", "사. f"), ("", "1."), ("", "제12조"), ("1", "1.1"), ("표", "표 7 표"), ("가", "나 가")],
    ids=["a number", "a letter", "nothing", "nothing, a long label", "itself", "a caption", "any letter"],
)
def test_a_line_that_names_its_place_holds_a_short_text_behind_a_label(text, said):
    """A cell can say no more than a number, and a list item can be empty: the layout says which paragraph it is, and
    its text is all there is behind the number."""
    result, _ = mapped([["앞", text, "뒤"]], page(line(said, 1)))
    assert (placed(result), result.missed) == ([(1, 2)], 0)
    other, _ = mapped([["앞", text, "뒤"]], page(line("앞의 글이 아닌 것", 1), line("길고 긴 다른 글이 여기 있다", 2)))
    assert (other.marks, other.missed) == ([], 2)


def test_a_line_of_dots_belongs_to_the_line_above():
    """It has no letters, so the letters cannot say that the paragraph above is printed to its end."""
    body = [Para(("본문",), (TextBox(["서명 ........"]), TextBox(["성명 ........"])))]
    boxes = [node("TextBox", line(word), line("....")) for word in ("서명", "성명")]
    result, _ = mapped([body], page(*boxes))
    assert placed(result) == [(1, 2), (1, 2), (1, 3), (1, 3)]


def test_two_notes_that_read_the_same_are_told_apart_by_nothing():
    """A miss is better than a guess."""
    notes = [Para(("본문",), (Footnote(["같은 책"]), Footnote(["같은 책"])))]
    result, _ = mapped([notes], page(node("Footnote", line("같은 책"))))
    assert (result.marks, result.missed) == ([], 1)


def test_only_neighbouring_lines_without_a_place_follow_each_other():
    """A line that names its place is judged by that place, and it lends its paragraph to no line after it."""
    body = [Para(("본문 글이다.",), (TextBox(["길게 이어지는 글이다."]), TextBox(["다른 글이다."])))]
    after_body, _ = mapped([body], page(line("본문", 0), node("TextBox", line("글이다."))))
    assert (placed(after_body), after_body.missed) == ([(1, 1)], 1)
    after_box, _ = mapped([body], page(node("TextBox", line("길게 이어지는")), line("이어지는", 0)))
    assert (placed(after_box), after_box.missed) == ([(1, 2)], 1)


def test_headers_and_footers_are_neither_marked_nor_counted():
    """Their text is not among the paragraphs, so counting it as missed would refuse documents that are fine."""
    running = [node("Header", line("쪽 머리", 0)), node("Footer", line("하나", 0))]
    result, _ = mapped([["하나"]], page(*running, line("하나", 0)))
    assert (placed(result), result.missed) == ([(1, 1)], 0)


def test_a_page_that_begins_in_one_section_can_go_on_in_the_next():
    """The layout names the section of a page's beginning only."""
    result, _ = mapped(
        [["하나"], ["둘"], ["셋"]], page(line("둘", 0), line("셋", 0)), page(line("셋", 0)), starts=[0, 2]
    )
    assert (placed(result), result.missed) == ([(1, 2), (2, 3)], 1)


def test_empty_lines_and_lines_off_the_page_are_passed_over():
    """Neither is something a person can point at."""
    off = node("TextLine", node("TextRun", box=(900, 10, 50, 20), text="하나"), box=(900, 10, 50, 20), pi=0)
    result, _ = mapped([["하나"]], page(line("  ", 0), node("TextLine", pi=0), off))
    assert (result.marks, result.missed) == ([], 0)


@pytest.mark.parametrize(
    "raw",
    [
        b"[]",
        b"not json",
        json.dumps({"type": "Page"}).encode(),
        json.dumps(node("Page", box=(0, 0, 0, 0))).encode(),
        json.dumps(node("Page", node("TextLine", node("TextRun", text="x") | {"bbox": {"x": "1"}}))).encode(),
    ],
)
def test_a_layout_of_another_form_is_an_error(raw):
    """A new rhwp that writes something else must fail the build, not publish an empty map."""
    with pytest.raises(ValueError):
        mapped([["하나"]], raw)


def test_a_layout_that_nests_too_deep_is_an_error():
    """The tree comes from a program that read an untrusted file."""
    tree = line("하나", 0)
    for _ in range(300):
        tree = node("Group", tree)
    with pytest.raises(ValueError, match="too deep"):
        mapped([["하나"]], page(tree))


def test_the_sections_of_the_pages_are_read_and_checked():
    """One section number for each page, else an error."""
    assert page_sections(b'{"pages": [{"section": 0}, {"section": 2, "more": 1}]}') == [0, 2]
    for raw in (
        b"{}",
        b'{"pages": []}',
        b'{"pages": [{}]}',
        b'{"pages": [{"section": -1}]}',
        b'{"pages": [{"section": true}]}',
    ):
        with pytest.raises(ValueError):
            page_sections(raw)


WORDS = st.text(alphabet="가나다ab1 .", min_size=1, max_size=8)
PLACES = st.tuples(st.integers(0, 6), st.integers(0, 2), st.integers(0, 2), st.integers(0, 2))


@example(outline=[("a11", [])], printed=[("111", (0, 0, 0, 0))])
@example(outline=[("가", [])], printed=[("1가 ", (0, 0, 0, 0))])
@settings(max_examples=150, deadline=None)
@given(
    outline=st.lists(st.tuples(WORDS, st.lists(WORDS, max_size=3)), min_size=1, max_size=5),
    printed=st.lists(st.tuples(WORDS, PLACES), max_size=12),
)
def test_a_mark_always_names_a_paragraph_that_holds_the_printed_text(outline, printed):
    """Whatever a layout claims about places, right or wrong, a line ends on a paragraph with its text or on none."""
    body = [Para((text,), (Table([[[cell] for cell in cells]]),) if cells else ()) for text, cells in outline]
    nodes = []
    for text, (para, how, row, col) in printed:
        inner = line(text, para, y=10.0 + len(nodes))
        if how == 1:
            inner = node("Table", node("Cell", inner, row=row, col=col), pi=para, ci=row)
        elif how == 2:
            inner = node("TextBox", inner)
        nodes.append(inner)
    result, texts = mapped([body], page(*nodes))
    said = {round((10.0 + at) / TALL, 6): text for at, (text, _) in enumerate(printed)}
    for mark in result.marks:
        seen, own = said[mark.rect[1]], texts[mark.line - 1]
        letters, whole = key_of(seen).plain.letters, key_of(own).plain.letters
        # behind a label of a line that names its place: two letters of the paragraph, or all of a shorter one
        rest = any(letters[cut:] in whole for cut in range(1, len(letters) - 1))
        assert belongs(key_of(seen), key_of(own)) or rest or letters.endswith(whole) and len(whole) < 2
    assert result.found + result.missed == sum(1 for text, _ in printed if text.strip())


# ---------------------------------------------------------------- Word


def piece(text, font, *, top=100, left=80, width=100, height=20):
    """A piece of text as pdftohtml writes it."""
    return '<text top="%s" left="%s" width="%s" height="%s" font="%d">%s</text>' % (
        top,
        left,
        width,
        height,
        font,
        text,
    )


def printed_xml(*pages, fonts=(1, 2, 3)):
    """What pdftohtml writes for these pages; font n has the colour of paragraph fonts[n], or the colour fonts[n] says."""
    specs = "".join(
        '<fontspec id="%d" size="10" family="x" color="%s"/>\n'
        % (n, colour if isinstance(colour, str) else "#%06x" % colour_of(colour))
        for n, colour in enumerate(fonts)
    )
    sheets = [
        '<page number="%d" position="absolute" top="0" left="0" height="1000" width="800">\n%s%s\n</page>'
        % (n, specs if n == 1 else "", "\n".join(body))
        for n, body in enumerate(pages, 1)
    ]
    return ("<pdf2xml>%s</pdf2xml>" % "\n".join(sheets)).encode()


def word(texts, *pages, fonts=(1, 2, 3)):
    """The map of a Word document with these paragraphs, printed as these pages."""
    return drawn_word([Paragraph(text, Place(0, n)) for n, text in enumerate(texts)], *pages, fonts=fonts)


def drawn_word(paragraphs, *pages, fonts=(1, 2, 3), shown=None):
    """The map of a Word document with these paragraphs as they were read, printed as these pages. People see the pages
    `shown`, or the same ones when it is None."""
    count, pieces = coloured_pieces(printed_xml(*pages, fonts=fonts))
    assert count == len(pages)
    _, seen = coloured_pieces(printed_xml(*(pages if shown is None else shown), fonts=fonts))
    return map_word("a.docx", paragraphs, pieces, [found.printed for found in seen])


def test_a_colour_names_the_paragraph_on_every_page():
    """The font list stands on the first page and holds for the rest."""
    result = word(["하나", "둘 셋"], [piece("하나", 0)], [piece("둘", 1), piece("셋", 1, top=140)])
    assert placed(result) == [(1, 1), (2, 2), (2, 2)]
    assert result.marks[0].rect == (0.1, 0.1, 0.125, 0.02)


TURNED = [("Re", 330, 29), ("siz", 347, 30), ("e.", 364, 28)]


def test_a_line_that_is_turned_down_the_page_is_one_mark():
    """pdftohtml gives its pieces no width; each begins where the one above it ends. The letters lie to the right of the
    line they stand on, and top is higher than the text by as much."""
    line = [piece(text, 0, top=top, left=417, width=0, height=tall) for text, top, tall in TURNED]
    beside = [
        piece(text, 1, top=top, left=383, width=0, height=tall) for text, top, tall in [("N", 330, 20), ("ow", 341, 28)]
    ]
    result = word(["Resize.", "Now"], [*line, *beside])
    assert placed(result) == [(1, 1), (1, 2)]
    left, top, width, height = result.marks[0].rect
    assert (left * WIDE, width * WIDE) == pytest.approx((417 - 0.22 * 20, 20), abs=1.5)
    assert (top * TALL, (top + height) * TALL) == pytest.approx((330 + 0.78 * 20, 364 + 0.78 * 20 + 10), abs=8)


def test_a_line_that_is_turned_up_the_page_is_one_mark():
    """Each piece begins where the one below it ends, and the letters lie to the left."""
    pieces = [
        piece(text, 0, top=top, left=61, width=0, height=20) for text, top in [("Ce", 390), ("nt", 373), ("er", 359)]
    ]
    result = word(["Center"], pieces)
    left, top, width, height = result.marks[0].rect
    assert (left * WIDE, width * WIDE) == pytest.approx((61 - 0.78 * 20, 20), abs=0.1)
    assert (top * TALL, (top + height) * TALL) == pytest.approx((359 + 0.78 * 20 - 10, 390 + 0.78 * 20), abs=0.1)


def test_a_turned_piece_alone_stands_around_its_place_and_a_sign_without_a_width_has_none():
    """One piece does not say which way it is turned, and a mark above a letter is no turned text."""
    result = word(["값", "\u0301"], [piece("값", 0, top=200, left=400, width=0), piece("\u0301", 1, left=300, width=0)])
    assert placed(result) == [(1, 1)]
    left, _, width, _ = result.marks[0].rect
    assert left * WIDE < 400 < (left + width) * WIDE


@pytest.mark.parametrize("way", [1, -1], ids=["down", "up"])
def test_turned_cells_below_each_other_are_lines_of_their_own(way):
    """Those of one column share their place from the left, and nothing else is printed between them."""
    rows = [(row, text) for row in range(3) for text in enumerate(("첫", "째", "칸"))]
    pieces = [piece(text, row, top=200 + 200 * row + way * 20 * n, left=300, width=0) for row, (n, text) in rows]
    result = word(["첫째칸"] * 3, pieces)
    assert placed(result) == [(1, 1), (1, 2), (1, 3)]
    assert all(mark.rect[3] * TALL < 60 for mark in result.marks)


def test_two_paragraphs_on_one_turned_line_have_a_mark_each():
    """A number in front of a turned line has no colour of a paragraph."""
    pieces = [
        piece(text, font, top=top, left=300, width=0)
        for text, font, top in [("1.", 3, 100), ("하나", 0, 130), ("둘", 1, 160)]
    ]
    result = word(["하나", "둘"], pieces, fonts=(1, 2, 3, "#000000"))
    assert placed(result) == [(1, 1), (1, 2)]
    (_, first, _, tall), (_, second, _, _) = (mark.rect for mark in result.marks)
    assert first + tall == pytest.approx(second)


def test_the_pieces_of_a_printed_line_become_one_mark():
    """A line is cut where its font changes; two lines, or two columns, stay two marks."""
    texts = ["하나 둘 셋 넷"]
    result = word(
        texts,
        [
            piece("하나 ", 0, left=80, width=100),
            piece("<b>둘</b>", 0, left=181, width=50, top=98, height=24),
            piece("셋", 0, left=500),
            piece("넷", 0, left=80, top=140),
        ],
    )
    assert [mark.rect for mark in result.marks] == [
        (0.1, 0.098, 0.18875, 0.024),
        (0.625, 0.1, 0.125, 0.02),
        (0.1, 0.14, 0.125, 0.02),
    ]
    assert (result.found, result.missed) == (4, 0)


def test_pieces_side_by_side_but_not_on_one_line_are_not_joined():
    """The last piece of a line can end where the next line, or the next page, begins."""
    below = word(["하나 둘"], [piece("하나", 0), piece("둘", 0, left=181, top=120)])
    assert [mark.rect[1] for mark in below.marks] == [0.1, 0.12]
    assert placed(word(["하나 둘"], [piece("하나", 0)], [piece("둘", 0, left=181)])) == [(1, 1), (2, 1)]


def test_neighbours_of_two_paragraphs_are_not_joined():
    """Two table cells stand side by side as two pieces of one line do."""
    assert placed(word(["하나", "둘"], [piece("하나", 0), piece("둘", 1, left=181)])) == [(1, 1), (1, 2)]


def test_a_colour_that_is_no_paragraph_counts_as_nothing_and_a_wrong_text_as_missed():
    """Headers and charts keep colours of their own; a colour that names a paragraph without the text is a miss."""
    result = word(
        ["하나", "둘"],
        [piece("머리글", 2), piece("검정", 3), piece("둘", 4), piece("하나", 1)],
        fonts=(1, 2, 3, "#000000", "#%06x" % (colour_of(2) ^ 1)),
    )
    assert (result.marks, result.found, result.missed) == ([], 0, 1)


def test_a_line_with_a_field_in_its_paragraph_belongs_to_it_by_the_colour_alone():
    """LibreOffice works a date, a page number or a reference out again, so the page and the file differ in it. One
    field can run over several paragraphs."""
    text, mark = "<w:r><w:t>%s</w:t></w:r>", '<w:r><w:fldChar w:fldCharType="%s"/></w:r>'
    page_of = "<w:r><w:instrText> PAGEREF a </w:instrText></w:r>"
    body = [
        text % "서울, " + "<w:fldSimple w:instr=' DATE '>%s</w:fldSimple>" % (text % "2020년 5월 3일") + text % " 드림",
        "".join((text % "표는 ", mark % "begin", page_of, mark % "separate", text % "12", mark % "end", text % "쪽")),
        text % "목차 " + mark % "begin" + "<w:r><w:instrText> TOC </w:instrText></w:r>" + mark % "separate",
        text % "하나 12",
        text % "둘 34" + mark % "end",
        text % "본문 56",
    ]
    main = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>%s</w:body>'
    raw = docx("x", extra={"word/document.xml": main % "".join("<w:p>%s</w:p>" % p for p in body) + "</w:document>"})
    lines = ["서울, 2026년 12월 24일 드림", "표는 9쪽", "목차", "하나 9", "둘 9", "본문 9"]
    result = drawn_word(
        read_paragraphs("a.docx", raw),
        [piece(line, n, top=100 + 40 * n) for n, line in enumerate(lines)],
        fonts=range(1, 7),
    )
    assert (placed(result), result.missed) == ([(1, n) for n in range(1, 6)], 1)


@pytest.mark.parametrize(
    ("text", "said", "held"),
    [
        ("보이는 글 숨긴 긴 글이 여기에 아주 길게 있다 끝까지 간다", ["보이는 글 끝까지 간다"], True),
        ("하나 숨김 둘 숨김 셋 넷", ["하나 둘 셋 넷"], True),
        ("I prefer w16sdtflw16du", ["I prefer w14"], False),
        ("I prefer ", ["I prefer w14"], True),
        ("가나다라마바사", ["다가"], False),
        ("값", ["값이 큰 다른 글"], False),
    ],
    ids=["one gap", "two gaps", "another word", "more than the file has", "another order", "too short"],
)
def test_a_paragraph_with_hidden_words_is_found_by_all_that_is_printed(text, said, held):
    """The file has words that LibreOffice does not print, so no piece around them reads as the paragraph."""
    pieces = [piece(one, 0, top=100 + 20 * n) for n, one in enumerate(said)]
    result = word([text], pieces)
    assert (bool(result.marks), result.missed) == (held, 0 if held else len(said))


def test_a_line_to_fill_in_belongs_to_the_paragraph_of_its_tab():
    """Word and LibreOffice print a tab as a row of signs, which are not in the text."""
    texts = ["  forduló 20  ", " ", "", "다른 글"]
    said = ["______ forduló", "20 ______", "______", "______", "______"]
    pieces = [
        piece(one, font, top=100 + 40 * n) for n, (one, font) in enumerate(zip(said, (0, 0, 1, 2, 3), strict=True))
    ]
    result = word(texts, pieces, fonts=(1, 2, 3, 4))
    assert (placed(result), result.missed) == ([(1, 1), (1, 1), (1, 2)], 2)


def test_a_bound_control_belongs_to_its_paragraph_by_the_colour_alone():
    """LibreOffice prints the document's title as it is now where Word left the one it last knew. That goes for the
    paragraphs the control stands in or holds, and not for the one a box with such a control hangs on."""
    run, bound = (
        "<w:r><w:t>%s</w:t></w:r>",
        "<w:sdt><w:sdtPr><w:dataBinding/></w:sdtPr><w:sdtContent>%s</w:sdtContent></w:sdt>",
    )
    box = "<w:r><w:drawing><w:txbxContent>%s</w:txbxContent></w:drawing></w:r>" % (
        bound % "<w:p>%s</w:p>" % (run % "옛 값")
    )
    inner = "<w:sdt><w:sdtContent>%s</w:sdtContent></w:sdt>" % (run % "옛 값")
    body = [run % "제목: " + bound % (run % "옛 값"), run % "상자" + box, run % "본문"]
    main = (
        "".join("<w:p>%s</w:p>" % p for p in body) + bound % ("<w:p>%s</w:p>" % inner) + "<w:p>%s</w:p>" % (run % "끝")
    )
    names = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    raw = docx("x", extra={"word/document.xml": "<w:document %s><w:body>%s</w:body></w:document>" % (names, main)})
    paragraphs = read_paragraphs("a.docx", raw)
    assert [p.text for p in paragraphs] == ["제목: 옛 값", "상자", "옛 값", "본문", "옛 값", "끝"]
    lines = [piece("새로운 값", n, top=100 + 40 * n) for n in range(6)]
    result = drawn_word(paragraphs, lines, fonts=range(1, 7))
    assert (placed(result), result.missed) == ([(1, 1), (1, 3), (1, 5)], 3)


def plain(*texts, fields=()):
    """Paragraphs of the body with these texts; those whose numbers are in fields hold a field."""
    return [Paragraph(text, Place(0, n), n + 1 in fields) for n, text in enumerate(texts)]


def test_a_line_that_people_see_at_another_place_gets_no_mark():
    """The marked copy broke the second paragraph into fewer lines, so all behind it lies higher there. What lies where
    people see it keeps its mark."""
    marked = [piece("첫 줄", 0), piece("둘째 줄이 길다", 1, top=120), piece("셋째 줄", 2, top=140)]
    seen = [piece("첫 줄", 0), piece("둘째 줄이", 1, top=120), piece("길다", 1, top=140), piece("셋째 줄", 2, top=160)]
    result = drawn_word(plain("첫 줄", "둘째 줄이 길다", "셋째 줄"), marked, shown=[seen])
    assert (placed(result), result.missed) == ([(1, 1)], 2)


def test_a_number_beside_a_line_that_moved_gets_no_mark():
    """The row that people see there has the same number, and it is another paragraph's."""
    rows = [("서울", "5"), ("부산", "5"), ("대구", "5")]
    marked = [
        piece(text, 2 * n + at, top=100 + 20 * n, left=80 + 300 * at)
        for n, row in enumerate(rows)
        for at, text in enumerate(row)
    ]
    seen = [
        piece(text, 0, top=120 + 20 * n, left=80 + 300 * at)
        for n, row in enumerate(rows)
        for at, text in enumerate(row)
    ]
    texts = [text for row in rows for text in row]
    fonts = range(1, 7)
    assert drawn_word(plain(*texts), marked, fonts=fonts).missed == 0
    result = drawn_word(plain(*texts), marked, fonts=fonts, shown=[seen])
    assert (placed(result), result.missed) == ([], 6)


def test_a_line_cut_into_other_pieces_is_at_the_same_place():
    """The author's colours cut a line where the marked copy has one colour, and bold letters make a piece higher."""
    marked = [piece("하나 <b>둘</b> 셋", 0, top=98, width=300, height=22), piece("넷", 1, top=130)]
    seen = [
        piece("하나", 0),
        piece("<b>둘</b>", 1, left=180, top=98, height=22),
        piece("셋 ", 0, left=280),
        piece("넷", 2, top=130),
    ]
    result = drawn_word(plain("하나 둘 셋", "넷"), marked, shown=[seen])
    assert (placed(result), result.missed) == ([(1, 1), (1, 2)], 0)


def test_a_cell_that_people_see_joined_to_the_number_beside_it_is_at_the_same_place():
    """Both are black there, so pdftohtml makes one piece of them, which is taller; the marked copy has two."""
    marked = [piece("i.", 1, width=10), piece("004", 0, left=98, top=108)]
    result = drawn_word(plain("004"), marked, fonts=(1, "#000000"), shown=[[piece("i.004", 1, height=28)]])
    assert (placed(result), result.missed) == ([(1, 1)], 0)
    lower = [piece("i.004", 1, height=28, top=122)]
    assert drawn_word(plain("004"), marked, fonts=(1, "#000000"), shown=[lower]).missed == 1


def test_a_field_that_the_two_copies_print_differently_keeps_its_mark_and_that_of_its_line():
    """The clock went on between the two copies, and the name of the file is another."""
    paragraphs = plain("인쇄: 1시 1분 1초", "표의 칸", fields=(1,))
    marked = [piece("인쇄: 9시 5분 8초", 0), piece("표의 칸", 1, left=400)]
    seen = [piece("인쇄: 9시 5분 7초", 0), piece("표의 칸", 1, left=400)]
    result = drawn_word(paragraphs, marked, shown=[seen])
    assert (placed(result), result.missed) == ([(1, 1), (1, 2)], 0)


def test_markup_and_entities_in_the_text_are_read():
    """pdftohtml escapes the text and wraps bold and links in tags."""
    _, pieces = coloured_pieces(printed_xml([piece('<a href="x"><b>A &amp; B</b></a> &lt;c&gt;', 0), piece(" ", 0)]))
    assert [found.printed.text for found in pieces] == ["A & B <c>"]


def test_a_line_that_runs_from_right_to_left_belongs_to_its_paragraph():
    """pdftohtml writes such a piece from the left as it lies on the page, but the two letters of an Arabic ligature in
    the order they are read. Digits and Latin letters in it are pieces of their own."""
    texts = ["השנה נמכרו 1,250 יחידות בעיר", "السلام عليكم والإسلام"]
    first, last = texts[0].split(" 1,250 ")
    signs = re.findall("\u0644[\u0622\u0623\u0625\u0627]|.", texts[1])
    result = word(
        texts,
        [piece(last[::-1], 0), piece("1,250", 0, left=300), piece(first[::-1], 0, left=500)],
        [piece("".join(reversed(signs)), 1)],
    )
    assert (placed(result), result.missed) == ([(1, 1), (1, 1), (1, 1), (2, 2)], 0)


@pytest.mark.parametrize(
    ("text", "read"),
    [
        (
            "\u0642\u0627\u0644 \u0644\u0650\u0623\u064e\u0646\u064e\u0651",
            "\u0642\u0627\u0644 \u064e\u0623\u0650\u0644\u0651\u064e\u0646",
        ),
        (
            "\u0627\u0644\u0633\u064e\u0651\u0644\u064e\u0627\u0645\u064f",
            "\u0627\u0644\u0651\u064e\u0633\u0627\u064e\u0644\u064f\u0645",
        ),
        (
            "\u0627\u0644\u0633\u064e\u0651\u0644\u064e\u0627\u0645\u064f \u0639\u064e\u0644\u064e\u064a\u0652\u0643\u064f\u0645\u0652"
            " \u0648\u064e\u0627\u0644\u0625\u0650\u0633\u0652\u0644\u064e\u0627\u0645\u064f",
            "\u0627\u0644\u0633\u0651\u064e\u064e \u0644\u064e\u0627\u0645\u064f \u0639\u064e\u0644\u064e\u064a\u0652\u0643\u064f\u0645\u0652"
            " \u0648\u064e\u0627\u0650\u0625\u0644\u0650\u0633\u0652 \u0644\u064e\u0627\u0645\u064f",
        ),
    ],
    ids=["he said because", "peace", "a greeting, by LibreOffice 7.3"],
)
def test_an_arabic_line_with_vowel_signs_belongs_to_its_paragraph(text, read):
    """A sign between the two letters of a ligature hides neither of them. The lines are as LibreOffice printed them,
    in the order they are read."""
    result = word([text], [piece(read[::-1], 0)])
    assert (placed(result), result.missed) == ([(1, 1)], 0)


def test_a_piece_that_reads_otherwise_belongs_to_a_paragraph_that_was_read_in_its_colour():
    """LibreOffice lengthens an Arabic word to fill a line, and pdftohtml writes those strokes as some Latin letter. The
    raised number of a note is in no text either. A colour in which nothing reads as the paragraph is a miss."""
    text = "السبل الملائمة مثال السياسات"
    result = word(
        [text, "하나", "둘"],
        [piece("السaaبل المالئمaaة"[::-1], 0), piece(text.split()[2][::-1], 0, top=140), piece("하나", 1, top=180)],
        [piece("12", 1), piece("셋", 2, top=140)],
    )
    assert (placed(result), result.missed) == ([(1, 1), (1, 1), (1, 2), (2, 2)], 1)


def told(low, high):
    """A length as pdftohtml writes one."""
    return st.integers(low * 10_000, high * 10_000).map(lambda parts: parts / 10_000)


PLACED = st.tuples(told(-20, 820), told(-20, 1020), told(0, 60), told(0, 60))


@given(st.lists(st.tuples(PLACED, st.integers(0, 1)), max_size=8))
@example([((391.4264, 298.0, 0.0008, 10.8), 0), ((384.0, 298.0, 6.05, 10.8), 0)])  # a combining sign before its letter
@example([((800 - 0.0004, 100.0, 60.0, 0.0004), 0)])
def test_every_map_of_a_word_document_can_be_read_again(found):
    """One mark without a width makes the whole map unreadable, and then no drag in the document finds a paragraph."""
    pieces = [piece("가", font, left=x, top=y, width=w, height=h) for (x, y, w, h), font in found]
    result = word(["가", "가"], pieces)
    _, marks = typst_parse.parse(typst_parse.decode(encode_map(result, 1).encode()))
    assert marks == result.marks


def test_output_without_pages_is_an_error():
    """An empty answer is not a document without text."""
    for raw in (
        b"",
        b"<pdf2xml></pdf2xml>",
        b'<page number="1" position="absolute" top="0" left="0" height="0" width="0">',
    ):
        with pytest.raises(ValueError):
            coloured_pieces(raw)


@settings(max_examples=200, deadline=None)
@given(st.binary(max_size=300))
def test_any_bytes_are_pieces_or_an_error(raw):
    """The reader never stops with another error."""
    head = b'<page number="1" position="absolute" top="0" left="0" height="1000" width="800"><fontspec id="0" color="#000001"/>'
    with contextlib.suppress(ValueError):
        coloured_pieces(head + raw)


# ---------------------------------------------------------------- the result


@pytest.mark.parametrize(
    ("found", "missed", "fits"),
    [(0, 0, True), (0, 1, False), (1, 5, True), (1, 6, False), (114, 6, True), (113, 6, False)],
)
def test_a_document_is_refused_only_when_more_than_a_few_lines_find_no_paragraph(found, missed, fits):
    """Five lines are free; beyond that a twentieth of all lines may miss. A document with text must find some."""
    assert MapResult([], found, missed).fits is fits


def test_the_map_is_written_in_the_form_the_line_lookup_reads():
    """The published file goes through the reader of Typst maps."""
    result, _ = mapped([["하나", "둘"]], page(line("하나", 0)), page(line("둘", 1)))
    assert typst_parse.parse(typst_parse.decode(encode_map(result, 2).encode())) == (2, result.marks)
