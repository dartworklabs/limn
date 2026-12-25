"""Small HWP and Word documents made for tests: the same outline written as .hwp, .hwpx or .docx.

The files hold what Limn's own readers read (limn.platform.paragraphs). The .hwpx and .docx ones are whole enough for
rhwp and LibreOffice to print; the .hwp ones hold no style tables, so only Limn's reader opens them.
"""

import io
import struct
import zipfile
import zlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

HP = "http://www.hancom.co.kr/hwpml/2011/paragraph"
HS = "http://www.hancom.co.kr/hwpml/2011/section"
HH = "http://www.hancom.co.kr/hwpml/2011/head"
HC = "http://www.hancom.co.kr/hwpml/2011/core"
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
RELATIONS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


@dataclass(frozen=True)
class Table:
    """A table: rows of cells, each a list of paragraphs."""

    rows: Sequence[Sequence[Sequence["str | Para"]]]


@dataclass(frozen=True)
class TextBox:
    """A drawing with a text box in it."""

    paragraphs: Sequence["str | Para"]


@dataclass(frozen=True)
class Footnote:
    """A footnote, or in a HWP document with at_end an endnote."""

    paragraphs: Sequence["str | Para"]
    at_end: bool = False


@dataclass(frozen=True)
class Para:
    """A paragraph: its text in runs, and the controls anchored at its end."""

    runs: Sequence[str]
    controls: Sequence[Table | TextBox | Footnote] = field(default=())


def as_para(given: "str | Para") -> Para:
    """A plain string as a paragraph of one run."""
    return Para((given,)) if isinstance(given, str) else given


# ---------------------------------------------------------------- .hwp


def ole(streams: dict[str, bytes]) -> bytes:
    """An OLE compound file with 512-byte sectors holding the streams ('BodyText/Section0'), one folder deep at most."""
    entries: list[list] = [["Root Entry", 5, -1, -1, -1, 0, 0]]
    folders: dict[str, list[int]] = {"": []}
    data: list[tuple[int, bytes]] = []
    for name, raw in streams.items():
        folder, _, leaf = name.rpartition("/")
        if folder not in folders:
            entries.append([folder, 1, -1, -1, -1, 0, 0])
            folders[""].append(len(entries) - 1)
            folders[folder] = []
        entries.append([leaf, 2, -1, -1, -1, 0, len(raw)])
        folders[folder].append(len(entries) - 1)
        data.append((len(entries) - 1, raw))
    for folder, children in folders.items():
        holder = next((e for e in entries if e[1] == 1 and e[0] == folder), entries[0])
        holder[4] = children[0] if children else -1
        for left, right in zip(children, children[1:], strict=False):
            entries[left][3] = right  # a list down the right side: a valid, unbalanced tree
    sectors: list[bytes] = []
    table: list[int] = []

    def put(raw: bytes) -> int:
        """Append raw as a chain of sectors and return its first."""
        first = len(sectors)
        pieces = [raw[at : at + 512].ljust(512, b"\0") for at in range(0, len(raw), 512)]
        sectors.extend(pieces)
        table.extend([*range(first + 1, first + len(pieces)), 0xFFFFFFFE])
        return first

    mini, mini_table = b"", []
    for number, raw in data:
        if len(raw) >= 4096:
            entries[number][5] = put(raw)
            continue
        count = (len(raw) + 63) // 64
        at = len(mini) // 64
        entries[number][5] = at if count else 0xFFFFFFFE
        mini += raw.ljust(count * 64, b"\0")
        mini_table += [*range(at + 1, at + count), 0xFFFFFFFE] if count else []
    entries[0][5], entries[0][6] = (put(mini), len(mini)) if mini else (0xFFFFFFFE, 0)
    listing = b""
    for name, kind, left, right, child, first, size in entries:
        words = (name + "\0").encode("utf-16-le")
        links = [0xFFFFFFFF if link < 0 else link for link in (left, right, child)]
        listing += words.ljust(64, b"\0") + struct.pack("<HBB3I", len(words), kind, 1, *links)
        listing += b"\0" * 36 + struct.pack("<IQ", first, size)
    directory = put(listing)
    mini_at = put(struct.pack("<%dI" % len(mini_table), *mini_table)) if mini_table else 0xFFFFFFFE
    count = 1
    while (len(sectors) + count + 127) // 128 > count:
        count += 1
    tables = list(range(len(sectors), len(sectors) + count))
    table += [0xFFFFFFFD] * count
    table += [0xFFFFFFFF] * (count * 128 - len(table))
    header = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 16 + struct.pack("<HHHHH", 62, 3, 0xFFFE, 9, 6) + b"\0" * 6
    header += struct.pack("<9I", 0, count, directory, 0, 4096, mini_at, 1 if mini_table else 0, 0xFFFFFFFE, 0)
    header += struct.pack("<109I", *tables, *[0xFFFFFFFF] * (109 - count))
    return header + b"".join(sectors) + struct.pack("<%dI" % len(table), *table)


def record(tag: int, level: int, raw: bytes) -> bytes:
    """One record of a HWP section."""
    if len(raw) < 0xFFF:
        return struct.pack("<I", tag | level << 10 | len(raw) << 20) + raw
    return struct.pack("<II", tag | level << 10 | 0xFFF << 20, len(raw)) + raw


def _hwp_paragraph(given: "str | Para", level: int) -> bytes:
    """The records of a paragraph and of all its controls hold."""
    para = as_para(given)
    text = "".join(para.runs).replace("\t", "\t\0\0\0\0\0\0\t")
    marks = "".join(("\x11" if isinstance(c, Footnote) else "\x0b") + "\0" * 7 for c in para.controls)
    out = record(66, level, b"\0" * 24)
    if text or marks:
        out += record(67, level + 1, (text + marks + "\r").encode("utf-16-le"))
    for control in para.controls:
        match control:
            case Table(rows=rows):
                out += record(71, level + 1, b" lbt") + record(77, level + 2, b"\0" * 8)
                for row, cells in enumerate(rows):
                    for col, paragraphs in enumerate(cells):
                        out += record(72, level + 2, struct.pack("<IIHH", len(paragraphs), 0, col, row))
                        out += b"".join(_hwp_paragraph(p, level + 2) for p in paragraphs)
            case TextBox(paragraphs=paragraphs):
                out += record(71, level + 1, b" osg") + record(76, level + 2, b"\0" * 8)
                out += record(72, level + 3, struct.pack("<II", len(paragraphs), 0))
                out += b"".join(_hwp_paragraph(p, level + 3) for p in paragraphs)
            case Footnote(paragraphs=paragraphs, at_end=at_end):
                name = b"  ne" if at_end else b"  nf"
                out += record(71, level + 1, name) + record(72, level + 2, struct.pack("<II", len(paragraphs), 0))
                out += b"".join(_hwp_paragraph(p, level + 2) for p in paragraphs)
    return out


def hwp(*sections: Sequence["str | Para"], flags: int = 1) -> bytes:
    """A .hwp file with these sections. flags are the file header's: 1 compressed, 2 password, 4 distribution copy."""
    streams = {"FileHeader": b"HWP Document File".ljust(32, b"\0") + struct.pack("<II", 0x05000300, flags)}
    streams["FileHeader"] = streams["FileHeader"].ljust(256, b"\0")
    for number, section in enumerate(sections):
        body = b"".join(_hwp_paragraph(p, 0) for p in section)
        if flags & 1:
            pack = zlib.compressobj(wbits=-15)
            body = pack.compress(body) + pack.flush()
        streams["BodyText/Section%d" % number] = body
    return ole(streams)


# ---------------------------------------------------------------- .hwpx and .docx


def zipped(entries: dict[str, str | bytes]) -> bytes:
    """A zip file with these entries."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, raw in entries.items():
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 2, 3, 4, 6)), raw)
    return out.getvalue()


def _hwpx_text(text: str) -> str:
    """The content of a text element."""
    return escape(text).replace("\t", '<hp:tab width="4000"/>').replace("\n", "<hp:lineBreak/>")


def _hwpx_list(paragraphs: Sequence["str | Para"]) -> str:
    """A list of paragraphs inside a control."""
    return '<hp:subList id="">%s</hp:subList>' % "".join(map(hwpx_paragraph, paragraphs))


def hwpx_paragraph(given: "str | Para") -> str:
    """The XML of a paragraph; every run has a character shape of its own number."""
    para = as_para(given)
    out = "".join(
        '<hp:run charPrIDRef="%d"><hp:t>%s</hp:t></hp:run>' % x for x in enumerate(map(_hwpx_text, para.runs))
    )
    for control in para.controls:
        match control:
            case Table(rows=rows):
                body = "".join(
                    "<hp:tr>%s</hp:tr>"
                    % "".join(
                        '<hp:tc>%s<hp:cellAddr colAddr="%d" rowAddr="%d"/>'
                        '<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="9000" height="1600"/></hp:tc>'
                        % (_hwpx_list(cell), col, row)
                        for col, cell in enumerate(cells)
                    )
                    for row, cells in enumerate(rows)
                )
                size = (len(rows), len(rows[0]), 9000 * len(rows[0]), 1600 * len(rows))
                out += (
                    '<hp:run charPrIDRef="0"><hp:tbl rowCnt="%d" colCnt="%d" cellSpacing="0" borderFillIDRef="1">'
                    '<hp:sz width="%d" height="%d"/><hp:pos treatAsChar="1"/>' % size
                ) + "%s</hp:tbl><hp:t/></hp:run>" % body
            case TextBox(paragraphs=paragraphs):
                out += '<hp:run charPrIDRef="0"><hp:rect><hp:drawText>%s</hp:drawText></hp:rect></hp:run>' % _hwpx_list(
                    paragraphs
                )
            case Footnote(paragraphs=paragraphs, at_end=at_end):
                name = "endNote" if at_end else "footNote"
                note = "<hp:%s>%s</hp:%s>" % (name, _hwpx_list(paragraphs), name)
                out += '<hp:run charPrIDRef="0"><hp:ctrl>%s</hp:ctrl></hp:run>' % note
    lines = '<hp:linesegarray><hp:lineseg textpos="0"/></hp:linesegarray>'
    return '<hp:p id="0" paraPrIDRef="0" styleIDRef="0">%s%s</hp:p>' % (out, lines)


def _hwpx_header(sections: int) -> str:
    """The tables a program needs to print the text: fonts, eight character shapes, one paragraph shape, one style."""
    scripts = ("HANGUL", "LATIN", "HANJA", "JAPANESE", "OTHER", "SYMBOL", "USER")
    each = " ".join('%s="%%d"' % script.lower() for script in scripts)
    faces = "".join(
        '<hh:fontface lang="%s" fontCnt="1"><hh:font id="0" face="함초롬바탕" type="TTF" isEmbedded="0"/></hh:fontface>'
        % script
        for script in scripts
    )
    sizes = "".join(
        "<hh:%s %s/>" % (name, each % ((value,) * 7))
        for name, value in (("fontRef", 0), ("ratio", 100), ("spacing", 0), ("relSz", 100), ("offset", 0))
    )
    shapes = "".join(
        '<hh:charPr id="%d" height="%d" textColor="#000000" shadeColor="none" borderFillIDRef="1">%s</hh:charPr>'
        % (number, 1000 + 100 * number, sizes)
        for number in range(8)
    )
    sides = "".join(
        '<hh:%sBorder type="NONE" width="0.1 mm" color="#000000"/>' % side
        for side in ("left", "right", "top", "bottom")
    )
    margins = "".join(
        '<hc:%s value="0" unit="HWPUNIT"/>' % side for side in ("intent", "left", "right", "prev", "next")
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><hh:head xmlns:hh="%s" xmlns:hc="%s" version="1.4" secCnt="%d">'
        '<hh:beginNum page="1" footnote="1" endnote="1" pic="1" tbl="1" equation="1"/><hh:refList>'
        '<hh:fontfaces itemCnt="7">%s</hh:fontfaces>'
        '<hh:borderFills itemCnt="1"><hh:borderFill id="1" threeD="0" shadow="0">%s</hh:borderFill></hh:borderFills>'
        '<hh:charProperties itemCnt="8">%s</hh:charProperties>'
        '<hh:paraProperties itemCnt="1"><hh:paraPr id="0"><hh:align horizontal="JUSTIFY" vertical="BASELINE"/>'
        '<hh:margin>%s</hh:margin><hh:lineSpacing type="PERCENT" value="160" unit="HWPUNIT"/></hh:paraPr>'
        "</hh:paraProperties>"
        '<hh:styles itemCnt="1"><hh:style id="0" type="PARA" name="바탕글" engName="Normal" paraPrIDRef="0" charPrIDRef="0"'
        ' nextStyleIDRef="0" langID="1042" lockForm="0"/></hh:styles></hh:refList></hh:head>'
    ) % (HH, HC, sections, faces, sides, shapes, margins)


def hwpx(*sections: Sequence["str | Para"], extra: dict[str, str | bytes] | None = None) -> bytes:
    """A .hwpx file with these sections, and more entries."""
    parts = ["section%d" % number for number in range(len(sections))]
    items = "".join(
        '<opf:item id="%s" href="Contents/%s.xml" media-type="application/xml"/>' % (p, p) for p in ["header", *parts]
    )
    spine = "".join('<opf:itemref idref="%s" linear="yes"/>' % p for p in ["header", *parts])
    entries: dict[str, str | bytes] = {
        "mimetype": "application/hwp+zip",
        "version.xml": '<hv:HCFVersion xmlns:hv="http://www.hancom.co.kr/hwpml/2011/version" tagetApplication="WORDPROCESSOR"'
        ' major="5" minor="1" micro="0" buildNumber="1" xmlVersion="1.4"/>',
        "META-INF/container.xml": '<ocf:container xmlns:ocf="urn:oasis:names:tc:opendocument:xmlns:container"><ocf:rootfiles>'
        '<ocf:rootfile full-path="Contents/content.hpf" media-type="application/hwpml-package+xml"/></ocf:rootfiles>'
        "</ocf:container>",
        "Contents/content.hpf": '<opf:package xmlns:opf="http://www.idpf.org/2007/opf/"><opf:manifest>%s</opf:manifest>'
        "<opf:spine>%s</opf:spine></opf:package>" % (items, spine),
        "Contents/header.xml": _hwpx_header(len(sections)),
    }
    for number, section in enumerate(sections):
        body = "".join(map(hwpx_paragraph, section))
        entries["Contents/section%d.xml" % number] = (
            '<?xml version="1.0" encoding="UTF-8"?><hs:sec xmlns:hs="%s" xmlns:hp="%s">%s</hs:sec>' % (HS, HP, body)
        )
    return zipped({**entries, "Preview/PrvText.txt": "미리보기", **(extra or {})})


def _docx_run(text: str, style: str = "") -> str:
    """One run; a tab and a line break are elements of their own."""
    body = '<w:t xml:space="preserve">%s</w:t>' % escape(text)
    body = body.replace("\t", '</w:t><w:tab/><w:t xml:space="preserve">')
    body = body.replace("\n", '</w:t><w:br/><w:t xml:space="preserve">')
    return "<w:r>%s%s</w:r>" % (style, body)


STYLES = ("", "<w:rPr><w:b/></w:rPr>", '<w:rPr><w:color w:val="FF0000"/></w:rPr>', "<w:rPr/>")


def docx_paragraph(given: "str | Para", notes: list[str]) -> str:
    """The XML of a paragraph and of the tables anchored at its end, which follow it; notes collects the footnotes."""
    para = as_para(given)
    out = "".join(_docx_run(text, STYLES[n % len(STYLES)]) for n, text in enumerate(para.runs))
    after = ""
    for control in para.controls:
        match control:
            case Table(rows=rows):
                after += "<w:tbl>%s</w:tbl>" % "".join(
                    "<w:tr>%s</w:tr>"
                    % "".join("<w:tc>%s</w:tc>" % "".join(docx_paragraph(p, notes) for p in cell) for cell in cells)
                    for cells in rows
                )
            case TextBox(paragraphs=paragraphs):
                inner = "".join(docx_paragraph(p, notes) for p in paragraphs)
                box = "<w:txbxContent>%s</w:txbxContent>" % inner
                out += (
                    "<w:r><mc:AlternateContent><mc:Choice><w:drawing>%s</w:drawing></mc:Choice>"
                    "<mc:Fallback><w:pict>%s</w:pict></mc:Fallback></mc:AlternateContent></w:r>" % (box, box)
                )
            case Footnote(paragraphs=paragraphs):
                body = "".join(docx_paragraph(p, notes) for p in paragraphs)
                notes.append('<w:footnote w:id="%d">%s</w:footnote>' % (len(notes) + 1, body))
                out += '<w:r><w:footnoteReference w:id="%d"/></w:r>' % len(notes)
    return "<w:p>%s</w:p>%s" % (out, after)


def docx(*paragraphs: "str | Para", extra: dict[str, str | bytes] | None = None) -> bytes:
    """A .docx file with these paragraphs, and more entries. Word and LibreOffice open it."""
    notes: list[str] = []
    names = 'xmlns:w="%s" xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"' % W
    body = "".join(docx_paragraph(p, notes) for p in paragraphs)
    relation = '<Relationship Id="r%d" Type="' + OFFICE + '/%s" Target="%s"/>'
    relations = '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="' + RELATIONS + '">%s</Relationships>'
    kind = "application/vnd.openxmlformats-officedocument.wordprocessingml.%s+xml"
    parts = [("document", "document.main")] + ([("footnotes", "footnotes")] if notes else [])
    types = '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    types += '<Default Extension="xml" ContentType="application/xml"/>'
    types += "".join('<Override PartName="/word/%s.xml" ContentType="%s"/>' % (n, kind % k) for n, k in parts)
    entries: dict[str, str | bytes] = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
        'package/2006/content-types">%s</Types>' % types,
        "_rels/.rels": relations % (relation % (1, "officeDocument", "word/document.xml")),
        "word/document.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document %s><w:body>%s'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:body></w:document>' % (names, body),
    }
    if notes:
        entries["word/_rels/document.xml.rels"] = relations % (relation % (1, "footnotes", "footnotes.xml"))
        entries["word/footnotes.xml"] = "<w:footnotes %s>%s</w:footnotes>" % (names, "".join(notes))
    return zipped({**entries, **(extra or {})})
