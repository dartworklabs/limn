"""The words of a line of source in any script, to tell whether two lines say the same.

Latin words and Hangul are told apart by spaces, and those of most scripts are too. Japanese, Chinese, Thai and their
like are written without spaces, so there two neighbouring letters stand for a word. What is written on or around a
letter - an accent typed by itself, the vowels of Hebrew, Arabic, Thai and Hindi - is left out: it is no letter to a
pattern, and a word would fall to pieces at each.
"""

import re
import unicodedata
from collections.abc import Iterable

_LATIN = "A-Za-z\u00c0-\u024f\u1e00-\u1eff"
_INDIC = "\u0900-\u0dff"  # a word loses its vowels with its marks
_UNSPACED = "\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3005-\u3007\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0003ffff"
# A letter that is neither plain Latin nor Hangul, or a mark typed by itself. A line without one, nearly every line of an
# English or a Korean manuscript, is read by the short patterns alone.
_OTHER = re.compile(
    "[\u00c0-\u024f\u0300-\u1eff\u2c00-\u2fff\u3005-\u30ff\u3400-\ua8df\uf900-\ufdff\ufe20-\ufe2f\ufe70-\ufefc\U00010000-\U0003ffff]"
)
_PLAIN_WORD = re.compile(r"[가-힣]{2,}|[A-Za-z]{4,}|\d+\.\d+")
_WORD = re.compile(
    f"[가-힣]{{2,}}|[{_LATIN}]{{4,}}|\\d+\\.\\d+|[{_INDIC}]{{2,}}|[^\\W\\d_{_LATIN}가-힣{_INDIC}{_UNSPACED}]{{3,}}"
)
_RUN = re.compile(f"[{_UNSPACED}]{{2,}}")
_UNSPACED_LETTER = re.compile(f"[{_UNSPACED}]")
_PIECE = re.compile(r"\d+(?:\.\d+)?|[^\W\d]+")
_SMALL_PIECE = re.compile(f"\\d+(?:\\.\\d+)?|[{_UNSPACED}]|[^\\W\\d{_UNSPACED}]+")


def _unmarked(text: str) -> str:
    """text in composed letters, without the marks written on or around them."""
    return "".join(letter for letter in unicodedata.normalize("NFC", text) if unicodedata.category(letter)[0] != "M")


def script_words(text: str) -> set[str]:
    """The words of text that say something of it: Hangul of two syllables or more, Latin words of four letters or more,
    decimal numbers, words of another alphabet of three letters or more (two in the scripts of India, whose
    vowels are marks), and each two neighbouring letters of a script that is written without spaces."""
    if _OTHER.search(text) is None:
        return set(_PLAIN_WORD.findall(text))
    text = _unmarked(text)
    words = set(_WORD.findall(text))
    runs: list[str] = _RUN.findall(text)
    for run in runs:
        words.update(run[at : at + 2] for at in range(len(run) - 1))
    return words


def script_pieces(text: str) -> list[str]:
    """The words, short ones too, and the numbers of text in order; of a script that is written without spaces, its
    letters."""
    return _PIECE.findall(text) if _OTHER.search(text) is None else _SMALL_PIECE.findall(_unmarked(text))


def is_unspaced(word: str) -> bool:
    """Whether word is a letter, or neighbouring letters, of a script that is written without spaces."""
    return _UNSPACED_LETTER.match(word) is not None


def words_say(words: Iterable[str]) -> int:
    """How much words (script_words, script_pieces) say together: 2 for each, and 1 for letters of a script without spaces.
    A word there has two letters or so and stands in as many pairs, so that a name in Chinese says no more of a sentence
    in Korean or English than it does in the letters of that."""
    return sum(1 if is_unspaced(word) else 2 for word in words)
