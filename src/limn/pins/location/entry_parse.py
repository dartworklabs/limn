"""Read a build's .bbl, the words of a page and a manuscript's .bib into what a bibliography pick weighs.

The .bbl and the .bib are the manuscript's: any bytes can stand in them. Every function here walks its text once, with
patterns that match a bounded piece at a time, so its time grows with the text's length and no faster. The callers bound
that length (limn.pins.location.entry_service, limn.builds.built_source).
"""

import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import replace
from itertools import islice

from limn.pins.location.entry_values import (
    BiberKeys,
    Bibliography,
    BibtexKeys,
    Edges,
    Entry,
    EntryKey,
    Joined,
    KeyMatching,
    PrintedLine,
    Token,
)
from limn.platform.text import SourceLine

ENTRIES_MAX = 20_000  # a .bbl with more entries is not read

# Letters that no Unicode decomposition takes apart, as a font without them prints them or a person types them.
_LETTERS = str.maketrans({"ø": "o", "ł": "l", "đ": "d", "ð": "d", "ı": "i", "ȷ": "j", "æ": "ae", "œ": "oe", "þ": "th"})
# TeX's own letters, by command name.
_TEX_LETTERS = {"o": "ø", "O": "ø", "l": "ł", "L": "ł", "ae": "æ", "AE": "æ", "oe": "œ", "OE": "œ", "ss": "ß"} | {
    "aa": "a", "AA": "a", "i": "i", "j": "j", "dh": "d", "DH": "d", "dj": "d", "DJ": "d", "th": "þ", "TH": "þ",
}  # fmt: skip
# Accents that are letters: the letter they stand on follows, in braces or not.
_TEX_ACCENTS = frozenset(("b", "c", "d", "G", "h", "H", "k", "r", "t", "u", "U", "v"))
# Commands that print nothing of their own beyond their arguments: what the common styles write into a .bbl. Any other
# command makes its entry one whose words are not all known (Entry.macros).
_KNOWN = re.compile(
    r"(?:bib|Bib|BIB|show|text|math|font|url|doi|cite)[A-Za-z@]*"
    r"|newblock|em|it|bf|sc|sf|tt|rm|sl|emph|enquote|href|path|penalty|hskip|vskip|kern|relax|natexlab|etalchar|protect"
    r"|noopsort|par|hbox|mbox|ensuremath|textsuperscript|unskip|space|quad|ldots|dots|and|begingroup|endgroup|providecommand"
    r"|newcommand|expandafter|DOIprefix|ArXivprefix|URLprefix|Pubmedprefix|Pubmed|Eprint|eprint|translation|selectlanguage"
    r"|foreignlanguage|BibitemOpen|BibitemShut|NoStop|urlprefix|urlstyle|Url|tempurl|urldef|field|list|name|verb|endverb"
    r"|slash|hyphen|autocap|adddot|addcomma|addspace|addnbspace|range|strng|true|keyw|warn|item|csname|endcsname|LaTeX|TeX"
    r"|alpha|beta|gamma|delta|epsilon|eta|theta|lambda|mu|nu|pi|rho|sigma|tau|phi|chi|psi|omega|Delta|Omega|Phi|Psi"
    r"|times|cdot|circ|sim|approx|leq|geq|le|ge|pm|to|infty|left|right|frac|sqrt|sub|sup|S|P|copyright|pounds"
)
_COMMAND = re.compile(r"\\(?:([A-Za-z@]+)[ \t]*|([\s\S]))")
_WORD = re.compile(r"[^\W\d_]+|\d+")  # a year apart from the letter biblatex sets behind it: 2024a
# Accents that stand beside their letter instead of on it, as an old font prints them.
_LOOSE_ACCENTS = re.compile(r"[\u00a8\u00af\u00b4\u00b8`^\u02c6-\u02dd\u0300-\u036f]")


def fold(text: str) -> str:
    """text without accents, ligatures and letter case."""
    bare = _LOOSE_ACCENTS.sub("", unicodedata.normalize("NFKD", _LOOSE_ACCENTS.sub("", text)))
    # Hangul is taken apart by NFKD as well, and has to be whole again to be compared by syllable.
    return unicodedata.normalize("NFC", bare).casefold().translate(_LETTERS)


def tokens(text: str) -> list[Token]:
    """The words and numbers of text, folded, without what stands between them."""
    return [Token(found.group()) for found in _WORD.finditer(fold(text))]


def _plain(tex: str) -> tuple[str, bool]:
    """The words of a .bbl's TeX with every command taken out, its arguments kept, and whether it holds a command that
    may print words of its own. The name of a command stays beside the text: \\LaTeX prints its own name."""
    names: list[str] = []
    unknown = False

    def replaced(found: re.Match[str]) -> str:
        """What stands for one command."""
        nonlocal unknown
        name = found[1]
        if name is None:
            return " " if found[2].isspace() or found[2] == "\\" else ""  # \" and its like join, "\ " parts
        if name in _TEX_LETTERS:
            return _TEX_LETTERS[name]
        if name in _TEX_ACCENTS:
            return ""
        if not _KNOWN.fullmatch(name):
            unknown = True
        names.append(name)
        return " "

    text = _COMMAND.sub(replaced, tex).replace("{", "").replace("}", "").replace("~", " ")
    return text + " " + " ".join(names), unknown


def _joined(text: str) -> Joined:
    """The tokens of text run together."""
    return Joined("".join(tokens(text)))


def read_bibliography(text: str) -> Bibliography | None:
    """The entries of a .bbl: BibTeX's \\bibitem list, or the \\entry records biblatex reads. None for a text that holds
    neither, or more than ENTRIES_MAX of them."""
    lines = text.split("\n")
    biber = any(line.startswith("% $ biblatex") for line in lines[:5])
    found = list(islice(_biblatex_entries(lines) if biber else _bibitems(lines), ENTRIES_MAX + 1))
    if not found or len(found) > ENTRIES_MAX:
        return None
    entries: dict[EntryKey, Entry] = {}
    for entry in found:
        # biblatex writes one entry once per sorted list; where two differ, either may be the printed one.
        kept = entries.get(entry.key)
        if kept is None:
            entries[entry.key] = entry
        elif kept.text != entry.text:
            entries[entry.key] = replace(kept, macros=True)
    return Bibliography(entries, BiberKeys() if biber else BibtexKeys())


_BIBITEM = re.compile(r"[ \t]*\\bibitem(?![A-Za-z@])")


def _bibitems(lines: Sequence[str]) -> Iterator[Entry]:
    """The \\bibitem entries, each up to the next one or the end of the list."""
    starts = [at for at, line in enumerate(lines) if _BIBITEM.match(line)][: ENTRIES_MAX + 1]
    last = next((at for at in range(len(lines) - 1, -1, -1) if "\\end{thebibliography}" in lines[at]), len(lines))
    for start, end in zip(starts, [*starts, last][1:], strict=True):
        body = "\n".join(lines[start:end])
        at = _BIBITEM.match(body)
        if at is None:  # nothing: an entry behind the end of the list
            continue
        found = _bibitem_key(body, at.end())
        if found is None:
            continue
        key, after = found
        words, macros = _plain(body[after:])
        label, _unknown = _plain(body[at.end() : after])  # an author-year label is printed beside or in the entry
        yield Entry(
            EntryKey(key), Joined(_joined(words) + _joined(label)), macros, (SourceLine(start + 1), SourceLine(end))
        )


_LABEL_PART = re.compile(r"\\[\s\S]|[{}\[\]]")


def _bibitem_key(body: str, start: int) -> tuple[str, int] | None:
    """The key of the \\bibitem whose arguments start at start, and where its text begins; None for one cut short."""
    depth, key_at, bracket = 0, -1, False
    for part in _LABEL_PART.finditer(body, start):
        mark = part[0]
        if mark == "{":
            if depth == 0 and not bracket:
                key_at = part.end()
            depth += 1
        elif mark == "}":
            depth -= 1
            if depth < 0:
                return None
            if depth == 0 and key_at >= 0:
                key = body[key_at : part.start()].strip()
                return (key, part.end()) if key else None
        elif depth == 0 and mark in "[]":
            bracket = mark == "["
    return None


_ENTRY = re.compile(r"[ \t]*\\entry\{([^{}]*)\}")
_END_ENTRY = re.compile(r"[ \t]*\\endentry(?![A-Za-z@])")
# What a biblatex record holds for its own use, and texts no style prints or only a reader of the file wants.
_UNPRINTED = re.compile(
    r"[ \t]*\\(?:strng|true|false|keyw|range|warn)(?![A-Za-z@])"
    r"|[ \t]*\\field\{(?:sortinit|sortinithash|label\w*source|extra\w*|abstract|annotation|file|library|keywords|nocite)\}"
)
_HASH = re.compile(r"(?:hash=[0-9a-f]{0,64}|un=\d{1,3}|uniquepart=\w{1,16}|givenun=\d{1,3})")


def _biblatex_entries(lines: Sequence[str]) -> Iterator[Entry]:
    """The \\entry records, each from its line to its \\endentry."""
    start, key = -1, ""
    for at, line in enumerate(lines):
        opened = _ENTRY.match(line)
        if opened is not None:
            start, key = at, opened[1].strip()
        elif start >= 0 and _END_ENTRY.match(line):
            body = "\n".join(_HASH.sub("", kept) for kept in lines[start + 1 : at] if not _UNPRINTED.match(kept))
            words, macros = _plain(body)
            if key:
                yield Entry(EntryKey(key), _joined(words), macros, (SourceLine(start + 1), SourceLine(at + 1)))
            start = -1


# ---------------------------------------------------------------- The words of a page

COLUMN_GAP = 2.5  # words of one line this many letter heights apart are in two columns
LABEL_GAP = 8.0  # a list label stands farther from its text: every text of a list starts where the widest label ends

LABEL_WORDS = 4  # and is a few words at most: [Kim, 2024]


def printed_lines(words: Iterable[tuple[Edges, str]]) -> list[PrintedLine]:
    """The words of a page, each with its box, as lines of print, one per column, from the top down. A word joins the
    line it is level with when it stands within COLUMN_GAP of it."""
    rows: list[list[tuple[Edges, str]]] = []
    for word in words:
        (left, top, _right, bottom), _text = word
        height = max(bottom - top, 1.0)
        for row in reversed(rows[-3:]):  # pdftotext gives the words of a line in one go, a raised one among them
            (_l, last_top, last_right, last_bottom), _t = row[-1]
            level = min(bottom, last_bottom) - max(top, last_top) >= 0.4 * min(height, last_bottom - last_top)
            label = len(row) <= LABEL_WORDS and _LABEL.fullmatch(" ".join(text for _box, text in row))
            reach = LABEL_GAP if label else COLUMN_GAP
            if level and -height <= left - last_right <= reach * height:
                row.append(word)
                break
        else:
            rows.append([word])
    lines: list[PrintedLine] = []
    for row in rows:
        boxes = [box for box, _text in row]
        box = (
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
        lines.append(PrintedLine(box, tuple(tokens(_without_label(" ".join(text for _box, text in row))))))
    return sorted(lines, key=lambda line: (line.box[1], line.box[0]))


_LABEL = re.compile(r"\s*(?:\[[^\[\]]{1,40}\]|\(?\d{1,4}[.)](?=\s|$))")


def _without_label(line: str) -> str:
    """The line without the list label it starts with: [12], [Kim+20], 12."""
    found = _LABEL.match(line)
    return line if found is None else line[found.end() :]


# ---------------------------------------------------------------- The .bib

_BIB_MARK = re.compile(r'[{}"]')
_BIB_ENTRY = re.compile(r"@[ \t\r\n]{0,64}([^\W\d][\w-]{0,63})[ \t\r\n]{0,64}([{(])")
_BLOCKS = frozenset(("comment", "string", "preamble"))


def entry_lines(text: str, key: EntryKey, keys: KeyMatching) -> list[tuple[SourceLine, SourceLine]]:
    """The lines of every entry of a .bib with that key, each from the line of its @ to the line of its closing brace.

    An entry ends where its braces balance outside a quoted value, so a brace or an @ inside a value ends nothing. A file
    that is broken off or unbalanced answers for the entries before that place alone."""
    match keys:
        case BibtexKeys():
            wanted = key.lower()
        case BiberKeys():
            wanted = str(key)
    found: list[tuple[SourceLine, SourceLine]] = []
    line, counted, at = 1, 0, 0
    while (opened := _BIB_ENTRY.search(text, at)) is not None:
        end = _closed(text, opened.end(), opened[2])
        if end is None:
            break
        line, counted = line + text.count("\n", counted, opened.start()), opened.start()
        if opened[1].lower() not in _BLOCKS:
            named = _key_after(text, opened.end())
            if (named.lower() if isinstance(keys, BibtexKeys) else named) == wanted:
                found.append((SourceLine(line), SourceLine(line + text.count("\n", counted, end))))
        at = end
    return found


KEY_MAX = 1200  # characters looked through for an entry's key


def _key_after(text: str, start: int) -> str:
    """The key that stands behind an entry's opening mark, up to its comma."""
    return text[start : start + KEY_MAX].lstrip().split(",", 1)[0].split("}", 1)[0].strip()


def entry_key(lines: Sequence[str], line: int) -> EntryKey | None:
    """The key of the entry of a .bib that starts on that line (1-based), None when none does, when a second one does
    and when the line holds something else before it: such an entry has no lines of its own."""
    if not 1 <= line <= len(lines):
        return None
    first = lines[line - 1]
    opened = [found for found in _BIB_ENTRY.finditer(first) if found[1].lower() not in _BLOCKS]
    if len(opened) != 1 or first[: opened[0].start()].strip():
        return None
    key = _key_after("\n".join((first[opened[0].start() :], *lines[line : line + 2])), len(opened[0][0]))
    return EntryKey(key) if key else None


def _closed(text: str, start: int, opener: str) -> int | None:
    """Where the entry opened by opener just before start ends, past its closing mark; None when it never does."""
    depth, quoted = 0, False
    marks = re.compile(r'[{}")]') if opener == "(" else _BIB_MARK
    for mark in marks.finditer(text, start):
        kind = mark[0]
        if kind == "{":
            depth += 1
        elif kind == '"':
            quoted ^= depth == 0
        elif depth and kind == "}":
            depth -= 1
        elif depth == 0 and not quoted and (kind == ")") == (opener == "("):
            return mark.end()
    return None
