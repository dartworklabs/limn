"""Puts a word together again that a row of the page breaks without a hyphen, as Korean, Chinese and Japanese ones are.

pdftotext gives the text of a drag row by row. A row may end after any syllable or character of these scripts, inside a
word or between two, and only the manuscript tells which: 사용하|고 is one word, 할|수 are two.
"""

import re
from collections.abc import Iterable
from itertools import pairwise

NEAR = 8  # the characters on each side of a row's end that are looked for in the manuscript, at most
# The scripts whose words a row breaks without a hyphen: Hangul, kana, and the characters Chinese shares with both.
_LETTER = "\u1100-\u11ff\u2e80-\u2fdf\u3005-\u3007\u3040-\u318f\u31f0-\u31ff\u3400-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff"
_ROW_END = re.compile(f"(?<=[{_LETTER}])[ \\t\\r\\f]*\\n\\s*(?=[{_LETTER}])")


def joined_rows(text: str, lines: Iterable[str]) -> str:
    """text, as it is printed row by row, on one line: every run of white space is one space, but for the end of a row
    that lies within a word of lines, the manuscript's. Where the manuscript holds what is around a row's end both with a
    space there and without, or neither, the space stays."""
    parts = [" ".join(part.split()) for part in _ROW_END.split(text)]
    if len(parts) == 1:
        return parts[0]
    written = " ".join(" ".join(lines).split())
    out = parts[0]
    for above, part in pairwise(parts):  # beside one row alone, which is as the manuscript has it
        out += part if _is_within_word(above, part, written) else " " + part
    return out


def _is_within_word(before: str, after: str, written: str) -> bool:
    """Whether what ends with before and goes on with after is one word in written: told by as many characters of each as
    written holds, with a space between the two or without."""
    for near in range(NEAR, 0, -1):
        left, right = before[-near:], after[:near]
        whole, parted = left + right in written, f"{left} {right}" in written
        if whole or parted:
            return whole and not parted
    return False
