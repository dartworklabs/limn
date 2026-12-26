"""limn.paragraph_edit.document_edit_service - one paragraph of a HWP or Word document changed, and nothing else.

The property tests make documents of every kind Limn reads and compare what is there before and after a change; the
readers and the bytes outside the paragraph are the judges. That word processors open the result is checked with rhwp
and LibreOffice in test_edited_documents.py.

Run: uv run pytest -q src/limn/paragraph_edit/tests/test_document_edit.py
"""

import re
import struct
import time
import zipfile
import zlib
from io import BytesIO

import pytest
from hypothesis import given, settings, strategies as st

from limn.paragraph_edit import document_edit_service
from limn.paragraph_edit.document_edit_service import edited
from limn.paragraph_edit.edit_values import (
    CannotChange,
    DeleteParagraph,
    InsertParagraph,
    NoSuchParagraph,
    ReadsOtherwise,
    SetWording,
)
from limn.paragraph_edit.wording_parse import NotOneParagraph, wording
from limn.platform import hwp_text
from limn.platform.ole import Ole
from limn.platform.paragraph_parts import Unreadable
from limn.platform.paragraphs import read_paragraphs

from helpers_cpu import cpu_budget
from helpers_office import Footnote, Para, Table, TextBox, docx, hwp, hwpx, hwpx_paragraph, ole, record

KINDS = {".hwp": hwp, ".hwpx": hwpx, ".docx": lambda body: docx(*body)}
KIND = pytest.mark.parametrize("suffix", KINDS)


def texts(name, raw):
    """The paragraphs' texts."""
    return [paragraph.text for paragraph in read_paragraphs(name, raw)]


def changed(name, raw, edit):
    """The changed file; the change must have been made."""
    made = edited(name, raw, edit)
    assert isinstance(made, tuple), made
    return made


# ---------------------------------------------------------------- any document, any change

TEXT = st.text(alphabet="가나다 <&>\"'a1.😀", max_size=6)
RUNS = st.lists(TEXT, min_size=1, max_size=3)


def paragraphs(depth):
    """Paragraphs that may hold controls with paragraphs of their own, `depth` levels down."""
    if not depth:
        return st.builds(Para, RUNS)
    inner = st.lists(paragraphs(depth - 1), min_size=1, max_size=3)
    table = st.integers(1, 2).flatmap(
        lambda wide: st.builds(Table, st.lists(st.lists(inner, min_size=wide, max_size=wide), min_size=1, max_size=2))
    )
    control = st.one_of(table, st.builds(TextBox, inner), st.builds(Footnote, inner))
    return st.builds(Para, RUNS, st.lists(control, max_size=2))


BODIES = st.lists(paragraphs(2), min_size=1, max_size=4)


@KIND
@settings(max_examples=120, deadline=None)
@given(body=BODIES, data=st.data())
def test_only_the_paragraph_asked_for_reads_otherwise_afterwards(suffix, body, data):
    """Set, insert and delete on any paragraph of any document: the texts are the old ones with that one change, or
    the change is refused. A refused setting is one of Word's text boxes and nothing else, since no control lies
    within these texts."""
    raw = KINDS[suffix](body)
    before = texts("a" + suffix, raw)
    at = data.draw(st.integers(0, len(before) - 1))
    text = data.draw(TEXT)

    made = edited("a" + suffix, raw, SetWording(at + 1, before[at], text))
    if isinstance(made, tuple):
        assert texts("a" + suffix, made[0]) == [*before[:at], text, *before[at + 1 :]]
    elif text != before[at]:
        assert suffix == ".docx" and "text box" in made.why

    made = edited("a" + suffix, raw, InsertParagraph(at + 1, text))
    if isinstance(made, tuple):
        new = made[1] - 1
        assert new > at and texts("a" + suffix, made[0]) == [*before[:new], text, *before[new:]]
    else:
        assert suffix == ".docx" and "text box" in made.why

    made = edited("a" + suffix, raw, DeleteParagraph(at + 1, before[at]))
    if isinstance(made, tuple):
        assert texts("a" + suffix, made[0]) == [*before[:at], *before[at + 1 :]]


@KIND
@settings(max_examples=60, deadline=None)
@given(body=BODIES, data=st.data())
def test_a_change_and_its_opposite_bring_back_every_text_and_place(suffix, body, data):
    """An inserted paragraph can be deleted again, and a changed one changed back."""
    raw = KINDS[suffix](body)
    before = read_paragraphs("a" + suffix, raw)
    at = data.draw(st.integers(0, len(before) - 1))
    made = edited("a" + suffix, raw, InsertParagraph(at + 1, "새 글"))
    if isinstance(made, tuple):
        back, _ = changed("a" + suffix, made[0], DeleteParagraph(made[1], "새 글"))
        assert read_paragraphs("a" + suffix, back) == before
    made = edited("a" + suffix, raw, SetWording(at + 1, before[at].text, "새 글"))
    if isinstance(made, tuple):
        back, _ = changed("a" + suffix, made[0], SetWording(at + 1, "새 글", before[at].text))
        assert read_paragraphs("a" + suffix, back) == before


# ---------------------------------------------------------------- bytes and looks


def parts(raw):
    """{entry: its bytes} of a zipped document, with each entry's own time and method."""
    with zipfile.ZipFile(BytesIO(raw)) as archive:
        return {i.filename: (i.date_time, i.compress_type, archive.read(i)) for i in archive.infolist()}


@pytest.mark.parametrize("suffix", [".hwpx", ".docx"])
def test_every_byte_outside_the_paragraph_stays(suffix):
    """Pictures, styles and the other paragraphs are not written anew."""
    body = ["첫째", Para(("굵은 ", "글"), (Table([[["칸"]]]),)), "셋째"]
    extra = {"BinData/a.png": b"\x89PNG\0\1"}
    raw = hwpx(body, extra=extra) if suffix == ".hwpx" else docx(*body, extra=extra)
    new, _ = changed("a" + suffix, raw, SetWording(1, "첫째", "첫 문단"))
    old, now = parts(raw), parts(new)
    main = "Contents/section0.xml" if suffix == ".hwpx" else "word/document.xml"
    assert list(old) == list(now)
    assert [name for name in old if old[name] != now[name]] == [main]
    want = old[main][2].replace("첫째".encode(), "첫 문단".encode())
    if suffix == ".hwpx":  # the changed paragraph's own laid-out lines go
        want = want.replace(LINES, b"", 1)
    assert now[main][2] == want


LINES = b'<hp:linesegarray><hp:lineseg textpos="0"/></hp:linesegarray>'


def test_every_stream_of_a_hwp_file_but_the_section_stays():
    """The file's other parts are copied as they are."""
    raw = hwp(["하나"], ["둘"])
    new, _ = changed("a.hwp", raw, SetWording(2, "둘", "두 번째"))
    old, now = Ole(raw), Ole(new)
    assert list(old.streams) == list(now.streams)
    assert [name for name in old.streams if old.read(name) != now.read(name)] == ["BodyText/Section1"]


def section(raw):
    """The records of the first section as (tag, level, data)."""
    return [r[:3] for r in hwp_text.records(hwp_text.read_sections(Ole(raw))[0].body)]


def hwp_with(shapes, text="가나다라마", ranges=()):
    """A .hwp file whose one paragraph has these character shapes [(first unit, shape)], lines and marked ranges."""
    units = (text + "\r").encode("utf-16-le")
    header = struct.pack("<IIHBBHHHI", len(units) // 2 | 1 << 31, 0, 7, 3, 1, len(shapes), len(ranges), 2, 99) + b"\0\0"
    body = record(66, 0, header) + record(67, 1, units)
    body += record(68, 1, b"".join(struct.pack("<II", *pair) for pair in shapes)) + record(69, 1, b"\1" * 72)
    if ranges:
        body += record(70, 1, b"".join(struct.pack("<3I", *mark) for mark in ranges))
    head = b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000300, 0)
    return ole({"FileHeader": head.ljust(256, b"\0"), "BodyText/Section0": body})


MARK = 2 << 24 | 77  # a highlight with a colour


def shapes_of(raw):
    """The character shapes of the first paragraph, checked against the count in its header."""
    header, *rest = section(raw)
    data = next(data for tag, _, data in rest if tag == 68)
    pairs = list(struct.iter_unpack("<II", data))
    assert struct.unpack_from("<H", header[2], 12) == (len(pairs),)
    return pairs


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("가나다라마바", [(0, 1), (2, 5), (4, 1)]),  # added at the end: as the last character
        ("가나XX라마", [(0, 1), (2, 5), (5, 1)]),  # a replaced character lends its look
        ("가나다라XX마", [(0, 1), (2, 5), (6, 1)]),  # between two looks: as the one before
        ("XX가나다라마", [(0, 1), (4, 5), (6, 1)]),
        ("가마", [(0, 1)]),  # the look in the middle is gone with its words, and the two around it are one
        ("가나다라", [(0, 1), (2, 5), (4, 1)]),
        ("다라마", [(0, 5), (2, 1)]),
        ("가X마", [(0, 1)]),
    ],
)
def test_the_words_that_stay_keep_their_character_shapes(text, want):
    """가나 has shape 1, 다라 shape 5, 마 shape 1; the unit behind them ends the paragraph."""
    new, _ = changed("a.hwp", hwp_with([(0, 1), (2, 5), (4, 1)]), SetWording(1, "가나다라마", text))
    assert shapes_of(new) == want


def test_a_changed_hwp_paragraph_drops_its_lines_and_keeps_the_rest_of_its_header():
    """Lines laid out for the old text would be drawn over each other; the paragraph's look and number stay."""
    new, _ = changed(
        "a.hwp", hwp_with([(0, 1)], ranges=[(1, 3, MARK), (4, 5, MARK + 1)]), SetWording(1, "가나다라마", "가나라마")
    )
    header, *rest = section(new)
    length, control, shape, style, split, _, ranges, lines, number = struct.unpack_from("<IIHBBHHHI", header[2])
    assert (length, control, shape, style, split, ranges, lines, number) == (5 | 1 << 31, 0, 7, 3, 1, 2, 0, 99)
    assert [tag for tag, _, _ in rest] == [67, 68, 70]
    assert list(struct.iter_unpack("<3I", rest[-1][2])) == [(1, 2, MARK), (3, 4, MARK + 1)]


def test_a_range_that_begins_or_ends_in_replaced_words_covers_the_new_ones():
    """Marked text stays marked up to the end of what took its place."""
    raw = hwp_with([(0, 1)], ranges=[(0, 3, MARK), (2, 5, MARK + 1)])
    new, _ = changed("a.hwp", raw, SetWording(1, "가나다라마", "가X마"))
    assert list(struct.iter_unpack("<3I", section(new)[-1][2])) == [(0, 2, MARK), (1, 3, MARK + 1)]


def test_a_hwp_paragraph_without_a_character_has_no_text_record():
    """The word processor writes an empty paragraph so, with a length of one for its end."""
    new, _ = changed("a.hwp", hwp_with([(0, 1)]), SetWording(1, "가나다라마", ""))
    header, *rest = section(new)
    assert struct.unpack_from("<I", header[2])[0] == 1 | 1 << 31
    assert [tag for tag, _, _ in rest] == [68]


def test_a_hwp_paragraph_too_long_for_a_short_record_can_be_changed():
    """A record of 4,095 bytes or more, 2,047 characters here, has its length in a word of its own."""
    for count in (2045, 2046, 2047, 5000):
        long = "가" * count
        new, _ = changed("a.hwp", hwp(["앞", "짧다", "뒤"]), SetWording(2, "짧다", long))
        assert texts("a.hwp", new) == ["앞", long, "뒤"], count


def test_a_new_hwp_paragraph_looks_as_the_one_before_it():
    """Its shape and style are taken over; its page break and its number are not, and the last one of a row says so."""
    new, number = changed("a.hwp", hwp_with([(0, 1), (2, 5)]), InsertParagraph(1, "새 글"))
    records = section(new)
    assert number == 2
    first, second = (data for tag, _, data in records if tag == 66)
    assert struct.unpack_from("<I", first)[0] == 6
    assert struct.unpack_from("<IIHBBHHHI", second) == (4 | 1 << 31, 0, 7, 3, 0, 1, 0, 0, 0)
    assert len(second) == len(first)
    assert records[-1] == (68, 1, struct.pack("<II", 0, 5))


def test_the_list_of_a_cell_counts_its_paragraphs():
    """A word processor reads as many paragraphs as the cell says it has."""

    def counts(raw):
        """What each list header says."""
        return [struct.unpack_from("<I", data)[0] for tag, _, data in section(raw) if tag == 72]

    raw = hwp([Para(("표",), (Table([[["가", "나"], ["다"]]]),))])
    more, number = changed("a.hwp", raw, InsertParagraph(3, "라"))
    assert (number, counts(raw), counts(more)) == (4, [2, 1], [3, 1])
    fewer, _ = changed("a.hwp", raw, DeleteParagraph(3, "나"))
    assert counts(fewer) == [1, 1]


def test_the_last_paragraph_of_a_hwp_row_is_marked_after_a_deletion():
    """The mark moves to the paragraph that is last now."""
    raw, _ = changed("a.hwp", hwp_with([(0, 1)]), InsertParagraph(1, "새 글"))
    new, _ = changed("a.hwp", raw, DeleteParagraph(2, "새 글"))
    (header,) = (data for tag, _, data in section(new) if tag == 66)
    assert struct.unpack_from("<I", header)[0] == 6 | 1 << 31


def test_the_lines_of_the_paragraph_around_a_changed_cell_go_too():
    """A cell that grew moves what stands below it in the paragraph that holds the table."""
    raw = hwpx(["앞", Para(("표",), (Table([[["칸"], ["옆"]]]),)), "뒤"])
    new, _ = changed("a.hwpx", raw, SetWording(3, "칸", "긴 칸"))
    main = parts(new)["Contents/section0.xml"][2].decode()
    lines = LINES.decode()
    assert main.count(lines) == 3  # 앞, 옆 and 뒤 keep theirs
    assert main.count("<hp:p ") == 5
    assert "</hp:tbl><hp:t/></hp:run></hp:p>" in main
    kept, _ = changed("a.hwpx", raw, SetWording(1, "앞", "앞글"))
    assert parts(kept)["Contents/section0.xml"][2].decode().count(lines) == 4


def test_the_lines_of_a_cell_stay_when_the_paragraph_around_it_has_none():
    """The last lines written in a paragraph can be those of a cell in it."""
    cell = "<hp:tc>%s<hp:cellAddr colAddr='0' rowAddr='0'/></hp:tc>" % (
        "<hp:subList>%s</hp:subList>" % hwpx_paragraph("칸")
    )
    table = "<hp:tbl><hp:tr>%s</hp:tr></hp:tbl>" % cell
    raw = hwpx_body('<hp:p id="1"><hp:run charPrIDRef="0"><hp:t>글</hp:t>%s</hp:run></hp:p>' % table)
    new, _ = changed("a.hwpx", raw, SetWording(1, "글", "새 글"))
    assert LINES in parts(new)["Contents/section0.xml"][2]


def test_new_words_between_two_runs_look_as_the_ones_before_them():
    """As when a person types there."""
    new, _ = changed("a.docx", docx(Para(("보통", "굵은"))), SetWording(1, "보통굵은", "보통 X굵은"))
    main = parts(new)["word/document.xml"][2].decode()
    assert '<w:t xml:space="preserve">보통 X</w:t>' in main


def test_words_go_into_the_run_they_replace():
    """The bold run stays bold and the plain one plain."""
    raw = docx(Para(("보통 ", "굵은 말", " 끝")))
    new, _ = changed("a.docx", raw, SetWording(1, "보통 굵은 말 끝", "보통 굵고 긴 말 끝"))
    main = parts(new)["word/document.xml"][2].decode()
    assert '<w:rPr><w:b/></w:rPr><w:t xml:space="preserve">굵고 긴 말</w:t>' in main
    assert '<w:t xml:space="preserve">보통 </w:t>' in main
    assert '<w:t xml:space="preserve"> 끝</w:t>' in main


def test_a_new_paragraph_takes_the_looks_of_the_one_before_it():
    """Paragraph look and the last run's look; a .hwpx paragraph's page break and number stay with the old one."""
    main = parts(docx(Para(("보통 ", "굵은"))))["word/document.xml"][2].decode()
    main = main.replace("<w:p>", '<w:p w:rsidR="1"><w:pPr><w:jc w:val="center"/></w:pPr>')
    raw = rezipped(docx(Para(("보통 ", "굵은"))), "word/document.xml", main)
    new, _ = changed("a.docx", raw, InsertParagraph(1, "새 & 글"))
    assert (
        '</w:p><w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:rPr><w:b/></w:rPr>'
        '<w:t xml:space="preserve">새 &amp; 글</w:t></w:r></w:p>'
    ) in parts(new)["word/document.xml"][2].decode()
    old = hwpx_paragraph(Para(("보통 ", "굵은")))
    ours = old.replace('<hp:p id="0"', '<hp:p id="77" pageBreak="1"')
    made = rezipped(hwpx([Para(("보통 ", "굵은"))]), "Contents/section0.xml", lambda main: main.replace(old, ours))
    new, _ = changed("a.hwpx", made, InsertParagraph(1, "새 글"))
    assert (
        '</hp:p><hp:p id="0" pageBreak="0" paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="1"><hp:t>새 글</hp:t>'
        "</hp:run></hp:p></hs:sec>"
    ) in parts(new)["Contents/section0.xml"][2].decode()


BOLD = "<w:rPr><w:b/></w:rPr>"
RAISED = '<w:rPr><w:rStyle w:val="Mark"/><w:vertAlign w:val="superscript"/></w:rPr>'
TURN = '<w:r>%s<w:fldChar w:fldCharType="%%s"/></w:r>' % RAISED


@pytest.mark.parametrize(
    "end",
    [
        '<w:r>%s<w:footnoteReference w:id="2"/></w:r>' % RAISED,
        '<w:r>%s<w:commentReference w:id="2"/></w:r>' % RAISED,
        '<w:hyperlink w:anchor="a"><w:r>%s<w:t>a link</w:t></w:r></w:hyperlink>' % RAISED,
        "%s<w:r>%s<w:instrText>CITE</w:instrText></w:r>%s<w:r>%s<w:t>[1]</w:t></w:r>%s"
        % (TURN % "begin", RAISED, TURN % "separate", RAISED, TURN % "end"),
        '<w:fldSimple w:instr="CITE"><w:r>%s<w:t>[1]</w:t></w:r></w:fldSimple>' % RAISED,
        "<w:r>%s<w:t>2</w:t></w:r>" % RAISED,
    ],
    ids=["footnote", "comment", "link", "field", "simple-field", "superscript"],
)
def test_a_new_word_paragraph_does_not_look_as_the_mark_at_the_end_of_the_one_before_it(end):
    """The raised number of a footnote or a citation, the small sign of a comment and the blue of a link are the look of
    what they mark, not of the paragraph. One that has nothing else gives the look of its own mark."""
    raw = word_body("<w:p><w:r>%s<w:t>Text</w:t></w:r>%s</w:p>" % (BOLD, end))
    new, _ = changed("a.docx", raw, InsertParagraph(1, "New"))
    run = '<w:p><w:r>%s<w:t xml:space="preserve">New</w:t></w:r></w:p>'
    assert run % BOLD in parts(new)["word/document.xml"][2].decode()
    alone, _ = changed("a.docx", word_body("<w:p>%s</w:p>" % end), InsertParagraph(1, "New"))
    assert run % "" in parts(alone)["word/document.xml"][2].decode()


def rezipped(raw, entry, new):
    """The zipped document with one entry replaced by the text new, or by what new makes of it."""
    out = BytesIO()
    with zipfile.ZipFile(BytesIO(raw)) as old, zipfile.ZipFile(out, "w") as copy:
        for info in old.infolist():
            data = old.read(info)
            if info.filename == entry:
                data = (new(data.decode()) if callable(new) else new).encode()
            copy.writestr(info, data)
    return out.getvalue()


def word_body(xml):
    """A .docx file whose body is xml."""
    start = '<w:p><w:r><w:t xml:space="preserve">X</w:t></w:r></w:p>'
    return rezipped(docx("X"), "word/document.xml", lambda main: main.replace(start, xml))


def hwpx_body(xml):
    """A .hwpx file whose section is xml."""
    return rezipped(hwpx(["X"]), "Contents/section0.xml", lambda main: main.replace(hwpx_paragraph("X"), xml))


def test_a_text_element_that_drops_its_spaces_is_told_to_keep_them():
    """Word ignores a space at the end of a plain text element."""
    raw = word_body("<w:p><w:r><w:t>글</w:t></w:r></w:p>")
    new, _ = changed("a.docx", raw, SetWording(1, "글", "글 "))
    assert '<w:t xml:space="preserve">글 </w:t>' in parts(new)["word/document.xml"][2].decode()


@pytest.mark.parametrize(
    ("suffix", "raw", "want"),
    [
        (".docx", word_body("<w:p/>"), '<w:p><w:r><w:t xml:space="preserve">글</w:t></w:r></w:p>'),
        (
            ".docx",
            word_body("<w:p><w:pPr/></w:p>"),
            '<w:p><w:pPr/><w:r><w:t xml:space="preserve">글</w:t></w:r></w:p>',
        ),
        (
            ".hwpx",
            hwpx_body('<hp:p id="1"><hp:run charPrIDRef="4"/>' + LINES.decode() + "</hp:p>"),
            '<hp:p id="1"><hp:run charPrIDRef="4"/><hp:run charPrIDRef="4"><hp:t>글</hp:t></hp:run></hp:p>',
        ),
        (".hwpx", hwpx_body('<hp:p id="1"/>'), '<hp:p id="1"><hp:run charPrIDRef="0"><hp:t>글</hp:t></hp:run></hp:p>'),
    ],
    ids=["word", "word-look", "hwpx-run", "hwpx"],
)
def test_an_empty_paragraph_can_be_given_text(suffix, raw, want):
    """However the file writes an empty paragraph, the text gets a run of its own."""
    new, _ = changed("a" + suffix, raw, SetWording(1, "", "글"))
    main = parts(new)["Contents/section0.xml" if suffix == ".hwpx" else "word/document.xml"][2].decode()
    assert want in main


def test_text_in_an_empty_word_paragraph_has_the_look_that_waits_for_it():
    """An empty cell of a form keeps the font and size of its text in the mark of its paragraph. What the mark says of
    tracked changes is about the mark alone."""
    look = '<w:rFonts w:eastAsia="맑은 고딕"/><w:sz w:val="28"/>'
    tracked = (
        '<w:ins w:id="1" w:author="A"/><w:moveTo w:id="2"/>',
        '<w:rPrChange w:id="3"><w:rPr><w:b/></w:rPr></w:rPrChange>',
    )
    want = '<w:r><w:rPr>%s</w:rPr><w:t xml:space="preserve">글</w:t></w:r></w:p>' % look
    named = ("<w:ins w:id='1' w:author='a > b'/><w:del w:id=\"2\" w:author=\"A\"></w:del>", "")
    for before, after in (("", ""), tracked, named):
        mark = '<w:pPr><w:jc w:val="center"/><w:rPr>%s%s%s</w:rPr></w:pPr>' % (before, look, after)
        raw = word_body("<w:p>%s</w:p>" % mark)
        new, _ = changed("a.docx", raw, SetWording(1, "", "글"))
        assert "<w:p>" + mark + want in parts(new)["word/document.xml"][2].decode()
    new, _ = changed(
        "a.docx", word_body("<w:p><w:pPr><w:rPr>%s</w:rPr></w:pPr></w:p>" % look), InsertParagraph(1, "글")
    )
    assert "</w:p><w:p><w:pPr><w:rPr>%s</w:rPr></w:pPr>%s" % (look, want) in parts(new)["word/document.xml"][2].decode()


# ---------------------------------------------------------------- refusals


@KIND
def test_a_paragraph_that_reads_otherwise_is_left_alone_and_shown(suffix):
    """Somebody changed it since the caller looked."""
    raw = KINDS[suffix](["지금 글", "둘"])
    assert edited("a" + suffix, raw, SetWording(1, "옛 글", "새 글")) == ReadsOtherwise("지금 글")
    assert edited("a" + suffix, raw, DeleteParagraph(1, "옛 글")) == ReadsOtherwise("지금 글")


@KIND
@pytest.mark.parametrize("number", [0, -1, 3])
def test_a_number_the_document_does_not_have_is_refused(suffix, number):
    """Counting from the end or past it is a mistake."""
    raw = KINDS[suffix](["하나", "둘"])
    for edit in (SetWording(number, "", "x"), InsertParagraph(number, "x"), DeleteParagraph(number, "")):
        assert edited("a" + suffix, raw, edit) == NoSuchParagraph(2)


@KIND
def test_a_change_that_changes_nothing_is_refused(suffix):
    """The caller is told instead of being left to believe that something happened."""
    assert isinstance(edited("a" + suffix, KINDS[suffix](["하나"]), SetWording(1, "하나", "하나")), CannotChange)


@KIND
def test_the_only_paragraph_of_a_body_or_a_cell_stays(suffix):
    """A cell without a paragraph is a damaged file to every word processor."""
    raw = KINDS[suffix]([Para(("표",), (Table([[["칸"]]]),)), "끝"])
    assert isinstance(edited("a" + suffix, raw, DeleteParagraph(2, "칸")), CannotChange)
    assert isinstance(edited("a" + suffix, KINDS[suffix](["하나"]), DeleteParagraph(1, "하나")), CannotChange)


@pytest.mark.parametrize("suffix", [".hwp", ".hwpx"])
@pytest.mark.parametrize("control", [Table([[["칸"]]]), TextBox(["상자"]), Footnote(["각주"])])
def test_a_hwp_paragraph_that_anchors_something_is_not_deleted(suffix, control):
    """The table, the box or the note would go with it."""
    raw = KINDS[suffix]([Para(("글",), (control,)), "끝"])
    assert isinstance(edited("a" + suffix, raw, DeleteParagraph(1, "글")), CannotChange)


def test_word_keeps_a_paragraph_behind_a_table():
    """Word calls a cell, or a document, that ends in a table damaged."""
    table = Para(("앞",), (Table([[["칸"]]]),))
    raw = docx(table, "끝")
    assert isinstance(edited("a.docx", raw, DeleteParagraph(3, "끝")), CannotChange)
    new, _ = changed("a.docx", docx(table, "끝", "더"), DeleteParagraph(3, "끝"))
    assert texts("a.docx", new) == ["앞", "칸", "더"]


@pytest.mark.parametrize(
    "inside",
    [
        '<w:bookmarkStart w:id="1" w:name="a"/>',
        '<w:commentRangeStart w:id="1"/>',
        "<w:ins><w:r><w:t>더</w:t></w:r></w:ins>",
        "<w:r><w:drawing/></w:r>",
        '<w:r><w:br w:type="page"/></w:r>',
        "<w:pPr><w:sectPr/></w:pPr>",
    ],
)
def test_a_word_paragraph_that_holds_more_than_text_is_not_deleted(inside):
    """What would go with it is not in the text the caller compared."""
    raw = word_body("<w:p>%s<w:r><w:t>글</w:t></w:r></w:p><w:p/>" % inside)
    now = texts("a.docx", raw)[0]
    assert isinstance(edited("a.docx", raw, DeleteParagraph(1, now)), CannotChange)


def test_a_new_paragraph_does_not_copy_a_section_end_or_a_tracked_change():
    """A second end of section would add a page; a copied change would carry another person's name."""
    for mark in ("<w:sectPr/>", "<w:rPr><w:ins w:id='1' w:author='A'/></w:rPr>"):
        raw = word_body("<w:p><w:pPr>%s</w:pPr><w:r><w:t>글</w:t></w:r></w:p>" % mark)
        assert isinstance(edited("a.docx", raw, InsertParagraph(1, "새 글")), CannotChange)


BETWEEN = {
    ".hwpx": hwpx_body(
        '<hp:p id="1"><hp:run charPrIDRef="0"><hp:t>앞<hp:tab/>뒤</hp:t><hp:pic/><hp:t>끝</hp:t></hp:run></hp:p>'
    ),
    ".docx": word_body(
        "<w:p><w:r><w:t>앞</w:t><w:tab/><w:t>뒤</w:t></w:r><w:r><w:drawing/></w:r><w:r><w:t>끝</w:t></w:r></w:p>"
    ),
    ".hwp": hwp_with([(0, 1)], "앞\t\0\0\0\0\0\0\t뒤\x0b\0\0\0\0\0\0\x0b끝"),
}


@pytest.mark.parametrize("suffix", BETWEEN)
@pytest.mark.parametrize(
    ("text", "possible"),
    [
        ("앞글 뒤끝", True),
        ("앞 뒷끝", True),
        ("앞 뒤끝말", True),
        ("앞 뒤로끝", True),
        ("앞뒤끝", False),  # the tab
        ("앞 끝", True),
        ("앞 X", False),  # the picture lies between 뒤 and 끝
        ("X", False),
    ],
)
def test_words_are_changed_around_a_tab_and_a_picture_and_never_across_them(suffix, text, possible):
    """What stands between the words stays where it is, or nothing changes."""
    made = edited("a" + suffix, BETWEEN[suffix], SetWording(1, "앞 뒤끝", text))
    assert isinstance(made, tuple) is possible, made
    if isinstance(made, tuple):
        assert texts("a" + suffix, made[0]) == [text]


def hwp_field(name):
    """The units of a .hwp text that begin a field of this kind."""
    return "\3%s\0\0\0\0\3" % name.encode()[::-1].decode("utf-16-le")


def hwp_end(name):
    """The units that end a field of this kind: the word processor keeps the last three letters of the name."""
    return "\4%s\0\0\0\0\4" % ("\0" + name[1:]).encode()[::-1].decode("utf-16-le")


HWP_END = "\4\0\0\0\0\0\0\4"  # an end without a name ends the last field


def hwpx_field(kind, number=1):
    """The XML that begins a field of this kind between two texts of a .hwpx run."""
    return '</hp:t><hp:ctrl><hp:fieldBegin id="%d" type="%s"/></hp:ctrl><hp:t>' % (number, kind)


def hwpx_end(number):
    """The XML that ends the field with this number."""
    return '</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="%d"/></hp:ctrl><hp:t>' % number


HWPX_END = hwpx_end(1)


def in_hwpx(*texts):
    """A .hwpx file with one paragraph for each text, which may hold XML."""
    form = '<hp:p id="1"><hp:run charPrIDRef="0"><hp:t>%s</hp:t></hp:run></hp:p>'
    return hwpx_body("".join(form % text for text in texts))


def link_in_hwpx(text, before, after):
    """A .hwpx file with a link that reads text between two texts; no text element stands where one of them is empty: a
    paragraph may begin or end with the control itself."""
    run = "<hp:t>%s</hp:t>" % (before + hwpx_field("HYPERLINK") + text + HWPX_END + after)
    return hwpx_body('<hp:p id="1"><hp:run charPrIDRef="0">%s</hp:run></hp:p>' % run.replace("<hp:t></hp:t>", ""))


def in_word(*bodies):
    """A .docx file with one paragraph for each body; {글} stands for a run that reads 글."""
    made = "".join("<w:p>%s</w:p>" % body for body in bodies)
    return word_body(made.replace("{", "<w:r><w:t>").replace("}", "</w:t></w:r>"))


WORD_FIELD = '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>X</w:instrText></w:r>'
WORD_FIELD += '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
WORD_END = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
GUARDED = {
    "field.hwp": hwp_with([(0, 1)], "앞" + hwp_field("%xrf") + "안" + HWP_END + "뒤"),
    "deletion.hwp": hwp_with([(0, 1)], "앞" + hwp_field("%%*d") + "안" + HWP_END + "뒤"),
    "field.hwpx": in_hwpx("앞" + hwpx_field("CROSSREF") + "안" + HWPX_END + "뒤"),
    "deletion.hwpx": in_hwpx('앞<hp:deleteBegin Id="1" TcId="1"/>안<hp:deleteEnd Id="1" TcId="1"/>뒤'),
    "insertion.hwpx": in_hwpx('앞<hp:insertBegin Id="1" TcId="1"/>안<hp:insertEnd Id="1" TcId="1"/>뒤'),
    "field.docx": in_word("{앞}" + WORD_FIELD + "{안}" + WORD_END + "{뒤}"),
    "insertion.docx": in_word('{앞}<w:ins w:id="1" w:author="A">{안}</w:ins>{뒤}'),
}


@pytest.mark.parametrize("name", GUARDED)
@pytest.mark.parametrize(
    ("text", "possible"),
    [
        ("글앞안뒤", True),
        ("앞글안뒤", True),
        ("앞안글뒤", True),
        ("앞안뒤글", True),
        ("X안X", False),
        ("X안뒤", True),
        ("앞X뒤", False),
        ("앞뒤", False),
        ("앞안안뒤", True),
    ],
)
def test_the_words_of_a_field_or_a_tracked_change_are_never_changed(name, text, possible):
    """They are computed, or stand for a decision that is still open. The words around them can be changed."""
    raw = GUARDED[name]
    made = edited(name, raw, SetWording(1, "앞안뒤", text))
    assert isinstance(made, tuple) is possible, made
    if isinstance(made, tuple):
        assert texts(name, made[0]) == [text]
        again = edited(name, made[0], SetWording(1, text, text.replace("안", "X")))
        assert isinstance(again, CannotChange), "the new words went into the field"


@pytest.mark.parametrize("name", GUARDED)
def test_a_paragraph_with_a_field_or_a_tracked_change_is_not_deleted(name):
    """The change would go with it, and with it the choice to accept or reject it."""
    raw, _ = changed(name, GUARDED[name], InsertParagraph(1, "끝"))
    assert texts(name, raw) == ["앞안뒤", "끝"]
    assert isinstance(edited(name, raw, DeleteParagraph(1, "앞안뒤")), CannotChange)


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("a.hwp", hwp_with([(0, 1)], "앞" + hwp_field("%hlk") + "안" + HWP_END + "뒤")),
        ("a.hwp", hwp_with([(0, 1)], "앞" + hwp_field("%clk") + "안" + HWP_END + "뒤")),
        ("a.hwpx", in_hwpx("앞" + hwpx_field("HYPERLINK") + "안" + HWPX_END + "뒤")),
        ("a.hwpx", in_hwpx("앞" + hwpx_field("CLICK_HERE") + "안" + HWPX_END + "뒤")),
    ],
)
def test_the_words_of_a_link_or_a_form_field_can_be_changed(name, raw):
    """The author wrote them. Whole official documents are typed into one form field."""
    new, _ = changed(name, raw, SetWording(1, "앞안뒤", "앞밖뒤"))
    assert texts(name, new) == ["앞밖뒤"]


LINKED = '<w:r><w:rPr><w:rStyle w:val="Link"/></w:rPr><w:t>%s</w:t></w:r>'
LINKS = {
    "a.hwp": (
        lambda text, before, after: hwp_with(
            [(0, 1), (len(before), 2), (len(before + hwp_field("%hlk") + text), 1)],
            before + hwp_field("%hlk") + text + hwp_end("%hlk") + after,
        )
    ),
    "a.hwpx": link_in_hwpx,
    "a.docx": (
        lambda text, before, after: in_word(
            "%s<w:hyperlink w:anchor='a'>%s</w:hyperlink>%s"
            % ("{%s}" % before if before else "", "".join(LINKED % c for c in text), "{%s}" % after if after else "")
        )
    ),
}


def link_of(name, raw):
    """What the only link of the document reads."""
    if name.endswith(".hwp"):
        text = section(raw)[1][2].decode("utf-16-le")
        return text[text.index(hwp_field("%hlk")) + 8 : text.index(hwp_end("%hlk"))]
    entry = "word/document.xml" if name.endswith(".docx") else "Contents/section0.xml"
    inside = re.search("<w:hyperlink.*</w:hyperlink>|<hp:fieldBegin.*<hp:fieldEnd", parts(raw)[entry][2].decode())
    return re.sub("<[^>]*>?", "", inside[0])


@pytest.mark.parametrize("name", LINKS)
@pytest.mark.parametrize(("before", "after"), [("", ""), ("앞", ""), ("", "뒤"), ("앞", "뒤")])
def test_words_put_beside_a_link_do_not_become_part_of_it(name, before, after):
    """As when a person types there: a sentence that goes on behind an address is not blue and does not open it. Words
    put between the characters of a link belong to it."""
    raw = LINKS[name]("주소", before, after)
    was = before + "주소" + after
    assert texts(name, raw) == [was] and link_of(name, raw) == "주소"
    for text, link in (("X주소", "주소"), ("주소X", "주소"), ("주X소", "주X소"), ("주소들", "주소")):
        new, _ = changed(name, raw, SetWording(1, was, before + text + after))
        assert (texts(name, new), link_of(name, new)) == ([before + text + after], link)


@pytest.mark.parametrize("name", LINKS)
@pytest.mark.parametrize(
    ("link", "text", "want"),
    [
        ("https://a.b", "https://a.b/c", "https://a.b/c"),
        ("https://a.b", "https://a.b.kr", "https://a.b.kr"),
        ("a.b", "https://a.b", "https://a.b"),
        ("Table 1", "Table 12", "Table 12"),
        ("https://a.b", "https://a.b.", "https://a.b"),
        ("https://a.b", "https://a.b는", "https://a.b"),
        ("https://a.b", "https://a.b and c", "https://a.b"),
        ("https://a.b", "(https://a.b", "https://a.b"),
        ("https://a.b", "see https://a.b", "https://a.b"),
    ],
)
def test_the_rest_of_an_address_or_a_word_stays_in_its_link(name, link, text, want):
    """Half an address outside of the link would look broken."""
    new, _ = changed(name, LINKS[name](link, "", ""), SetWording(1, link, text))
    assert (texts(name, new), link_of(name, new)) == ([text], want)


def test_words_behind_a_link_have_the_look_of_the_paragraph():
    """Not the blue of the link, in a paragraph that begins or ends with one."""
    new, _ = changed("a.hwp", LINKS["a.hwp"]("주소", "앞", ""), SetWording(1, "앞주소", "앞주소 끝"))
    assert shapes_of(new)[-1][1] == 1
    new, _ = changed("a.docx", LINKS["a.docx"]("주소", "", ""), SetWording(1, "주소", "주소 끝"))
    assert '<w:r><w:t xml:space="preserve"> 끝</w:t></w:r></w:p>' in parts(new)["word/document.xml"][2].decode()


# The marks a paragraph can end in, as (its text around them, the character shape of each part). 1 is the look of the text,
# 2 that of a link, 5 a superscript, 6 a subscript; 3 is the look of the paragraph's style.
RAISED_SHAPES = {5: 1 << 15, 6: 1 << 16}
ENDS = {
    "superscript": [("본문", 1), ("2", 5)],
    "subscript": [("본문", 1), ("2", 6)],
    "link": [("본문 ", 1), ("[", 2), ("주소", 2), ("]", 2)],
    "citation": [("본문 ", 1), ("{", 1), ("[1]", 4), ("}", 4)],
    "both": [("본문", 1), ("2", 5), ("[", 2), ("주소", 2), ("]", 2)],
}


def hwp_with_looks(pieces):
    """A .hwp file of one paragraph with these (text, shape) pieces; brackets alone begin and end a link, braces a
    cross-reference. The shapes and the style are in the document's tables."""
    marks = {"[": hwp_field("%hlk"), "]": hwp_end("%hlk"), "{": hwp_field("%xrf"), "}": hwp_end("%xrf")}
    text, shapes = "", []
    for piece, shape in pieces:
        shapes += [(len(text), shape)]
        text += marks.get(piece, piece)
    looks = [struct.pack("<42xiI", 1000, 3 | RAISED_SHAPES.get(n, 0)) + b"\0" * 22 for n in range(7)]
    style = "바탕글".encode("utf-16-le")
    styles = [struct.pack("<H", 3) + style + struct.pack("<HBBhHH", 0, 0, 0, 1042, 0, shape) for shape in (0, 0, 0, 3)]
    tables = b"".join(record(21, 1, look) for look in looks) + b"".join(record(26, 1, one) for one in styles)
    raw = Ole(hwp_with(shapes, text))
    return ole({**{name: raw.read(name) for name in ("FileHeader", "BodyText/Section0")}, "DocInfo": tables})


def hwpx_with_looks(pieces):
    """The same as a .hwpx file."""
    marks = {
        "[": '<hp:ctrl><hp:fieldBegin id="1" type="HYPERLINK"/></hp:ctrl>',
        "{": '<hp:ctrl><hp:fieldBegin id="1" type="CROSSREF"/></hp:ctrl>',
        **dict.fromkeys("]}", '<hp:ctrl><hp:fieldEnd beginIDRef="1"/></hp:ctrl>'),
    }
    runs = "".join(
        '<hp:run charPrIDRef="%d">%s</hp:run>' % (shape, marks.get(piece) or "<hp:t>%s</hp:t>" % piece)
        for piece, shape in pieces
    )
    raw = hwpx_body('<hp:p id="1" styleIDRef="3">%s</hp:p>' % runs)
    looks = "".join(
        '<hh:charPr id="%d"><hh:bold/>%s</hh:charPr>' % (n, {5: "<hh:supscript/>", 6: "<hh:subscript/>"}.get(n, ""))
        for n in range(7)
    )
    head = '<hh:head xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head">%s<hh:style id="3" charPrIDRef="3"/></hh:head>'
    return rezipped(raw, "Contents/header.xml", lambda _: head % looks)


def look_of_the_new(name, raw):
    """The character shape of the paragraph `limn para insert` puts behind the only one of the document."""
    new, _ = changed(name, raw, InsertParagraph(1, "새 글"))
    if name.endswith(".hwp"):
        return struct.unpack("<II", section(new)[-1][2])[1]
    return int(re.findall('charPrIDRef="([0-9]+)"', parts(new)["Contents/section0.xml"][2].decode())[-1])


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx"])
@pytest.mark.parametrize("end", ENDS)
def test_a_new_hwp_paragraph_does_not_look_as_the_mark_at_the_end_of_the_one_before_it(name, end):
    """The raised 2 of a square, the blue of a link and the look of a citation are what they mark, not the paragraph. One
    that has nothing else gives the look of its style, and one without a character its only look."""
    made = hwp_with_looks if name == "a.hwp" else hwpx_with_looks
    assert look_of_the_new(name, made(ENDS[end])) == 1
    assert look_of_the_new(name, made([*ENDS[end], (" 끝", 4)])) == 4
    assert look_of_the_new(name, made([piece for piece in ENDS[end] if "본문" not in piece[0]])) == 3
    assert look_of_the_new(name, made([("", 2)])) == 2


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx"])
def test_a_hwp_document_with_damaged_tables_still_takes_a_new_paragraph(name):
    """What the tables of looks say only chooses between two looks: without them the last words give theirs."""
    raw = (hwp_with_looks if name == "a.hwp" else hwpx_with_looks)([("본문", 1), ("2", 5)])
    if name == "a.hwp":
        old = Ole(raw)
        kept = {stream: old.read(stream) for stream in ("FileHeader", "BodyText/Section0")}
        damaged = ole({**kept, "DocInfo": b"\xff" * 9})
    else:
        damaged = rezipped(raw, "Contents/header.xml", lambda _: "<hh:head")
    assert look_of_the_new(name, damaged) == 5


def test_a_hwp_field_at_the_beginning_stays_behind_new_words():
    """There is no character before it that says where they go."""
    raw = hwp_with([(0, 1)], hwp_field("%xrf") + "안" + HWP_END)
    new, _ = changed("a.hwp", raw, SetWording(1, "안", "글안"))
    assert section(new)[1][2].decode("utf-16-le") == "글" + hwp_field("%xrf") + "안" + HWP_END + "\r"


OVER = {
    "a.hwp": hwp(["하나" + hwp_field("%xrf"), "둘", HWP_END + "셋", "넷"]),
    "a.hwpx": in_hwpx("하나" + hwpx_field("CROSSREF"), "둘", HWPX_END + "셋", "넷"),
    "b.hwpx": in_hwpx('하나<hp:deleteBegin Id="1" TcId="1"/>', "둘", '<hp:deleteEnd Id="1" TcId="1"/>셋', "넷"),
    "a.docx": in_word("{하나}" + WORD_FIELD, "{둘}", WORD_END + "{셋}", "{넷}"),
}


@pytest.mark.parametrize("name", OVER)
@pytest.mark.parametrize(
    ("edit", "possible"),
    [
        (SetWording(1, "하나", "한 나"), True),
        (SetWording(1, "하나", "하나 더"), True),
        (InsertParagraph(1, "새 글"), False),
        (SetWording(2, "둘", "두"), False),
        (SetWording(2, "둘", "둘 더"), False),
        (InsertParagraph(2, "새 글"), False),
        (DeleteParagraph(2, "둘"), False),
        (DeleteParagraph(3, "셋"), False),
        (SetWording(3, "셋", "셋 더"), True),
        (InsertParagraph(3, "새 글"), True),
        (DeleteParagraph(4, "넷"), True),
    ],
)
def test_a_field_or_a_tracked_change_can_run_over_paragraphs(name, edit, possible):
    """A paragraph in the middle of one names it nowhere itself."""
    assert isinstance(made := edited(name, OVER[name], edit), tuple) is possible, made


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("a.hwp", hwp_with([(0, 1)], hwp_field("%bmk") + hwp_field("%xrf") + hwp_end("%bmk") + "안" + hwp_end("%xrf"))),
        ("a.hwpx", in_hwpx(hwpx_field("BOOKMARK") + hwpx_field("CROSSREF", 2) + HWPX_END + "안" + hwpx_end(2))),
    ],
)
def test_fields_that_overlap_are_told_apart(name, raw):
    """The bookmark's end does not end the reference that began inside it."""
    assert isinstance(edited(name, raw, SetWording(1, "안", "X")), CannotChange)


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("a.hwp", hwp(["앞" + hwp_field("%xrf"), "", HWP_END + "뒤", ""])),
        ("a.hwpx", in_hwpx("앞" + hwpx_field("CROSSREF"), "", HWPX_END + "뒤", "")),
    ],
)
def test_an_empty_paragraph_inside_a_field_stays_empty(name, raw):
    """It has no character that could say where it is."""
    assert isinstance(edited(name, raw, SetWording(2, "", "글")), CannotChange)
    assert texts(name, changed(name, raw, SetWording(4, "", "글"))[0]) == ["앞", "", "뒤", "글"]


def test_a_hwp_table_is_inside_a_field_when_it_is_anchored_there():
    """The text of the paragraph that holds it, end of the field included, stands before the cells in the file."""

    def table(text):
        """The records of a table of one cell."""
        cell = record(72, 2, struct.pack("<IIHH", 1, 0, 0, 0)) + record(66, 2, b"\0" * 24)
        return (
            record(71, 1, b" lbt") + record(77, 2, b"\0" * 8) + cell + record(67, 3, (text + "\r").encode("utf-16-le"))
        )

    anchor = "\x0b" + "\0" * 6 + "\x0b"
    text = anchor + hwp_field("%xrf") + anchor + HWP_END + anchor + "글\r"
    body = record(66, 0, b"\0" * 24) + record(67, 1, text.encode("utf-16-le"))
    body += table("앞") + record(71, 1, b"frx%") + table("안") + table("뒤")
    head = b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000300, 0)
    raw = ole({"FileHeader": head.ljust(256, b"\0"), "BodyText/Section0": body})
    assert texts("a.hwp", raw) == ["글", "앞", "안", "뒤"]
    for number, was, possible in ((2, "앞", True), (3, "안", False), (4, "뒤", True)):
        assert isinstance(edited("a.hwp", raw, SetWording(number, was, "X")), tuple) is possible, was


def test_a_hwp_table_is_inside_a_field_that_began_before_its_paragraph():
    """The field runs over the paragraph that holds the table, and so over its cells."""
    raw = hwp(
        [
            "앞" + hwp_field("%xrf"),
            Para(("표",), (Table([[["칸"]]]),)),
            HWP_END + "뒤",
            Para(("표",), (Table([[["칸"]]]),)),
        ]
    )
    assert isinstance(edited("a.hwp", raw, SetWording(3, "칸", "X")), CannotChange)
    changed("a.hwp", raw, SetWording(6, "칸", "X"))


def test_a_hwp_field_left_open_guards_what_follows():
    """Real files close a field in its paragraph; one that does not is no reason to write into it."""
    raw = hwp_with([(0, 1)], "앞" + hwp_field("%xrf") + "안")
    for edit in (InsertParagraph(1, "새 글"), SetWording(1, "앞안", "앞안글"), SetWording(1, "앞안", "앞")):
        assert isinstance(edited("a.hwp", raw, edit), CannotChange)
    assert texts("a.hwp", changed("a.hwp", raw, SetWording(1, "앞안", "글안"))[0]) == ["글안"]


def test_a_marked_range_of_an_unknown_kind_is_left_alone():
    """Only a highlight is known to be nothing but a colour."""
    raw = hwp_with([(0, 1)], ranges=[(1, 3, 5 << 24)])
    for text in ("가X다라마", "가나X라마", "가나 다라마", "가 나다라마"):
        assert isinstance(edited("a.hwp", raw, SetWording(1, "가나다라마", text)), CannotChange), text
    for text in ("X나다라마", "가나다X마", "가나다 라마"):
        new, _ = changed("a.hwp", raw, SetWording(1, "가나다라마", text))
        ((low, high, _),) = struct.iter_unpack("<3I", section(new)[-1][2])
        assert text[low:high] == "나다", text
    more, _ = changed("a.hwp", raw, InsertParagraph(1, "끝"))
    assert isinstance(edited("a.hwp", more, DeleteParagraph(1, "가나다라마")), CannotChange)


MATH = '<m:oMath xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"><m:r><m:t>x</m:t></m:r></m:oMath>'


@pytest.mark.parametrize(("text", "possible"), [("앞글뒤", True), ("앞", True), ("X", False)])
def test_an_equation_in_word_stays_between_the_words_around_it(text, possible):
    """It is not in the text the caller sees, so words that take the place of both sides would move it."""
    for form in ("%s", "<w:bdo w:val='rtl'>%s</w:bdo>"):
        raw = in_word("{앞}" + form % MATH + "{뒤}")
        assert isinstance(edited("a.docx", raw, SetWording(1, "앞뒤", text)), tuple) is possible


def test_a_paragraph_that_keeps_two_tables_apart_is_not_deleted():
    """Word would join them into one."""
    table = "<w:tbl><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>"
    raw = word_body("%s\n<w:p><w:r><w:t>글</w:t></w:r></w:p> %s<w:p/>" % (table, table))
    assert isinstance(edited("a.docx", raw, DeleteParagraph(2, "글")), CannotChange)
    marked = word_body('%s<w:bookmarkEnd w:id="1"/><w:p><w:r><w:t>글</w:t></w:r></w:p>%s<w:p/>' % (table, table))
    assert isinstance(edited("a.docx", marked, DeleteParagraph(2, "글")), CannotChange)
    changed(
        "a.docx",
        word_body("%s<w:p/><w:p><w:r><w:t>글</w:t></w:r></w:p>%s<w:p/>" % (table, table)),
        DeleteParagraph(3, "글"),
    )


def test_the_only_paragraph_of_a_content_control_is_not_deleted():
    """Word calls an empty one damaged."""
    form = "<w:sdt><w:sdtPr/><w:sdtContent>%s</w:sdtContent></w:sdt><w:p/>"
    one, two = "<w:p><w:r><w:t>글</w:t></w:r></w:p>", "<w:p><w:r><w:t>글</w:t></w:r></w:p><w:p/>"
    marks = '<w:bookmarkStart w:id="1" w:name="a"/>', '<w:bookmarkEnd w:id="1"/>'
    for content in (one, one.join(marks)):
        assert isinstance(edited("a.docx", word_body(form % content), DeleteParagraph(1, "글")), CannotChange)
    changed("a.docx", word_body(form % two), DeleteParagraph(1, "글"))
    changed("a.docx", word_body(form % ("<w:p/>" + one)), DeleteParagraph(2, "글"))


@pytest.mark.parametrize("space", ["w", "w15"])
def test_the_words_of_a_control_bound_to_a_value_elsewhere_are_never_changed(space):
    """Word and LibreOffice print the value the control is bound to, such as the document's title, so words written in
    its place would be lost while the command says it changed them. The words around it can be changed."""
    named = "xmlns:w15='http://schemas.microsoft.com/office/word/2012/wordml'"
    control = "<w:sdt><w:sdtPr><%s:dataBinding %s w:xpath='/a'/></w:sdtPr><w:sdtContent>%%s</w:sdtContent></w:sdt>" % (
        space,
        named,
    )
    title = "<w:r><w:t>Title</w:t></w:r>"
    raw = word_body("<w:p><w:r><w:t>A </w:t></w:r>%s<w:r><w:t> end</w:t></w:r></w:p>" % (control % title))
    assert isinstance(edited("a.docx", raw, SetWording(1, "A Title end", "A Topic end")), CannotChange)
    new, _ = changed("a.docx", raw, SetWording(1, "A Title end", "The Title end"))
    new, _ = changed("a.docx", new, SetWording(1, "The Title end", "The Title end."))
    assert texts("a.docx", new)[0] == "The Title end."
    block = word_body(control % ("<w:p>%s</w:p>" % title) + "<w:p/>")
    for edit in (SetWording(1, "Title", "Topic"), SetWording(1, "Title", "Title 2"), InsertParagraph(1, "More")):
        assert isinstance(edited("a.docx", block, edit), CannotChange), edit


def test_a_new_word_paragraph_does_not_begin_a_page():
    """The heading before it does; its other properties are taken over."""
    raw = word_body('<w:p><w:pPr><w:pageBreakBefore/><w:jc w:val="right"/></w:pPr><w:r><w:t>글</w:t></w:r></w:p>')
    new, _ = changed("a.docx", raw, InsertParagraph(1, "새 글"))
    main = parts(new)["word/document.xml"][2].decode()
    assert (main.count("<w:pageBreakBefore/>"), main.count('<w:jc w:val="right"/>')) == (1, 2)


def test_a_comment_of_unfinished_tags_in_a_word_paragraph_is_read_in_one_pass():
    """It takes some hundred bytes in the file, and the person at the terminal would wait for minutes."""
    comment = "<!--%s-->" % ("<" * 40_000)
    raw = word_body("<w:p><w:pPr>%s</w:pPr></w:p>" % comment * 2)
    began = time.process_time()
    raw, _ = changed("a.docx", raw, InsertParagraph(1, "새 글"))
    raw, _ = changed("a.docx", raw, DeleteParagraph(3, ""))
    assert texts("a.docx", raw) == ["", "새 글"]
    assert time.process_time() - began < cpu_budget(3)


@pytest.mark.parametrize(("value", "copies"), [("0", 2), ("false", 2), ("off", 2), ("1", 1), ("true", 1), ("on", 1)])
def test_a_page_break_that_is_switched_off_stays_so_in_a_new_paragraph(value, copies):
    """Without the switch the break of the paragraph's style would apply."""
    for switch in ('<w:pageBreakBefore w:val="%s"/>' % value, "<w:pageBreakBefore w:val='%s' />" % value):
        raw = word_body("<w:p><w:pPr>%s</w:pPr><w:r><w:t>글</w:t></w:r></w:p>" % switch)
        new, _ = changed("a.docx", raw, InsertParagraph(1, "새 글"))
        assert parts(new)["word/document.xml"][2].decode().count(switch) == copies


def test_the_comment_and_the_names_of_a_zipped_document_stay():
    """A name without the mark for UTF-8 is read as another alphabet and must not be written so."""
    out = BytesIO()
    with (
        zipfile.ZipFile(BytesIO(docx("글", extra={"word/media/NAME.png": b"x"}))) as old,
        zipfile.ZipFile(out, "w") as copy,
    ):
        copy.comment = b"note"
        for info in old.infolist():
            copy.writestr(info, old.read(info))
    raw = out.getvalue()
    utf8 = raw.replace(b"NAME", "그".encode() + b"x")
    new, _ = changed("a.docx", utf8, SetWording(1, "글", "새 글"))
    with zipfile.ZipFile(BytesIO(new)) as archive:
        assert archive.comment == b"note"
        assert archive.read("word/media/그x.png") == b"x"
    with pytest.raises(Unreadable, match="name"):
        edited("a.docx", raw.replace(b"NAME", b"\xb1\xd7xx"), SetWording(1, "글", "새 글"))


def test_a_name_an_entry_gives_in_utf_8_as_well_is_taken():
    """Zip programs for Korean Windows write the name in their own alphabet and in a field for UTF-8."""
    name = "word/media/그림.png"
    old = name.encode("cp949")
    more = struct.pack("<BI", 1, zlib.crc32(old)) + name.encode()
    out = BytesIO(docx("글"))
    with zipfile.ZipFile(out, "a") as archive:
        info = zipfile.ZipInfo("word/media/NAME.png")
        info.extra = struct.pack("<HH", 0x7075, len(more)) + more
        archive.writestr(info, b"x")
    raw = out.getvalue().replace(b"word/media/NAME.png", old)
    if name not in zipfile.ZipFile(BytesIO(raw)).namelist():
        pytest.skip("this Python does not read the field")
    new, _ = changed("a.docx", raw, SetWording(1, "글", "새 글"))
    assert parts(new)[name][2] == b"x"


def test_a_result_that_differs_anywhere_else_is_never_given_out(monkeypatch):
    """The last guard: were the editor wrong about a file, the document would stay as it is."""

    def careless(_form, part, _paragraph, _splice):
        """Changes the first paragraph as asked, and the second one too."""
        return part.replace("하나".encode(), "한 글".encode()).replace("둘".encode(), "셋".encode())

    monkeypatch.setattr(document_edit_service, "set_wording", careless)
    made = edited("a.docx", docx("하나", "둘"), SetWording(1, "하나", "한 글"))
    assert isinstance(made, CannotChange) and "other paragraphs" in made.why


@pytest.mark.parametrize("text", ["두\n줄", "탭\t글", "\r", "줄\u2028줄", "\0", "\x07", "\ud800", "\uffff"])
def test_a_text_that_is_not_one_line_of_characters_is_refused(text):
    """A paragraph holds one line, and XML cannot hold every character."""
    with pytest.raises(NotOneParagraph):
        wording(text)
