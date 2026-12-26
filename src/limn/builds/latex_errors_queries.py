"""The errors in TeX's own log, each at the place in the manuscript it comes from. The log is read line by line."""

import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import BinaryIO

from limn.builds import mistake_parse, tex_log_parse
from limn.builds.values import LatexError


def _reads_none(_name: str) -> bool:
    """IsRead of a log whose TeX is not known to have read any file."""
    return False


def latex_errors(
    lines: Iterable[str],
    is_read: tex_log_parse.IsRead = _reads_none,
    manuscript: mistake_parse.Manuscript | None = None,
) -> list[LatexError]:
    """The first 5 errors of a TeX log's lines, each at the place in the manuscript it comes from (limn.builds.mistake_parse).
    Takes no more of lines than that needs."""
    errors = tex_log_parse.tex_errors(lines, is_read)
    return mistake_parse.mistakes(errors, manuscript or mistake_parse.Manuscript({}))


LOG_LINE = 1024  # bytes read of one line of TeX's log: an error keeps 200 characters
LOG_BLOCK = 1 << 20  # bytes of TeX's log searched for the next error at a time
_NUMBERED = re.compile(rb":\d+: ")
_RUNAWAY = "Runaway "  # begins the lines before an error in which TeX shows an argument it read on and on


def _first_error_in(text: bytes, is_read: tex_log_parse.IsRead) -> int | None:
    """Where the first line of text that begins an error, or what TeX shows before one, begins. Such a line stands behind a
    line end within text."""
    found = [at for sign in (b"\n! ", b"\n" + _RUNAWAY.encode()) if (at := text.find(sign)) >= 0]
    first = min(found, default=len(text))
    for number in _NUMBERED.finditer(text, 0, first):
        begins = text.rfind(b"\n", max(0, number.start() - LOG_LINE), number.start())
        if begins >= 0 and is_read(text[begins + 1 : number.start()].decode("utf-8", "replace")):
            return begins + 1
    return first + 1 if found else None


def _to_next_error(log: BinaryIO, is_read: tex_log_parse.IsRead) -> bool:
    """Move log from the start of a line to the start of the next line that begins an error, that one included. Whether
    there is one."""
    kept = b"\n"  # the unfinished line in front of the block, with the line end before it; b"" when it is too long to
    at = log.tell() - 1  # begin an error. at: where kept and the block begin in the log
    while block := log.read(LOG_BLOCK):
        text = kept + block
        found = _first_error_in(text, is_read)
        if found is not None:
            log.seek(at + found)
            return True
        last = text.rfind(b"\n")
        kept = text[last:] if last >= 0 and len(text) - last <= LOG_LINE else b""
        at += len(text) - len(kept)
    return False


def error_lines(log: Path, is_read: tex_log_parse.IsRead = _reads_none) -> Iterator[str]:
    """The lines of TeX's log that tex_errors has a use for, the first LOG_LINE bytes of each: every line that begins an
    error or shows a runaway argument, and the lines after it up to the first that its number cannot be in. Read as they
    are asked for: the log of a manuscript stuck in a printing loop is many GB long, and may be one line. Raises OSError."""
    with open(log, "rb") as f:
        left = 0
        while left or _to_next_error(f, is_read):
            piece = f.readline(LOG_LINE)
            if not piece:
                return
            text = piece.decode("utf-8", "replace")
            begins = text.startswith(_RUNAWAY) or tex_log_parse.error_at(text, is_read) is not None
            left = tex_log_parse.ERROR_LINE_WITHIN + 1 if begins else left - 1
            yield text
            while piece and not piece.endswith(b"\n"):
                piece = f.readline(LOG_LINE)
