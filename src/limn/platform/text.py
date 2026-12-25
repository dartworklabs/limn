"""Lines, whitespace normalization and bounded text, independent of any capability."""

import re
import unicodedata
from collections.abc import Iterable
from typing import NewType, TypeAlias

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
