"""Puts the text of a drag on one line as the manuscript spaces it, where Korean, Chinese and Japanese are broken and spaced
without a sign of it.

pdftotext gives the text of a drag row by row. A row may end after any syllable or character of these scripts, inside a
word or between two, and only the manuscript tells which: 사용하|고 is one word, 할|수 are two. Chinese and Japanese have
no spaces between words at all, but the page does: a quarter of a letter between them and Latin ones (4 文字), or a little
between all letters of a row set out to its full width (解 説 す る), and pdftotext reads each as a space.
"""

import re
from collections.abc import Iterable

NEAR = 8  # the characters on each side of a space that are looked for in the manuscript, at most
# The scripts whose words a row breaks without a hyphen: Hangul, kana, and the characters Chinese shares with both.
_LETTER = "\u1100-\u11ff\u2e80-\u2fdf\u3005-\u3007\u3040-\u318f\u31f0-\u31ff\u3400-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff"
# Those of them that are written without spaces, with their stops, their brackets and the wide forms.
_UNSPACED = "\u2e80-\u2fdf\u3001-\u3030\u3040-\u30ff\u31f0-\u31ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff60"
_PRINTED_SPACE = re.compile(
    f"(?<=[{_LETTER}])[ \\t\\r\\f]*\\n\\s*(?=[{_LETTER}])|(?<=[{_UNSPACED}])\\s+(?=\\S)|(?<=\\S)\\s+(?=[{_UNSPACED}])"
)


def joined_rows(text: str, lines: Iterable[str], most: int | None = None) -> str:
    """text, as it is printed row by row, on one line: every run of white space is one space, but for the end of a row
    that lies within a word of lines, the manuscript's, and a space beside a kana or a Chinese letter that lines do not
    have there. Where the manuscript holds what is around such a place both with a space there and without, or neither, the
    space stays. most: how many characters of the answer are asked for, None for all; the spaces behind them stay as they
    are printed."""
    parts = [" ".join(part.split()) for part in _PRINTED_SPACE.split(text)]
    if len(parts) == 1:
        return parts[0]
    written = " ".join(" ".join(lines).split())
    out = parts[0]
    known = 0  # where what stands in out as the manuscript has it begins: behind the last space that nothing told
    for number, part in enumerate(parts[1:], 1):
        if most is not None and len(out) >= most:
            return " ".join([out, *parts[number:]])
        gap = _gap(out[known:], part, written)
        out += (" " if gap is None else gap) + part
        if gap is None:
            known = len(out) - len(part)
    return out


def _gap(before: str, after: str, written: str) -> str | None:
    """What stands in written between what ends with before and goes on with after, a space or nothing: told by as many
    characters of each as written holds. None where it holds them both ways, or neither."""
    told: str | None = None
    for near in range(1, NEAR + 1):  # what written holds of more characters it holds of fewer
        left, right = before[-near:], after[:near]
        whole, parted = left + right in written, f"{left} {right}" in written
        if not whole and not parted:
            break
        told = None if whole and parted else "" if whole else " "
    return told
