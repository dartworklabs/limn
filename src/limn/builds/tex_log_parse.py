"""Read what a LaTeX run said of its errors: TeX's own log, and the reports of BibTeX and biber.

latexmk runs TeX with -file-line-error, so an error begins with the file and the line TeX was reading:

    ./sections/one.tex:3: Undefined control sequence.
    l.3 A \\misspelt
                    word.

One that TeX meets with no file open, or that LaTeX only prints, still begins with "! ". The lines are the log's own:
the build has TeX break none of them (limn.builds.latexmk_service.latexmk_env). Where in the manuscript the mistake
itself is, is for limn.builds.mistake_parse.
"""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

ERRORS_MAX = 5  # the errors of a run that are told
MESSAGE_MAX = 200  # the characters of one that are told
ERROR_LINE_WITHIN = 39  # lines after an error in which TeX's "l.<n>", the source line it stopped at, is looked for

IsRead = Callable[[str], bool]  # whether TeX read a file by this name


@dataclass
class LoggedError:
    """One error as a log tells it. file: the file TeX was reading, as TeX spells it, and line the line it had come to,
    each None when the log does not say. stopped: that line up to where TeX stopped. runaway: the start of an argument
    that TeX read on and on, in TeX's spelling, "" when there was none. shown: what TeX had read, up to where it stopped,
    of an argument or of a command's text, and command that command; both "" when TeX read the line itself.
    ahead: what came next, there or in the line."""

    message: str
    file: str | None = None
    line: int | None = None
    stopped: str = ""
    runaway: str = ""
    shown: str = ""
    ahead: str = ""
    command: str = ""


_PLACED = re.compile(r":(\d+): (.*)")
_CONTINUED = re.compile(r"\([\w.@-]+\)\s+(\S.*)")  # "(babel)      or the language definition file ..."
_LAST_COMMAND = re.compile(r"\\(?:[^\W\d_]|@)+(?=\s*$)|\\[^\w\s](?=\s*$)")
_STOPPED = re.compile(r"l\.(\d+) ?(.*)")
_SHOWN = re.compile(r"(?:<argument> |(\\\S+) (?:[^>]*?->|(?=\.\.\.)))(.*)")  # "\ours ->call it R&", "<argument> a^2^"
_REASON = re.compile(r"\*\*\* (\(.*\))")
_UNDEFINED = "Undefined control sequence."
_FATAL = "==> Fatal error occurred"


def error_at(line: str, is_read: IsRead) -> LoggedError | None:
    """The error that begins on this line of a log, None when none does. A line of the form <name>:<number>: is one
    only when TeX read a file of that name: a manuscript may print such a line itself."""
    if line.startswith("! "):
        return LoggedError(line[2:].strip())
    at = 0
    while (colon := line.find(":", at)) > 0:
        placed = _PLACED.match(line, colon)
        if placed is not None and is_read(line[:colon]):
            return LoggedError(placed[2].strip(), line[:colon], int(placed[1]))
        at = colon + 1
    return None


def tex_errors(lines: Iterable[str], is_read: IsRead) -> list[LoggedError]:
    """The first ERRORS_MAX errors of a TeX log's lines. Takes no more of lines than that needs.

    A message goes on through the lines LaTeX continues it with, an unknown command is named, and so is the reason of an
    emergency stop. That no PDF came out is told as an error only when nothing else is."""
    out: list[LoggedError] = []
    until = -1  # the last line in which the last error's number may still come
    runaway: str | None = None  # what TeX showed of an argument it read on and on; None before it shows any
    begins = continues = False  # whether the next line shows a runaway argument, or may go on with the message
    follows = False  # whether the next line shows how what TeX stopped in goes on
    fatal: LoggedError | None = None
    for n, raw in enumerate(lines):
        line = raw.rstrip("\r\n")
        error = error_at(line, is_read)
        if len(out) == ERRORS_MAX and (error is not None or n > until):
            break
        if error is not None:
            if error.message.startswith(_FATAL):
                fatal = error
                continue
            error.runaway, runaway = runaway or "", None
            out.append(error)
            until, continues, follows = n + ERROR_LINE_WITHIN, True, False
        elif line.startswith("Runaway "):
            begins = True
        elif begins:
            runaway, begins = line, False
        elif out and n <= until:
            last = out[-1]
            if continues and (more := _CONTINUED.match(line)) is not None:
                last.message = f"{last.message} {more[1].strip()}".strip()
                continue
            if continues and last.message == _UNDEFINED and (name := _LAST_COMMAND.search(line)) is not None:
                last.message = f"{_UNDEFINED} {name[0]}"
            continues = False
            if follows:
                last.ahead, follows = line.strip(), False
            elif not last.shown and (shown := _SHOWN.match(line)) is not None:
                last.command, last.shown, follows = shown[1] or "", shown[2], True
            if (stopped := _STOPPED.match(line)) is not None:
                last.line, last.stopped = last.line or int(stopped[1]), stopped[2]
                follows = not last.shown and len(out) < ERRORS_MAX
                until = n + follows
        if out and (reason := _REASON.match(line)) is not None and out[-1].message == "Emergency stop.":
            out[-1].message += " " + reason[1]
    return _with_places_of_stops(out) or ([fatal] if fatal is not None else [])


def _with_places_of_stops(errors: list[LoggedError]) -> list[LoggedError]:
    """errors, where one without a place takes that of the emergency stop right behind it: LaTeX prints that a file is
    missing without a place, asks for another, and stops there."""
    for error, stop in zip(errors, errors[1:], strict=False):
        if error.line is None and stop.file is not None and stop.message.startswith("Emergency stop."):
            error.file, error.line, error.stopped = stop.file, stop.line, stop.stopped
    return errors


# How BibTeX names the place of an error, on the error's own line or on the next. Its warnings begin with "Warning--",
# and that a manuscript cites nothing is its business.
_BIBTEX_PLACE = re.compile(r"(?P<message>.*?)---line (?P<line>\d+) of file (?P<file>.+)")
_BIBER_ERROR = re.compile(r"\[\d+\] \S+?:\d+> ERROR - (?P<message>.*)")
_BIBER_PLACE = re.compile(r"BibTeX subsystem: (?P<file>.+?), line (?P<line>\d+), (?P<message>.*)")
_BIBER_SOURCE = re.compile(r"\[\d+\] \S+?:\d+> INFO - Found BibTeX data source '(?P<file>.+)'")


def bibliography_errors(report: str) -> list[LoggedError]:
    """The first ERRORS_MAX errors of a .blg, BibTeX's or biber's; its warnings are none."""
    found: list[LoggedError] = []
    before = source = ""
    for line in report.splitlines():
        if (reads := _BIBER_SOURCE.match(line)) is not None:
            source = reads["file"]
        elif (error := _BIBER_ERROR.match(line)) is not None:
            placed = _BIBER_PLACE.match(error["message"])
            if placed is None:
                found.append(LoggedError(error["message"]))
            else:  # biber reads a copy under a name of its own, line for line the source it named last
                found.append(LoggedError(placed["message"], source or None, int(placed["line"])))
        elif (placed := _BIBTEX_PLACE.match(line)) is not None and not line.startswith("Warning--"):
            message = placed["message"] or before
            if not message.startswith("Warning--"):
                found.append(LoggedError(message, placed["file"], int(placed["line"])))
        before = line
    return found[:ERRORS_MAX]


_VETOED = re.compile(
    r"only to use bibtex/biber if all \.bib files exist,\n *but the following didn't:\n((?: +\S.*\n)+)"
)


_UNCITED = re.compile(r"Citation [`'].+?' .*undefined")


def lacks_a_database(printed: str) -> bool:
    """Whether latexmk printed that it ran neither BibTeX nor biber because a .bib is missing: a .bbl beside it is then
    of an earlier manuscript."""
    return _VETOED.search(printed) is not None


def missing_databases(printed: str) -> list[LoggedError]:
    """The .bib files for whose lack latexmk ran neither BibTeX nor biber and left a citation without its entry, from
    what it printed, each in the words BibTeX has for it."""
    vetoed = _VETOED.search(printed)
    if vetoed is None or _UNCITED.search(printed) is None:
        return []
    names = dict.fromkeys(name.strip() for name in vetoed[1].splitlines())
    return [LoggedError("I couldn't open database file %s" % name) for name in names]
