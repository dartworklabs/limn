"""What a line of a table or of a text says apart from its values (docs/adr/0127-a-row-is-told-by-its-name.md): the cells
of a row as LaTeX, Markdown and Typst part them, and the frame of a cell or a line - its text with a hole for each value.

Pure: text in, cells and frames out.
"""

import re
from dataclasses import dataclass
from typing import NewType

from limn.pins.location.words_rules import LineText

FrameText = NewType("FrameText", str)  # a text with a hole for each value in it
ValueText = NewType("ValueText", str)  # one value as the text writes it

_HOLE = "\0"
# A number that stands by itself. One that is part of a name (ResNet-50, fig1, 3rd), of a label, a date or a path is none,
# nor is an index or the argument of a function: x_{1}, f(1).
_VALUE_RE = re.compile(
    r"(?<![\w.,:/\\-])(?<![_^]\{)(?<!\b[A-Za-z]\()[-+\u2212]?\d+(?:[.,]\d+)*(?![\w:/-]|[.,]\w)"
    r"|(?<![^\s&|])(?:--+|[\u2013\u2014])(?![^\s&|\\])"
)
_INNER = r"((?:[^{}\\\w]|\\(?:pm|times|cdot|,|;|%|!| ))*)"
# What marks one value of a column, the best one: bold, a line under it, a colour. It moves with the values. The colour
# of a row says no more about it.
_COLOR_RE = re.compile(r"\\(?:cell|text|row)color(?:\[[^\[\]{}]*\])?\{[^{}]*\}")
_WRAPPED_RE = re.compile(rf"\\[A-Za-z@]+\{{{_INNER}\}}|\{{(?:\\[a-z]+ )?{_INNER}\}}")
_STARRED_RE = re.compile(rf"(\*{{1,3}})(\s*{_HOLE}[^\w*]*)\1")
_SPACE_RE = re.compile(r"\s+")
_LOOSE_RE = re.compile(r" ?([^\w ]) ?")
_LETTER_RE = re.compile(r"[^\W\d_]")
_COMMAND_RE = re.compile(r"\\[A-Za-z]+")
# How a name starts, and a measurement (5 kW, 25M) does not; and the measurement a cell may start with, behind which a
# name can stand all the same: 3D-ResNet, 2nd floor.
# A letter with an index may be written as a command: \alpha_1.
_WORDED_RE = re.compile(rf"(?:\\[A-Za-z]+(?![A-Za-z])|[^\w\\{_HOLE}])*(?:[^\W\d_]|\\[A-Za-z]+[_^])")
_MEASURE_RE = re.compile(r"\W*\d[\w.,]*")
_SPELLED_RE = re.compile(r"[^\W\d_]{2}")

_ROW_END_RE = re.compile(r"\\\\|\\tabularnewline(?![A-Za-z])")
_COMMENT_RE = re.compile(r"(?<=.)(?<!\\)%.*$")
_CELL_RE = re.compile(r"(?<!\\)&")
# The same where nothing else says that the line is a row: the mark in R&D and AT&T parts nothing.
_LONE_CELL_RE = re.compile(r"(?<!\\)&(?!\w)|(?<![\w\\])&")
_BAR_RE = re.compile(r"(?<!\\)\|")
_BRACKET_RE = re.compile(r"\]\s*,\s*\[")
_GROUP_RE = re.compile(r"\{(?:[^{}]|\{[^{}]*\})*\}")
_RULED_RE = re.compile(r"\s*:?-+:?\s*")
_TYPST_CELL_RE = re.compile(r"table\.cell\((?:[^()]|\([^()]*\))*\)(?=\[)")
# What may stand before the first cell of a row: the line above it.
_LINE_ABOVE_RE = re.compile(
    r"(?:\s*\\(?:(?:top|mid|bottom|cmid|special)rule|hline|cline|addlinespace)(?![A-Za-z])"
    r"(?:\([^()]*\)|\[[^\[\]]*\]|\{[^{}]*\})*)+"
)
# How a cell of an equation set on its relation starts, and one of a table does not: f(x) &= a + b. The line below one
# may go on with a term.
_RELATION_RE = re.compile(
    r"\s*(?:\{\}\s*)?(?::?=|\\(?:equiv|approx|leq?|geq?|neq?|sim|simeq|cong|propto|to|coloneqq|in)(?![A-Za-z]))"
)
_TERM_RE = re.compile(r"\s*(?:\{\}\s*)?[-+]\s*[A-Za-z\\]")
_MULTIROW_RE = re.compile(
    r"\\multirow(?:\[[^\[\]]*\])?\s*\{[^{}]*\}(?:\[[^\[\]]*\])?\s*\{[^{}]*\}(?:\[[^\[\]]*\])?\s*(?=\{)"
)
_MULTICOLUMN_RE = re.compile(r"\s*\\multicolumn\s*\{\s*(\d{1,2})\s*\}\s*\{(?:[^{}]|\{[^{}]*\})*\}\s*(?=\{)")
_CLOSED_RE = re.compile(r"\s*(?:\\(?:begin|end|hline|[a-z]*rule)(?![a-z])|[|\[#%])")
# The number a line of its own is named by: Case 1, Step 2:, Table 3.
_LABEL_RE = re.compile(
    r"[^\w\\]*(?:\\[A-Za-z]+(?![A-Za-z])[^\w\\]*)*[^\W\d_]+ (?:[^\W\d_]+ )?(\d+)(?![\d.,]*\d)\s*(?:[^\w\s]|$)"
)


@dataclass(frozen=True, slots=True)
class Frame:
    """A text without its values: what it says around them (text), and the values in order. The mark of a column's best
    value belongs to neither, nor does how wide a table is spaced."""

    text: FrameText
    values: tuple[ValueText, ...]


def frame_of(text: LineText) -> Frame:
    """The frame of a line or of one cell of it."""
    held = _COLOR_RE.sub("", text) if "\\" in text else text
    values = tuple(ValueText(m.group()) for m in _VALUE_RE.finditer(held))
    if values:
        held = _VALUE_RE.sub(_HOLE, held)
    if "\\" in held or "{" in held:
        for _ in range(3):  # bold in a colour in a group
            bare = _WRAPPED_RE.sub(_unwrapped, held)
            if bare == held:
                break
            held = bare
    held = held.replace("$", "")
    if "*" in held:
        held = _STARRED_RE.sub(r"\2", held)
    return Frame(FrameText(_LOOSE_RE.sub(r"\1", _SPACE_RE.sub(" ", held).strip())), values)


def _unwrapped(m: re.Match[str]) -> str:
    """What a command or a group holds, when that is a value; the match as it stands when it is none."""
    inner = m.group(1) or m.group(2) or ""
    return inner if _HOLE in inner else m.group()


def has_value(line: LineText) -> bool:
    """Whether a value stands in this line."""
    return _VALUE_RE.search(line) is not None


def label_of(line: LineText) -> ValueText:
    """The number that names a line which is no row, behind its first word or two; empty when it has none."""
    m = _LABEL_RE.match(line)
    return ValueText(m.group(1) if m else "")


def says_something(frame: Frame) -> bool:
    """Whether a frame holds more than values and marks."""
    return _LETTER_RE.search(frame.text) is not None


def is_worded(cell: Frame) -> bool:
    """Whether a cell is written as a name is: it starts with a letter, or holds no digit but the letters of a word or of
    a command, or says something behind the number and unit it starts with."""
    if _WORDED_RE.match(cell.text):
        return True
    if cell.values:
        return False
    if not any(map(str.isdigit, cell.text)):
        return says_something(cell)
    return _SPELLED_RE.search(_MEASURE_RE.sub("", _COMMAND_RE.sub("", cell.text), count=1)) is not None


def is_number(cell: Frame) -> bool:
    """Whether a whole number is all that a cell holds."""
    return cell.text == _HOLE and len(cell.values) == 1 and cell.values[0].isdecimal() and len(cell.values[0]) < 10


def is_next(number: Frame, other: Frame) -> bool:
    """Whether the number of the second cell is the one after that of the first (is_number)."""
    return int(other.values[0]) == int(number.values[0]) + 1


def goes_on(line: LineText, below: LineText) -> bool:
    """Whether this line starts a row of a LaTeX table that it does not end: with the mark between two cells in it, or with
    the first cell alone and that mark at the start of the line below."""
    if "&" not in line:
        return below.lstrip().startswith("&") and not ends_row(line) and not stops_row(line)
    return line.lstrip()[0] not in "%|[" and not ends_row(line) and _LONE_CELL_RE.search(line) is not None


def ends_row(line: LineText) -> bool:
    """Whether a row of a LaTeX table ends on this line."""
    return "\\" in line and _ROW_END_RE.search(_COMMENT_RE.sub("", line)) is not None


def stops_row(line: LineText) -> bool:
    """Whether this line can be no part of a row that started above it."""
    return _CLOSED_RE.match(line) is not None


def cells_of(row: LineText) -> tuple[LineText, ...]:
    """The cells of a text that is one row of a table: in LaTeX between `&`, in Markdown between `|`, in Typst in
    brackets. No cells for any other text: a sentence, the line under a head, an equation, two rows in one line."""
    text = row.strip()
    if text.startswith("|"):
        cells = _BAR_RE.split(text.strip("|"))
        if all(map(_RULED_RE.fullmatch, cells)):
            return ()
    elif text.startswith(("[", "table.cell(")):
        text = _TYPST_CELL_RE.sub("", text)
        cells = _BRACKET_RE.split(text.rstrip(", ").removeprefix("[").removesuffix("]"))
    elif "&" in text:
        cells = _latex_cells(text)
    else:
        return ()
    if len(cells) < 2 or any(map(_RELATION_RE.match, cells[1:])):
        return ()
    if len(cells) == 2 and not cells[0].strip() and _TERM_RE.match(cells[1]):
        return ()
    return tuple(map(LineText, cells))


def _latex_cells(text: str) -> list[str]:
    """The cells of a row as LaTeX writes it, one that spans several columns followed by empty ones; none for two rows."""
    text = _COMMENT_RE.sub("", text)
    ends = _ROW_END_RE.findall(text)
    if ends:  # a cell may be broken into lines: \makecell{a \\ b}
        text = _GROUP_RE.sub(lambda m: _ROW_END_RE.sub(" ", m.group()), text)
    body, *others = _ROW_END_RE.split(text)
    if any(map(_CELL_RE.search, others)):
        return []
    cells = (_CELL_RE if ends else _LONE_CELL_RE).split(body)
    if "\\" not in body:
        return cells
    if m := _LINE_ABOVE_RE.match(cells[0]):
        cells[0] = cells[0][m.end() :]
    if "\\multi" not in body or len(cells) < 2:
        return cells
    spread: list[str] = []
    for cell in cells:
        span = _MULTICOLUMN_RE.match(cell)
        bare = _MULTIROW_RE.sub("", cell[span.end() :] if span else cell).strip()
        spread.append(bare[1:-1] if bare != cell.strip() and bare.startswith("{") and bare.endswith("}") else bare)
        spread += [""] * (int(span[1]) - 1 if span else 0)
    return spread
