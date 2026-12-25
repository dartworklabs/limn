"""One paragraph changed in the bytes of an XML part (.hwpx, .docx); every byte outside it stays as it is.

Text goes where the replaced characters were, in the run they were in, so its look stays. A .hwpx paragraph also holds
the lines it was last laid out in. They no longer fit, so they are dropped there and in the paragraphs around it, and
the word processor lays them out itself.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import escape

from limn.paragraph_edit.edit_values import CannotChange, Reason, Splice, Wording
from limn.paragraph_edit.hangul_looks_parse import NO_LOOKS, Looks
from limn.platform.paragraph_parts import Box
from limn.platform.xml_paragraphs import Fixed, Run, Written, XmlParagraph

_NAME = re.compile(rb"<(?!/)(?:[^\s/<>:]+:)?([^\s/>]+)")
_LINES = re.compile(rb"<((?:[^\s/<>:]+:)?linesegarray)\b[^>]*>")
_TRACKED = re.compile(rb"<(?:[^\s/<>:]+:)?(?:ins|del|moveFrom|moveTo|pPrChange|sectPr)\b")
# In the properties of a Word paragraph, those of its mark, and what these say of tracked changes to the mark itself
_MARK_STYLE = re.compile(rb"<((?:[^\s/<>:]+:)?rPr)(?:\s[^<>]*)?(?<!/)>.*</\1\s*>", re.DOTALL)
_MARK_CHANGES = re.compile(
    rb"""<((?:[^\s/<>:]+:)?rPrChange)\b.*</\1\s*>"""
    rb"""|<((?:[^\s/<>:]+:)?(?:ins|del|moveFrom|moveTo))\b(?:[^<>"']|"[^"]*"|'[^']*')*(?:/>|(?<!/)>\s*</\2\s*>)""",
    re.DOTALL,
)
# A page break that is on; one that is off can hold back the break of the paragraph's style
_PAGE_BREAK = re.compile(
    rb"""<(?:[^\s/<>:]+:)?pageBreakBefore(?:\s+[^\s=/>"']+\s*=\s*(?:"(?!0"|false"|off")[^"]*"|'(?!0'|false'|off')[^']*'))*\s*/>"""
)
_MARKS = rb"(?:\s*<(?!(?:[^\s/<>:]+:)?p[\s/])[^<>]*/>)*\s*"  # empty elements between paragraphs, such as bookmarks
_TABLE_ENDS = re.compile(rb"</(?:[^\s/<>:]+:)?tbl\s*>" + _MARKS + rb"\Z")
_TABLE_BEGINS = re.compile(_MARKS + rb"<(?:[^\s/<>:]+:)?tbl[\s>]")
_CONTENT_BEGINS = re.compile(rb"<(?:[^\s/<>:]+:)?sdtContent\s*>" + _MARKS + rb"\Z")
_CONTENT_ENDS = re.compile(_MARKS + rb"</(?:[^\s/<>:]+:)?sdtContent\s*>")
_BREAKS = re.compile(rb"""\b(id|pageBreak|columnBreak|merged)\s*=\s*(?:"[^"]*"|'[^']*')""")
_CHAR_SHAPE = re.compile(rb"""\bcharPrIDRef\s*=\s*["'](\d{1,9})["']""")
_STYLE = re.compile(rb"""\bstyleIDRef\s*=\s*["'](\d{1,9})["']""")
BETWEEN = "a table, a picture, a note, a field, a tab or a line break lies within the changed words"
NEAR = 4000  # the bytes around a paragraph in which its neighbours are looked for
INSIDE = "it lies in a field or a tracked change, which would take the change with it"
HOLDS_MORE = "the paragraph holds more than text (%s), which would go with it"

Change = tuple[int, int, bytes]  # the bytes from start to end of the part give way to these


@dataclass(frozen=True)
class HwpxForm:
    """How a .hwpx part writes a paragraph. looks are those of the document."""

    looks: Looks = NO_LOOKS
    plain: frozenset[bytes] = frozenset(b"p run t tab lineBreak nbSpace fwSpace hyphen linesegarray lineseg".split())

    def text(self, prefix: str, text: str) -> bytes:
        """A text element."""
        return ("<%st>%s</%st>" % (prefix, escape(text), prefix)).encode()

    def run(self, part: bytes, like: XmlParagraph, text: str) -> bytes:
        """A run that reads text and looks as the last text of `like` that stands in no link or computed field and is
        neither raised nor lowered. When all its text is such a mark, it looks as its style says, and without text as its
        last run."""
        name = _prefix(like.prefix)
        own = (
            like.run_of(atom)
            for atom in reversed(like.atoms)
            if isinstance(atom, Written) and atom.text and not atom.link
        )
        plain = next((run for run in own if run and _shape(part, run) not in self.looks.raised), None)
        start = b'<%srun charPrIDRef="0">' % name.encode()
        style = _STYLE.search(part, like.start, like.inner)
        shape = self.looks.of_style.get(int(style[1])) if style else None
        if plain or like.runs and (shape is None or not like.text):
            run = plain or like.runs[-1]
            tag = part[run.start : run.inner]
            start = tag[:-2] + b">" if tag.endswith(b"/>") else tag
        elif shape is not None and like.text:
            start = b'<%srun charPrIDRef="%d">' % (name.encode(), shape)
        return start + self.text(name, text) + ("</%srun>" % name).encode()

    def beside_link(self, _part: bytes, paragraph: XmlParagraph, text: str) -> bytes:
        """What reads text next to a link of the paragraph: the marks that begin and end one stand inside a run."""
        return self.text(_prefix(paragraph.prefix), text)

    def paragraph(self, part: bytes, like: XmlParagraph, text: str) -> bytes | CannotChange:
        """A paragraph that reads text and looks as `like`, without its page break and its number."""
        tag = part[like.start : like.inner]
        tag = tag[:-2] + b">" if tag.endswith(b"/>") else tag
        tag = _BREAKS.sub(lambda found: found[1] + b'="0"', tag)
        return tag + self.run(part, like, text) + ("</%sp>" % _prefix(like.prefix)).encode()


@dataclass(frozen=True)
class WordForm:
    """How a .docx part writes a paragraph."""

    plain: frozenset[bytes] = frozenset(
        b"p r t tab br cr noBreakHyphen softHyphen lastRenderedPageBreak proofErr hyperlink".split()
    )

    def text(self, prefix: str, text: str) -> bytes:
        """A text element that keeps its spaces."""
        return ('<%st xml:space="preserve">%s</%st>' % (prefix, escape(text), prefix)).encode()

    def run(self, part: bytes, like: XmlParagraph, text: str) -> bytes:
        """A run that reads text and looks as the last run of `like` that is neither a link nor a mark, such as a note's
        raised number, or as the mark that ends a paragraph without such a run."""
        name = _prefix(like.prefix)
        runs = [run for run in like.runs if not run.marks]
        if runs:
            style = part[slice(*runs[-1].style)] if runs[-1].style else b""
        else:
            mark = _MARK_STYLE.search(part[slice(*like.properties)] if like.properties else b"")
            style = _MARK_CHANGES.sub(b"", mark[0]) if mark else b""
        return ("<%sr>" % name).encode() + style + self.text(name, text) + ("</%sr>" % name).encode()

    def beside_link(self, part: bytes, paragraph: XmlParagraph, text: str) -> bytes:
        """What reads text next to a link of the paragraph: a link stands between runs."""
        return self.run(part, paragraph, text)

    def paragraph(self, part: bytes, like: XmlParagraph, text: str) -> bytes | CannotChange:
        """A paragraph that reads text and looks as `like`, without its page break."""
        properties = part[slice(*like.properties)] if like.properties else b""
        if _TRACKED.search(properties):
            return CannotChange(Reason("the paragraph before it ends a section or carries a tracked change"))
        name = _prefix(like.prefix)
        run = self.run(part, like, text) if text else b""
        properties = _PAGE_BREAK.sub(b"", properties)
        return ("<%sp>" % name).encode() + properties + run + ("</%sp>" % name).encode()


WORD = WordForm()


def _shape(part: bytes, run: Run) -> int | None:
    """The number of a .hwpx run's character shape."""
    found = _CHAR_SHAPE.search(part, run.start, run.inner)
    return int(found[1]) if found else None


def _prefix(prefix: str) -> str:
    """A namespace prefix with its colon."""
    return prefix + ":" if prefix else ""


def set_wording(
    form: HwpxForm | WordForm, part: bytes, paragraph: XmlParagraph, splice: Splice
) -> bytes | CannotChange:
    """The part with the paragraph's characters changed."""
    if form is WORD and _in_box(paragraph):
        return CannotChange(Reason("Word keeps the text of a text box twice: change it in Word"))
    chosen = _touched(paragraph, splice)
    if isinstance(chosen, CannotChange):
        return chosen
    changes: list[Change] = []
    if isinstance(chosen, int):
        changes.append((chosen, chosen, form.beside_link(part, paragraph, splice.text)))
        chosen = []
    elif not chosen:
        if splice.start < len(paragraph.text):
            return CannotChange(Reason(BETWEEN))
        if paragraph.open_end:
            return CannotChange(Reason(INSIDE))
        changes.append(_behind_all(form, part, paragraph, splice.text))
    for number, (atom, first) in enumerate(chosen):
        low, high = max(splice.start - first, 0), min(splice.end - first, len(atom.text))
        text = atom.text[:low] + (splice.text if number == 0 else "") + atom.text[max(low, high) :]
        if not atom.spaced and text != text.strip():
            tag = part[atom.tag : atom.start]
            changes.append((atom.tag, atom.start, tag[:-1] + b' xml:space="preserve">'))
        changes.append((atom.start, atom.end, escape(text).encode()))
    return _applied(part, [*changes, *_lines_of(part, paragraph)])


def insert_paragraph(form: HwpxForm | WordForm, part: bytes, like: XmlParagraph, text: str) -> bytes | CannotChange:
    """The part with a new paragraph behind `like`."""
    if form is WORD and _in_box(like):
        return CannotChange(Reason("Word keeps the text of a text box twice: change it in Word"))
    if like.open_end:
        return CannotChange(Reason(INSIDE))
    new = form.paragraph(part, like, text)
    if isinstance(new, CannotChange):
        return new
    outer = like.row.outer
    return _applied(part, [(like.end, like.end, new), *(_lines_of(part, outer) if outer is not None else ())])


def delete_paragraph(
    form: HwpxForm | WordForm, part: bytes, paragraph: XmlParagraph, before: XmlParagraph | None, last: bool
) -> bytes | CannotChange:
    """The part without the paragraph. before is the paragraph in front of it in the same row; last says that none
    follows it there."""
    if form is WORD and _in_box(paragraph):
        return CannotChange(Reason("Word keeps the text of a text box twice: change it in Word"))
    if paragraph.open_end:
        return CannotChange(Reason(INSIDE))
    inside = part[paragraph.inner : max(paragraph.inner, paragraph.close)]
    if form is WORD:
        properties = part[slice(*paragraph.properties)] if paragraph.properties else b""
        if _TRACKED.search(properties):
            return CannotChange(Reason("the paragraph ends a section or carries a tracked change"))
        for style in [properties, *(part[slice(*run.style)] for run in paragraph.runs if run.style)]:
            inside = inside.replace(style, b"", 1) if style else inside
        between = part[before.end : paragraph.start] if before is not None else b""
        if last and between.strip():
            return CannotChange(Reason("Word needs a paragraph behind the table before it"))
        ahead, behind = part[max(0, paragraph.start - NEAR) : paragraph.start], part[paragraph.end :][:NEAR]
        if _TABLE_ENDS.search(ahead) and _TABLE_BEGINS.match(behind):
            return CannotChange(Reason("it keeps the tables before and behind it apart"))
        if _CONTENT_BEGINS.search(ahead) and _CONTENT_ENDS.match(behind):
            return CannotChange(Reason("it is the only paragraph of a content control: set its text to ''"))
    if any(isinstance(atom, Fixed) and not atom.text for atom in paragraph.atoms):
        return CannotChange(Reason(HOLDS_MORE % "a picture, a table, a note, a field or a break"))
    names: list[bytes] = _NAME.findall(inside)
    more = sorted({name for name in names if name not in form.plain})
    if more:
        return CannotChange(Reason(HOLDS_MORE % b", ".join(more).decode("utf-8", "replace")))
    outer = paragraph.row.outer
    changes = [(paragraph.start, paragraph.end, b""), *(_lines_of(part, outer) if outer is not None else ())]
    return _applied(part, changes)


def _in_box(paragraph: XmlParagraph) -> bool:
    """Whether the paragraph stands in a text box, at any depth."""
    return any(isinstance(step.part, Box) for step in paragraph.place.inside)


def _touched(paragraph: XmlParagraph, splice: Splice) -> list[tuple[Written, int]] | int | CannotChange:
    """The pieces of text to change, each with the offset of its first character; none when no piece is there to take
    new characters. A number is the byte of the part where new characters go that would else go into a link."""
    pieces: list[tuple[Written, int]] = []
    fixed: list[tuple[int, int]] = []
    offsets: list[int] = []  # the characters before each atom, and before the end
    at = 0
    for atom in paragraph.atoms:
        offsets.append(at)
        if isinstance(atom, Fixed):
            fixed.append((at, at + len(atom.text)))
        else:
            pieces.append((atom, at))
        at += len(atom.text)
    offsets.append(at)
    if splice.start == splice.end:
        ending = [piece for piece in pieces if piece[1] < splice.start <= piece[1] + len(piece[0].text)]
        beginning = [piece for piece in pieces if piece[1] == splice.start]
        near = [(piece, _link_edge(piece[0], offsets, splice.start)) for piece in [*ending, *beginning]]
        for piece, edge in near:
            if edge is not None and splice.goes_on(edge[1]):
                return [piece]
        for piece, edge in near:
            if edge is None:
                return [piece]
        return near[0][1][0] if near and near[0][1] else []
    if any(low < splice.end and high > splice.start for low, high in fixed):
        return CannotChange(Reason(BETWEEN))
    return [piece for piece in pieces if piece[1] < splice.end and piece[1] + len(piece[0].text) > splice.start]


def _link_edge(piece: Written, offsets: Sequence[int], place: int) -> tuple[int, Wording] | None:
    """When the character offset `place` is the beginning or the end of the link the piece stands in: the byte next to
    the link there, and the link's character at that end."""
    link = piece.link
    if link is None or not link.end:
        return None
    if place == offsets[link.last]:
        return link.end, Wording(piece.text[-1:])
    return (link.start, Wording(piece.text[:1])) if place == offsets[link.first] else None


def _behind_all(form: HwpxForm | WordForm, part: bytes, paragraph: XmlParagraph, text: str) -> Change:
    """The change that puts a new run at the end of a paragraph that has no piece of text there."""
    run = form.run(part, paragraph, text)
    if paragraph.close < paragraph.inner:  # <w:p/>
        tag = part[paragraph.start : paragraph.inner]
        name = _prefix(paragraph.prefix)
        return paragraph.start, paragraph.end, tag[:-2] + b">" + run + ("</%sp>" % name).encode()
    return paragraph.close, paragraph.close, run


def _lines_in(part: bytes, paragraph: XmlParagraph) -> tuple[int, int] | None:
    """Where the paragraph keeps the lines it was laid out in: its last element, when it has them."""
    found = list(_LINES.finditer(part, paragraph.inner, max(paragraph.inner, paragraph.close)))
    if not found:
        return None
    last = found[-1]
    end = last.end()
    if not last[0].endswith(b"/>"):
        end = part.index(b">", part.index(b"</" + last[1], end)) + 1
    # the last one found can be that of a paragraph inside this one
    return None if part[end : paragraph.close].strip() else (last.start(), end)


def _lines_of(part: bytes, paragraph: XmlParagraph | None) -> list[Change]:
    """The changes that drop the laid-out lines of the paragraph and of every one it stands in."""
    out: list[Change] = []
    while paragraph is not None:
        if paragraph.inner and (lines := _lines_in(part, paragraph)) is not None:
            out.append((*lines, b""))
        paragraph = paragraph.row.outer
    return out


def _applied(part: bytes, changes: Sequence[Change]) -> bytes:
    """The part with changes that do not overlap."""
    out: list[bytes] = []
    at = 0
    for start, end, new in sorted(changes, key=lambda change: change[:2]):
        out += (part[at:start], new)
        at = end
    return b"".join([*out, part[at:]])
