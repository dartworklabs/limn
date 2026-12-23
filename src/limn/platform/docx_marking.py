"""A copy of a Word document in which the text of every paragraph has a colour of its own: the paragraph's number.

A colour changes neither a line nor a page, so the copy prints as the document does, and the colour of each printed
piece says which paragraph it came from (limn.builds.office_parse.coloured_pieces). Nobody sees the copy.
"""

from collections.abc import Iterable

from limn.platform.docx_text import margin_parts, read_margin, read_parts
from limn.platform.paragraph_parts import Meter
from limn.platform.xml_paragraphs import Run, XmlParagraph
from limn.platform.zip_parts import Package

NO_PARAGRAPH = 0xFFFFFE  # the colour of page headers and footers, which no paragraph number reaches


def marked_copy(raw: bytes) -> bytes:
    """The coloured copy of a .docx file's bytes. Raises Unreadable as read_parts does."""
    changed: dict[str, bytes] = {}
    number = 0
    for part, paragraphs in read_parts(raw):
        numbered: list[tuple[XmlParagraph, int]] = []
        for paragraph in paragraphs:
            number += 1
            numbered.append((paragraph, number))
        if paragraphs:
            changed[paragraphs[0].source] = _coloured(part, numbered)
    package = Package(raw, Meter())
    for name in margin_parts(package):
        part, paragraphs = read_margin(package, name)
        changed[name] = _coloured(part, [(paragraph, NO_PARAGRAPH) for paragraph in paragraphs])
    return package.rewritten(changed)


def _coloured(part: bytes, numbered: Iterable[tuple[XmlParagraph, int]]) -> bytes:
    """The part with the runs of each paragraph in the colour of its number."""
    changes: list[tuple[int, int, bytes]] = []
    for paragraph, number in numbered:
        changes += [_colour(run, number) for run in paragraph.runs]
    out: list[bytes] = []
    at = 0
    for start, end, text in sorted(changes):
        out += (part[at:start], text)
        at = end
    out.append(part[at:])
    return b"".join(out)


def _colour(run: Run, number: int) -> tuple[int, int, bytes]:
    """The one change that colours a run: the bytes it replaces and what stands there after."""
    name = run.prefix + ":" if run.prefix else ""
    colour = '<%scolor %sval="%06X"/>' % (name, name, number)
    if run.colour is not None:
        return (*run.colour, colour.encode())
    if run.style is not None and run.style_inner is not None:
        return run.style_inner, run.style_inner, colour.encode()
    if run.style is not None:  # <w:rPr/>
        return (*run.style, ("<%srPr>%s</%srPr>" % (name, colour, name)).encode())
    return run.inner, run.inner, ("<%srPr>%s</%srPr>" % (name, colour, name)).encode()
