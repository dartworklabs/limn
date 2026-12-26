"""The paragraphs of HWP and Word documents (limn.platform.paragraphs): their numbers, places and refusals."""

import contextlib
import io
import re
import struct
import time
import tracemalloc
import zipfile
import zlib
from pathlib import Path
from typing import ClassVar

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform import paragraph_parts as parts, zip_parts
from limn.platform.docx_colours import NO_PARAGRAPH, colour_of, number_of
from limn.platform.docx_marking import marked_copy, shown_copy
from limn.platform.docx_text import read_parts
from limn.platform.hwp_text import record_text
from limn.platform.paragraph_parts import Box, Caption, Cell, Elsewhere, Inside, Margin, Note, Place, Unreadable
from limn.platform.paragraphs import paragraph_lines, read_paragraphs
from limn.platform.xml_paragraphs import Written

from helpers_cpu import cpu_budget
from helpers_office import Footnote, Para, Table, TextBox, docx, hwp, hwpx, ole, record, zipped

INNER = Table([[["안쪽"]]])
OUTLINE = [
    "첫 문단",
    "",
    Para(("표 앞 ", "굵게"), (Table([[["가"], ["나", "나2"]], [[Para(("다",), (INNER,))], [""]]]),)),
    Para(("주석",), (Footnote(["각주 글"]),)),
    Para(("상자",), (TextBox(["상자 하나", "상자 둘"]),)),
    "끝 문단",
]
HWP_LINES = [
    "첫 문단", "", "표 앞 굵게", "가", "나", "나2", "다", "안쪽", "", "주석", "각주 글", "상자", "상자 하나", "상자 둘", "끝 문단",
]  # fmt: skip

# Content controls round `{}`: one that prints a value kept elsewhere in the file, and one that prints what is in it
BOUND = (
    "<w:sdt><w:sdtPr><w:alias w:val='제목'/><w:dataBinding w:xpath='/a' w:storeItemID='b'/><w:text/></w:sdtPr>"
    "<w:sdtContent>{}</w:sdtContent></w:sdt>"
)
PLAIN = "<w:sdt><w:sdtPr><w:comboBox><w:listItem w:value='a'/></w:comboBox></w:sdtPr><w:sdtContent>{}</w:sdtContent></w:sdt>"
WORD_NAMESPACE = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def write(name: str, outline: list) -> bytes:
    """The outline as a file of the kind `name` says."""
    return {"a.hwp": hwp, "a.hwpx": hwpx}[name](outline) if name != "a.docx" else docx(*outline)


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx"])
def test_controls_follow_the_paragraph_that_holds_them(name: str) -> None:
    """Every paragraph has a number in file order: empty ones too, and what a control holds comes after its anchor."""
    assert paragraph_lines(name, write(name, OUTLINE)) == HWP_LINES


def test_a_word_document_puts_its_notes_last() -> None:
    """The main part is numbered in order and the footnotes, which lie in a part of their own, after it."""
    lines = paragraph_lines("a.docx", docx(*OUTLINE))
    assert lines == [line for line in HWP_LINES if line != "각주 글"] + ["각주 글"]


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx"])
def test_a_control_stands_in_its_own_paragraph_and_not_in_the_one_before_it(name: str) -> None:
    """A box or a note behind a table is anchored beside the table, although a cell's paragraph was read last."""
    table = Table([[[Para(("칸",), (INNER,))]]])
    body = [Para(("글",), (table, TextBox(["상자"]), table, Footnote(["각주"])))]
    raw = hwp(body) if name == "a.hwp" else hwpx(body)
    assert [p.place for p in read_paragraphs(name, raw)] == [
        Place(0, 0),
        Place(0, 0, (Inside(0, Cell(0, 0), 0),)),
        Place(0, 0, (Inside(0, Cell(0, 0), 0), Inside(0, Cell(0, 0), 0))),
        Place(0, 0, (Inside(1, Box(0), 0),)),
        Place(0, 0, (Inside(2, Cell(0, 0), 0),)),
        Place(0, 0, (Inside(2, Cell(0, 0), 0), Inside(0, Cell(0, 0), 0))),
        Place(0, 0, (Inside(3, Note(), 0),)),
    ]


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx"])
def test_a_place_says_where_a_paragraph_stands(name: str) -> None:
    """Cells, nested tables, notes and boxes are told apart, whichever form the file has."""
    found = {p.text: p.place for p in read_paragraphs(name, write(name, OUTLINE)) if p.text}
    assert found["나2"] == Place(0, 2, (Inside(0, Cell(0, 1), 1),))
    assert found["안쪽"] == Place(0, 2, (Inside(0, Cell(1, 0), 0), Inside(0, Cell(0, 0), 0)))
    assert found["각주 글"] == Place(0, 3, (Inside(0, Note(), 0),))
    assert found["상자 둘"] == Place(0, 4, (Inside(0, Box(0), 1),))


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx"])
def test_an_endnote_is_told_from_a_footnote(name: str) -> None:
    """A program prints the two in different places and counts them apart."""
    body = [Para(("글",), (Footnote(["아래"]), Footnote(["끝"], at_end=True)))]
    raw = hwp(body) if name == "a.hwp" else hwpx(body)
    assert [p.place.inside for p in read_paragraphs(name, raw)[1:]] == [
        (Inside(0, Note(), 0),),
        (Inside(1, Note(at_end=True), 0),),
    ]


def test_the_text_of_a_drawing_is_not_in_the_caption_before_it() -> None:
    """HWP writes the caption first, and its number is a control of its own; what follows belongs to the drawing."""
    listing, text = struct.pack("<II", 1, 0), "가\r".encode("utf-16-le")
    body = [(66, 0, b"\0" * 24), (71, 1, b" osg")]
    body += [(72, 2, listing), (66, 2, b"\0" * 24), (67, 3, text), (71, 3, b"onta")]
    body += [(76, 2, b"\0" * 8), (72, 3, listing), (66, 3, b"\0" * 24), (67, 4, text)]
    raw = ole(
        {
            "FileHeader": (b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000300, 0)).ljust(256, b"\0"),
            "BodyText/Section0": b"".join(record(tag, level, data) for tag, level, data in body),
        }
    )
    assert [p.place.inside for p in read_paragraphs("a.hwp", raw)[1:]] == [
        (Inside(0, Caption(), 0),),
        (Inside(0, Box(0), 0),),
    ]


def test_what_stands_in_a_margin_or_an_unknown_control_of_a_hwp_file_is_told_from_the_body() -> None:
    """The text of a header and of a footer is printed on every page, and that of a control nobody knows anywhere."""
    listing, text = struct.pack("<II", 1, 0), "가\r".encode("utf-16-le")
    body = [(66, 0, b"\0" * 24)]
    for name in (b"daeh", b"toof", b"zzzz"):
        body += [(71, 1, name), (72, 2, listing), (66, 2, b"\0" * 24), (67, 3, text)]
    raw = ole(
        {
            "FileHeader": (b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000300, 0)).ljust(256, b"\0"),
            "BodyText/Section0": b"".join(record(tag, level, data) for tag, level, data in body),
        }
    )
    assert [p.place.inside for p in read_paragraphs("a.hwp", raw)[1:]] == [
        (Inside(0, Margin(), 0),),
        (Inside(1, Margin(), 0),),
        (Inside(2, Elsewhere(), 0),),
    ]


@pytest.mark.parametrize(("control", "part"), [("header", Margin()), ("footer", Margin()), ("caption", Caption())])
def test_a_margin_and_a_caption_of_a_hwpx_file_are_told_from_the_body(control: str, part: Margin | Caption) -> None:
    """The list of paragraphs in a header, a footer or a caption stands where that control prints it."""
    with zipfile.ZipFile(io.BytesIO(hwpx([Para(("글",), (TextBox(["안"]),))]))) as archive:
        entries: dict[str, str | bytes] = {name: archive.read(name) for name in archive.namelist()}
    section = entries["Contents/section0.xml"]
    assert isinstance(section, bytes)
    entries["Contents/section0.xml"] = section.replace(b"drawText", control.encode())
    assert [p.place.inside for p in read_paragraphs("a.hwpx", zipped(entries))[1:]] == [(Inside(0, part, 0),)]


def test_a_hyphen_that_breaks_no_line_reads_as_a_hyphen() -> None:
    """Word keeps it as an element, and the page prints it like any other."""
    with zipfile.ZipFile(io.BytesIO(docx("R\tD"))) as archive:
        entries: dict[str, str | bytes] = {name: archive.read(name) for name in archive.namelist()}
    main = entries["word/document.xml"]
    assert isinstance(main, bytes)
    entries["word/document.xml"] = main.replace(b"<w:tab/>", b"<w:noBreakHyphen/>")
    assert paragraph_lines("a.docx", zipped(entries)) == ["R-D"]


@pytest.mark.parametrize("write_sections", [hwp, hwpx])
def test_numbers_go_on_in_the_next_section(write_sections) -> None:
    """A section starts no new count, and its paragraphs' places name it."""
    raw = write_sections(["하나", "둘"], ["셋"])
    read = read_paragraphs("a.hwp", raw)
    assert [(p.text, p.place.section, p.place.para) for p in read] == [("하나", 0, 0), ("둘", 0, 1), ("셋", 1, 0)]


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx", "a.docx"])
def test_a_tab_and_a_line_break_read_as_one_space(name: str) -> None:
    """A paragraph is one line: what would break it is a space."""
    assert paragraph_lines(name, write(name, ["가\t나\n다"])) == ["가 나 다"]


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx", "a.docx"])
@settings(max_examples=60, deadline=None)
@given(
    texts=st.lists(st.text(st.characters(exclude_categories=["C", "Zl", "Zp"]), max_size=20), min_size=1, max_size=8)
)
def test_any_text_comes_back_as_written(name: str, texts: list[str]) -> None:
    """Reading a written document gives its paragraphs, markup characters and astral ones included."""
    assert paragraph_lines(name, write(name, texts)) == texts


def test_a_hyphenation_point_reads_as_nothing_and_a_field_code_is_skipped() -> None:
    """The units HWP keeps inside a text for itself are not the author's words."""
    units = [ord("가"), 24, ord("나"), 3, 1, 2, 3, 4, 5, 6, 3, ord("다"), 30, ord("라"), 13]
    assert record_text(struct.pack("<%dH" % len(units), *units)) == "가나다 라"


def test_word_text_of_a_deletion_does_not_count_and_an_insertion_is_locked() -> None:
    """A tracked deletion is not the document's text any more; a tracked insertion is, but no plain text to edit."""
    body = "<w:p><w:r><w:t>가</w:t></w:r><w:del><w:r><w:delText>나</w:delText></w:r></w:del>"
    body += "<w:ins><w:r><w:t>다</w:t></w:r></w:ins></w:p>"
    raw = docx("x", extra=None)
    raw = replaced(raw, "word/document.xml", b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>', body.encode())
    ((_, (paragraph,)),) = read_parts(raw)
    assert paragraph.text == "가다"
    assert [atom.text for atom in paragraph.atoms if isinstance(atom, Written)] == ["가"]


def replaced(raw: bytes, name: str, old: bytes, new: bytes) -> bytes:
    """A zipped document with `old` replaced in one entry."""

    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = {n: archive.read(n) for n in archive.namelist()}
    assert old in entries[name]
    entries[name] = entries[name].replace(old, new)
    return zipped(entries)


def test_a_symbol_that_is_half_a_character_reads_as_nothing() -> None:
    """Text with a lone surrogate could be written nowhere."""
    start = b'<w:t xml:space="preserve">x</w:t>'
    symbols = b'<w:sym w:font="A" w:char="D800"/><w:sym w:font="A" w:char="00B1"/><w:sym w:font="A" w:char="zz"/><w:sym w:char="-001"/><w:sym w:char="0_01"/>'
    assert paragraph_lines("a.docx", replaced(docx("x"), "word/document.xml", start, symbols)) == ["\xb1"]


@pytest.mark.parametrize("name", ["a.hwpx", "a.docx"])
def test_text_in_many_pieces_takes_no_more_than_its_length(name: str) -> None:
    """The XML reader hands over every entity by itself, so a small file can hold very many."""

    def seconds(count: int) -> float:
        """How long the reader works on a text with so many entities."""
        entry = {"a.hwpx": "Contents/section0.xml", "a.docx": "word/document.xml"}[name]
        raw = replaced(write(name, ["글"]), entry, "글".encode(), "가&amp;".encode() * count)
        began = time.process_time()
        assert read_paragraphs(name, raw)[0].text == "가&" * count
        return time.process_time() - began

    small, large = (min(seconds(count) for _ in range(2)) for count in (25_000, 200_000))
    assert large < small * 24  # eight times the text: 8 when it grows with the length, 64 with its square


class TestRefusals:
    """A document that cannot be read is refused with the reason, never read as an empty one."""

    @pytest.mark.parametrize(("flags", "why"), [(3, "password"), (5, "distribution")])
    def test_a_locked_hwp(self, flags: int, why: str) -> None:
        """A password and a distribution copy are told apart."""
        with pytest.raises(Unreadable, match=why):
            read_paragraphs("a.hwp", hwp(["글"], flags=flags))

    def test_a_locked_hwpx(self) -> None:
        """An encrypted .hwpx says so in its manifest."""
        raw = hwpx(["글"], extra={"META-INF/manifest.xml": "<m><encryption-data/></m>"})
        with pytest.raises(Unreadable, match="password"):
            read_paragraphs("a.hwpx", raw)

    def test_a_locked_word_file(self) -> None:
        """Word puts an encrypted document into an OLE file, as the old .doc was."""
        with pytest.raises(Unreadable, match="password"):
            read_paragraphs("a.docx", ole({"EncryptedPackage": b"x"}))

    @pytest.mark.parametrize("name", ["a.hwpx", "a.docx"])
    def test_a_document_type_declaration(self, name: str) -> None:
        """No entity is ever declared, so none can grow or name a file."""
        entry, root = {
            "a.hwpx": ("Contents/section0.xml", b"<hs:sec"),
            "a.docx": ("word/document.xml", b"<w:document"),
        }[name]
        raw = replaced(write(name, ["글"]), entry, root, b'<!DOCTYPE x [<!ENTITY a "b">]>' + root)
        with pytest.raises(Unreadable, match="document type"):
            read_paragraphs(name, raw)

    @pytest.mark.parametrize("name", ["a.hwp", "a.hwpx", "a.docx"])
    def test_a_file_of_another_kind(self, name: str) -> None:
        """Text, an empty file and a zip file without a document."""
        for raw in (b"", b"plain text", zipped({"a.txt": "x"})):
            with pytest.raises(Unreadable):
                read_paragraphs(name, raw)

    def test_a_chain_of_sectors_that_comes_back_on_itself(self) -> None:
        """A sector table whose chain has a loop ends in a refusal."""
        raw = bytearray(hwp(["가" * 9000], flags=0))
        at = (struct.unpack_from("<I", raw, 76)[0] + 1) * 512
        struct.pack_into("<I", raw, at + 4, 0)
        with pytest.raises(Unreadable):
            read_paragraphs("a.hwp", bytes(raw))

    def test_a_body_that_unpacks_to_too_much(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A deflated bomb stops at the limit and is not unpacked past it."""
        monkeypatch.setattr(parts, "INFLATED_LIMIT", 1 << 20)
        pack = zlib.compressobj(9, wbits=-15)
        bomb = b"".join(pack.compress(b"\0" * (1 << 20)) for _ in range(64)) + pack.flush()
        head = b"HWP Document File".ljust(36, b"\0") + struct.pack("<I", 1)
        raw = ole({"FileHeader": head.ljust(256, b"\0"), "BodyText/Section0": bomb})
        tracemalloc.start()
        try:
            with pytest.raises(Unreadable, match="MiB|too"):
                read_paragraphs("a.hwp", raw)
            assert tracemalloc.get_traced_memory()[1] < 8 << 20
        finally:
            tracemalloc.stop()

    def test_a_compressed_body_that_is_cut_short(self) -> None:
        """What did unpack is not taken for the whole document."""
        pack = zlib.compressobj(wbits=-15)
        body = pack.compress(record(66, 0, b"\0" * 24)) + pack.flush(zlib.Z_FULL_FLUSH)
        head = b"HWP Document File".ljust(36, b"\0") + struct.pack("<I", 1)
        with pytest.raises(Unreadable, match="cut short"):
            read_paragraphs("a.hwp", ole({"FileHeader": head.ljust(256, b"\0"), "BodyText/Section0": body}))

    def test_an_entry_that_unpacks_to_too_much(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The same for a zipped document, whose own listing is not believed."""
        monkeypatch.setattr(parts, "INFLATED_LIMIT", 1 << 20)
        raw = hwpx(["가"], extra={"Contents/section1.xml": b" " * (1 << 26)})
        tracemalloc.start()
        try:
            with pytest.raises(Unreadable, match="MiB"):
                read_paragraphs("a.hwpx", raw)
            assert tracemalloc.get_traced_memory()[1] < 8 << 20
        finally:
            tracemalloc.stop()

    def test_an_entry_named_twice(self) -> None:
        """Two readers could take different ones, so neither is taken."""
        out = io.BytesIO(hwpx(["가"]))
        with zipfile.ZipFile(out, "a") as archive, pytest.warns(UserWarning, match="Duplicate"):
            archive.writestr("Contents/section0.xml", "<a/>")
        with pytest.raises(Unreadable, match="twice"):
            read_paragraphs("a.hwpx", out.getvalue())

    def test_elements_that_nest_too_deep(self) -> None:
        """An element that is no paragraph counts too, so the walk's own lists stay small."""
        raw = replaced(
            hwpx(["가"]), "Contents/section0.xml", b"</hs:sec>", b"<a>" * 1100 + b"</a>" * 1100 + b"</hs:sec>"
        )
        with pytest.raises(Unreadable, match="deep"):
            read_paragraphs("a.hwpx", raw)

    @pytest.mark.parametrize("name", ["a.hwpx", "a.docx"])
    def test_an_entry_of_too_many_tags(self, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """Empty elements are neither text nor paragraphs, but take their time."""
        raw = write(name, ["글"])
        read_paragraphs(name, raw)
        monkeypatch.setattr(zip_parts, "EVENT_LIMIT", 3)
        with pytest.raises(Unreadable, match="parts"):
            read_paragraphs(name, raw + b"")

    @pytest.mark.parametrize("name", ["a.hwp", "a.hwpx", "a.docx"])
    def test_the_limits_on_text_paragraphs_and_nesting(self, name: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """Each limit refuses the document one step past it and not at it."""
        nested = "바닥"
        for _ in range(4):
            nested = Para(("칸",), (Table([[[nested]]]),))
        for limit, at, outline in (
            ("TEXT_LIMIT", 30, ["가나다라마바사아자차"]),
            ("PARAGRAPH_LIMIT", 3, ["가", "나", "다"]),
            ("NESTING_LIMIT", 4, [nested]),
        ):
            with monkeypatch.context() as patch:
                patch.setattr(parts, limit, at)
                read_paragraphs(name, write(name, outline))
                patch.setattr(parts, limit, at - 1)
                with pytest.raises(Unreadable):
                    read_paragraphs(name, write(name, outline))


@pytest.mark.parametrize("name", ["a.hwp", "a.hwpx", "a.docx"])
@settings(max_examples=250, deadline=None)
@given(data=st.data())
def test_a_damaged_file_is_read_or_refused(name: str, data: st.DataObject) -> None:
    """Whatever bytes are changed, cut or added, the reader answers paragraphs or Unreadable and nothing else."""
    raw = bytearray(SAMPLES[name])
    for _ in range(data.draw(st.integers(1, 6))):
        at = data.draw(st.integers(0, len(raw) - 1))
        raw[at : at + data.draw(st.integers(0, 8))] = data.draw(st.binary(max_size=8))
        if len(raw) < 2:
            break
    with contextlib.suppress(Unreadable):
        read_paragraphs(name, bytes(raw))


# uncompressed where the format allows it, so that a changed byte reaches the records and not only the checksum
SAMPLES = {"a.hwp": hwp(OUTLINE, flags=0), "a.hwpx": hwpx(OUTLINE), "a.docx": docx(*OUTLINE)}


@settings(max_examples=250, deadline=None)
@given(
    st.lists(
        st.tuples(st.sampled_from([66, 67, 71, 72, 76, 77, 90]), st.integers(0, 40), st.binary(max_size=24)),
        max_size=30,
    )
)
def test_any_records_are_read_or_refused(found: list[tuple[int, int, bytes]]) -> None:
    """Records in any order, on any level and of any length end in paragraphs or Unreadable."""
    head = b"HWP Document File".ljust(256, b"\0")
    raw = ole({"FileHeader": head, "BodyText/Section0": b"".join(record(*one) for one in found)})
    with contextlib.suppress(Unreadable):
        read_paragraphs("a.hwp", raw)


class TestMarkedCopy:
    """The copy of a Word document whose colours are paragraph numbers."""

    def test_a_damaged_picture_is_refused_and_a_large_one_too(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Entries no reader looks at are copied, so they are checked as they are copied."""
        raw = docx("가", extra={"word/media/a.bin": b"abcdefgh" * 100})
        with monkeypatch.context() as patch:
            patch.setattr(zip_parts, "COPY_LIMIT", 1000)
            with pytest.raises(Unreadable, match="MiB"):
                marked_copy(raw)
        damaged = bytearray(raw)
        damaged[raw.index(b"word/media/a.bin") + 18] ^= 0xFF
        with pytest.raises(Unreadable, match="a.bin"):
            marked_copy(bytes(damaged))

    def test_the_headers_of_a_document_share_one_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A small file can hold hundreds of headers, each with as many paragraphs as a whole document may have."""
        header = '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p/><w:p/></w:hdr>'
        raw = docx("가", extra={"word/header%d.xml" % n: header for n in (1, 2)})
        monkeypatch.setattr(parts, "PARAGRAPH_LIMIT", 4)
        marked_copy(raw)
        monkeypatch.setattr(parts, "PARAGRAPH_LIMIT", 3)
        with pytest.raises(Unreadable, match="paragraphs"):
            marked_copy(raw)

    def test_the_text_stays_and_every_run_has_its_number(self) -> None:
        """Runs with no properties, some, a colour of their own or an empty element all get the one colour."""
        raw = docx(Para(("가", "나", "다", "라")), "마", Para(("바",), (Footnote(["사"]),)))
        copy = marked_copy(raw)
        assert paragraph_lines("a.docx", copy) == paragraph_lines("a.docx", raw)
        colours = [
            [part[slice(*run.colour)] for run in paragraph.runs if run.colour]
            for part, paragraphs in read_parts(copy)
            for paragraph in paragraphs
        ]
        assert [len(found) for found in colours] == [4, 1, 2, 1]
        assert [set(found) for found in colours] == [{b'<w:color w:val="%06X"/>' % colour_of(n)} for n in (1, 2, 3, 4)]

    def test_tracked_insertions_print_as_ordinary_text(self) -> None:
        """LibreOffice prints them in the colour of their author, whatever colour the text has."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        body = "<w:p><w:pPr><w:rPr><w:ins w:id='1' w:author='A'/></w:rPr></w:pPr>"
        body += "<w:ins w:id='2' w:author='a > b'><w:r><w:t>가</w:t></w:r></w:ins>"
        body += '<w:moveTo w:id="3"><w:r><w:t>나</w:t></w:r></w:moveTo ><w:r><w:t>다</w:t></w:r></w:p>'
        raw = replaced(docx("x"), "word/document.xml", start, body.encode())
        copy = marked_copy(raw)
        assert paragraph_lines("a.docx", copy) == ["가나다"]
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            main = archive.read("word/document.xml").decode()
        assert main.count("<w:ins ") == 1 and "<w:ins w:id='1' w:author='A'/>" in main
        assert "</w:ins" not in main and "moveTo" not in main
        assert main.count('w:val="%06X"' % colour_of(1)) == 3

    def test_what_a_tracked_change_did_to_a_look_stays_without_the_colour_of_its_author(self) -> None:
        """LibreOffice prints an insertion underlined and changed text bold, an insertion in a changed paragraph only
        underlined, and all of it in the author's colour. Bold letters are wider, so they stay bold for the lines to
        end where people see them end; the record of the change, which brings the colour, goes."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        run, was = (
            "<w:r>%s<w:t>가</w:t></w:r>",
            '<w:rPrChange w:id="1"><w:rPr><w:color w:val="00FF00"/></w:rPr></w:rPrChange>',
        )
        looks = ["<w:rPr>%s</w:rPr>" % was, '<w:rPr><w:color w:val="FF0000"/><w:b w:val="0"/>%s</w:rPr>' % was]
        inserted = '<w:ins w:id="2">%s</w:ins>' % (run % looks[0])
        former = '<w:pPr><w:jc w:val="end"/><w:pPrChange w:id="3"><w:pPr><w:ind/></w:pPr></w:pPrChange></w:pPr>'
        body = "<w:p>%s</w:p>" % "".join((run % looks[0], run % looks[1], inserted, run % ""))
        body += "<w:p>%s</w:p>" % "".join((former, run % "", run % "<w:rPr/>", inserted))
        copy = marked_copy(replaced(docx("x"), "word/document.xml", start, body.encode()))
        assert paragraph_lines("a.docx", copy) == ["가가가가", "가가가"]
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            main = archive.read("word/document.xml").decode()
        assert "Change" not in main and "00FF00" not in main and '<w:pPr><w:jc w:val="end"/></w:pPr>' in main
        one, two = ('<w:color w:val="%06X"/>' % colour_of(number) for number in (1, 2))
        bold, line = "<w:b/><w:bCs/>", '<w:u w:val="single"/>'
        assert re.findall("<w:rPr>(.*?)</w:rPr>", main) == [
            *(one + bold, one + '<w:b w:val="0"/>' + bold, one + line, one),
            *(two + bold, two + bold, two + line),
        ]

    def test_links_print_as_ordinary_text(self) -> None:
        """LibreOffice prints a link in the colour of its style when text in that style follows. The words stay, and
        nothing of the field that made them a link: its marks would take a line of their own where its text is hidden."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        mark, said = '<w:r><w:fldChar w:fldCharType="%s"/></w:r>', "<w:r><w:instrText>%s</w:instrText></w:r>"
        text = "<w:r><w:t>%s</w:t></w:r>"
        page = mark % "begin" + said % " PAGEREF HYPERLINK " + mark % "separate" + text % "7" + mark % "end"
        link = mark % "begin" + said % " HYPER" + said % 'LINK "https://example.com" ' + mark % "separate"
        body = "<w:p><w:hyperlink w:anchor='a' w:tooltip='a > b'>%s</w:hyperlink >" % text % "가"
        body += link + text % "나" + page + mark % "end"
        body += '<w:fldSimple w:dirty="1" w:instr=" hyperlink \\l a ">%s</w:fldSimple>' % text % "다"
        body += '<w:fldSimple w:instr=" PAGEREF HYPERLINK ">%s</w:fldSimple></w:p>' % text % "HYPERLINK"
        copy = marked_copy(replaced(docx("x"), "word/document.xml", start, body.encode()))
        assert paragraph_lines("a.docx", copy) == ["가나7다HYPERLINK"]
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            main = re.sub("<w:rPr>.*?</w:rPr>", "", archive.read("word/document.xml").decode())
        assert "w:hyperlink" not in main and "tooltip" not in main and "example.com" not in main
        assert main.count(page.removesuffix(mark % "end")) == 1 and main.count("<w:instrText>") == 2

    def test_a_field_in_one_element_is_written_as_runs_in_the_colour_of_its_paragraph(self) -> None:
        """LibreOffice prints what it works out for one element in black, such as the number of a caption. A box in the
        field has a paragraph of its own, and one without words gets the marks all the same."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        text = "<w:r><w:t>%s</w:t></w:r>"
        box = "<w:r><w:pict><w:txbxContent><w:p>%s</w:p></w:txbxContent></w:pict></w:r>"
        body = '<w:p>%s<w:fldSimple w:instr=" SEQ &quot;a&lt;b&quot; ">%s</w:fldSimple></w:p>' % (
            text % "표 ",
            text % "1",
        )
        body += '<w:p><w:fldSimple w:instr=" PAGE ">%s</w:fldSimple></w:p>' % (box % '<w:fldSimple w:instr=" DATE "/>')
        copy = marked_copy(replaced(docx("x"), "word/document.xml", start, body.encode()))
        assert paragraph_lines("a.docx", copy) == ["표 1", "", ""]
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            main = archive.read("word/document.xml").decode()
        assert "fldSimple" not in main and '> SEQ "a&lt;b" <' in main
        for number, instruction in ((1, "SEQ"), (2, "PAGE"), (3, "DATE")):
            look = '<w:r><w:rPr><w:color w:val="%06X"/></w:rPr>' % colour_of(number)
            begin = look + '<w:fldChar w:fldCharType="begin"/></w:r>' + look + "<w:instrText> " + instruction
            assert begin in main and main.count(look + '<w:fldChar w:fldCharType="end"/>') == 1

    @pytest.mark.parametrize(
        "body",
        [
            "<w:p>{begin}{link}{separate}{run}</w:p>",
            "<w:p>{link}{run}{end}</w:p>",
            "<w:p>{begin}{separate}{run}{link}{end}{end}</w:p>",
        ],
        ids=["never ended", "never begun", "named late"],
    )
    def test_a_field_that_is_not_whole_leaves_its_words(self, body: str) -> None:
        """A program may write a field in half, or one may end in a part of the file that is not read."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        marks = {kind: '<w:r><w:fldChar w:fldCharType="%s"/></w:r>' % kind for kind in ("begin", "separate", "end")}
        link = "<w:r><w:instrText>HYPERLINK a</w:instrText></w:r>"
        body = body.format(run="<w:r><w:t>가</w:t></w:r>", link=link, **marks) + start.decode()
        raw = replaced(docx("x"), "word/document.xml", start, body.encode())
        assert paragraph_lines("a.docx", marked_copy(raw)) == ["가", "x"]

    def test_the_text_of_a_content_control_prints_as_ordinary_text(self) -> None:
        """Some versions of LibreOffice print a form's controls in black, whatever colour the text has. The words and
        what holds them stay, in a paragraph, round paragraphs and one in another."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        pick = '<w:sdtPr><w:rPr><w:b/></w:rPr><w:dropDownList><w:listItem w:value="a > b"/></w:dropDownList></w:sdtPr>'
        body = "<w:p><w:sdt>%s<w:sdtEndPr/><w:sdtContent><w:r><w:t>가</w:t></w:r></w:sdtContent ></w:sdt></w:p>" % pick
        body += (
            "<w:sdt w:rsid='1'><w:sdtPr w:rsid='2'/><w:sdtContent><w:p><w:sdt><w:sdtContent><w:r><w:t>나</w:t></w:r>"
        )
        body += "</w:sdtContent></w:sdt></w:p></w:sdtContent></w:sdt>"
        copy = marked_copy(replaced(docx("x"), "word/document.xml", start, body.encode()))
        assert paragraph_lines("a.docx", copy) == ["가", "나"]
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            main = archive.read("word/document.xml").decode()
        assert "sdt" not in main and "listItem" not in main
        assert [main.count('w:val="%06X"' % colour_of(number)) for number in (1, 2)] == [1, 1]

    @pytest.mark.parametrize(
        ("body", "lines", "stays"),
        [
            ("<w:p>%s{run}</w:p>" % BOUND.format("{run}"), ["가가"], 1),
            (BOUND.format("<w:p>{run}</w:p><w:p>{run}</w:p>") + "<w:p>{run}</w:p>", ["가", "가", "가"], 1),
            (BOUND.format("<w:tbl><w:tr><w:tc><w:p>{run}</w:p></w:tc></w:tr></w:tbl>") + "<w:p/>", ["가", ""], 1),
            (PLAIN.format("<w:p>%s</w:p><w:p>{run}</w:p>" % BOUND.format("{run}")), ["가", "가"], 1),
            (BOUND.format("<w:p>%s</w:p>" % PLAIN.format("{run}")), ["가"], 1),
            ("<w:p>%s</w:p>" % PLAIN.format(BOUND.format(PLAIN.format("{run}")) + BOUND.format("{run}")), ["가가"], 2),
        ],
        ids=["in a paragraph", "round paragraphs", "round a table", "in another", "round another", "between others"],
    )
    def test_a_control_bound_to_a_value_kept_elsewhere_stays_and_no_other(
        self, body: str, lines: list[str], stays: int
    ) -> None:
        """LibreOffice prints the value, a title of three lines say, and not the text in the control. Without the
        control the copy would print that text, and every line behind it would lie at another place than people see."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        body = body.format(run="<w:r><w:t>가</w:t></w:r>")
        copy = marked_copy(replaced(docx("x"), "word/document.xml", start, body.encode()))
        assert paragraph_lines("a.docx", copy) == lines
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            main = archive.read("word/document.xml").decode()
        assert main.count("<w:dataBinding ") == stays == main.count("<w:sdt>") == main.count("</w:sdtContent>")
        assert "listItem" not in main

    @pytest.mark.parametrize(
        "body",
        [
            "<!-- <w:sdtPr> --><w:p>%s</w:p>" % PLAIN,
            "<w:p><w:r><w:t><![CDATA[<w:sdt><w:sdtPr>]]></w:t></w:r>%s</w:p>" % "<w:sdt><w:sdtPr></w:sdtPr></w:sdt>",
            "<w:p><w:sdt><w:sdtPr><w:rPr><w:ins w:id='1' w:author='A'></w:ins></w:rPr></w:sdtPr></w:sdt>{}</w:p>",
        ],
        ids=["a comment", "the text itself", "a mark in the settings"],
    )
    def test_only_the_tags_of_a_control_go_and_not_what_reads_like_them(self, body: str) -> None:
        """The copy stays XML with the text of the document, so LibreOffice opens it."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        raw = replaced(docx("x"), "word/document.xml", start, body.format("<w:r><w:t>가</w:t></w:r>").encode())
        assert paragraph_lines("a.docx", marked_copy(raw)) == paragraph_lines("a.docx", raw)

    @pytest.mark.parametrize("tags", [b"<w:sdtPr>" * 12_000, b"<" * 40_000], ids=["settings of controls", "beginnings"])
    def test_tags_without_an_end_are_read_in_one_pass(self, tags: bytes) -> None:
        """A comment may hold them by the thousand in a file of a few hundred bytes, and the server waits meanwhile."""
        start = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'
        body = b"<!--" + tags + b"-->" + start
        raw = replaced(docx("x"), "word/document.xml", start, body)
        began = time.process_time()
        assert paragraph_lines("a.docx", marked_copy(raw)) == ["x"]
        assert time.process_time() - began < cpu_budget(3)

    def test_every_number_has_a_colour_and_the_usual_colours_have_no_number(self) -> None:
        """A list's number or a chart in a colour of the author's must not name a paragraph."""
        for number in (*range(1, 3000), parts.PARAGRAPH_LIMIT):
            assert number_of(colour_of(number)) == number and colour_of(number) <= 0xFFFFFF
        assert len({colour_of(number) for number in range(1, 3000)}) == 2999
        levels = (0x00, 0x33, 0x66, 0x80, 0x99, 0xC0, 0xCC, 0xFF)
        usual = {r << 16 | g << 8 | b for r in levels for g in levels for b in levels}
        usual |= {grey * 0x010101 for grey in range(256)}
        usual |= {0x4472C4, 0xED7D31, 0xA5A5A5, 0xFFC000, 0x5B9BD5, 0x70AD47, 0x0563C1, 0x2F5496, 0x1F3763, 0x44546A}
        usual |= {0x0F4761, 0x156082, 0xE97132, 0x196B24, 0x0F9ED5, 0xA02B93, 0x4EA72E, 0x467886, 0x96607D, 0x0E2841}
        usual |= {0x1F3864, 0x833C0B, 0x525252, 0x7F6000, 0x375623, 0xC45911, 0x7B7B7B, 0xBF8F00, 0x538135, 0x8EAADB}
        usual |= {0xF4B083, 0xC9C9C9, 0xFFD966, 0x9CC2E5, 0xA8D08D, 0xB4C6E7, 0xF7CAAC, 0xFFE599, 0xBDD6EE, 0xC5E0B3}
        usual |= {0x1F497D, 0x4F81BD, 0xC0504D, 0x9BBB59, 0x8064A2, 0x4BACC6, 0xF79646, 0x365F91, 0x243F60, 0x0070C0}
        assert {"%06X" % colour for colour in usual if number_of(colour)} == set()
        assert number_of(NO_PARAGRAPH) is None

    def test_a_page_header_has_the_colour_of_no_paragraph(self) -> None:
        """Its text is on every page and belongs to no number."""

        header = '<w:hdr xmlns:w="%s"><w:p><w:r><w:t>머리</w:t></w:r></w:p></w:hdr>' % (
            "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        )
        copy = marked_copy(docx("가", extra={"word/header1.xml": header}))
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            assert b'w:val="%06X"' % NO_PARAGRAPH in archive.read("word/header1.xml")


class TestShownCopy:
    """The copy of a Word document that people see printed."""

    START: ClassVar[bytes] = b'<w:p><w:r><w:t xml:space="preserve">x</w:t></w:r></w:p>'

    @staticmethod
    def field(instruction: str) -> str:
        """The runs of a field, with the text Word left in it."""
        mark, run = '<w:r><w:fldChar w:fldCharType="%s"/></w:r>', "<w:r><w:instrText>%s</w:instrText></w:r>"
        text = "<w:r><w:t>30</w:t></w:r>"
        return mark % "begin" + run % instruction + mark % "separate" + text + mark % "end"

    def test_a_page_number_in_a_control_of_a_footer_is_a_field_of_the_page(self) -> None:
        """LibreOffice 7.3 prints `PAGE \\* MERGEFORMAT30` for it, on every page, while the control stands round it. The
        field stays whole, in a footer as in the body and in a note."""
        paragraph = "<w:p>%s</w:p>" % self.field(r"PAGE \* MERGEFORMAT")
        footer = '<w:ftr xmlns:w="%s">%%s</w:ftr>' % WORD_NAMESPACE
        raw = docx(Para(("x",), (Footnote(["주"]),)), extra={"word/footer1.xml": footer % PLAIN.format(paragraph)})
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            body, notes = (archive.read("word/%s.xml" % name).decode() for name in ("document", "footnotes"))
        assert "<w:p>" in body and "<w:p>" in notes
        for name, part in (("document", body), ("footnotes", notes)):
            first = part.index("<w:p>")
            changed = part[:first] + PLAIN.format(paragraph) + part[first:]
            raw = replaced(raw, "word/%s.xml" % name, part.encode(), changed.encode())
        with zipfile.ZipFile(io.BytesIO(shown_copy(raw))) as archive:
            assert archive.read("word/footer1.xml").decode() == footer % paragraph
            assert archive.read("word/document.xml").decode() == body.replace("<w:p>", paragraph + "<w:p>", 1)
            assert archive.read("word/footnotes.xml").decode() == notes.replace("<w:p>", paragraph + "<w:p>", 1)

    @pytest.mark.parametrize("what", ["Ins", "Del", "MoveFrom", "MoveTo"])
    def test_a_tracked_change_of_a_control_goes_with_it(self, what: str) -> None:
        """LibreOffice takes everything up to the end of the document for changed when the control alone goes."""
        start = '<w:customXml%sRangeStart w:id="%%d" w:author="A"/>' % what
        end = '<w:customXml%sRangeEnd w:id="%%d"></w:customXml%sRangeEnd>' % (what, what)
        run = "<w:r><w:t>가</w:t></w:r>"
        for control in (PLAIN, BOUND):
            inside = control.format(end % 1 + run + start % 2)
            raw = replaced(
                docx("x"),
                "word/document.xml",
                self.START,
                ("<w:p>%s%s%s</w:p>" % (start % 1, inside, end % 2)).encode(),
            )
            for copy in (shown_copy(raw), marked_copy(raw)):
                with zipfile.ZipFile(io.BytesIO(copy)) as archive:
                    main = archive.read("word/document.xml").decode()
                assert "customXml" not in main and "가" in main
                assert read_paragraphs("a.docx", copy) == read_paragraphs("a.docx", raw)

    def test_what_is_no_control_stays_as_it_is(self) -> None:
        """People see a tracked insertion and a link in the colours LibreOffice gives them, and no colour of Limn's."""
        kept = '<w:ins w:id="1" w:author="A"><w:r><w:t>가</w:t></w:r></w:ins>'
        kept += '<w:hyperlink w:anchor="a"><w:r><w:t>나</w:t></w:r></w:hyperlink>'
        body = "<w:p>%s%s</w:p>" % (kept, PLAIN.format("<w:r><w:t>다</w:t></w:r>"))
        copy = shown_copy(replaced(docx("x"), "word/document.xml", self.START, body.encode()))
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            assert "<w:p>%s<w:r><w:t>다</w:t></w:r></w:p>" % kept in archive.read("word/document.xml").decode()

    def test_a_control_bound_to_a_value_kept_elsewhere_stays(self) -> None:
        """LibreOffice prints the value, as Word does, and the text in the control may be an old one."""
        body = "<w:p>%s</w:p>" % BOUND.format("<w:r><w:t>옛 제목</w:t></w:r>")
        raw = replaced(docx("x"), "word/document.xml", self.START, body.encode())
        assert shown_copy(raw) == raw

    def test_a_document_without_controls_is_the_file_itself(self) -> None:
        """Nothing is packed again for the many documents that have none."""
        raw = docx("sdt 가", Para(("나",), (Footnote(["다"]),)))
        assert shown_copy(raw) is raw


def test_the_answer_is_kept_by_content_and_not_shared(tmp_path: Path) -> None:
    """A caller may change the list it got; the next one still reads the document."""
    raw = hwp(["하나", "둘"])
    paragraph_lines("a.hwp", raw).append("셋")
    assert paragraph_lines("a.hwp", raw) == ["하나", "둘"]
    assert paragraph_lines("a.hwp", hwp(["하나"])) == ["하나"]
