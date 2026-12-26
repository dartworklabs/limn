"""The errors a TeX log holds, told apart so that two builds can be compared.

A manuscript whose own build has errors still gives its author a PDF: TeX goes on behind each one. Its comparison may do the
same, as long as the errors in it are the manuscript's and none came with latexdiff's marks. tex_errors() names the errors
of a log for that question. The first of them can also say that the manuscript is set with another engine
(wanted_engine), and a missing font by name (missing_fonts). Pure: it reads the text it is given.
"""

import re
from typing import Literal

_ERROR = re.compile(r"^! (?! *==>)(.*)$", re.MULTILINE)
_AT = re.compile(r"^l\.\d+ ?(.*)$", re.MULTILINE)
_LAST_COMMAND = re.compile(r"\\[A-Za-z@]+(?=\s*$)")
_AT_WITHIN = 2000  # characters behind the message in which TeX shows the line it stopped at
_MORE = re.compile(r"\n\([\w-]+\)[ \t]+")  # a package's message goes on in lines that start with its name in brackets
_MESSAGE_MAX = 600  # characters of one message read
_XETEX = re.compile(r"Xe(?:La)?TeX|CTeX fontset", re.IGNORECASE)  # ctex has no Chinese font for pdfTeX here
_LUATEX = re.compile(r"Lua(?:\(HB\))?(?:La|\(La\))?TeX|\\directlua", re.IGNORECASE)
_REQUIRED = "TeX is required to compile"  # what iftex writes before it stops with a bare message
_WRAPPED = re.compile(r"^(.{79})\n", re.MULTILINE)  # TeX breaks a longer line of its log at this width
_LOST_FONT = re.compile(r'The font "([^"\n]+)" cannot be found')
MISSING_LETTER = "Missing character: There is no "  # what a log says of a letter that is not on the page


def tex_errors(log: str) -> list[str]:
    """The messages of a TeX log's errors, each once and in order. An undefined command is named, as the message is the same
    for each: TeX ends the line it shows behind that command."""
    found: list[str] = []
    for m in _ERROR.finditer(log):
        message = m[1].strip()
        if message.endswith(" Error:") and (more := _MORE.match(log, m.end())):
            message += " " + log[more.end() : more.end() + _MESSAGE_MAX].partition("\n")[0].strip()
        if message.startswith("Undefined control sequence"):
            at = _AT.search(log, m.end(), m.end() + _AT_WITHIN)
            command = _LAST_COMMAND.search(at[1]) if at else None
            message = "Undefined control sequence" + (" " + command[0] if command else "")
        found.append(message)
    return list(dict.fromkeys(found))


def wanted_engine(log: str) -> Literal["xelatex", "lualatex"] | None:
    """The engine the first error of a log asks for instead of the one that ran: XeLaTeX when either would do, None when
    the error is about something else. A package that cannot work with an engine stops with such a message, and a command
    of the other engine is undefined."""
    first = _ERROR.search(log)
    if first is None:
        return None
    if first[1].startswith("Emergency stop"):
        before = log[max(0, first.start() - _MESSAGE_MAX) : first.start()]
        at = before.rfind(_REQUIRED)
        message = before[before.rfind("\n", 0, at) + 1 : at + 3] if at >= 0 else ""
    else:
        message = "\n".join(tex_errors(log[: first.end() + _AT_WITHIN])[:1])
        for more in _MORE.finditer(log, first.end(), first.end() + _MESSAGE_MAX):
            message += " " + log[more.end() : more.end() + _MESSAGE_MAX].partition("\n")[0]
    if _XETEX.search(message):
        return "xelatex"
    return "lualatex" if _LUATEX.search(message) else None


def missing_fonts(log: str) -> tuple[str, ...]:
    """The fonts a log says fontspec did not find, each once."""
    return tuple(dict.fromkeys(_LOST_FONT.findall(_MORE.sub(" ", _WRAPPED.sub(r"\1", log)))))


def stopped_early(log: str) -> bool:
    """Whether TeX gave up before the end of the document: at a file it cannot do without, or at its hundredth error."""
    return "\n! Emergency stop." in log or "(That makes 100 errors" in log
