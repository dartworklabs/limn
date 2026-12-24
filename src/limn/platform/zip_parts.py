"""The XML parts of a zipped document (.hwpx, .docx): bounded reading, and one bounded walk over a part's elements.

A part that declares a document type is refused, so no entity can grow and nothing outside the file is asked for. The
walk reports byte offsets, because an editor changes a paragraph by its bytes and leaves all others as they are.
"""

import copy
import io
import lzma
import re
import struct
import zipfile
import zlib
from collections.abc import Mapping
from typing import Protocol
from xml.parsers import expat

from limn.platform.paragraph_parts import HasPassword, Meter, PastLimit, Unreadable

DEPTH_LIMIT = 1024  # open elements; a table level takes about ten
ENTRY_LIMIT = 100_000
EVENT_LIMIT = 6_000_000  # tags and stretches of text in one part; a full one of INFLATED_LIMIT has about half
COPY_LIMIT = 1024 * 1024 * 1024  # what a copy may unpack to, with the pictures
# What zipfile raises for a damaged file, depending on which byte is wrong.
DAMAGE = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, struct.error, EOFError, OSError, RuntimeError, ValueError)
_TAG = re.compile(rb"""<[^\s/>"']+(?:\s+[^\s=/>"']+\s*=\s*(?:"[^"]*"|'[^']*'))*\s*/?>""")


class Package:
    """The entries of one zipped document, read by name within the document's limits."""

    def __init__(self, raw: bytes, meter: Meter) -> None:
        """Read the listing of raw. Unreadable when it is no zip file or names an entry twice."""
        self._meter: Meter = meter
        try:
            self.archive: zipfile.ZipFile = zipfile.ZipFile(io.BytesIO(raw))
        except DAMAGE as error:
            raise Unreadable("the file is damaged or not a zipped document") from error
        self.names: list[str] = self.archive.namelist()
        if len(self.names) > ENTRY_LIMIT or len(set(self.names)) != len(self.names):
            raise Unreadable("the file is damaged: its listing names an entry twice")

    def read(self, name: str) -> bytes:
        """The unpacked bytes of entry name. Unreadable when it is missing, damaged, encrypted or too large."""
        room = self._meter.room()
        data = self._unpacked(name, room + 1)
        self._meter.add_inflated(len(data))
        return data

    def rewritten(self, changed: Mapping[str, bytes]) -> bytes:
        """The document with the entries in changed in place of its own and every other as it is. Raises Unreadable when
        an entry is damaged or cannot keep its name, or all of them unpack to more than COPY_LIMIT."""
        out = io.BytesIO()
        left = COPY_LIMIT
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            target.comment = self.archive.comment
            for info in self.archive.infolist():
                data = changed.get(info.filename)
                if data is None:
                    data = self._unpacked(info.filename, left + 1)
                left -= len(data)
                if left < 0:
                    raise PastLimit("the document unpacks to more than %d MiB" % (COPY_LIMIT >> 20))
                named = _named(info)
                try:
                    target.writestr(named, data)
                except DAMAGE as error:
                    raise Unreadable("the file is damaged: %s cannot be copied" % info.filename) from error
        return out.getvalue()

    def _unpacked(self, name: str, most: int) -> bytes:
        """At most `most` unpacked bytes of entry name."""
        try:
            info = self.archive.getinfo(name)
        except KeyError as error:
            raise Unreadable("the file is damaged: %s is missing" % name) from error
        if info.flag_bits & 1:
            raise HasPassword("the document has a password: save a copy without one")
        try:
            with self.archive.open(info) as entry:
                return entry.read(most)
        except DAMAGE as error:
            raise Unreadable("the file is damaged: %s does not unpack" % name) from error


def _named(info: zipfile.ZipInfo) -> zipfile.ZipInfo:
    """The entry to write so that its name keeps its bytes. Python writes a name beyond ASCII as UTF-8, and reads one
    not marked as UTF-8 as code page 437, unless the entry gives it in UTF-8 as well: such a name is taken back to its
    bytes, which are UTF-8 or refused."""
    if info.filename.isascii() or info.flag_bits & 0x800 or info.filename != info.orig_filename:
        return info
    out = copy.copy(info)
    try:
        out.filename = info.filename.encode("cp437").decode("utf-8")
    except UnicodeError as error:
        raise Unreadable("the file cannot be copied: the name of an entry is not UTF-8") from error
    return out


class Walker(Protocol):
    """Takes a walk's events in document order. An offset is a byte position in the part."""

    def opened(self, space: str, name: str, prefix: str, values: Mapping[str, str], at: int, /) -> None:
        """An element of namespace `space` starts at `at`. values are its attributes by local name."""
        ...

    def closed(self, space: str, name: str, at: int, /) -> None:
        """The element ends: its end tag is at `at`, or at its start when it has none (`<a/>`)."""
        ...

    def characters(self, text: str, at: int, /) -> None:
        """Characters inside the innermost open element. One text may arrive in several calls."""
        ...


def _split(name: str) -> tuple[str, str, str]:
    """The namespace, local name and prefix in what expat reports."""
    parts = name.split("\n")
    if len(parts) == 1:
        return "", parts[0], ""
    return parts[0], parts[1], parts[2] if len(parts) > 2 else ""


def walk(part: bytes, walker: Walker) -> None:
    """Report the elements of the UTF-8 XML in part to walker. Raises Unreadable for XML that is damaged, declares a
    document type, nests past DEPTH_LIMIT, has more than EVENT_LIMIT tags or is in another encoding."""
    parser = expat.ParserCreate(namespace_separator="\n")
    parser.namespace_prefixes = True
    parser.buffer_text = False
    depth = events = 0
    fresh = -1  # the offset of the start tag just reported, when nothing came after it

    def declared(_version: str, encoding: str | None, _alone: int) -> None:
        """Refuse an encoding whose byte offsets this reader could not use."""
        if encoding is not None and encoding.lower() not in ("utf-8", "utf8", "us-ascii"):
            raise Unreadable("the document's XML is not UTF-8")

    def doctype(*_: object) -> None:
        """Refuse a document type declaration."""
        raise Unreadable("the document's XML declares a document type")

    def counted() -> None:
        """Count one tag or stretch of text."""
        nonlocal events
        events += 1
        if events > EVENT_LIMIT:
            raise PastLimit("the document's XML has more than %d parts" % EVENT_LIMIT)

    def opened(name: str, values: dict[str, str]) -> None:
        """Report a start tag."""
        nonlocal depth, fresh
        counted()
        depth += 1
        if depth > DEPTH_LIMIT:
            raise PastLimit("the document's XML nests too deep")
        fresh = at()
        space, local, prefix = _split(name)
        walker.opened(space, local, prefix, {_split(key)[1]: value for key, value in values.items()}, at())

    def closed(name: str) -> None:
        """Report an end tag."""
        nonlocal depth, fresh
        depth -= 1
        # expat puts the end of `<a/>` past the tag; the start is what a caller can use
        alone = fresh >= 0 and part[tag_end(part, fresh) - 2 : tag_end(part, fresh)] == b"/>"
        space, local, _ = _split(name)
        walker.closed(space, local, fresh if alone else at())
        fresh = -1

    def characters(text: str) -> None:
        """Report characters."""
        nonlocal fresh
        counted()
        fresh = -1
        walker.characters(text, at())

    def at() -> int:
        """The byte offset of the event being reported."""
        return parser.CurrentByteIndex

    parser.XmlDeclHandler = declared
    parser.StartDoctypeDeclHandler = doctype
    parser.StartElementHandler = opened
    parser.EndElementHandler = closed
    parser.CharacterDataHandler = characters
    if part[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise Unreadable("the document's XML is not UTF-8")
    try:
        parser.Parse(part, True)
    except (expat.ExpatError, UnicodeError) as error:
        raise Unreadable("the file is damaged: its XML does not parse") from error


def tag_end(part: bytes, at: int) -> int:
    """The offset just past the start tag that begins at `at` in a part that parsed."""
    found = _TAG.match(part, at)
    if found is None:
        raise Unreadable("the file is damaged: a tag does not end")
    return found.end()


def past(part: bytes, at: int) -> int:
    """The offset just past the tag at `at`, a start tag or an end tag, in a part that parsed."""
    if part[at + 1 : at + 2] != b"/":
        return tag_end(part, at)
    found = part.find(b">", at)
    if found < 0:
        raise Unreadable("the file is damaged: a tag does not end")
    return found + 1
