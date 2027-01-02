"""Words printed from another file than the one SyncTeX names: the files a place reads, the bibliography's print
commands, and whether an answer in such a file is the drag's (other_file)."""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace

from limn.pins.location.pick_values import WEAK_SCORE
from limn.pins.location.range_choice import Traced
from limn.pins.location.tex_blocks import document_body, env_spans
from limn.pins.location.tex_lines import BRACKETS, COMMAND_RE, IMAGE_RE, NO_INK_RE, keyless, strip_comment
from limn.pins.location.tex_macros import macros_of
from limn.pins.location.tex_words import (
    SPLIT_MARGIN,
    TOKEN_RE,
    TokenWeights,
    read_codes,
    score_range,
    text_candidate_lines,
    text_rival,
)

_BIBLIOGRAPHY_NAME = r"\\(?:printbibliography|printshorthands|bibbysection|bibbysegment|bibbycategory)"
_BIBLIOGRAPHY_PRINT = re.compile(_BIBLIOGRAPHY_NAME + r"(?:[ \t]*" + BRACKETS + r")?")
_BIBLIOGRAPHY_BARE = re.compile(_BIBLIOGRAPHY_NAME)
# The command's option alone on the next line: TeX skips the line end while it looks for the option.
_BIBLIOGRAPHY_OPTION = re.compile(BRACKETS)
# Only cross known nonprinting syntax. A bare command such as \printindex, \ref or a manuscript macro can print, and so
# can an environment's end code, except for the document and the bibliography's own sections.
_BIBLIOGRAPHY_GAP = re.compile(
    r"(?:[ \t{}]|\\end[ \t]*\{(?:document|refsection|refsegment|refcontext)\}|\\label[ \t]*\{[^{}\\]*\}"
    r"|\\(?:appendix|clearpage|endgroup|newpage|par|relax)(?![A-Za-z@]))*"
)


def bibliography_command(lines: Sequence[str], synctex: tuple[int, int]) -> tuple[int, int] | None:
    """The lines of the standalone biblatex print command(s) the inclusive, 1-based SyncTeX range belongs to, or None.

    biblatex typesets its entries from the .bbl, which SyncTeX never names: the entries are numbered by the command
    that printed them, or by a later line TeX read while looking for an option or breaking a paragraph. Walk back
    across blank lines, comments and nonprinting syntax, stopping at any other content; an option alone on a line
    belongs to a bare command above it with only comment lines between. A range that includes other content can belong to that
    content. Each source line is read at most once.
    """
    lo, hi = synctex
    if not 1 <= lo <= hi <= len(lines):
        return None
    found: list[int] = []
    option_below = False
    for number in range(hi, 0, -1):
        line = lines[number - 1]
        code = strip_comment(line).strip()
        if option_below:
            # A comment line ends without a space, so TeX goes on looking for the option past it; a blank line ends it.
            if not code and line.strip():
                continue
            if not _BIBLIOGRAPHY_BARE.fullmatch(code):
                return None
            found.append(number)
            option_below = False
        elif _BIBLIOGRAPHY_PRINT.fullmatch(code):
            found.append(number)
        elif _BIBLIOGRAPHY_OPTION.fullmatch(code):
            option_below = True
        elif not _BIBLIOGRAPHY_GAP.fullmatch(code):
            return None
        if number <= lo and found and not option_below:
            return min(found), max(found)
    return None


def bibliography_commands(lines: Sequence[str], span: tuple[int, int]) -> list[str]:
    """What each print command whose line is in span (a print command's lines, bibliography_command) prints by: its
    code without the comment, with the option TeX reads from the start of a later line joined on - past comment lines,
    and past the end of span, where bibliography_command leaves a last command's option. What follows the option on its
    line is not the command's."""
    lo, hi = span
    commands: list[str] = []
    for number in range(lo, hi + 1):
        code = strip_comment(lines[number - 1]).strip()
        if not _BIBLIOGRAPHY_PRINT.fullmatch(code):
            continue
        ahead = number
        while _BIBLIOGRAPHY_BARE.fullmatch(code) and ahead < len(lines):
            line = lines[ahead]
            option = strip_comment(line).strip()
            ahead += 1
            if not option and line.strip():
                continue  # a comment line: TeX goes on looking for the option past it
            found = _BIBLIOGRAPHY_OPTION.match(option)
            if found is not None:
                code += found.group()
            break
        commands.append(code)
    return commands


# A file a line reads: \input{name} or \include{name}, the command's name and the name in braces, after the \string
# or \noexpand that writes the command's name instead (group 1, None when absent), which reads nothing.
INPUT_RE = re.compile(
    r"(?:(\\(?:string|noexpand))[ \t]*)?"
    r"\\(input|include)(?![A-Za-z@])[ \t]*\{[ \t]*([^{}\\%\s][^{}\\%]*?)[ \t]*\}"
)
# A command that reads another manuscript file, with braces or not (reads_files).
READS_FILE_RE = re.compile(
    r"\\(?:input|include|subfile|InputIfFileExists|(?:sub)?(?:import|includefrom|inputfrom))(?![A-Za-z@])"
)
# What prints nothing by itself on a line (prints_nothing): such a command with its files, the document's ends, a page break.
_NO_PRINT_RE = re.compile(
    READS_FILE_RE.pattern
    + r"(?:[ \t]*\{[^{}]*\}){0,2}|\\(?:begin|end)\{document\}|\\(?:par|newpage|pagebreak|clearpage|cleardoublepage)(?![A-Za-z@])"
)
INPUTS_SPANS_ENVS = 3  # the environments around SyncTeX's range whose \input files are read, as the ladder climbs
# A blank line, or the \begin of an environment.
OPENS_OR_BLANK_RE = re.compile(r"\s*(?:\\begin\s*\{|$)")
# Either end of an environment that draws a picture from commands (group 1: which).
PICTURE_ENV_RE = re.compile(r"\\(begin|end)\{(?:tikzpicture|tikzcd|pgfpicture|pspicture|picture)\*?\}")


def sets_nothing(line: str) -> bool:
    """Whether a source line sets nothing by itself: a blank one, or one that opens an environment. SyncTeX names what
    stands beside it by such a line."""
    return OPENS_OR_BLANK_RE.match(strip_comment(line)) is not None


def sets_no_ink(code: str) -> bool:
    """Whether a piece of a source line, its comment stripped, holds nothing but commands that put no ink on the page
    (NO_INK_RE), or nothing at all. A command not known to print nothing counts as ink."""
    return not NO_INK_RE.sub("", code).strip()


def drawing_lines(lines: Mapping[int, str]) -> set[int]:
    """The numbers of the source lines, of some that follow each other, that draw a picture: with an image command
    (IMAGE_RE), or from the \\begin to the \\end of a picture's environment (PICTURE_ENV_RE), which may open above the
    first line or close below the last. SyncTeX names a picture by any of them."""
    drawn: set[int] = set()
    first, depth = min(lines, default=0), 0
    for number in sorted(lines):
        code = strip_comment(lines[number])
        if any(m.group(1) is None for m in IMAGE_RE.finditer(code)):
            drawn.add(number)
        for m in PICTURE_ENV_RE.finditer(code):
            if m.group(1) == "end":
                drawn.update(range(first, number + 1))
                depth = max(depth - 1, 0)
            elif depth == 0:
                first, depth = number, 1
            else:
                depth += 1
    return drawn | (set(range(first, max(lines) + 1)) if depth else set())


def reads_files(lines: Sequence[str]) -> bool:
    """Whether a file's lines read another file (READS_FILE_RE) outside comments: a manuscript whose main file reads
    none is one file."""
    return any(READS_FILE_RE.search(strip_comment(line)) for line in lines)


def prints_nothing(lines: Sequence[str], lo: int, hi: int) -> bool:
    """Whether lines lo..hi (1-based, inclusive) print nothing by themselves: they read a file, break the page or end the
    document, or are blank. TeX may well be reading one when it puts a page out, and what SyncTeX then names it for is
    written elsewhere."""
    return not "".join(_NO_PRINT_RE.sub("", strip_comment(line)) for line in lines[max(0, lo - 1) : hi]).strip()


def input_spans(lines: Sequence[str], synctex: tuple[int, int]) -> list[tuple[int, int]]:
    """The lines (1-based, inclusive spans) whose \\input files may hold what SyncTeX's range printed without words of
    its own (prints_no_word): the preamble of a file with a document body, down to its \\begin{document} line, where a
    file defining the title, the authors or an abstract macro is read for \\maketitle to print, and SyncTeX's range
    with the environments around it, up to INPUTS_SPANS_ENVS as the range ladder climbs, where an externalized
    picture's file is read inside its tikzpicture.

    An \\input elsewhere in the body prints its own words, which SyncTeX names in that file, so it is not read: a
    chapter that repeats a title in a sentence is no place for the title's pin."""
    spans = env_spans(lines)
    out: list[tuple[int, int]] = []
    body = document_body(lines, spans)
    if body is not None and body[0] > 1:
        out.append((1, body[0] - 1))
    lo, hi = synctex
    around = sorted(
        ((a, b) for a, b, name in spans if a <= lo and hi <= b and name != "document"), key=lambda s: s[1] - s[0]
    )[:INPUTS_SPANS_ENVS]
    out.append((min(lo, around[-1][0]), max(hi, around[-1][1])) if around else (lo, hi))
    return out


def input_names(lines: Sequence[str], spans: Sequence[tuple[int, int]]) -> list[tuple[str, ...]]:
    """The files \\input{name} and \\include{name} on the lines of spans (1-based, inclusive) read, in source order and
    each once, as the names TeX tries in turn: name.tex, then name, for \\input of a name without the .tex suffix;
    name.tex for \\include; the name as written when it ends in .tex. Names are relative to the folder TeX runs in.

    What TeX does not read reads nothing: a comment, an \\iffalse branch, a comment or filecontents environment
    (text_candidate_lines), the command's name written with \\string or \\noexpand. TeX's own \\input name without
    braces, \\import and \\subfile are not read."""
    found: dict[tuple[str, ...], None] = {}
    for names in input_names_by_line(lines, spans).values():
        for tried in names:
            found.setdefault(tried)
    return list(found)


def input_names_by_line(lines: Sequence[str], spans: Sequence[tuple[int, int]]) -> dict[int, list[tuple[str, ...]]]:
    """input_names for each line of spans (1-based, inclusive) that reads a file, keyed by its line number in source
    order, each line's names once: the file is scanned once, however many lines read files."""
    wanted = {n for lo, hi in spans for n in range(lo, hi + 1)}
    by_line: dict[int, list[tuple[str, ...]]] = {}
    for index, _code, original in text_candidate_lines(lines):
        if index + 1 not in wanted:
            continue
        found: dict[tuple[str, ...], None] = {}
        for m in INPUT_RE.finditer(strip_comment(original)):
            written, command, name = m.group(1), m.group(2), m.group(3)
            if written is not None:
                continue
            if name.endswith(".tex"):
                names: tuple[str, ...] = (name,)
            elif command == "include":
                names = (name + ".tex",)
            else:
                names = (name + ".tex", name)
            found.setdefault(names)
        if found:
            by_line[index + 1] = list(found)
    return by_line


@dataclass(frozen=True)
class InOtherFile:
    """The pick is traced, the text path's answer in the index-th of the other files weighed (other_file)."""

    index: int
    traced: Traced


@dataclass(frozen=True)
class Weighed:
    """A file the drag's words are weighed in for other_file: its lines, the words weighed there (TokenWeights), and
    the text path's answer there (trace_range without SyncTeX), None when the words do not place it."""

    lines: Sequence[str]
    tw: TokenWeights
    traced: Traced | None


def _place_lines(lines: Sequence[str], fold: bool) -> list[str]:
    """Each line's code as the text path reads it (text_candidate_lines) without the keys and files of reference and
    file commands (keyless) and without command names (COMMAND_RE), "" for a line TeX skips, in lower case when fold:
    a label key that spells the words, or \\input when the words are "input", is no place for them."""
    places = [""] * len(lines)
    for index, code, _original in text_candidate_lines(lines):
        place = COMMAND_RE.sub(" ", keyless(code))
        places[index] = place.lower() if fold else place
    return places


def _own_share(answer: Weighed, names: Collection[str], fold: bool) -> float:
    """The share of the drag's weighed words that the raw lines of a file's answer hold outside the definitions of the
    macros names, each line read as a place of words is (_place_lines, fold with it)."""
    if answer.traced is None:
        return 0.0
    codes = read_codes(answer.lines)
    defining = {n for macro in macros_of(codes) if macro.name in names for n in range(macro.lo, macro.hi + 1)}
    rows = range(answer.traced.raw_lo, answer.traced.raw_hi + 1)
    text = COMMAND_RE.sub(" ", " ".join(keyless(codes[n - 1]) for n in rows if n not in defining))
    tw = [(t.lower(), w) for t, w in answer.tw] if fold else answer.tw
    return score_range(tw, [text.lower() if fold else text], 1, 1)


def other_file(
    here: Traced,
    home: Sequence[str],
    synctex: tuple[int, int],
    there: Sequence[Weighed],
    text: str,
    names: Collection[str] = (),
) -> Traced | InOtherFile:
    """The answer for a SyncTeX range that prints no word of its own (prints_no_word) or calls a macro whose text is
    picked at its definition (MacroCalls.kept): here, the answer in SyncTeX's file, whose lines are home, as it is or
    with the split warning, or the answer in one of the files read where that range lies (input_names over
    input_spans), each in there. text is the region's printed text, names the macros whose text is the calling line's
    (MacroCalls.names).

    An answer there counts when it is not weak, nor would be without the definitions of names (_own_share): what
    such a macro prints is the calling line's, and an equation of symbols from a macro file is no edit of that file,
    while a row written right below the definition of a unit it prints is a row. The best of them is the pick when
    its score beats here's and every other file's by SPLIT_MARGIN or more, and no other place holds its words about
    as well (text_rival, with its weights, over each line's code without reference keys, so a label key that spells
    them is none): no line of another file read there, whatever its own answer - a file that writes the words twice
    weighs them as common and may answer nothing - and no line of home outside SyncTeX's range. When text holds a
    word printed in capitals, places are sought in any case: a class that prints the title in capitals prints a
    title written in lower case as well, whatever spelling the chosen file's weights gave the word. here is then
    SyncTeX's line holding none of the words, or a sentence holding fewer of them. Short of that, the words are
    about as much in two places, and the answer does not move: a text answer here - a sentence that repeats a title
    its preamble input defines - names its first line and SyncTeX's as split, unless it has a split already or holds
    SyncTeX's line; SyncTeX's weak answer keeps its warning."""
    # A word printed in capitals (amsart's title) may be written in any case, so its places are sought in any case.
    fold = any(m.group().isupper() for m in TOKEN_RE.finditer(text))
    sure = sorted(
        (
            (w.traced.score, i, w)
            for i, w in enumerate(there)
            if w.traced is not None
            and w.traced.score is not None
            and not w.traced.weak
            and (not names or _own_share(w, names, fold) >= WEAK_SCORE)
        ),
        key=lambda s: -s[0],
    )
    if not sure:
        return here
    best, index, chosen = sure[0]
    assert chosen.traced is not None
    mine = here.score or 0.0
    tw = [(t.lower(), w) for t, w in chosen.tw] if fold else chosen.tw
    if (
        best - mine >= SPLIT_MARGIN
        and all(best - score >= SPLIT_MARGIN for score, _i, _w in sure[1:])
        and text_rival(tw, _place_lines(home, fold), synctex, best) is None
        and all(
            text_rival(tw, _place_lines(w.lines, fold), (0, 0), best) is None for i, w in enumerate(there) if i != index
        )
    ):
        return InOtherFile(index, chosen.traced)
    if (
        here.via == "text"
        and not here.weak
        and here.split is None
        and best > mine - SPLIT_MARGIN
        and not here.lo <= synctex[0] <= here.hi
    ):
        return replace(here, split=(here.raw_lo, synctex[0]))
    return here
