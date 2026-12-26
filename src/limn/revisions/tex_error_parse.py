"""The errors a TeX log holds, told apart so that two builds can be compared.

A manuscript whose own build has errors still gives its author a PDF: TeX goes on behind each one. Its comparison may do the
same, as long as the errors in it are the manuscript's and none came with latexdiff's marks. tex_errors() names the errors
of a log for that question. Pure: it reads the text it is given.
"""

import re

_ERROR = re.compile(r"^! (?! *==>)(.*)$", re.MULTILINE)
_AT = re.compile(r"^l\.\d+ ?(.*)$", re.MULTILINE)
_LAST_COMMAND = re.compile(r"\\[A-Za-z@]+(?=\s*$)")
_AT_WITHIN = 2000  # characters behind the message in which TeX shows the line it stopped at


def tex_errors(log: str) -> list[str]:
    """The messages of a TeX log's errors, each once and in order. An undefined command is named, as the message is the same
    for each: TeX ends the line it shows behind that command."""
    found: list[str] = []
    for m in _ERROR.finditer(log):
        message = m[1].strip()
        if message.startswith("Undefined control sequence"):
            at = _AT.search(log, m.end(), m.end() + _AT_WITHIN)
            command = _LAST_COMMAND.search(at[1]) if at else None
            message = "Undefined control sequence" + (" " + command[0] if command else "")
        found.append(message)
    return list(dict.fromkeys(found))
