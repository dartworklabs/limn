"""What a paragraph says, apart from how it is laid out: the same words in the same order are one wording, whatever
lines they are broken into, however far they are indented and wherever in the documents they stand.

The source-ahead list (lag_rules) asks whether a paragraph changed. git answers for lines, and a paragraph wrapped
anew, indented, moved or put in a file of its own has new lines and nothing new to translate. Pure.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from limn.pins.pairing.model import Block, SourceLine, Wording

# White space between two characters of a script written without it (Chinese, Japanese): a line may break there, and
# TeX sets nothing for it. Korean is written with spaces, and one put in or taken out is a change.
_CJK = "\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef"
_NO_SPACE = re.compile(f"(?<=[{_CJK}]) (?=[{_CJK}])")


def wording(lines: Iterable[SourceLine]) -> Wording:
    """What lines say, one after another. lines are as TeX reads them: comments are the caller's to take out."""
    return Wording(_NO_SPACE.sub("", " ".join(" ".join(lines).split())))


def wordings(blocks: Iterable[Block]) -> Counter[Wording]:
    """How many of blocks say each wording."""
    return Counter(wording(block.lines) for block in blocks)
