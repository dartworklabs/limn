"""Reads the bytes of a text of before UTF-8 in the encoding of the language it is written in.

Two bytes that are a letter of Chinese are one of Korean and of Japanese too, so that bytes can be read in an encoding does
not say that they are written in it. What says it is the letters they make: in any text of a language a few of them come
again and again, and bytes of another encoding make those by chance alone.
"""

import contextlib
import re
from collections.abc import Iterator

SHARE_MIN = 0.1  # of the letters of a text, how many are common ones of its language at least; it is a fourth or more
KINDS_MIN = 2  # and how many different ones: a sign that a table repeats is one letter of some other encoding
_KANA = frozenset(map(chr, (*range(0x3041, 0x3094), *range(0x30A1, 0x30F7), 0x30FC)))  # in every Japanese sentence
_JAPANESE = _KANA | frozenset("論文章節図表式定理日本大学院年月東京研究")
# The most frequent letters of each other language, in general text and in papers.
_SIMPLIFIED = frozenset(
    "的一是不了在有中和为这个上以到大用我们对可文能出会于时分要章节图数学定式使如方表性下字明设函量号题程理与行论成点间得则由"
    "面本作标法其所果等子同后正线相模件体列经值位义而小度自动来过转内并名类或实算者系入它多关生计第人年"
)
_TRADITIONAL = frozenset(
    "的一是不了在有中和為這個上以到大用我們對可文能出會於時分要章節圖數學定式使如方表性下字明設函量號題程理與行論成點間得則由"
    "面本作標法其所果等子同後正線相模件體列經值位義而小度自動來過轉內並名類或實算者系入它多關生計第人年"
)
_KOREAN = frozenset("이다의는에을를은가고하한로지기서도인사리대있그자수어일정과")
_ENCODINGS = (  # each language's own, Korean first: of two that tell as much, that is the one
    ("cp949", _KOREAN),
    ("euc_jp", _JAPANESE),
    ("cp932", _JAPANESE),
    ("gb18030", _SIMPLIFIED),
    ("big5hkscs", _TRADITIONAL),
)
_ESCAPED = re.compile(rb"\x1b\$[@B]")  # what a Japanese text of seven bits, ISO-2022-JP, begins its letters with


def _readings(raw: bytes) -> Iterator[tuple[float, str]]:
    """The text of raw in each encoding whose letters it all is, with the share of common ones among its letters, where it has any."""
    for encoding, common in _ENCODINGS:
        with contextlib.suppress(UnicodeDecodeError):
            text = raw.decode(encoding)
            letters = [letter for letter in text if letter > "\x7f" and letter.isalpha()]
            if len(common.intersection(letters)) >= KINDS_MIN:
                yield sum(letter in common for letter in letters) / len(letters), text


def escaped_japanese(raw: bytes) -> str | None:
    """The text of raw in ISO-2022-JP, whose letters are ASCII bytes between escapes; None where it holds none. Pure."""
    if _ESCAPED.search(raw) is None:
        return None
    with contextlib.suppress(UnicodeDecodeError):
        return raw.decode("iso2022_jp")
    return None


def east_asian(raw: bytes) -> str | None:
    """The text of raw, which is no UTF-8, in the encoding of the language that its letters tell: Korean, Japanese or
    Chinese; None where they tell none of them, as those of a Western text do. Pure."""
    share, text = max(_readings(raw), key=lambda one: one[0], default=(0.0, ""))
    return text if share >= SHARE_MIN else None
