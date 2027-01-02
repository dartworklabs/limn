"""Words that a macro of the manuscript prints: the macros a file defines, the lines that call them, and what those
lines print through them (macro_calls)."""

import re
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from limn.pins.location.tex_blocks import env_spans, paragraph_edges
from limn.pins.location.tex_lines import (
    BRACES,
    BRACKETS,
    COMMAND_RE,
    MATH_ENVS,
    MATH_REACH,
    PRINTED_ARG_RE,
    TABLE_ENVS,
    keyless,
    norm,
    source_of,
    source_start,
    strip_comment,
    strip_options,
    unnamed,
)
from limn.pins.location.tex_math import math_spans
from limn.pins.location.tex_words import read_codes

# What gives a macro its text, up to the brace that opens the text (macros_of): \newcommand and its kin with an argument
# count and a default, \DeclareMathOperator, the document commands with their argument specification, and TeX's \def and
# its kin with their parameter text. The one group that matched is the macro's name, written in braces or bare.
_MACRO_NAME = r"\s*(?:\{\s*(\\[A-Za-z@]+)\s*\}|(\\[A-Za-z@]+))"
MACRO_TEXT_RE = re.compile(
    r"\\(?:(?:(?:new|renew|provide)command|DeclareRobustCommand|DeclareMathOperator)(?![A-Za-z@])\*?"
    + _MACRO_NAME
    + r"(?:\s*"
    + BRACKETS
    + r")*\s*"
    + r"|(?:New|Renew|Provide|Declare)(?:Expandable)?DocumentCommand(?![A-Za-z@])"
    + _MACRO_NAME
    + r"\s*"
    + BRACES
    + r"\s*"
    + r"|[gex]?def(?![A-Za-z@])\s*(\\[A-Za-z@]+)[^{}\\\n]*)(?=\{)"
)
_BRACE_RE = re.compile(r"\\[\s\S]|[{}]")
DISPLAY_ENV_RE = re.compile(r"(?:" + MATH_ENVS + r"|IEEEeqnarray(?:box)?|" + TABLE_ENVS + r")\*?")
MATH_NAME_RE = re.compile(r"(?:" + MATH_ENVS + r"|IEEEeqnarray(?:box)?)\*?")
# What closes a formula set on rows of its own without an environment (math_spans), and a line that is one.
_FORMULA_ENDS = ("\\]", "$$")
_FORMULA_LINE_RE = re.compile(r"\s*(?:\\\[.*\\\]|\$\$.*\$\$)[\s.,;]*")
# What stands between a symbol and its subscript or superscript, which print as one word (glued).
SCRIPT_RE = re.compile(r"(?<!\s)\s*[_^]\s*(?:\\[A-Za-z@]+\s*|\{\s*)*")
# What a macro's text opens, closes or breaks (Macro.holds_text): an environment, a group, a row or cell of the
# environment that calls the macro, an item, a paragraph.
_TEXT_PART_RE = re.compile(r"\\(begin|end)(?![A-Za-z@])|\\(item|par)(?![A-Za-z@])|(\\\\|&)|\\[\s\S]|([{}])")
_WORD_RE = re.compile(r"[^\W\d_]{2,}")
NAME_WORDS = 12  # a name, a term or a symbol has at most this many words; longer text is the manuscript's own
# A table, but for array, which sets a matrix of symbols.
_TABLE_BEGIN_RE = re.compile(r"\\begin\s*\{\s*(?!array\b)" + TABLE_ENVS + r"\*?\s*\}")
# The full stop that ends a sentence and a text: after a Hangul syllable or a word of four lower-case letters or more.
# An abbreviation that ends a name (et al., Inc., Ltd.) is shorter or starts with a capital.
_SENTENCE_END_RE = re.compile(r"(?:[가-힣]|(?<![^\W\d_])[a-z]{4,})[.!?](?:\\[A-Za-z@]+|[\s}\"')\]])*$")


@dataclass(frozen=True)
class Macro:
    """One definition of a macro (macros_of): its name with its backslash, the text it prints, and the lines (1-based,
    inclusive) the definition takes in its file."""

    name: str
    text: str
    lo: int
    hi: int

    def holds_text(self) -> bool:
        """Whether the macro's text is text of the manuscript kept in a macro, to be edited where it is written, and no
        name or symbol: it holds a table, an item, a paragraph's end or, outside its own groups and environments (a
        matrix), a row or cell of the table that calls it; or it is a sentence, two words or more that end in a full
        stop (_SENTENCE_END_RE), or more than NAME_WORDS words."""
        if _TABLE_BEGIN_RE.search(self.text):
            return True
        depth = 0
        for m in _TEXT_PART_RE.finditer(self.text):
            edge, block, row, brace = m.groups()
            if block or (row and depth <= 0):
                return True
            if edge or brace:
                depth += 1 if edge == "begin" or brace == "{" else -1
        most = 1 if _SENTENCE_END_RE.search(self.text) else NAME_WORDS
        # Command names and keys count at first, which is cheap and settles a name.
        return len(_WORD_RE.findall(self.text)) > most and len(_WORD_RE.findall(unnamed(keyless(self.text)))) > most


def macros_of(codes: Sequence[str]) -> list[Macro]:
    """The macros that codes, a file's lines without comments (text_candidate_lines), defines (MACRO_TEXT_RE), in source
    order. A definition whose text does not close is left out. It takes time linear in the file."""
    text = "\n".join(codes)
    found = list(MACRO_TEXT_RE.finditer(text))
    if not found:
        return []
    ends: dict[int, int] = {}
    opened: list[int] = []
    for m in _BRACE_RE.finditer(text):
        if m.group() == "{":
            opened.append(m.start())
        elif m.group() == "}" and opened:
            ends[opened.pop()] = m.start()
    starts = [0]
    for code in codes:
        starts.append(starts[-1] + len(code) + 1)
    return [
        Macro(
            next(name for name in m.groups() if name),
            text[m.end() + 1 : ends[m.end()]],
            bisect_right(starts, m.start()),
            bisect_right(starts, ends[m.end()]),
        )
        for m in found
        if m.end() in ends
    ]


def macros_called(source: str, macros: Sequence[Macro]) -> list[Macro]:
    """The macros that source calls and those they call in turn, every definition of each once: any of a name's may be
    the one that printed. What a macro that holds text of the manuscript (Macro.holds_text) calls is that text's."""
    by_name: dict[str, list[Macro]] = {}
    for macro in macros:
        by_name.setdefault(macro.name, []).append(macro)
    found: list[Macro] = []
    waiting = [source]
    while waiting:
        for call in COMMAND_RE.finditer(waiting.pop()):
            called = by_name.pop(call.group(), [])
            found += called
            waiting += [macro.text for macro in called if not macro.holds_text()]
    return found


def glued(text: str) -> str:
    """text with its subscripts and superscripts set against their symbols, as the page's words are read (M_{\\rm hdr}
    prints Mhdr), without the braces that closed them: a line that took one over would read as the end of an argument
    opened above it (source_start)."""
    text = SCRIPT_RE.sub("", text)
    kept: list[str] = []
    start = depth = 0
    for m in _BRACE_RE.finditer(text):
        if m.group() == "{":
            depth += 1
        elif m.group() == "}" and depth:
            depth -= 1
        elif m.group() == "}":
            kept.append(text[start : m.start()])
            start = m.end()
    return " ".join([*kept, text[start:]])


def macro_words(called: Sequence[Macro]) -> str:
    """What macros print, on one line: each one's text, and that text glued where it has subscripts or superscripts."""
    return norm(" ".join(part for macro in called for part in dict.fromkeys((macro.text, glued(macro.text)))))


# A line that is a text of its own: a heading, or the line that opens or closes an environment.
_OWN_LINE_RE = re.compile(r"\s*\\(?:begin|end|part|chapter|(?:sub){0,2}section|(?:sub)?paragraph)(?![A-Za-z@])")
_TEXT_START_RE = re.compile(r"\s*\\(?:item|caption)(?![A-Za-z@])")
# A line break, with its star and its space, that ends a source line.
_ROW_END_RE = re.compile(r"\\\\\*?\s*(?:\[[^][]*\])?$")
# What a command takes and does not print (prints_only_macros): the arguments that set a color, a size, a style, a
# counter or a link's target; a length, in braces (\vspace{1cm}, \parbox{.4\linewidth}{...}) or bare after a command
# that takes one so (\vskip 2pt plus 1pt).
_LENGTH = (
    r"[-+]?\s*(?:\d+\.?\d*|\.\d+)\s*(?:(?:true\s*)?(?:pt|mm|cm|in|ex|em|bp|pc|dd|cc|sp|mu)(?![A-Za-z])|\\[A-Za-z@]+)"
)
_SETTING_RE = re.compile(
    r"\\(?:(?:text|page|row|cell|column)?color(?:box)?|(?:this)?pagestyle|pagenumbering|selectlanguage|foreignlanguage"
    r"|font(?:family|series|shape)|linespread|setstretch|scalebox|hypertarget|hyperlink|href|hypersetup|[hv]?phantom"
    rf"|(?:fontsize|fcolorbox|(?:set|addto)(?:counter|length))\s*{BRACES})\*?\s*{BRACES}"
    rf"|\{{\s*{_LENGTH}\s*\}}"
    rf"|\\[a-z]*(?:skip|kern|sep|indent)\s*=?\s*{_LENGTH}(?:\s*(?:plus|minus)\s*{_LENGTH})*"
)


def prints_only_macros(text: str) -> bool:
    """Whether a source text prints no letter and no digit of its own, only what its macros print: none is left without
    its comments, keys and files (keyless), options (strip_options), what its commands take and do not print
    (_SETTING_RE), other keys and command names (unnamed). An argument that a text command prints is read as text though
    it looks like a key (PRINTED_ARG_RE: \\textbf{Keywords:})."""
    text = PRINTED_ARG_RE.sub(r" \2 ", strip_options(keyless(text)))
    return re.search(r"[^\W_]", unnamed(_SETTING_RE.sub(" ", text))) is None


def _text_edges(line: str) -> tuple[bool, bool]:
    """Whether the text a line stands in starts with the line, and whether it ends there: at a blank line, a heading or
    an environment's edge (_OWN_LINE_RE), at an \\item or a \\caption, which start one, and at a paragraph or page
    break (paragraph_edges) or a line break, before the braces that close a group or after them: a title page sets
    each of its lines so ({\\Large \\degree \\par}, {\\Large \\degree}\\\\[2mm])."""
    if not line.strip() or _OWN_LINE_RE.match(line):
        return True, True
    code = strip_comment(line).rstrip("} \t")
    before, after = paragraph_edges(code)
    return before or _TEXT_START_RE.match(line) is not None, after or _ROW_END_RE.search(code) is not None


def text_around(lines: Sequence[str], number: int) -> tuple[int, int]:
    """The lines (1-based, inclusive) of the text line number stands in - a paragraph, an item, a heading, a caption -
    between the nearest edges above and below it (_text_edges)."""
    a = b = number
    while a > 1 and not _text_edges(lines[a - 1])[0] and not _text_edges(lines[a - 2])[1]:
        a -= 1
    while b < len(lines) and not _text_edges(lines[b - 1])[1] and not _text_edges(lines[b])[0]:
        b += 1
    return a, b


@dataclass(frozen=True)
class Caller:
    """A line of SyncTeX's range that calls a command (calling_lines): the source whose macros print there, how it
    stands, and whether the middle of the drag is on the text the line is in."""

    source: str
    stands: Literal["prose", "display", "alone"]
    middle: bool


def formula_spans(lines: Sequence[str], lo: int, hi: int) -> list[tuple[int, int]]:
    """The lines (1-based, inclusive) of each formula set between \\[ and \\] or two $$ that shares a line with lo..hi:
    from the line that opens it to the line that closes it (math_spans), which may be one line that holds nothing else
    (_FORMULA_LINE_RE)."""
    first = lo
    while first > 1 and first > lo - MATH_REACH and lines[first - 2].strip():
        first -= 1
    spans: list[tuple[int, int]] = []
    closer, opened = "", 0
    for number in range(first, len(lines) + 1):
        if number > hi and closer not in _FORMULA_ENDS:
            break
        before, closer = closer, math_spans(lines[number - 1], closer)[0]
        if closer != before:
            if before in _FORMULA_ENDS and number >= lo:
                spans.append((opened, number))
            opened = number
        elif not before and number >= lo and _FORMULA_LINE_RE.fullmatch(strip_comment(lines[number - 1])):
            spans.append((number, number))
    return spans


def calling_lines(lines: Sequence[str], synctex: tuple[int, int], middle: Sequence[int] = ()) -> dict[int, Caller]:
    """Each line of SyncTeX's range synctex (1-based, inclusive) that calls a command, by its number.

    A line of running text prints what SyncTeX names it for (source_of), one in a display or a table (DISPLAY_ENV_RE,
    formula_spans) the whole of it, as SyncTeX names its last line for all of its body. A line stands alone when the
    text it is in prints nothing but macros (text_around, prints_only_macros), as \\plantname between blank lines or in
    \\section{\\plantname}. In a sentence broken over lines, \\plantname on a line of its own is a word of the sentence.

    middle gives the line SyncTeX names for each point sampled across the middle of the drag (source.middle_lines). The
    drag is on the text that at least half of them are in, or on the blank line that ends it: a box drawn a few points
    too large reaches the texts above and below at its edges, not at its middle.

    None for a range past the end of the file, which was cut short since a build that kept no record of its lines."""
    lo, hi = max(1, synctex[0]), min(synctex[1], len(lines))
    if lo > hi:
        return {}
    spans = [(a, b) for a, b, name in env_spans(lines) if a <= hi and lo <= b and DISPLAY_ENV_RE.fullmatch(name)]
    spans += formula_spans(lines, lo, hi)

    def on(first: int, last: int) -> bool:
        """Whether half of the points across the drag's middle or more are in the text of lines first..last."""
        ended = last + 1 if last < len(lines) and not lines[last].strip() else last
        return bool(middle) and 2 * sum(1 for n in middle if first <= n <= ended) >= len(middle)

    found: dict[int, Caller] = {}
    first = last = 0
    alone = False
    for number in range(lo, hi + 1):
        around = [(a, b) for a, b in spans if a <= number <= b]
        if around:
            top, bottom = min(a for a, _ in around), max(b for _, b in around)
            source = "\n".join(lines[top - 1 : bottom])
            if COMMAND_RE.search(source):
                found[number] = Caller(source, "display", on(top, bottom))
            continue
        source = source_of(lines, number)
        if not COMMAND_RE.search(source):
            continue
        if number > last:
            first, last = text_around(lines, number)
            alone = prints_only_macros("\n".join(lines[source_start(lines, first) - 1 : last]))
        found[number] = Caller(source, "alone" if alone else "prose", on(first, last))
    return found


@dataclass(frozen=True)
class MacroCalls:
    """Where the text belongs that the macros called on SyncTeX's range print (macro_calls): to the line that calls a
    macro, or to its definition.

    prose and displays give, by the number of a line of running text and of one in a display or a table, what the names
    and symbols it calls print: words of that line, like those written on it. alone gives what the macros of a line
    that stands alone print (Caller), which is picked at their definitions. names are the macros whose text is the
    calling line's, whose definitions are therefore no place of the drag's words. kept says that a file besides
    SyncTeX's defines a macro the range calls whose text is picked there: one on a line that stands alone, or text of
    the manuscript (Macro.holds_text). middle are the lines of the text the middle of the drag is on."""

    prose: Mapping[int, str]
    displays: Mapping[int, str]
    alone: Mapping[int, str]
    names: frozenset[str]
    kept: bool
    middle: frozenset[int]


NO_CALLS = MacroCalls({}, {}, {}, frozenset(), False, frozenset())


def macro_calls(
    lines: Sequence[str],
    synctex: tuple[int, int],
    defined: Sequence[Sequence[str]] = (),
    *,
    middle: Sequence[int] = (),
    lend: bool = True,
) -> MacroCalls:
    """Where the text of the macros called on SyncTeX's range synctex of lines belongs. defined is the lines of the
    other files that may define them, middle the lines the middle of the drag is on (calling_lines).

    The page prints a macro's text where it is called, while the file holds its words where it is defined, and that
    line took the drag (observed: a plant's name set by \\plantname in a sentence was answered with its \\newcommand).
    So a name's or a symbol's text is the calling line's. It stays the definition's, the place to edit it, when it is
    text of the manuscript (observed: a list of symbols whose rows are one macro) or all that the calling line's text
    prints. Texts beside each other may call one macro, and its words tell none of them from the others: they are the
    text's that the middle of the drag is on, where it calls the macro. lend=False leaves every macro's text at its
    definition, for a drag that turns out not to be where the calling line prints (a page's header, which SyncTeX names
    for the line TeX was reading)."""
    callers = calling_lines(lines, synctex, middle)
    if not callers:
        return NO_CALLS
    there = macros_of([line for file in defined for line in read_codes(file)])
    macros = [*macros_of(read_codes(lines)), *there]
    if not macros:
        return NO_CALLS
    called = {source: macros_called(source, macros) for source in {caller.source for caller in callers.values()}}
    taken = {macro.name for caller in callers.values() if caller.middle for macro in called[caller.source]}
    prints = {
        number: [macro for macro in called[caller.source] if caller.middle or macro.name not in taken]
        for number, caller in callers.items()
    }
    lent = {
        number: [macro for macro in prints[number] if lend and not macro.holds_text()]
        for number, caller in callers.items()
        if caller.stands != "alone"
    }
    names = frozenset(macro.name for own in lent.values() for macro in own)
    kept = {macro.name for number in callers if number not in lent for macro in prints[number]}
    kept |= {macro.name for number in lent for macro in prints[number]} - names
    words = {number: macro_words(own) for number, own in lent.items() if own}
    return MacroCalls(
        {number: text for number, text in words.items() if callers[number].stands == "prose"},
        {number: text for number, text in words.items() if callers[number].stands == "display"},
        {number: macro_words(own) for number, own in prints.items() if number not in lent},
        names,
        any(macro.name in kept for macro in there),
        frozenset(number for number, caller in callers.items() if caller.middle),
    )


def with_words(lines: Sequence[str], words: Mapping[int, str]) -> list[str]:
    """lines with each line that words names by its number (1-based) without its comment and followed by those words."""
    return [strip_comment(line) + " " + words[n] if n in words else line for n, line in enumerate(lines, 1)]
