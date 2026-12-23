"""The paragraphs of HWP and Word documents (limn.platform.paragraphs): their numbers, places and refusals."""

import contextlib
import io
import struct
import tracemalloc
import zipfile
import zlib
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from limn.platform import paragraph_parts as parts, zip_parts
from limn.platform.docx_marking import NO_PARAGRAPH, marked_copy
from limn.platform.docx_text import read_parts
from limn.platform.hwp_text import record_text
from limn.platform.paragraph_parts import Box, Cell, Inside, Note, Place, Unreadable
from limn.platform.paragraphs import paragraph_lines, read_paragraphs
from limn.platform.xml_paragraphs import Written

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
        assert [set(found) for found in colours] == [{b'<w:color w:val="%06X"/>' % n} for n in (1, 2, 3, 4)]

    def test_a_page_header_has_the_colour_of_no_paragraph(self) -> None:
        """Its text is on every page and belongs to no number."""

        header = '<w:hdr xmlns:w="%s"><w:p><w:r><w:t>머리</w:t></w:r></w:p></w:hdr>' % (
            "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        )
        copy = marked_copy(docx("가", extra={"word/header1.xml": header}))
        with zipfile.ZipFile(io.BytesIO(copy)) as archive:
            assert b'w:val="%06X"' % NO_PARAGRAPH in archive.read("word/header1.xml")


def test_the_answer_is_kept_by_content_and_not_shared(tmp_path: Path) -> None:
    """A caller may change the list it got; the next one still reads the document."""
    raw = hwp(["하나", "둘"])
    paragraph_lines("a.hwp", raw).append("셋")
    assert paragraph_lines("a.hwp", raw) == ["하나", "둘"]
    assert paragraph_lines("a.hwp", hwp(["하나"])) == ["하나"]
