"""File names that are not `main`, for the tests that a name reaches its reader as it is: a table of kinds of names, and
seeded pairs of the signs in it. A name is bytes, so one of the table is not UTF-8."""

import os
import random
import unicodedata

# Signs that Markdown, a shell, a URL, JSON, git, TeX or argparse takes for its own.
SIGNS = (
    [" ", "#", "%", "%20", "?", "&", "+", "=", ";", ",", "'", '"', "`", "$", "~", "!", "*", "[1]", "{x}", "(1)", "<b>"]
    + ["|", "\\", "\\|", "^", "@", ":", "\t", "\u00a0", "\u200b", "\U0001f4c4", "\u202e", "\x01"]
    + ["\n", "\r", "\x0c", "\x85", "\u2028"]
)
WHOLE = (
    ["main", " ab", "ab ", "a  b", "-ab", "-e", "--help", "~", "@{u}", "main..HEAD", ":(top)ab", ":!ab", "a.tex:12"]
    + ["a L1-L3", "a ⏎ b", "#12", "a | b", "a` | `b", "$(touch x)", "`touch x`", "a;touch x", "%s", "v2.1", "ab."]
    + ["2장 결과 (최종본) v2.1", unicodedata.normalize("NFD", "2장 결과"), "résumé", "مقال", "가" * 80]
    + [os.fsdecode(b"r\xe9sum\xe9"), os.fsdecode(b"a\xff\xfeb")]
)
LINE_ENDS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"  # where Python ends a line


def odd_names(pairs: int = 40, seed: int = 1226) -> list[str]:
    """The names, without a suffix and as os.fsdecode gives them: the table's, one for each sign, and pairs of two signs."""
    chosen = random.Random(seed)
    two = ["p%sq%sr" % tuple(chosen.sample(SIGNS, 2)) for _ in range(pairs)]
    return list(dict.fromkeys([*WHOLE, *("a%sb" % sign for sign in SIGNS), *two]))


def is_text(name: str) -> bool:
    """Whether the name's bytes are UTF-8."""
    return name == os.fsencode(name).decode("utf-8", "replace")
