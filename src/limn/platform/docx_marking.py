"""A copy of a Word document in which the text of every paragraph has a colour of its own, made from its number.

A colour changes neither a line nor a page, so the copy prints as the document does, and the colour of each printed
piece says which paragraph it came from (limn.builds.office_parse.coloured_pieces). Nobody sees the copy.
"""

import re
from collections.abc import Iterable

from limn.platform.docx_colours import NO_PARAGRAPH, colour_of
from limn.platform.docx_text import margin_parts, read_margin, read_parts
from limn.platform.paragraph_parts import Meter
from limn.platform.xml_paragraphs import Run, XmlParagraph
from limn.platform.zip_parts import Package

# The start and end tags around runs that were inserted or moved while changes were tracked, which print in the colour
# of their author whatever their own one is. An empty element of the name marks something else.
_TRACKED = re.compile(
    rb"""</(?:[^\s/>:]+:)?(?:ins|moveTo)\s*>"""
    rb"""|<(?:[^\s/>:]+:)?(?:ins|moveTo)(?:\s+[^\s=/>"']+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*>"""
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
    package = Package(raw, Meter())
    for name in margin_parts(package):
        part, paragraphs = read_margin(package, name)
        changed[name] = _coloured(part, [(paragraph, NO_PARAGRAPH) for paragraph in paragraphs])
    return package.rewritten(changed)


def _coloured(part: bytes, coloured: Iterable[tuple[XmlParagraph, int]]) -> bytes:
    """The part with the runs of each paragraph in its colour, and tracked insertions as ordinary text."""
    changes: list[tuple[int, int, bytes]] = [(*found.span(), b"") for found in _TRACKED.finditer(part)]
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
