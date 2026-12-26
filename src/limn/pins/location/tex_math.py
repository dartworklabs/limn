"""Formulas and groups that run over several source lines: where they open and close, and which lines hold a half of one."""

import re

from limn.pins.location.tex_lines import (
    KEY_OPEN,
    KEY_REST_RE,
    LITERAL_ARG_RE,
    MATH_ENV_RE,
    MATH_RE,
    OPENER_RE,
    SILENT_IN_MATH_RE,
    brace_ends,
    escaped,
    only_comment,
    strip_comment,
)


def math_spans(line: str, closer: str) -> tuple[str, bool]:
    """The delimiter that closes the math open at the end of a source line, "" when none is open, given the one that
    closes the math open at its start (closer); and whether anything that prints in math sits in math on the line.

    Outside the line's comment (from an unescaped %, a line break's \\\\% included), $ and $$ open math that the same
    one closes, a $ closing inline math before it reads as half of a $$ ($x$$$y$$ is two formulas); a delimiter met in
    other math changes nothing (the $ of \\text{$x$} in an equation, the \\( \\) of \\mbox{\\(y\\)} in
    $x+\\mbox{\\(y\\)}$). \\[ and \\], \\( and \\), and a math environment's \\begin and \\end (MATH_ENV_RE) open and
    close math. A \\verb's text, a URL or path argument, a reference or citation key, the token after \\string
    (LITERAL_ARG_RE) and an escaped character (\\$, \\\\[2pt]) are no delimiter. A key left open at the line's end
    (\\label{eq:$x%) holds the lines below up to its } (KEY_REST_RE): the closer returned then starts with KEY_OPEN
    before the one for the math open around the key, and the key's text is read in that math. A line in math prints
    symbols though its commands print no word (\\alpha), but what prints nothing visible there (SILENT_IN_MATH_RE:
    \\label{eq:energy}, \\nonumber, \\displaystyle, a line break's \\\\[2pt], an environment's \\begin or \\end) is not
    counted, so a \\begin{equation} or \\end{equation} line holds nothing in math. A comment line keeps math and a key
    as they are, and a blank line closes both: LaTeX stops with an error at a paragraph break in math or in a key. It
    takes time linear in the line's length."""
    if not line.strip():
        return "", False
    text = line
    held = False

    def prints(part: str) -> bool:
        """Whether part, a stretch of the line in math, holds anything that prints there (SILENT_IN_MATH_RE)."""
        return bool(SILENT_IN_MATH_RE.sub(" ", part).strip())

    start = i = 0
    if closer.startswith(KEY_OPEN):
        # A key left open above holds the line up to its }, read in the math open around it with no delimiter in it.
        closer = closer[len(KEY_OPEN) :]
        if (rest := KEY_REST_RE.match(text)) is not None:
            if rest.group("shut") is None:
                return KEY_OPEN + closer, bool(closer) and prints(text[: rest.end()])
            i = rest.end()
    while i < len(text):
        char = text[i]
        if char == "%":
            # An unescaped % starts the line's comment: an escaped one (\%, not \\%) was skipped below.
            break
        if char == "$":
            # A $ closes inline math before it reads as half of a $$.
            end = i + 2 if text.startswith("$$", i) and closer != "$" else i + 1
            mark = text[i:end]
            after = "" if closer == mark else closer or mark
        elif char != "\\":
            i += 1
            continue
        elif text.startswith("verb", i + 1) and not text[i + 5 : i + 6].isalpha():
            # \verb's text runs from the character after it (after a star) to that character's next use.
            at = i + 6 if text[i + 5 : i + 6] == "*" else i + 5
            close = text.find(text[at : at + 1], at + 1) if at < len(text) else -1
            i = len(text) if close < 0 else close + 1
            continue
        elif (literal := LITERAL_ARG_RE.match(text, i)) is not None:
            if literal.group("open") is not None:
                # The key runs on below and holds the rest of the line.
                return KEY_OPEN + closer, held or (bool(closer) and prints(text[start : literal.end()]))
            i = literal.end()
            continue
        elif (env := MATH_ENV_RE.match(text, i)) is not None:
            end = env.end()
            after = (closer or "\\end") if env.group(1) == "begin" else "" if closer == "\\end" else closer
        elif text[i + 1 : i + 2] in ("[", "("):
            end = i + 2
            after = closer or "\\" + ("]" if text[i + 1] == "[" else ")")
        elif text[i + 1 : i + 2] in ("]", ")"):
            end = i + 2
            after = "" if closer == text[i:end] else closer
        else:
            # A backslash escapes the character after it, a backslash included.
            i += 2
            continue
        if after != closer:
            held = held or (bool(closer) and prints(text[start:i]))
            closer, start = after, end
        i = end
    return closer, held or (bool(closer) and prints(text[start:i]))


def open_half(line: str) -> int:
    """Where the first half of a label or option broken over two lines starts on line, a source line without its comment:
    the opener (OPENER_RE) of the first bracket that no ] after it on the line closes (\\bibitem[International
    Standards), or -1 for none. A ] in a group in braces that opens after the bracket ([Short {A [b] c}) or an escaped
    \\] closes nothing. It takes time linear in the line's length and reads the line only from the first opener's
    bracket on, so a long line without one costs a search for one, and one without a [ less."""
    if "[" not in line:
        return -1
    # Openers are found as the search below reaches them, so one that comes back early reads no later one.
    openers = (opener for opener in OPENER_RE.finditer(line) if not escaped(line, opener.end() - 1))
    first = next(openers, None)
    if first is None:
        return -1
    # No ] before the first bracket closes one, and a group opened before it keeps no ] from closing one after it.
    start = first.end() - 1
    ends = brace_ends(line, start)
    # Each ] from start on with where the innermost group in braces around it that opens from start on opens (-1 for
    # none).
    closers: list[tuple[int, int]] = []
    groups: list[int] = []
    i = start
    while i < len(line):
        char = line[i]
        if char == "\\":
            i += 2
            continue
        if char == "{" and i in ends:
            groups.append(i)
        elif char == "}" and groups and ends[groups[-1]] == i:
            groups.pop()
        elif char == "]":
            closers.append((i, groups[-1] if groups else -1))
        i += 1
    # From each ] on, the earliest place an innermost group around one opens: a later ] closes a bracket at b where
    # that place is before b, as no group opened after b holds it.
    earliest = [len(line)] * (len(closers) + 1)
    for k in range(len(closers) - 1, -1, -1):
        earliest[k] = min(earliest[k + 1], closers[k][1])
    k = 0
    opener: re.Match[str] | None = first
    while opener is not None:
        bracket = opener.end() - 1
        while k < len(closers) and closers[k][0] < bracket:
            k += 1
        if earliest[k] >= bracket:
            return opener.start()
        opener = next(openers, None)
    return -1


def close_half(line: str) -> int:
    """Where the second half of a label or option broken over two lines ends on line, a source line without its comment
    just below the first (open_half): the first ] from the line's start outside groups in braces ({X] Calibration}]) and
    math closed on the line (MATH_RE: Calibration $x$]), or -1 where a bracket, displayed math or math left open comes
    before any."""
    ends = brace_ends(line)
    i = 0
    while i < len(line):
        char = line[i]
        if char == "]":
            return i
        if char == "[" or line.startswith("\\[", i):
            return -1
        if char == "$" or line.startswith("\\(", i):
            math = MATH_RE.match(line, i)
            if math is None:
                return -1
            i = math.end()
        elif char == "\\":
            i += 2
        elif char == "{" and i in ends:
            i = ends[i] + 1
        else:
            i += 1
    return -1


def leaves_open(line: str) -> bool:
    """Whether line, a source line comment and all, leaves the first half of a label or option open (open_half). A line
    without a % has no comment to take off, which is found without reading it further."""
    return open_half(strip_comment(line) if "%" in line else line) >= 0


def broken_halves(text: str, *, opened: bool = False) -> str:
    """text, a source text whose first line comes below a line that leaves the first half of a label or option open or
    not (opened: leaves_open), without its comments and without both halves of a label or option broken over two lines,
    which may print nothing, each half replaced by a space: a line's first half (open_half: \\bibitem[International
    Standards) and the next line's second (close_half: (2021)]{iso}), across lines that are only a comment. Below no
    first half, a bracket that starts a line is printed text (lie in (0,1].)."""
    kept: list[str] = []
    for source in text.split("\n"):
        line = strip_comment(source)
        if only_comment(source):
            kept.append(line)
            continue
        end = close_half(line) if opened else -1
        if end >= 0:
            line = " " + line[end + 1 :]
        start = open_half(line)
        opened = start >= 0
        kept.append(line[:start] + " " if opened else line)
    return "\n".join(kept)
