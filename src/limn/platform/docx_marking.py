"""A copy of a Word document in which the text of every paragraph has a colour of its own, made from its number.

A colour changes neither a line nor a page, so the copy prints as the document does, and the colour of each printed
piece says which paragraph it came from (limn.builds.office_parse.coloured_pieces). Nobody sees the copy.
"""

import re
from collections.abc import Iterable, Iterator

from limn.platform.docx_colours import NO_PARAGRAPH, colour_of
from limn.platform.docx_text import margin_parts, read_margin, read_parts
from limn.platform.paragraph_parts import Meter
from limn.platform.xml_paragraphs import Run, XmlParagraph
from limn.platform.zip_parts import Package

# The start and end tags whose runs LibreOffice prints in a colour of its own choice: runs that were inserted or moved
# while changes were tracked take their author's, a link takes its style's when more text in that style touches it, and
# some versions print a content control in black. An empty element of these names marks something else.
_WRAPPER = re.compile(
    rb"""</(?:[^\s/>:]+:)?(?:ins|moveTo|hyperlink|sdt|sdtContent)\s*>"""
    rb"""|<(?:[^\s/>:]+:)?(?:ins|moveTo|hyperlink|sdt|sdtContent)(?:\s+[^\s=/>"']+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*>"""
)
# The tags round what a content control says of itself, which has no meaning outside of one.
_CONTROL = re.compile(
    rb"""(?P<end></(?:[^\s/>:]+:)?sdt(?:End)?Pr\s*>)"""
    rb"""|<(?:[^\s/>:]+:)?sdt(?:End)?Pr(?:\s+[^\s=/>"']+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*(?P<empty>/)?>"""
)
# The name of the field that makes a link, where a field's instruction starts. Under a name LibreOffice does not know,
# the field prints the text Word left in it.
_LINK_FIELD = re.compile(
    rb"""(?:<(?:[^\s/>:]+:)?instrText(?:\s[^<>]*)?>|<(?:[^\s/>:]+:)?fldSimple\s(?:[^<>]*\s)?(?:[^\s=<>:]+:)?instr\s*=\s*["'])"""
    rb"""\s*(?P<name>(?i:HYPERLINK))\b"""
)


def marked_copy(raw: bytes) -> bytes:
    """The coloured copy of a .docx file's bytes. Raises Unreadable as read_parts does."""
    changed: dict[str, bytes] = {}
    number = 0
    for part, paragraphs in read_parts(raw):
        numbered: list[tuple[XmlParagraph, int]] = []
        for paragraph in paragraphs:
            number += 1
            numbered.append((paragraph, colour_of(number)))
        if paragraphs:
            changed[paragraphs[0].source] = _coloured(part, numbered)
    meter = Meter()
    package = Package(raw, meter)
    for name in margin_parts(package):
        part, paragraphs = read_margin(package, name, meter)
        changed[name] = _coloured(part, [(paragraph, NO_PARAGRAPH) for paragraph in paragraphs])
    return package.rewritten(changed)


def _control_settings(part: bytes) -> Iterator[tuple[int, int]]:
    """The spans of what the content controls say of themselves. Read tag by tag, since a comment can hold any number of
    start tags without an end."""
    start: int | None = None
    for tag in _CONTROL.finditer(part):
        if tag["end"] is None and tag["empty"] is None:
            start = tag.start() if start is None else start
        elif start is not None and tag["end"] is not None:
            yield start, tag.end()
            start = None
        elif start is None and tag["empty"] is not None:
            yield tag.span()


def _coloured(part: bytes, coloured: Iterable[tuple[XmlParagraph, int]]) -> bytes:
    """The part with the runs of each paragraph in its colour, and tracked insertions, links and content controls as
    ordinary text."""
    changes: list[tuple[int, int, bytes]] = [(*found.span(), b"") for found in _WRAPPER.finditer(part)]
    changes += [(*span, b"") for span in _control_settings(part)]
    changes += [(*found.span("name"), b"LIMNPLAIN") for found in _LINK_FIELD.finditer(part)]
    for paragraph, colour in coloured:
        changes += [_colour(run, colour) for run in paragraph.runs]
    out: list[bytes] = []
    at = 0
    for start, end, text in sorted(changes):
        out += (part[at:start], text)
        at = end
    out.append(part[at:])
    return b"".join(out)


def _colour(run: Run, value: int) -> tuple[int, int, bytes]:
    """The one change that colours a run: the bytes it replaces and what stands there after."""
    name = run.prefix + ":" if run.prefix else ""
    colour = '<%scolor %sval="%06X"/>' % (name, name, value)
    if run.colour is not None:
        return (*run.colour, colour.encode())
    if run.style is not None and run.style_inner is not None:
        return run.style_inner, run.style_inner, colour.encode()
    if run.style is not None:  # <w:rPr/>
        return (*run.style, ("<%srPr>%s</%srPr>" % (name, colour, name)).encode())
    return run.inner, run.inner, ("<%srPr>%s</%srPr>" % (name, colour, name)).encode()
