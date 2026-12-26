"""The lines of an edited file with their Korean spaces where the version before had them (spaced_as), so that a corrected
spacing is not read as other words.

Korean writes `할 수 있다` and `할수있다` for one another, and a spelling checker or a co-author moves such spaces all over a
paragraph. The letters are the same, but every word between two spaces is another one, and a comparison by lines or by
words finds nothing left of the text. Pure: lines in, lines out."""

import re
from collections.abc import Sequence, Set

# The most characters of changed lines, of both versions, whose spaces are read: about half a second. The search for
# a pin's lines runs under the pin lock.
SPACING_CHARACTERS = 2_000_000
# How many letters on either side of a place tell it from other places of the text.
REACH = 2

_HANGUL_RE = re.compile("[가-힣]")
_EDGE = "\n" * REACH  # stands before the first and after the last letter of a line, which holds no line feed


def _places(line: str) -> tuple[list[str], list[tuple[int, str]]]:
    """The words of line, and each place between two letters of which one is a Hangul syllable: how many letters stand before it,
    spaces not counted, and the REACH letters on either side of it."""
    words = line.split()
    letters = "".join(words)
    held = _EDGE + letters + _EDGE
    places: list[tuple[int, str]] = []
    for m in _HANGUL_RE.finditer(letters):
        at = m.start()
        if at and (not places or places[-1][0] != at):
            places.append((at, held[at : at + 2 * REACH]))
        if at + 1 < len(letters):
            places.append((at + 1, held[at + 1 : at + 1 + 2 * REACH]))
    return words, places


def _spaces(words: Sequence[str]) -> set[int]:
    """Where the spaces between words stand: how many letters come before each."""
    spaces: set[int] = set()
    count = 0
    for word in words[:-1]:
        count += len(word)
        spaces.add(count)
    return spaces


def spaced_as(before: Sequence[str], now: Sequence[str], gone: Set[int], came: Set[int]) -> Sequence[str]:
    """The lines now, those of came with a space beside a Hangul syllable where a line of gone has one between the same letters,
    and none where it has none; now itself when no line changes by it. gone and came are the 0-based lines of either
    version that the other does not have.

    A line of the same letters as one of gone is that line. In any other, and where two of gone have those letters and are
    spaced two ways, the REACH letters on either side tell; where the lines of gone do not have them, or space them both
    ways, the line's own space stays, as does one that no Hangul syllable is beside. No letter is changed, and no
    line is added or taken away. Lines of more than SPACING_CHARACTERS characters together are left as they are."""
    old = [before[i] for i in sorted(gone) if _HANGUL_RE.search(before[i])]
    new = [j for j in sorted(came) if _HANGUL_RE.search(now[j])]
    if not old or not new or sum(map(len, old)) + sum(len(now[j]) for j in new) > SPACING_CHARACTERS:
        return now
    whole: dict[str, set[int] | None] = {}  # by the letters of a line, None for two ways
    is_spaced: dict[str, bool | None] = {}  # by the letters around a place, None for both ways
    for line in old:
        words, places = _places(line)
        spaces = _spaces(words)
        letters = "".join(words)
        whole[letters] = spaces if whole.get(letters, spaces) == spaces else None
        for at, around in places:
            is_spaced[around] = (at in spaces) if is_spaced.get(around, at in spaces) == (at in spaces) else None
    out = list(now)
    for j in new:
        words, places = _places(now[j])
        letters, spaces = "".join(words), _spaces(words)
        line_of_old = whole.get(letters)
        read = set(spaces)
        for at, around in places:
            told = is_spaced.get(around) if line_of_old is None else at in line_of_old
            if told is not None:
                (read.add if told else read.discard)(at)
        if read != spaces:
            cuts = [0, *sorted(read), len(letters)]
            indent = now[j][: len(now[j]) - len(now[j].lstrip())]
            out[j] = indent + " ".join(letters[a:b] for a, b in zip(cuts, cuts[1:], strict=False))
    return out if out != list(now) else now
