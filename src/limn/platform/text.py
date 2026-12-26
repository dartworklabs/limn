"""Lines, whitespace normalization and bounded text, independent of any capability."""

import contextlib
import re
import unicodedata
from collections.abc import Iterable
from typing import NewType, TypeAlias, TypeGuard

from limn.platform.east_asian_text import east_asian, escaped_japanese

SourceLine = NewType("SourceLine", int)
PageNumber = NewType("PageNumber", int)

# The literal file name recorded by TeX. Normalizing this string can select a different input tag.
SyncTeXInputName = NewType("SyncTeXInputName", str)

# What bibtex or biber wrote for TeX to print: a whole .bbl.
BibliographyText = NewType("BibliographyText", str)

# Text a person writes and no code reads for meaning: a note, a reply, a close reason. Decision, model and protocol
# modules name such a value FreeText instead of str; it is the reviewed exception of the primitive-type rule
# (tools/check_fitness.py PRIMITIVE_ALIASES), so a str there otherwise means a domain value still to be typed.
FreeText: TypeAlias = str


# One line with its end: LF, CRLF or a lone CR; the last may have none.
_LINE = re.compile("[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")


_CONTROL = re.compile(rb"[\x00-\x08\x0e-\x1a\x1c-\x1f]")  # what no text holds; an escape, \x1b, stands in some mail
_HIGH = re.compile(rb"[\x80-\xff]+")
_DECLARED = re.compile(rb"\\(?:usepackage\s*\[([a-z0-9-]+)\]\s*\{inputenc\}|inputencoding\s*\{([a-z0-9-]+)\})")
# The encodings of inputenc that a byte beyond ASCII is one letter in, by the name Python has for each. Of latin1 and
# latin9 the quotation marks and dashes of Windows are read too, which TeX leaves out.
_ENCODINGS = {
    b"latin2": "iso8859-2",
    b"cp1250": "cp1250",
    b"cp1251": "cp1251",
    b"koi8-r": "koi8-r",
    b"iso-8859-7": "iso8859-7",
    b"cp1257": "cp1257",
    b"latin4": "iso8859-4",
    b"latin5": "iso8859-9",
    b"applemac": "mac-roman",
}


def is_utf8(name: str) -> bool:
    """Whether a file's name can be written as UTF-8: False for one named in another encoding, which the file system hands
    over with lone surrogates. No JSON answer and no pins.md can hold such a name."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def is_text(v: object) -> TypeGuard[str]:
    """A JSON string that an answer and a file can hold (is_utf8): json.loads lets half of a surrogate pair through
    ("\\ud800"), which is no character."""
    return type(v) is str and is_utf8(v)


def name_fault(name: str) -> str | None:
    """What about a path keeps Limn from telling it to the viewer and to agents, None for nothing: every JSON answer is
    UTF-8, and a reader of pins.md, one line for a pin, may end a line wherever str.splitlines does. Pure."""
    if not is_utf8(name):
        return "is not valid UTF-8"
    end = next((char for char in name if len(("a%sb" % char).splitlines()) > 1), None)
    return None if end is None else "holds a line break (U+%04X)" % ord(end)


def on_one_line(text: str) -> str:
    """The text with what name_fault finds in a name written as an escape (\\u2028, \\udce9), so that it prints on any
    terminal and as one line. Pure."""
    return "".join(ascii(char)[1:-1] if name_fault(char) is not None else char for char in text)


def manuscript_text(raw: bytes) -> str | None:
    """The text of a TeX file by its bytes; None for bytes that are no text, a picture's.

    TeX reads bytes, whatever they are, so a manuscript of before UTF-8 builds and has lines like any other. Bytes that
    are not UTF-8 are read as the encoding the file declares, as the Korean, Japanese or Chinese that their letters tell,
    as Korean (CP949) where that makes Hangul of them, and else as Western European; the numbers of the lines hold in
    each. A few stray bytes do not make a UTF-8 file one of those. Pure."""
    try:
        text = raw.decode("utf-8")
        return escaped_japanese(raw) or text if text.isascii() else text
    except UnicodeDecodeError:
        pass
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff") or _CONTROL.search(raw.rstrip(b"\x1a")) is not None:
        return None
    text = raw.decode("utf-8", errors="replace")
    stray = text.count("\ufffd")
    if sum(letter > "\x7f" for letter in text) > 2 * stray:
        return text
    declared = _DECLARED.search(raw)
    told = None if declared is not None else east_asian(raw)
    if told is not None:
        return told
    if declared is None and all(len(found[0]) % 2 == 0 for found in _HIGH.finditer(raw)):
        with contextlib.suppress(UnicodeDecodeError):
            korean = raw.decode("cp949")
            if any("가" <= letter <= "힣" for letter in korean):
                return korean
    named = b"" if declared is None else declared[1] or declared[2]
    return raw.decode(_ENCODINGS.get(named, "cp1252"), errors="replace")


def without_mark(line: str) -> str:
    """The line without the byte order mark that an editor may write at the head of a file: the mark says how the file is
    encoded and is no text of its first line, though split_lines keeps it there. Pure."""
    return line.removeprefix("\ufeff")


def split_lines(text: str) -> list[str]:
    """The lines of a manuscript, a diff's side or any text a person keeps in a file, without their ends: the one rule
    by which Limn numbers lines.

    A line ends at LF, CRLF or a lone CR, as TeX (so SyncTeX), Python and an editor read a file; git ends one at LF
    alone, and what a lone CR sets apart is mapped where git's numbers are read. str.splitlines() also ends a line at a
    form feed, a vertical tab, U+001C-U+001E, U+0085, U+2028 and U+2029, which none of them counts: past such a
    character its numbers name other lines. Here they are characters of their line. An end after the last line starts no
    further line. Pure."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return lines if lines[-1] else lines[:-1]


def split_lines_with_ends(text: str) -> list[str]:
    """split_lines with each line's end kept on it, so that the pieces joined are the text. Pure."""
    return _LINE.findall(text)


def same_name(one: str, other: str) -> bool:
    """Whether two file names or paths are one but for how Unicode spells them: an accented letter or a Hangul syllable
    composed (NFC, as git and Linux programs write it) or taken apart (NFD, as macOS hands it out). Letter case and
    look-alike characters count. Pure."""
    return one == other or unicodedata.normalize("NFC", one) == unicodedata.normalize("NFC", other)


def name_among(name: str, names: Iterable[str]) -> str | None:
    """The one of names that name means: name itself when it is there, else the only one that differs from it in
    spelling alone (same_name). None when there is none or more than one - two files, of which neither is chosen.
    Pure."""
    alike = [other for other in names if same_name(name, other)]
    return name if name in alike else alike[0] if len(alike) == 1 else None


def truncate_quote(s: object, n: int = 60) -> str:
    """Truncates a quote to at most n characters (ellipsis included, matching the «...» convention).

    If a truncated quote looked like a complete sentence, it would be confusing when trying to relocate the
    source - the truncation mark is what tells the user/agent to read this as a "search hint", not the
    "whole thing". When truncating, the ellipsis is appended after n-1 characters of body text, so the
    result is always n characters or fewer (never n+1 from n characters plus the ellipsis)."""
    text = str(s)
    return text[: n - 1] + "…" if len(text) > n else text


def flat(s: object, n: int) -> str:
    """Collapses whitespace/newlines to a single space and truncates at n characters (with an ellipsis if cut).
    None and "" both give "". The one rule for a text shown on one line: pins.md's thread posts and close replies
    (limn.pins.listing.render), and the excerpt of an events.jsonl notice (limn.collaboration.events.make_event)."""
    return truncate_quote(" ".join(str(s or "").split()), n)


def one_reason(error: Exception) -> str:
    """An error as a command prints it. One of the system about a file reads `<path>: Permission denied`, without the
    `[Errno 13]` Python puts before it."""
    match error:
        case OSError(filename=str(file), strerror=str(why)):
            return "%s: %s" % (file, why)
        case Exception():
            return str(error)


def is_canonical_path(path: str) -> bool:
    """Whether path is a canonical relative POSIX path, the only form of a source or implementation path that a figure
    map may give and a pin stores: no leading or trailing '/', no empty, '.' or '..' part, and no backslash or NUL.
    It says nothing of where the path leads and grants no permission to read it."""
    return "\\" not in path and "\x00" not in path and all(part not in ("", ".", "..") for part in path.split("/"))
