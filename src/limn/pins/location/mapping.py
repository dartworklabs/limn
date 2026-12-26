"""Where a selection lands in the manuscript - the pure half of Limn's position rules.

Everything here takes lines of text, numbers and path strings and returns values: no files, clock, subprocess, HTTP
or module state (coding rule R1, docs/handbook/code-style-roadmap.md). That includes finding a stored pin's file
under a moved manuscript (pin_rel_path), whose existence checks come in as a callback. The effectful half - running
SyncTeX and pdftotext, reading .tex files, the token-weight cache, re-syncing stored pins, resolving paths - is in
pins/location and limn/pins/location/lookup.py. Both call into this module; stored pin rules also use limn.pins.location.position. The rules
themselves are described in docs/handbook/domain.md.
"""

import re
from bisect import bisect_right
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from difflib import SequenceMatcher
from typing import Any, Literal, TypeAlias, get_args

from limn.platform.paragraph_parts import holds_paragraphs
from limn.platform.text import flat as flat, truncate_quote as truncate_quote
from limn.platform.values import is_int

FLOAT_KINDS = ("figure", "table", "algorithm")


ENV_TOK_RE = re.compile(r"\\(begin|end)\{([^{}]+)\}")
# A word token worth weighting: a Hangul word of 2+ syllables, a Latin word of 4+ letters, or a decimal number.
TOKEN_RE = re.compile(r"[가-힣]{2,}|[A-Za-z]{4,}|\d+\.\d+")
# A number as a table prints it, and what held_share reads of a drag's text: such a number, or three letters or more.
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
_HELD_RE = re.compile(_NUMBER_RE.pattern + r"|[^\W\d_]{3,}")
# A LaTeX command's name (\item, \textbf, \nrfbox): it prints no word, so a line's words are read without it.
COMMAND_RE = re.compile(r"\\[A-Za-z@]+")

# A word token of the selected text and its rarity weight (features.pins.location.source.TokenCache.weights()).
TokenWeights: TypeAlias = Sequence[tuple[str, float]]
# One rung of the range ladder: level, lo, hi, label, n, snippet, and env/merged when present (compute_levels()).
Level: TypeAlias = dict[str, Any]
# What block expansion found around a selection (expand_block()): a float environment (FLOAT_KINDS), another listed
# environment, the paragraph - or nothing, for an empty file. compute_levels() answers it as the pick's `kind`.
BlockKind: TypeAlias = Literal["float", "block", "paragraph", "none"]


# ---------------------------------------------------------------- Line text


def norm(line: str) -> str:
    """The line with runs of whitespace collapsed to one space and the ends trimmed - the form anchors compare."""
    return " ".join(line.split())


def is_comment(line: str, marker: str = "%") -> bool:
    """True for a whole-line comment: the first non-blank character is marker (a LaTeX % by default)."""
    return line.lstrip().startswith(marker)


def comment_marker(path: str) -> str:
    """The whole-line comment prefix to skip when anchoring a source range. A paragraph of a HWP or Word document is
    never a comment, so for those it is a line end, which no line begins with."""
    if holds_paragraphs(path):
        return "\n"
    if path.lower().endswith(".typ"):
        return "//"
    return "#" if path.lower().endswith(".py") else "%"


def strip_comment(line: str) -> str:
    """The line without its trailing LaTeX comment. A \\% is printed and stays; the % after a \\\\, which ends a row or a
    line, starts a comment."""
    return re.sub(r"(?<!\\)((?:\\\\)*)%.*", r"\1", line) if "%" in line else line


# ---------------------------------------------------------------- Reverse mapping: picking lines


# Lines of a file farther apart than this, as SyncTeX names them for one box, are two places of it (densest, reaching).
LINE_GAP = 30


def densest(values: list[int], gap: int = LINE_GAP) -> list[int]:
    """Breaks at large gaps and keeps only the densest cluster.

    synctex returns the node *closest* to the query coordinate, so even a point inside the selection
    rectangle can pull in a line from an adjacent float (observed: selecting a single table returned a
    range spanning 740-801)."""
    if not values:
        return values
    groups = [[values[0]]]
    for v in values[1:]:
        if v - groups[-1][-1] <= gap:
            groups[-1].append(v)
        else:
            groups.append([v])
    return max(groups, key=len)


def synctex_range(hits: Sequence[tuple[str, int]]) -> tuple[str, int, int] | None:
    """Choose the file hit by the most sampled PDF points and its densest cluster of source lines.

    None means no point mapped to a source. Callers sample points and run SyncTeX; this function only
    judges its answers. Of files hit by as many points the one hit first, in the order of hits, is chosen: the same
    points get the same file in every run.
    """
    if not hits:
        return None
    best = max(
        dict.fromkeys(file for file, _ in hits), key=lambda file: sum(1 for hit_file, _ in hits if hit_file == file)
    )
    lines = densest(sorted(line for file, line in hits if file == best))
    return best, lines[0], lines[-1]


def reaching(lo: int, hi: int, named: Collection[int]) -> tuple[int, int]:
    """The range lo..hi of a drag's points (synctex_range) with the lines named for what the box prints that stand near
    it, within LINE_GAP of it or of one another. The points of a box can miss the one row of a paragraph or an item at
    its edge, which a word there names (source.named_lines). A line farther off is another place of the page - the
    other column, a footnote - and one range cannot hold both."""
    for line in sorted((k for k in named if k < lo), reverse=True):
        lo = line if lo - line <= LINE_GAP else lo
    for line in sorted(k for k in named if k > hi):
        hi = line if line - hi <= LINE_GAP else hi
    return lo, hi


@dataclass(frozen=True)
class Carried:
    """Where a range of the lines a build read stands in the file now (carry_range): lo..hi, 1-based and inclusive,
    from the first to the last of its lines still there. whole: every line of the range is there and they are still
    next to one another, so lo..hi holds exactly the text the range held."""

    lo: int
    hi: int
    whole: bool


def carry_range(built: Sequence[str], now: Sequence[str], lo: int, hi: int) -> Carried | None:
    """Carry lines lo..hi (1-based, inclusive) of built - a file as a build read it - over to now, the same file as it
    is today, or None when that text no longer stands there.

    SyncTeX numbers the lines of the source its build read. Used on a file edited since, the numbers name whatever
    moved into their place (observed: five lines added above a paragraph put its pin on the two paragraphs before it).
    The two line lists are compared as a line diff: a line of built survives when the diff pairs it with an equal line of
    now, in order, so a repeated line is followed to its own twin. The answer spans the surviving lines of the range,
    first to last. None when the range names no line of built (lo..hi is cut to 1..len(built) first) or when no line
    with text survives: a blank line left behind is not the text that was dragged.

    The lines the two files share at their start and end are paired directly; only the stretch between is handed to
    difflib, whose shortcut for lines repeated all over a long file can miss a pairing but never invents one - a miss
    reads as a line that did not survive."""
    lo, hi = max(1, lo), min(hi, len(built))
    if lo > hi:
        return None
    head, tail = _shared_ends(built, now)
    mid_end = len(built) - tail  # built[head:mid_end] is the stretch the two files do not plainly share
    shift = len(now) - len(built)
    between = _paired_between(built, now, head, tail) if lo - 1 < mid_end and hi > head else {}
    places: list[int] = []
    text = False
    for i in range(lo - 1, hi):
        j = i if i < head else i + shift if i >= mid_end else between.get(i)
        if j is None:
            continue
        places.append(j)
        text = text or bool(built[i].strip())
    if not text:
        return None
    first, last = places[0] + 1, places[-1] + 1
    return Carried(first, last, len(places) == hi - lo + 1 and last - first == hi - lo)


def _shared_ends(built: Sequence[str], now: Sequence[str]) -> tuple[int, int]:
    """How many lines built and now share at their start and, of what is left, at their end."""
    head = 0
    limit = min(len(built), len(now))
    while head < limit and built[head] == now[head]:
        head += 1
    tail = 0
    while tail < limit - head and built[len(built) - 1 - tail] == now[len(now) - 1 - tail]:
        tail += 1
    return head, tail


def _paired_between(built: Sequence[str], now: Sequence[str], head: int, tail: int) -> dict[int, int]:
    """The line diff of the stretch between the shared ends (_shared_ends): for each line of built there (0-based) that
    the diff pairs with an equal line of now, that line's 0-based index in now."""
    paired: dict[int, int] = {}
    matcher = SequenceMatcher(None, built[head : len(built) - tail], now[head : len(now) - tail])
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            paired[head + a + k] = head + b + k
    return paired


def paired_lines(built: Sequence[str], now: Sequence[str]) -> list[int | None]:
    """For every line of built - a file as a build read it - the 0-based index of the line of now, the same file as it
    is today, that the line diff pairs it with, or None for a line that did not survive. The pairing is carry_range's:
    the lines the two files share at their start and end pair directly, the stretch between through difflib."""
    head, tail = _shared_ends(built, now)
    mid_end = len(built) - tail
    shift = len(now) - len(built)
    between = _paired_between(built, now, head, tail)
    return [i if i < head else i + shift if i >= mid_end else between.get(i) for i in range(len(built))]


# The most line comparisons pair_stretches spends on one stretch: lines of built times lines of now.
STRETCH_CELLS = 250_000


def pair_stretches(built: Sequence[str], now: Sequence[str], pairs: Sequence[int | None]) -> list[int | None]:
    """pairs (paired_lines(built, now)) with each run of unpaired lines of built paired again with the run of now
    between the same two pairs. difflib over a whole file leaves a line the file holds often (\\end{equation}, a blank
    line) unpaired unless a match runs through it; within the run it is compared like any line. A run larger than
    STRETCH_CELLS comparisons is left as it was."""
    out = list(pairs)
    i = 0
    while i < len(out):
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < len(out) and out[j] is None:
            j += 1
        left = out[i - 1] if i > 0 else None
        right = out[j] if j < len(out) else None
        start, stop = 0 if left is None else left + 1, len(now) if right is None else right
        if 0 < (j - i) * (stop - start) <= STRETCH_CELLS:
            matcher = SequenceMatcher(None, built[i:j], now[start:stop], autojunk=False)
            for a, b, size in matcher.get_matching_blocks():
                for k in range(size):
                    out[i + a + k] = start + b + k
        i = j
    return out


CONTROL_TOKEN_RE = re.compile(r"\\(?:[A-Za-z@]+|.)|%")
# TeX, e-TeX and common engine primitives that open a conditional. \iff and \ifthenelse are macros.
CONDITIONALS = frozenset(
    [
        r"\if",
        r"\ifx",
        r"\ifcat",
        r"\ifnum",
        r"\ifdim",
        r"\ifodd",
        r"\ifvmode",
        r"\ifhmode",
        r"\ifmmode",
        r"\ifinner",
        r"\ifvoid",
        r"\ifhbox",
        r"\ifvbox",
        r"\ifeof",
        r"\iftrue",
        r"\iffalse",
        r"\ifcase",
        r"\ifdefined",
        r"\ifcsname",
        r"\iffontchar",
        r"\ifincsname",
        r"\ifpdfprimitive",
        r"\ifpdfabsnum",
        r"\ifpdfabsdim",
        r"\ifprimitive",
        r"\ifabsnum",
        r"\ifabsdim",
        r"\ifcondition",
    ]
)
OPAQUE_ENVS = frozenset({"comment", "filecontents", "filecontents*"})
# A file writer opens only from a directive at the head of its line, where group braces and commands may precede it.
# A comment opener also executes anywhere else on its line outside the arguments and options opened there
# (\vspace{1em}\begin{comment}). Inside one it is printed or defined but not run: \texttt{\detokenize{\begin{comment}}},
# \newcommand{\x}[1][\begin{comment}]{#1}, \def\x#1{\begin{comment}}. A brace or bracket opens an argument or option only
# right after a command or an argument that just closed, or as the body after a \def's parameter text; elsewhere it is a
# group or text, as in {\em ...} or $[0,1)$.
OPAQUE_DIRECTIVE_RE = re.compile(
    r"(?:[\s{}]|\\(?:begingroup|endgroup|bgroup|egroup|relax)(?![A-Za-z@]))*\\begin\{(?:filecontents\*?|comment)\}"
)
# The braces and brackets a line with a comment opener opens and closes before it (_LineArguments).
GROUP_MARK_RE = re.compile(r"[][{}]")
# Primitives whose parameter text ends at the first brace, which opens the body they store and do not run.
DEFINERS = frozenset({r"\def", r"\gdef", r"\edef", r"\xdef"})


def _after_literal(line: str, token: re.Match[str]) -> int:
    """The cursor after a visible control word, including any literal argument that must not be scanned."""
    pos = token.end()
    if token[0] == r"\verb":
        pos += line.startswith("*", pos)
        while pos < len(line) and line[pos].isspace():
            pos += 1
        close = line.find(line[pos : pos + 1], pos + 1)
        return len(line) if close < 0 else close + 1
    if token[0] in (r"\url", r"\nolinkurl", r"\path", r"\href", r"\string") and (
        literal := LITERAL_ARG_RE.match(line, token.start())
    ):
        return literal.end()
    return pos


def _candidate_code(line: str) -> str:
    if "%" not in line:
        return line
    if "\\" not in line:
        return line.partition("%")[0]
    pos = 0
    while token := CONTROL_TOKEN_RE.search(line, pos):
        if token[0] == "%":
            return line[: token.start()]
        pos = _after_literal(line, token)
    return line


@dataclass
class _ControlOperands:
    """Unexpanded operands of a visible ifx, ifdefined or newif, which may continue on the next line."""

    remaining: int
    declare: bool = False
    skip_space: bool = True

    def read(self, line: str, pos: int, known: set[str]) -> int:
        """Consume control sequences and character tokens; a control word absorbs its following spaces."""
        while self.remaining and pos < len(line):
            char = line[pos]
            if char == "%":
                return len(line)
            if char.isspace():
                pos += 1
                if self.skip_space:
                    continue
                self.skip_space = True
            elif char == "\\" and (token := CONTROL_TOKEN_RE.match(line, pos)):
                pos = token.end()
                self.skip_space = token[0][1].isalpha() or token[0][1] == "@"
                if self.declare and token[0].startswith(r"\if"):
                    known.add(token[0])
            else:
                pos += 1
                self.skip_space = False
            self.remaining -= 1
        if self.remaining and not self.skip_space:
            self.remaining -= 1  # The line end after a character token supplies one space.
            self.skip_space = True
        return pos


@dataclass
class _LineArguments:
    """The braces and brackets open on a line with a comment opener, each marked by whether it opened an argument or
    option, read up to the opener."""

    braces: list[bool] = field(default_factory=list)
    brackets: list[bool] = field(default_factory=list)
    command_end: int = -1
    body: int = -1  # the brace depth where a \def-family command waits for the brace of its body, -1 for none

    def read(self, line: str, start: int, end: int) -> None:
        """Push and pop the braces and brackets of line[start:end], which holds no backslash, so each is a real one (\\{
        and \\[ are control tokens). One opens an argument or option right after the last command, spaces between, or
        right after a closing brace or bracket; the first brace after a \\def's parameter text, at the \\def's own depth,
        opens its body (a \\def named in an argument that closes, \\texttt{\\def}, waits for none). Elsewhere it opens a
        group or is text. A closer with none of its kind open on the line ends a group from a line above or is text, as in
        (0,1]: it closes nothing here."""
        for mark in GROUP_MARK_RE.finditer(line, start, end):
            char = mark[0]
            if char in "{[":
                head = mark.start()
                while head > 0 and line[head - 1] in " \t":
                    head -= 1
                argument = head == self.command_end or (head > 0 and line[head - 1] in "}]")
                if char == "{":
                    self.braces.append(argument or self.body == len(self.braces))
                    self.body = -1
                else:
                    self.brackets.append(argument)
            elif stack := self.braces if char == "}" else self.brackets:
                stack.pop()
                if len(self.braces) < self.body:
                    self.body = -1

    def command(self, token: re.Match[str]) -> None:
        """Note the control token that follows what was read."""
        self.command_end = token.end()
        if token[0] in DEFINERS:
            self.body = len(self.braces)

    def inside(self) -> bool:
        """Whether an argument or option is open."""
        return any(self.braces) or any(self.brackets)


@dataclass
class _TextExclusion:
    """A half-open source interval. An unfinished conditional or comment has no confirmed end."""

    start: tuple[int, int]
    end: tuple[int, int] | None = None


def _text_exclusions(lines: Sequence[str]) -> tuple[list[_TextExclusion], set[int], int]:
    """Find skipped regions in source order, verbatim lines and the number of input lines read."""
    excluded: list[_TextExclusion] = []
    verbatim: set[int] = set()
    known = set(CONDITIONALS)
    conditions: list[_TextExclusion | None] = []
    hidden_depth = env_depth = 0
    operands: _ControlOperands | None = None
    literal_env = ""
    for row, line in enumerate(lines):
        if literal_env:
            closing = rf"\end{{{literal_env}}}"
            if literal_env in OPAQUE_ENVS:
                closed = (
                    line.partition("%")[0].strip() == closing
                    if literal_env == "comment"
                    else line.lstrip().startswith(closing)
                )
                if closed:
                    excluded[-1].end = (row, len(line))
                    literal_env = ""
            else:
                verbatim.add(row)
                if line.lstrip().startswith(closing):
                    literal_env = ""
            continue

        if operands is None and "\\" not in line:
            continue
        first = len(line) - len(line.lstrip())
        if operands is not None and first == len(line):
            operands.remaining -= 1  # A blank input line contributes the control token \par.
            operands.skip_space = True
            if not operands.remaining:
                operands = None
            continue
        if line.startswith("%", first):
            continue
        commented = r"\begin{comment}" in line
        directive = OPAQUE_DIRECTIVE_RE.match(line) if commented or r"\begin{filecontents" in line else None
        resumed = False
        pos = 0
        arguments = _LineArguments()
        while pos < len(line):
            if operands is not None:
                pos = operands.read(line, pos, known)
                if operands.remaining:
                    break
                operands = None
            token = CONTROL_TOKEN_RE.search(line, pos)
            if not token or token[0] == "%":
                break
            if commented and not hidden_depth:
                arguments.read(line, pos, token.start())
                arguments.command(token)
            name = token[0]
            pos = token.end()
            if not hidden_depth:
                pos = _after_literal(line, token)
                if pos > token.end():
                    continue
            if name == r"\newif" and not hidden_depth:
                operands = _ControlOperands(1, declare=True)
            elif name in known or name.startswith(r"\if@"):
                skip = None
                if name == r"\iffalse" and not hidden_depth and (token.start() == first or resumed):
                    skip = _TextExclusion((row, token.start()))
                    excluded.append(skip)
                    hidden_depth = len(conditions) + 1
                conditions.append(skip)
                if not hidden_depth and name in (r"\ifdefined", r"\ifx"):
                    operands = _ControlOperands(2 if name == r"\ifx" else 1)
            elif name in (r"\fi", r"\else") and conditions:
                if hidden_depth == len(conditions):
                    excluded[-1].end = (row, token.end())
                    hidden_depth = 0
                    resumed = True
                if name == r"\fi":
                    conditions.pop()
            elif hidden_depth:
                continue
            elif name == r"\endinput" and not conditions and not env_depth and (token.start() == first or resumed):
                excluded.append(_TextExclusion((row, token.start()), (row, token.end())))
                return excluded, verbatim, row + 1
            elif name in (r"\begin", r"\end") and (env := ENV_TOK_RE.match(line, token.start())):
                env_name = env[2]
                if name == r"\end":
                    if env_name not in OPAQUE_ENVS:
                        env_depth = max(0, env_depth - 1)
                elif env_name in OPAQUE_ENVS:
                    at_head = directive is not None and directive.end() == env.end()
                    if not at_head and (env_name != "comment" or arguments.inside()):
                        continue
                    literal_env = env_name
                    excluded.append(_TextExclusion((row, token.start())))
                    break
                elif env_name in VERBATIM_ENVS:
                    verbatim.add(row)
                    if line.find(rf"\end{{{env_name}}}", env.end()) < 0:
                        literal_env = env_name
                    break
                else:
                    env_depth += 1

    # An else may have resumed visible text before EOF without a matching fi confirming that exclusion.
    for skip in conditions:
        if skip is not None:
            skip.end = None
    return excluded, verbatim, len(lines)


def text_candidate_lines(lines: Sequence[str]) -> Iterator[tuple[int, str, str]]:
    """Yield (zero-based index, candidate code, eligible original including its comment), in source order."""
    excluded, verbatim, count = _text_exclusions(lines)
    cuts: dict[int, list[tuple[int, int]]] = {}
    for region in excluded:
        if region.end is None:
            continue
        first, start = region.start
        last, end = region.end
        for row in range(first, last + 1):
            cuts.setdefault(row, []).append((start if row == first else 0, end if row == last else len(lines[row])))
    for row in range(count):
        line = lines[row]
        if row in cuts:
            pos = 0
            pieces: list[str] = []
            for start, end in cuts[row]:
                pieces.append(line[pos:start])
                pos = end
            pieces.append(line[pos:])
            line = " ".join(piece for piece in pieces if piece)
        code = line if row in verbatim else _candidate_code(line)
        if row not in cuts or line.strip():
            yield row, code, line


def score_range(
    tw: TokenWeights,
    lines: Sequence[str],
    lo: int,
    hi: int,
    *,
    include_neighbors: bool = True,
    whole_words: bool = False,
) -> float:
    """Score the share of the drag's weighted words in the range, normally including one line on each side. A word
    counts wherever its letters appear, or with whole_words only as a word of its own (_holds_word): the re-sync,
    choosing among places by an old quote, must not take heat for wheat."""
    if not tw:
        return 0.0
    slack = int(include_neighbors)
    blob = " ".join(lines[max(0, lo - 1 - slack) : hi + slack])
    held = sum(w for t, w in tw if (_holds_word(t, blob) if whole_words else t in blob))
    return held / sum(w for _, w in tw)


def one_word_will_do(tw: TokenWeights, lines: Sequence[str], near: int | None) -> bool:
    """Whether one word may place a drag: SyncTeX named a line that prints no word of its own (near, prints_no_word; it
    names a word of the title by \\maketitle or \\end{frontmatter}), and the word is on exactly one line of the file and
    there neither in a command's name nor in a key (keyless). A \\begin line does not count: it prints nothing that is
    written elsewhere, but TeX often reads one when it puts a page out, and SyncTeX then names a table of another file by
    it. A line of text is an answer to weigh, and a word found there or not says too little to overrule it, so a drag on
    the wrong file keeps its warning."""
    if len(tw) != 1 or near is None or not 0 < near <= len(lines) or not prints_no_word(lines, near, near):
        return False
    if "\\begin{" in strip_comment(lines[near - 1]):
        return False
    word = tw[0][0]
    holding = [line for line in lines if word in line]
    return len(holding) == 1 and word in COMMAND_RE.sub(" ", keyless(holding[0]))


def by_text(tw: TokenWeights, lines: Sequence[str], near: int | None = None) -> tuple[int, int, float] | None:
    """Recovers source lines from the rendered text's word tokens.

    This is the path used when SyncTeX stays silent or points somewhere wrong on a table/equation region.
    Korean word tokens survive almost untouched by markup (e.g. `타겟--소스 $i$ 간 코사인 거리`), so they
    remain in the source text as-is. One word is enough only where one_word_will_do says so."""
    if len(tw) < 2 and not one_word_will_do(tw, lines, near):
        return None
    scores = [sum(w for t, w in tw if t in ln) for ln in lines]
    if max(scores, default=0) <= 0:
        return None
    peak = max(range(len(scores)), key=lambda i: (scores[i], -abs(i + 1 - (near or i + 1))))
    lo = hi = peak
    while lo > 0 and scores[lo - 1] > 0:
        lo -= 1
    while hi < len(scores) - 1 and scores[hi + 1] > 0:
        hi += 1
    return lo + 1, hi + 1, score_range(tw, lines, lo + 1, hi + 1)


# What bounds a Latin word: Latin letters and digits, ASCII or fullwidth (Sensor2, Sensor２ are identifiers).
_LATIN_BOUND = "A-Za-z0-9\uff10-\uff19\uff21-\uff3a\uff41-\uff5a"


def _holds_word(token: str, text: str) -> bool:
    """Whether text holds token as a word of its own: a Latin word not inside a longer Latin word or identifier (Amber
    in Ambergris, Vole in Voles, Sensor in Sensor2), any other token not inside a Latin word. A Korean word may carry
    its particle (거리는) and follow a digit (3차원), so only Latin letters bound it."""
    bound = _LATIN_BOUND if token.isascii() and token.isalpha() else "A-Za-z"
    return re.search(f"(?<![{bound}])" + re.escape(token) + f"(?![{bound}])", text) is not None


def text_rival(tw: TokenWeights, lines: Sequence[str], chosen: tuple[int, int], score: float) -> int | None:
    """The first line (1-based) of another place in lines that holds the drag's weighed words about as well as the
    answer, or None. chosen is the answer's lines, every line its range takes in, and score the answer's score.

    A place is a run of lines outside chosen that each hold a weighed word as a word of its own (_holds_word), as
    by_text grows its answer; a run that reaches into chosen is cut where chosen starts and ends, so a heading right
    below the answer's heading is a place of its own. It is about as good when its score, one line on each side outside
    chosen included as score_range measures, is less than SPLIT_MARGIN below score. Of several, the best scoring and
    then the first. Words inside longer words (Ambergris Voles) make no place: the warning would doubt a right answer on
    a coincidence of letters. by_text breaks a tie by nearness to SyncTeX's line, which says little when that line
    holds none of the words (\\maketitle): a name repeated in a sentence is then as good a place as the \\author
    line."""
    if not tw:
        return None
    total = sum(w for _, w in tw)

    def outside(number: int) -> bool:
        """Whether line number (1-based) lies outside chosen."""
        return number < chosen[0] or number > chosen[1]

    held = [outside(n) and any(_holds_word(t, ln) for t, _ in tw) for n, ln in enumerate(lines, 1)]
    best: tuple[float, int] | None = None
    start = 0
    while start < len(held):
        if not held[start]:
            start += 1
            continue
        end = start
        while end + 1 < len(held) and held[end + 1]:
            end += 1
        lo, hi = start + 1, end + 1
        blob = " ".join(lines[n - 1] for n in range(max(1, lo - 1), min(len(lines), hi + 1) + 1) if outside(n))
        found = sum(w for t, w in tw if _holds_word(t, blob)) / total
        if score - found < SPLIT_MARGIN and (best is None or found > best[0]):
            best = (found, lo)
        start = end + 1
    return None if best is None else best[1]


# ---------------------------------------------------------------- A pin's mark: boxes on the PDF

# One box on the PDF: (page, x, y, w, h) in PDF points from the page's top left, as SyncTeX's forward search gives it.
Box: TypeAlias = tuple[int, float, float, float, float]

# One piece of a pin's mark: the page (1-based) and that piece's box as fractions of the page, (x, y, w, h) from its
# top left - what limn.pins.location.source.boxes_for_range answers and mark_wire puts on the wire.
MarkPiece: TypeAlias = tuple[int, tuple[float, float, float, float]]

# Reads one range of a file as it is today back into the lines a build read: (lo, hi) -> that build's line range, or
# None when the range no longer stands there whole (built_range). A caller bound to one file holds one of these
# (built_ranges), because it is what a mark's answer is a function of and so what a listing keys that answer by
# (limn.builds.artifacts.RangeBoxCache).
BuiltRange: TypeAlias = Callable[[int, int], tuple[int, int] | None]

# The most boxes a pin's mark is drawn with. A range that merges into more pieces than this is scattered over the
# document (a float's lines and its text far apart); one mark of many bits says less than none.
BOX_LIMIT = 8

# The most pieces the mark of a range that is one whole environment (a float) may have. Measured over 12 floats of a
# real manuscript with the range's own \\begin and \\end lines not asked (source.environment_delimiters), every float
# needs exactly one piece; two still admits a float split across a page break (structurally possible, not observed)
# and refuses scatter. The wider BOX_LIMIT never fired there: the two worst floats came within one piece of it while
# still answering a mark of 6 junk pieces and 1 real one, so 8 did not protect against the defect the rule removes.
ENV_BOX_LIMIT = 2

# The most lines of a range the forward pass asks SyncTeX about; a longer range gets no mark. The cost is one process
# per line and grows with the document: measured on a 35-page document, one call is 13 ms, a 5-line paragraph 64 ms and
# 40 lines 513 ms. A pick sits on the drag's critical path, so a 100-line float environment would stall it for over a
# second, and the drawn rectangle it falls back to is the answer the pin had before marks followed the range.
FORWARD_LINES_MAX = 40

# A box at least this tall, as a share of the page height, is the page or column body, not a line of text.
# Measured: the page body box is 65% of the page height and the tallest float box is 26.3% (a 221.67 pt graphic; four
# more figures sit at 20.6-24.0%), so 0.45 lies about 19 percentage points above the tallest float and 20 below the
# body box - the room either side of it. Raising it toward the body box's share risks letting a body box in; lowering
# it toward the tallest float's drops graphics. At the old 0.25 the 26.3% graphic was dropped and its pin's mark
# covered its caption alone.
BODY_HEIGHT_SHARE = 0.45
# With a single line there is no blank between lines to measure; the padding is this share of the line's height.
_LONE_LINE_PAD_SHARE = 0.175


def line_boxes(rows: Sequence[Box], page_h: float) -> list[Box]:
    """The boxes of rows that are lines of text, without the boxes that are the page or a column body.

    SyncTeX answers a line like \\end{document} or \\begin{table} with the boxes of the page body and of each column
    body it sits in (measured on an A4 two-column 10 pt article: 467 pt wide and 548 pt tall for the page body, and
    229 pt wide and 548 pt tall for each column body, on a 595 x 842 pt page). A mark drawn from one would cover a
    column or the page. Height alone tells them from text: a body text line is 8.86 pt high, 1.05% of the page height,
    and a body box is 65%, two orders of magnitude apart, so a box at least BODY_HEIGHT_SHARE of page_h high is dropped. Width cannot
    be the test: a column body is only 38% of the page width, so a width gate lets it through. Nor is the test a
    comparison among the range's own boxes: a table's cells differ wildly in size, so such a comparison drops real
    cells or keeps the body. The trade-off: a float box taller than BODY_HEIGHT_SHARE of the page is dropped too, and a
    pin on it falls back to the dragged rectangle, which the spec allows for floats. A box as wide as the page but short
    (a rule, a full-width one-line float) is ink of the range and stays, so the page width is not asked for.

    A box of no size is dropped at the other end, because it is ink of nothing. SyncTeX answers some lines with such
    boxes - measured on a deployed manuscript, 4 of the 34 boxes of one paragraph line had a zero width or height, one
    of them 35.4 pt wide and 0 pt high in the page's top margin - and a mark drawn from one is a stray sliver. The
    topmost box of the lowest page is the mark's first piece, where the number badge, the undo chip, [View] and the
    popover sit, so a sizeless box there put the pin's badge in the margin while the block of text the pin holds
    carried none. They also joined the steps range_pad reads its leading from, pulling the mean box height below that
    leading until the padding came out zero and the real lines stopped meeting."""
    return [row for row in rows if 0 < row[4] < BODY_HEIGHT_SHARE * page_h and row[3] > 0]


def _median(values: Sequence[float]) -> float:
    """The middle of values (the mean of the two middle ones for an even count); values is not empty."""
    ordered = sorted(values)
    mid = len(ordered) // 2
    return ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2


def _overlaps_across(a: Box, b: Box) -> bool:
    """True when a and b lie on one page and their horizontal spans meet - one column, not two."""
    return a[0] == b[0] and a[1] <= b[1] + b[3] and b[1] <= a[1] + a[3]


def _gap_below(a: Box, b: Box) -> float:
    """The vertical blank between a and b: negative when they overlap."""
    return max(a[2], b[2]) - min(a[2] + a[4], b[2] + b[4])


def range_pad(rows: Sequence[Box]) -> float:
    """How far to grow a mark's boxes on every side: half the blank between the range's lines, to 2 decimals.

    A text line's box is about 8.86 pt high with about 11.96 pt between baselines in 10 pt body text, so the blank
    between two lines is about 3.10 pt. Half of it on each side makes the boxes of neighbouring lines meet exactly, so
    a range reads as one block with no stripes, and a mark never reaches into the line above or below it. The padding
    is measured from the range's own leading, never assumed, because the leading follows the font size and the line
    spacing: at line spacing 1.8 the blank is 12.66 pt and the padding 6.33 pt, in \\Large text 1.0 pt and 0.50 pt. The
    line advance is the middle of the steps down from one box to the next in the same column (so one big skip inside a
    long range does not move it); the blank is that advance less the mean box height. A step that is not downward means
    the boxes restarted at the top of a column or page, which is no leading, and is left out. With no step (a single
    line) the padding is a share of the line's height instead."""
    ordered = sorted(rows, key=lambda r: (r[0], r[2], r[1]))
    steps = [b[2] - a[2] for a, b in zip(ordered, ordered[1:], strict=False) if _overlaps_across(a, b) and b[2] > a[2]]
    if steps:
        mean_h = sum(row[4] for row in ordered) / len(ordered)
        return round(max(0.0, (_median(steps) - mean_h) / 2), 2)
    if not ordered:
        return 0.0
    return round(_median([row[4] for row in ordered]) * _LONE_LINE_PAD_SHARE, 2)


def page_pad(pad: float, line_gap: float | None) -> float:
    """How far a mark's piece grows on a page whose printed lines stand line_gap points apart (PagesRecord.line_gaps;
    None when unknown): pad, the range's own padding (range_pad), but no more than half that blank, to 2 decimals and
    never rounded up.

    The range's own boxes cannot always tell how near the next line of the page is: a single line shows no blank at all
    and takes a share of its height, and lines of uneven height show a blank between the middle ones only. In tightly set text
    the padding taken so reached into the lines above and below, and the marks of two neighbouring pins ran into each
    other. Half the blank on each side lets them meet at most."""
    return pad if line_gap is None else min(pad, int(line_gap * 50) / 100)


def _touch(a: Box, b: Box, pad: float) -> bool:
    """True when a and b are one block: the same column on one page, and the blank between them no wider than the
    one between two lines of this range - 2 * pad (the leading) plus the taller box."""
    return _overlaps_across(a, b) and _gap_below(a, b) <= 2 * pad + max(a[4], b[4])


def _union(a: Box, b: Box) -> Box:
    """The smallest box that holds both a and b (on one page)."""
    x0, y0 = min(a[1], b[1]), min(a[2], b[2])
    x1, y1 = max(a[1] + a[3], b[1] + b[3]), max(a[2] + a[4], b[2] + b[4])
    return a[0], x0, y0, x1 - x0, y1 - y0


def merge_boxes(
    rows: Sequence[Box],
    pad: float,
    page_w: float,
    page_h: float,
    limit: int,
    *,
    grow: float | None = None,
    precision: int = 2,
) -> list[Box]:
    """The mark's pieces: line boxes joined into blocks, grown by `grow` (page_pad; pad when None) and cut to the page -
    or [] over limit boxes.

    Boxes join when they lie on one page, their horizontal spans meet and the blank between them is at most the one
    between two lines of the range (2 * pad plus the taller box). The lines of a paragraph become one block, while a
    range that runs from one column into the next stays two pieces, one per column, and one that crosses a page stays
    one per page. Touching is judged between the boxes as given and joins chain, so a tall block does not widen the
    threshold for what lies below it. Padding is added after joining and clipped to 0..page_w and 0..page_h, so a
    mark at the page's edge does not leave the page. More than limit pieces is a range scattered over the document,
    and there the mark gives up: [] means "draw nothing", not "nothing found". Pieces are rounded to 2 decimals by default and
    sorted by (page, y, x): the first is the topmost piece of the lowest page, which the viewer draws the pin's number
    badge on. In a single-column layout that is the head of the range. In two columns it is not: a paragraph running
    from the foot of column 1 into the head of column 2 answers the column 2 piece first, because that piece starts
    higher on the page. Reading order would need the columns told apart, which no box here says; the order is the one
    the viewer's pieces are pinned to, so changing it moves a badge and is a change of its own."""
    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(rows):
        for j in range(i + 1, len(rows)):
            if _touch(a, rows[j], pad):
                parent[find(j)] = find(i)
    groups: dict[int, Box] = {}
    for i, row in enumerate(rows):
        root = find(i)
        groups[root] = _union(groups[root], row) if root in groups else row
    blocks = list(groups.values())
    margin = pad if grow is None else grow
    grown: list[Box] = []
    for page, x, y, w, h in blocks:
        x0, y0 = max(0.0, x - margin), max(0.0, y - margin)
        x1, y1 = min(page_w, x + w + margin), min(page_h, y + h + margin)
        grown.append(
            (page, round(x0, precision), round(y0, precision), round(x1 - x0, precision), round(y1 - y0, precision))
        )
    if len(grown) > limit:
        return []
    return sorted(grown, key=lambda b: (b[0], b[2], b[1]))


def line_map_mark(pieces: Sequence[MarkPiece]) -> tuple[MarkPiece, ...]:
    """Apply the same block and scatter rules to the normalized fragments of a line map. Bound the pairwise join."""
    if len(pieces) > 256:
        return ()
    rows = [(page, *frac) for page, frac in pieces]
    blocks = merge_boxes(rows, 0, 1, 1, BOX_LIMIT, precision=8)
    return tuple((page, (x, y, w, h)) for page, x, y, w, h in blocks)


def text_above_item(lines: Sequence[str], first: int) -> int | None:
    """When line `first` (1-based) of lines starts a list item (ITEM_RE): the nearest line above it that may print a
    word, the text whose boxes the item's mark leaves out (without_text_above). None when `first` starts no item or
    no line above it may print one.

    LuaTeX's SyncTeX tags the last printed lines of a paragraph or an item with the line that ends them, and an \\item
    line ends the one before it, so `synctex view` answers the \\item line with those lines as well as its own.
    Measured: a build of a manuscript class answered a list's first item with the two printed lines of the paragraph
    above the list and its second item with the first item's line, and a plain article answers each later item with
    the last printed line of the item before it. A line may print a word when something is left of it without its
    comment, options, environment names and command names (printable, strip_options, BARE_RE), so a blank or comment
    line, the list's own \\begin with its options and the \\end of a list nested in the item before are passed over."""
    if ITEM_RE.match(lines[first - 1]) is None:
        return None
    return next(
        (k for k in range(first - 1, 0, -1) if BARE_RE.fullmatch(printable(strip_options(lines[k - 1]))) is None),
        None,
    )


def without_text_above(first: Sequence[Box], above: Sequence[Box], rest: Sequence[Box]) -> list[Box]:
    """first - what the \\item line that starts a range answers - without the boxes that the text above the item
    (text_above_item) answers as well; first as it came when that would not leave the range's own. rest is what the
    range's later lines answer, all of it the range's own. first and rest hold only boxes a mark draws (the caller
    drops the rest first): a box drawn nowhere, such as one of no height in the page's top margin, is no evidence of
    where the range prints, and as the range's earliest box it would keep the text above in the mark.

    An item starts a printed line of its own below the text above it, so none of that text's boxes is the item's. The
    shared boxes go only when every one of them prints before every box that is the range's own - the rest of first,
    and rest - on an earlier page or higher on the same page, and there is such a box. That guards the item's own
    lines against a line read as the text above that answers them too (a list's \\begin line answers its first item's
    lines under enumitem's topsep=0pt, measured, and a line of list settings written beside it may as well): a shared
    box a later line answers too is one of the range's own, and none prints before itself. It keeps first as it came
    where the text above prints lower than the item, in the column before it. rest also tells a bare \\item line,
    which answers only the item above it, from the item whose words stand on the line below it."""
    theirs = set(above)
    shared = [row for row in first if row in theirs]
    own = [row for row in first if row not in theirs] + list(rest)
    if not shared or not own or max((r[0], r[2]) for r in shared) >= min((r[0], r[2]) for r in own):
        return list(first)
    return [row for row in first if row not in theirs]


def mark_wire(pieces: Sequence[MarkPiece]) -> list[dict[str, int | list[float]]]:
    """A mark on the wire: [{"page": <1-based>, "frac": [x, y, w, h]}, ...] in the order the pieces came.

    Every answer that carries a mark sends this one shape - a pick's default rung (limn.pins.location.http) and each
    rung of a snippet (limn.pins.location.range) - so the two agree by construction and the viewer has one shape to
    read. An empty mark is not shaped at all: the callers leave the key out, because an absent key says "no mark for
    this range" where [] would say "a mark of no pieces"."""
    return [{"page": page, "frac": [x, y, w, h]} for page, (x, y, w, h) in pieces]


def built_range(built: Sequence[str], now: Sequence[str], lo: int, hi: int) -> tuple[int, int] | None:
    """The lines of built - a file as a build read it - that hold today's lines lo..hi (1-based, inclusive) of now, or
    None when they are not there whole.

    This is carry_range turned around: SyncTeX numbers the lines of the file the build read, so a range chosen in
    today's file must be read back into that file before its boxes are asked for. "Whole" is carry_range's
    (Carried.whole): every line of lo..hi pairs with a line of built and the paired lines stand next to one another.
    A range that is only partly there - a line edited or added inside it - would get a box for some of its text and
    pass it off as the range's, so it gets none. The same rule on both paths, a fresh pick and a stored pin's listing,
    is what makes them draw the same box instead of flickering between two. A range of blank lines alone is no text
    either, as in carry_range. lo and hi are cut to 1..len(now) first.

    A caller with several ranges of one file takes built_ranges, which reads the line diff of the two lists once."""
    return _in_built(_built_at(built, now), now, lo, hi)


def built_ranges(built: Sequence[str], now: Sequence[str]) -> BuiltRange:
    """built_range for every range of one file, with the line diff of built and now read once.

    A pin listing asks for one range per pin of the file, and the diff does not depend on the range: read per range it
    walks the whole file once per pin, and the listing of a manuscript with dozens of pins pays that for every one of
    them. Range for range the answer is built_range's."""
    at = _built_at(built, now)
    return lambda lo, hi: _in_built(at, now, lo, hi)


def _built_at(built: Sequence[str], now: Sequence[str]) -> Mapping[int, int]:
    """For each line of now (0-based) that the line diff pairs with a line of built, that line's 0-based index in
    built - paired_lines read the other way round."""
    return {j: i for i, j in enumerate(paired_lines(built, now)) if j is not None}


def _in_built(at: Mapping[int, int], now: Sequence[str], lo: int, hi: int) -> tuple[int, int] | None:
    """built_range from the pairing it has already read (_built_at)."""
    lo, hi = max(1, lo), min(hi, len(now))
    if lo > hi:
        return None
    places = [at.get(j) for j in range(lo - 1, hi)]
    if None in places:
        return None
    found = [i for i in places if i is not None]
    if found[-1] - found[0] != hi - lo or not any(now[j].strip() for j in range(lo - 1, hi)):
        return None
    return found[0] + 1, found[-1] + 1


# ---------------------------------------------------------------- Block expansion and the range ladder

WITHOUT_TEXT_RE = re.compile(r"\s*(\\end\{[^{}]*\}\W*)?")  # blank, or the end of an environment
# What prints no word of its own on a source line: an environment's \begin{name} or \end{name} (ENV_TOK_RE), the keys
# a reference, citation or bibliography command names and the file a command reads, however they are spelled
# (KEY_COMMAND_RE: \label{pipeline}, \cite{doe}, \includegraphics{response}), any other key or path argument - a
# colon, a slash or a file extension in one unspaced word ({fig:concept}, {figures/a}, {a.pdf}, {.4\linewidth}; not
# {Overview.}) - and a command's name (COMMAND_RE). drop_closing_lines reads a line without them.
KEY_ARG_RE = re.compile(r"\{[^{}\s]*(?::|/|\.[A-Za-z0-9])[^{}\s]*\}")
# An escaped character (\{, \%, \\), which opens and closes no group.
ESCAPE = r"\\[\s\S]"


def nested_braces(depth: int) -> str:
    """A pattern for a group in braces with groups nested in it up to depth levels deep, escaped braces (ESCAPE) opening
    and closing none. depth is at least 1."""
    group = r"\{(?:[^{}\\]|" + ESCAPE + r")*\}"
    for _ in range(depth - 1):
        group = r"\{(?:[^{}\\]|" + ESCAPE + "|" + group + r")*\}"
    return group


# An argument's contents in braces and an option's in brackets, with groups nested in them up to six levels deep
# ({Calibration with \mbox{\texttt{config.yaml}}}, [{\emph{Logarithmic scale}}], [title={A [b] c}], [{using \{}],
# [see {\emph{\textbf{\textit{note}}}}]).
BRACES = nested_braces(6)
BRACKETS = r"\[(?:[^\[\]{}\\]|" + ESCAPE + "|" + BRACES + r")*\]"
# A multiple citation's note in parentheses, with groups in it that may hold parentheses (\parencites(see {(online)})()).
PARENS = r"\((?:[^(){}\\]|" + ESCAPE + "|" + BRACES + r")*\)"
# The space TeX skips before a command's option: spaces and one line end (\includegraphics [scale=.7]); a blank line
# ends the paragraph instead. An option on the next line is read with UNSURE_RE.
GAP = r"[ \t]*(?:\n[ \t]*)?"
# A reference, citation, bibliography or file command with its options and the keys or file it names
# (unkeyed): \label{pipeline}, \subref{a}, \cite[p.~3]{doe}, \parencites(see)(){smith}{jones}, \bibitem{doe},
# \includegraphics{\detokenize{a b.pdf}}. \citetext prints its argument, so it is text.
KEYED = (
    r"label|ref|eqref|pageref|autoref|cref|Cref|nameref|vref|subref|labelcref|cpageref|bibitem"
    r"|(?!citetext(?![A-Za-z@]))[A-Za-z]*cite[A-Za-z]*|includegraphics|input|include|bibliography"
)
KEY_COMMAND_RE = re.compile(
    r"\\(?:[A-Za-z]*cites\*?(?:" + GAP + PARENS + r")*(?:(?:" + GAP + BRACKETS + r")*" + GAP + BRACES + r")+"
    r"|(?:" + KEYED + r")\*?(?:" + GAP + BRACKETS + r")*\s*" + BRACES + r")"
)
# A note in parentheses, an option or a braced argument, read in turn along a command (unkeyed).
ARGUMENT_RE = re.compile(PARENS + "|" + BRACKETS + "|" + BRACES)
# Commands after which a bracket prints ({\small [scale]}, \ldots [n], \left[a, b\right], A\xrightarrow[\text{heat}]{k}
# B): size, shape and family declarations, alignment, spacing, math delimiters, a few symbols, which take no option,
# and the extensible arrows, which print theirs under the arrow.
NO_OPTION = (
    r"tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge|bfseries|mdseries|itshape|slshape"
    r"|scshape|upshape|rmfamily|sffamily|ttfamily|normalfont|selectfont|em|bf|it|tt|rm|sf|sc|sl|centering|raggedright"
    r"|raggedleft|noindent|indent|par|newline|quad|qquad|enspace|enskip|thinspace|negthinspace|hfill|vfill|smallskip"
    r"|medskip|bigskip|ldots|dots|LaTeX|TeX|today|relax|left|right|middle|big|Big|bigg|Bigg|bigl|bigr|Bigl|Bigr|biggl"
    r"|biggr|Biggl|Biggr"
    r"|x[A-Za-z]*(?:arrow|harpoon[a-z]*|mapsto|equal)"
)
# The options in brackets after an environment's \begin{name} or a command's name, and the one after a line break,
# across the space TeX skips (GAP): \begin{figure}[h!], \includegraphics [scale=.7], \\[2pt]. They set how it typesets
# and print nothing of their own (strip_options). A bracket elsewhere is printed text: in prose ("errors [interquartile
# range]", \\[1ex] [a]), after a command that takes no option (NO_OPTION: {\small [scale]}), an item's label
# (\item[white]) and a citation's note (\cite[p.~3], \parencite[see][]). A bibliography label (\bibitem[Doe]) may print
# (UNSURE_RE). An escaped \[ opens displayed math.
OPTION_RE = re.compile(
    r"(\\begin\{[^{}]*\}|\\(?!(?:item|bibitem|[A-Za-z]*cite[A-Za-z]*|" + NO_OPTION + r")(?![A-Za-z@]))[A-Za-z@]+\*?)"
    r"(?:" + GAP + BRACKETS + r")+|(\\\\\*?)" + GAP + BRACKETS
)
# What may print nothing, so it accounts for no word of another line, though the line holding it may print it
# (sure_words): a bibliography label, which LaTeX's standard style prints and natbib's author-year style does not
# (\bibitem[IPCC(2021)]), and a bracket starting a line, which may be the option of a command on the line above
# (\includegraphics / [scale=.7]{a.pdf}, \caption% / [Short]{Long}). Either half of a label or option broken over two
# lines may print nothing as well (broken_halves).
UNSURE_RE = re.compile(r"(\\bibitem\*?)" + GAP + BRACKETS + r"|^[ \t]*" + BRACKETS, re.MULTILINE)
# A bracket that may open a label or option, with what opens it: an environment's \begin{name}, a command's name or a
# line break before it, across spaces and tabs, or the line's start. After a command that takes no option (NO_OPTION:
# \noindent [Earlier) a bracket is printed text.
OPENER_RE = re.compile(
    r"(?:\\(?:begin\{[^{}]*\}|(?!(?:" + NO_OPTION + r")(?![A-Za-z@]))[A-Za-z@]+\*?|\\\*?)[ \t]*|^[ \t]*)\["
)
# Math closed on the line it opens on ($x$, \(x\in(0,1]\)), whose brackets close nothing; an escaped \$ in it closes none.
MATH_RE = re.compile(r"\$(?:[^$\\\n]|\\[^\n])*\$|\\\((?:[^\\\n]|\\[^)\n])*\\\)")
# What is left of a line with nothing printable: space, braces, backslashes, stars, tildes and column marks.
BARE_RE = re.compile(r"[\s{}\\*~&]*")
# A displayed or inline math environment's \begin or \end (math_spans): what stands between them sits in math.
DISPLAY_ENVS = r"(?:equation|align|alignat|flalign|gather|multline|eqnarray|displaymath|dmath|dgroup|darray)"
MATH_ENVS = r"(?:math|" + DISPLAY_ENVS + r")"
MATH_ENV_RE = re.compile(r"\\(begin|end)\s*\{\s*" + MATH_ENVS + r"\*?\s*\}")
# The environment of a displayed equation or a table (dragged_body), and the \end of one that a line starts with, with
# the punctuation after it.
TABLE_ENVS = r"(?:(?:x|xl|super|long)?tabular[xy]?|longtable|(?:long)?tabu|(?:long|tall)?tblr|NiceTabularX?|array)"
BODY_ENV_RE = re.compile(r"(?:" + DISPLAY_ENVS + r"|IEEEeqnarray(?:box)?|" + TABLE_ENVS + r")\*?")
BODY_END_RE = re.compile(r"\s*\\end\{\s*" + BODY_ENV_RE.pattern + r"\s*\}[\s.,;]*")
# The \end line of an environment TeX reads whole and sets there, so that SyncTeX names it for each word of the
# environment (last_words_above): a beamer frame, a verbatim block, a display or a table.
WHOLE_END_RE = re.compile(r"\s*\\end\{\s*(?:frame|verbatim\*?|" + BODY_ENV_RE.pattern + r")\s*\}\s*")
# What prints the title a manuscript gives above it (whole_blocks): the command, or the environment holding \title.
MAKES_TITLE_RE = re.compile(r"\\(?:maketitle|titlepage)(?![A-Za-z@])")
TITLE_RE = re.compile(r"\\title(?![A-Za-z@])")
# A space of a given height or width, whose length is no text: \vspace{-1mm}.
SPACE_RE = re.compile(r"\\[vh]space\*?\s*\{[^{}]*\}")
# What stands beside an environment's \\begin or \\end and puts no ink on the page (sets_no_ink): a size, shape, family or
# alignment declaration, a label, a space, a length given a value and the options of the captions.
NO_INK_RE = re.compile(
    r"\\(?:tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge|bfseries|mdseries|itshape|slshape"
    r"|scshape|upshape|rmfamily|sffamily|ttfamily|normalfont|selectfont|centering|raggedright|raggedleft|noindent|par"
    r"|smallskip|medskip|bigskip|hfill|vfill|relax)(?![A-Za-z@])"
    r"|" + SPACE_RE.pattern + r"|\\label\s*\{[^{}]*\}|\\captionsetup\*?\s*(?:\[[^][]*\]\s*)?\{[^{}]*\}"
    r"|\\(?:setlength|addtolength)\s*(?:\{\s*\\[A-Za-z@]+\s*\}|\\[A-Za-z@]+)\s*\{[^{}]*\}"
)
# What may hold a $ and opens no math, as TeX reads it (math_spans): a URL or path argument, \url{https://a.org/$x},
# \href[pdfnewwindow]{https://a.org/$x%20y} after its options, or \url|https://a.org/$x| with any other delimiter (a *
# too), which runs to the delimiter's next use or the line's end; a reference or citation key after any options, read
# with an escaped character in it as it is (\label{eq:$x}, \eqref{eq\}$x}, \citep[p.~3]{..}, \cite[50\%]{..}): that of
# \label or a standard reference or citation command (KEY_COMMAND) up to its closing brace, the line's comment or the
# line's end, where it runs on below (\label{eq:$x% going on below: the match's open group, KEY_OPEN), and that of
# another command named like one only where it closes on its line, if need be by its first } even after a \, since a
# macro of the author's named so may print its argument (\myref{$x); and the token \string prints as it is (\string$,
# \string\(), though not a %, which starts a comment.
KEY_COMMAND = r"\\(?:label|(?:eq|page|auto|name|v|c|C)?ref|(?:no)?cite[pt]?)"
LITERAL_ARG_RE = re.compile(
    r"\\(?:url|nolinkurl|path|href(?:\s*\[(?:[^][%\\]|\\.)*\])?)\s*\{[^{}]*\}"
    r"|" + KEY_COMMAND + r"\*?(?:\s*\[(?:[^][%\\]|\\.)*\])*\s*\{(?:[^{}%\\]|\\.)*(?:\}|(?P<open>(?=%)|$))"
    r"|\\(?:[A-Za-z]*ref|cite[A-Za-z]*)\*?(?:\s*\[(?:[^][%\\]|\\.)*\])*\s*\{(?:(?:[^{}%\\]|\\.)*|[^{}%]*)\}"
    r"|\\(?:url|nolinkurl|path)\s*(?P<mark>[^\sA-Za-z{]).*?(?:(?P=mark)|$)|\\string\s*(?:\\(?:[A-Za-z@]+|.)|[^%])"
)
# Put before a closer (math_spans): the line above ends in a reference or citation key left open (LITERAL_ARG_RE), and
# the closer names the math open around the key.
KEY_OPEN = "{"
# What of a line the key left open above holds (math_spans): up to its } (the shut group), or all of the line to its
# comment or end, the key running on; no match where a { or a \ at the line's end comes first.
KEY_REST_RE = re.compile(r"(?:[^{}%\\]|\\.)*(?:(?P<shut>\})|(?=%)|$)")
# Where math may open or close on a line (math_spans): a $, a \[, \], \( or \), a math environment's \begin or
# \end, a \verb, whose text may hold a $, or a reference or citation command, whose key may run on below holding one.
# A line without one leaves math as it is.
MATH_MARK_RE = re.compile(r"\$|\\[][()]|\\verb|" + KEY_COMMAND + "|" + MATH_ENV_RE.pattern)
# What a line in math may hold and print nothing visible (math_spans): an equation's \label{eq:energy}, \nonumber and
# \notag, which only drop its number, style, limit and spacing commands, a line break with its spacing (\\[2pt]),
# \displaybreak and column marks; and an environment's \begin or \end and an \item, which the text's lists and floats
# hold (a matrix's \begin{pmatrix} line prints its parenthesis and is read so too).
SILENT_IN_MATH_RE = re.compile(
    r"\\label\s*\{[^{}]*\}|\\(?:begin|end)\s*\{[^{}]*\}|\\(?:nonumber|notag|displaystyle|textstyle|scriptstyle"
    r"|scriptscriptstyle|limits|nolimits|allowdisplaybreaks|quad|qquad|item)(?![A-Za-z@])\*?|\\[,;:! ]"
    r"|\\\\\*?(?:\s*\[[^][]*\])?|\\displaybreak(?![A-Za-z@])(?:\s*\[[^][]*\])?|&"
)
# How many lines above a range drop_closing_lines reads for math left open at its first line (math_spans): where the
# range's paragraph runs on further, no math is read, so the read stays short on any file.
MATH_REACH = 200
# A closer no delimiter matches: math_spans reads all of a line under it as in math, so a line it finds nothing
# printing on holds nothing in math under any closer.
UNCLOSED = "unclosed"
# A line drawing a picture, in any of \includegraphics's forms (starred, a space before its argument).
PICTURE_RE = re.compile(r"\\includegraphics(?![A-Za-z@])")
# A command that prints its argument as text, so what looks like a key or path in it is printed: \url{https://...},
# \path{results/a.csv}, \texttt{src/main.py}, a run-in label \textbf{Baseline:}, \citetext{arXiv:2401.12345}. Other keys
# (\label{fig:pipeline}, \ref, \cite) print nothing.
PRINTED_ARG_RE = re.compile(
    r"\\(url|nolinkurl|path|text|textbf|textit|textsl|textsc|textrm|textsf|texttt|textmd|textup|textnormal|emph"
    r"|underline|mbox|fbox|citetext)\*?\s*\{([^{}]*)\}"
)
# Where a text command stood on either side of its argument (own_words), until what meets there is known (joined).
JOIN = "\0"
JOINS_RE = re.compile(JOIN + "+")
PICTURE_LINE_RE = re.compile(r"\\includegraphics(\[[^\]]*\])?\{[^{}]*\}")
SECTION_RE = re.compile(r"\s*\\(part|chapter|section|subsection|subsubsection|paragraph)\*?[\[{]")
RUN_IN_HEADING_RE = re.compile(r"\s*\\(?:sub)?paragraph(?![A-Za-z@])")
# A line that starts a list item: \item, with or without a label, after any indentation - not \itemsep or the like.
ITEM_RE = re.compile(r"\s*\\item(?![A-Za-z@])")
# A line that only names a place, which belongs to the heading above it (heading_piece).
LABEL_LINE_RE = re.compile(r"\s*\\label\s*\{[^{}]*\}\s*")
# Environments whose lines TeX prints as they are written: an \item at the head of one of their lines is text, not a list
# item (rung_ladder).
VERBATIM_ENVS = frozenset(
    {"verbatim", "verbatim*", "Verbatim", "Verbatim*", "BVerbatim", "LVerbatim", "lstlisting", "minted", "comment"}
)
# Lists set inline, in the run of a paragraph's text (paralist's, and enumitem's starred ones of its inline option):
# they end no paragraph (ends_paragraph).
INLINE_LISTS = frozenset({"inparaenum", "inparaitem", "inparadesc", "itemize*", "enumerate*", "description*"})
# A heading command with its title, which is no paragraph: a run-in \paragraph{...}'s body after it on the line is one.
HEADING_RE = re.compile(
    r"\\(?:part|chapter|section|subsection|subsubsection|paragraph)\*?(?:" + GAP + BRACKETS + r")?" + GAP + BRACES
)


def word_counts(text: str) -> dict[str, int]:
    """Every word token (TOKEN_RE) of text with how often it occurs."""
    counts: dict[str, int] = {}
    for m in TOKEN_RE.finditer(text):
        w = m.group(0)
        counts[w] = counts.get(w, 0) + 1
    return counts


def held_share(text: str, lines: Sequence[str], lo: int, hi: int) -> float | None:
    """The share of the words and numbers a drag printed (text) that lines lo..hi (1-based, inclusive) of a file hold
    outside comments, command and environment names and the keys and files commands name (keyless: \\input{results}
    prints no "results"), in any case; None when it printed none.

    It asks whether the drag can be on those lines at all, so unlike score_range it weighs nothing and drops nothing: a
    table's row of numbers that the file does not hold says that the row is in another file, where the weights leave
    such numbers out and say nothing. A word counts wherever its letters stand, as small capitals print in pieces
    (S EASONAL), a number only as a number of its own."""
    asked = {m.group().lower() for m in _HELD_RE.finditer(text)}
    if not asked:
        return None
    blob = COMMAND_RE.sub(" ", "\n".join(keyless(line) for line in lines[max(0, lo - 1) : hi])).lower()
    numbers = {m.group() for m in _NUMBER_RE.finditer(blob)}
    return sum(1 for word in asked if (word in numbers if word[0].isdigit() else word in blob)) / len(asked)


def printed_words(text: str, spellings: Mapping[str, str] | None = None) -> dict[str, int]:
    """Every word token of a drag's printed text with how often it was printed (word_counts), the common ones its
    weights leave out included. spellings maps a word printed in capitals to the spelling the file writes it in
    (limn.pins.location.source.TokenCache.spellings): the spelling counts the word's printings on top of its own, so a
    line holding the word as the file writes it holds a word the drag printed, as the drag's weights already say, and
    AMBER and Amber printed together are two printings that one line holding Amber does not account for."""
    counts = word_counts(text)
    for word, spelling in (spellings or {}).items():
        counts[spelling] = counts.get(spelling, 0) + counts.get(word, 0)
    return counts


def printable(line: str) -> str:
    """What of a source line may print words: the line without its comment, environment names, the keys and files of
    reference and file commands (keyless), other key or path arguments and command names (unnamed)."""
    return unnamed(keyless(line))


def keyless(text: str) -> str:
    """A source text without its comments, environment names, and the keys and files of reference and file commands
    (KEY_COMMAND_RE, unkeyed)."""
    return KEY_COMMAND_RE.sub(unkeyed, ENV_TOK_RE.sub(" ", strip_comment(text)))


def unnamed(text: str) -> str:
    """A source text without its key or path arguments (KEY_ARG_RE) and command names, each replaced by a space."""
    return COMMAND_RE.sub(" ", KEY_ARG_RE.sub(" ", text))


def unkeyed(m: re.Match[str]) -> str:
    """A key command (KEY_COMMAND_RE) with each key or file it names replaced by a space; its name, options and notes in
    parentheses stay, as a citation's note prints, groups in it included, but for the keys a reference in them names
    (Section~\\ref{a})."""
    return ARGUMENT_RE.sub(
        lambda a: KEY_COMMAND_RE.sub(unkeyed, a.group(0)) if a.group(0)[0] in "[(" else " ", m.group(0)
    )


def brace_depth(line: str) -> tuple[int, int]:
    """How a source line moves the brace depth, its comment, escaped braces (\\{) and line breaks (\\\\) aside: the
    groups it opens minus those it closes, and how many groups opened on lines above it it closes - the depth's lowest
    point, so a caption closed where a note opens (runs.}\\parbox{4cm}{) closes one though it opens as many."""
    depth = low = 0
    for char in re.sub(r"\\[{}]", "", re.sub(r"\\\\", "", strip_comment(line))):
        if char in "{}":
            depth += 1 if char == "{" else -1
            low = min(low, depth)
    return depth, -low


def source_start(lines: Sequence[str], i: int) -> int:
    """The first line (1-based) of what SyncTeX names line i for: the line where the groups line i closes opened.

    TeX reads a command's argument whole before printing it, so SyncTeX names the line closing the argument for words
    printed from any of its lines: a drag on a two-line caption's first line came back as its second (observed with
    LuaLaTeX). A line closing no group opened above it starts there itself; one closing more than the file opened
    starts at the first line."""
    need = brace_depth(lines[i - 1])[1]
    first, opened = i, 0
    while opened < need and first > 1:
        first -= 1
        opened += brace_depth(lines[first - 1])[0]
    return first


def source_of(lines: Sequence[str], i: int) -> str:
    """Line i (1-based) with the lines above it back to its source_start, joined by newlines."""
    return "\n".join(lines[source_start(lines, i) - 1 : i])


def own_words(text: str) -> dict[str, int]:
    """Every word a source text may print with how often (printable), the arguments its text commands print as written
    (PRINTED_ARG_RE) read as text though they look like a key or path, the innermost first, so one nested in another
    (\\textbf{\\emph{Open}}) still meets what it prints beside. A citation's keys go first (keyless), as a text command
    in its note may guard a bracket ([see \\emph{the [CLS] token}]) that unwrapping it would leave bare; a note is read
    with groups nested up to six levels deep in it (BRACES)."""
    text = keyless(text)
    unwrapped = PRINTED_ARG_RE.sub(unwrap, text)
    while unwrapped != text:
        text, unwrapped = unwrapped, PRINTED_ARG_RE.sub(unwrap, unwrapped)
    return word_counts(unnamed(JOINS_RE.sub(joined, unwrapped)))


def unwrap(m: re.Match[str]) -> str:
    """A text command (PRINTED_ARG_RE) as the argument it prints: set apart by spaces where the command sets it in
    delimiters of its own (\\citetext, in the citation's parentheses), else marked on either side (JOIN) until what
    meets there is known (joined)."""
    edge = " " if m.group(1) == "citetext" else JOIN
    return edge + m.group(2) + edge


def joined(m: re.Match[str]) -> str:
    """Nothing where text commands stood between letters or digits they print together (a run of JOIN:
    Open\\texttt{FOAM} and \\textsf{Open}\\texttt{FOAM} print OpenFOAM), else a space, so the group around one
    ({\\texttt{a.yaml}}) reads as no key and a command's name before it (\\centering\\texttt{x}, \\emph{see \\S}tests)
    takes in no letter."""
    text, start, end = m.string, m.start(), m.end()
    letters = start > 0 and end < len(text) and text[start - 1].isalnum() and text[end].isalnum()
    return "" if letters and not ends_in_command(text, start) else " "


def ends_in_command(text: str, at: int) -> bool:
    """Whether text[:at] ends in a command's name (\\centering, \\S), which a letter glued to it would lengthen."""
    i = at
    while i > 0 and ("a" <= text[i - 1].lower() <= "z" or text[i - 1] == "@"):
        i -= 1
    return 0 < i < at and text[i - 1] == "\\"


def strip_options(text: str) -> str:
    """A source text without its options (OPTION_RE), each replaced by a space; the command, environment or line break
    they follow stays."""
    return OPTION_RE.sub(lambda m: (m.group(1) or m.group(2) or "") + " ", text)


def brace_ends(line: str, start: int = 0) -> dict[int, int]:
    """Where each group in braces that opens and closes on line from index start on closes: the index of its } by that
    of its {. start is a character the line is read from, not one an escape (\\{, \\}) takes in; an escaped character
    opens and closes none, and a brace whose partner is on another line or before start pairs with none. A pair found
    from start is the pair found from the line's start, as what pairs with a { depends only on what follows it."""
    ends: dict[int, int] = {}
    opened: list[int] = []
    i = start
    while i < len(line):
        if line[i] == "\\":
            i += 2
            continue
        if line[i] == "{":
            opened.append(i)
        elif line[i] == "}" and opened:
            ends[opened.pop()] = i
        i += 1
    return ends


def escaped(line: str, at: int) -> bool:
    """Whether the character at index at of line is escaped: an odd run of backslashes is just before it (\\], not
    \\\\]). The runs before different characters that are not backslashes share no backslash, so reading the run before
    each of them takes time linear in the line's length."""
    run = 0
    while run < at and line[at - run - 1] == "\\":
        run += 1
    return run % 2 == 1


def math_spans(line: str, closer: str) -> tuple[str, bool]:
    """The delimiter that closes the math open at the end of a source line, "" when none is open, given the one that
    closes the math open at its start (closer); and whether anything that prints in math sits in math on the line.

    Outside the line's comment (from an unescaped %, a line break's \\\\% included), $ and $$ open math that the same
    one closes, a $ closing inline math before it reads as half of a $$ ($x$$$y$$ is two formulas); a delimiter met in
    other math changes nothing (the $ of \\text{$x$} in an equation, the \\( \\) of \\mbox{\\(y\\)} in
    $x+\\mbox{\\(y\\)}$). \\[ and \\], \\( and \\), and a math environment's \\begin and \\end (MATH_ENV_RE) open and
    close math. A \\verb's text, a URL or path argument, a reference or citation key, the token after \\string
    (LITERAL_ARG_RE) and an escaped character (\\$, \\\\[2pt]) are no delimiter. A key left open at the line's end
    (\\label{eq:$x%) holds the lines below up to its } (KEY_REST_RE): the closer returned then starts with KEY_OPEN
    before the one for the math open around the key, and the key's text is read in that math. A line in math prints
    symbols though its commands print no word (\\alpha), but what prints nothing visible there (SILENT_IN_MATH_RE:
    \\label{eq:energy}, \\nonumber, \\displaystyle, a line break's \\\\[2pt], an environment's \\begin or \\end) is not
    counted, so a \\begin{equation} or \\end{equation} line holds nothing in math. A comment line keeps math and a key
    as they are, and a blank line closes both: LaTeX stops with an error at a paragraph break in math or in a key. It
    takes time linear in the line's length."""
    if not line.strip():
        return "", False
    text = line
    held = False

    def prints(part: str) -> bool:
        """Whether part, a stretch of the line in math, holds anything that prints there (SILENT_IN_MATH_RE)."""
        return bool(SILENT_IN_MATH_RE.sub(" ", part).strip())

    start = i = 0
    if closer.startswith(KEY_OPEN):
        # A key left open above holds the line up to its }, read in the math open around it with no delimiter in it.
        closer = closer[len(KEY_OPEN) :]
        if (rest := KEY_REST_RE.match(text)) is not None:
            if rest.group("shut") is None:
                return KEY_OPEN + closer, bool(closer) and prints(text[: rest.end()])
            i = rest.end()
    while i < len(text):
        char = text[i]
        if char == "%":
            # An unescaped % starts the line's comment: an escaped one (\%, not \\%) was skipped below.
            break
        if char == "$":
            # A $ closes inline math before it reads as half of a $$.
            end = i + 2 if text.startswith("$$", i) and closer != "$" else i + 1
            mark = text[i:end]
            after = "" if closer == mark else closer or mark
        elif char != "\\":
            i += 1
            continue
        elif text.startswith("verb", i + 1) and not text[i + 5 : i + 6].isalpha():
            # \verb's text runs from the character after it (after a star) to that character's next use.
            at = i + 6 if text[i + 5 : i + 6] == "*" else i + 5
            close = text.find(text[at : at + 1], at + 1) if at < len(text) else -1
            i = len(text) if close < 0 else close + 1
            continue
        elif (literal := LITERAL_ARG_RE.match(text, i)) is not None:
            if literal.group("open") is not None:
                # The key runs on below and holds the rest of the line.
                return KEY_OPEN + closer, held or (bool(closer) and prints(text[start : literal.end()]))
            i = literal.end()
            continue
        elif (env := MATH_ENV_RE.match(text, i)) is not None:
            end = env.end()
            after = (closer or "\\end") if env.group(1) == "begin" else "" if closer == "\\end" else closer
        elif text[i + 1 : i + 2] in ("[", "("):
            end = i + 2
            after = closer or "\\" + ("]" if text[i + 1] == "[" else ")")
        elif text[i + 1 : i + 2] in ("]", ")"):
            end = i + 2
            after = "" if closer == text[i:end] else closer
        else:
            # A backslash escapes the character after it, a backslash included.
            i += 2
            continue
        if after != closer:
            held = held or (bool(closer) and prints(text[start:i]))
            closer, start = after, end
        i = end
    return closer, held or (bool(closer) and prints(text[start:i]))


def open_half(line: str) -> int:
    """Where the first half of a label or option broken over two lines starts on line, a source line without its comment:
    the opener (OPENER_RE) of the first bracket that no ] after it on the line closes (\\bibitem[International
    Standards), or -1 for none. A ] in a group in braces that opens after the bracket ([Short {A [b] c}) or an escaped
    \\] closes nothing. It takes time linear in the line's length and reads the line only from the first opener's
    bracket on, so a long line without one costs a search for one, and one without a [ less."""
    if "[" not in line:
        return -1
    # Openers are found as the search below reaches them, so one that comes back early reads no later one.
    openers = (opener for opener in OPENER_RE.finditer(line) if not escaped(line, opener.end() - 1))
    first = next(openers, None)
    if first is None:
        return -1
    # No ] before the first bracket closes one, and a group opened before it keeps no ] from closing one after it.
    start = first.end() - 1
    ends = brace_ends(line, start)
    # Each ] from start on with where the innermost group in braces around it that opens from start on opens (-1 for
    # none).
    closers: list[tuple[int, int]] = []
    groups: list[int] = []
    i = start
    while i < len(line):
        char = line[i]
        if char == "\\":
            i += 2
            continue
        if char == "{" and i in ends:
            groups.append(i)
        elif char == "}" and groups and ends[groups[-1]] == i:
            groups.pop()
        elif char == "]":
            closers.append((i, groups[-1] if groups else -1))
        i += 1
    # From each ] on, the earliest place an innermost group around one opens: a later ] closes a bracket at b where
    # that place is before b, as no group opened after b holds it.
    earliest = [len(line)] * (len(closers) + 1)
    for k in range(len(closers) - 1, -1, -1):
        earliest[k] = min(earliest[k + 1], closers[k][1])
    k = 0
    opener: re.Match[str] | None = first
    while opener is not None:
        bracket = opener.end() - 1
        while k < len(closers) and closers[k][0] < bracket:
            k += 1
        if earliest[k] >= bracket:
            return opener.start()
        opener = next(openers, None)
    return -1


def close_half(line: str) -> int:
    """Where the second half of a label or option broken over two lines ends on line, a source line without its comment
    just below the first (open_half): the first ] from the line's start outside groups in braces ({X] Calibration}]) and
    math closed on the line (MATH_RE: Calibration $x$]), or -1 where a bracket, displayed math or math left open comes
    before any."""
    ends = brace_ends(line)
    i = 0
    while i < len(line):
        char = line[i]
        if char == "]":
            return i
        if char == "[" or line.startswith("\\[", i):
            return -1
        if char == "$" or line.startswith("\\(", i):
            math = MATH_RE.match(line, i)
            if math is None:
                return -1
            i = math.end()
        elif char == "\\":
            i += 2
        elif char == "{" and i in ends:
            i = ends[i] + 1
        else:
            i += 1
    return -1


def only_comment(line: str) -> bool:
    """Whether line is a comment and nothing more, which TeX reads past as if the lines around it were one."""
    return "%" in line and not strip_comment(line).strip()


def line_above(lines: Sequence[str], number: int) -> int:
    """The number (1-based) of the nearest line above line number that is more than a comment (only_comment); 0 for
    none."""
    for i in range(number - 2, -1, -1):
        if not only_comment(lines[i]):
            return i + 1
    return 0


def lines_above(lines: Sequence[str], first: int, last: int) -> list[int]:
    """line_above of each line from first to last (1-based, first <= last), the one of line first + k at index k, found
    in one pass down from first's, so a block of comment lines is read once however many lines it is above."""
    above = line_above(lines, first)
    found = [above]
    for i in range(first + 1, last + 1):
        if not only_comment(lines[i - 2]):
            above = i - 1
        found.append(above)
    return found


def leaves_open(line: str) -> bool:
    """Whether line, a source line comment and all, leaves the first half of a label or option open (open_half). A line
    without a % has no comment to take off, which is found without reading it further."""
    return open_half(strip_comment(line) if "%" in line else line) >= 0


def broken_halves(text: str, *, opened: bool = False) -> str:
    """text, a source text whose first line comes below a line that leaves the first half of a label or option open or
    not (opened: leaves_open), without its comments and without both halves of a label or option broken over two lines,
    which may print nothing, each half replaced by a space: a line's first half (open_half: \\bibitem[International
    Standards) and the next line's second (close_half: (2021)]{iso}), across lines that are only a comment. Below no
    first half, a bracket that starts a line is printed text (lie in (0,1].)."""
    kept: list[str] = []
    for source in text.split("\n"):
        line = strip_comment(source)
        if only_comment(source):
            kept.append(line)
            continue
        end = close_half(line) if opened else -1
        if end >= 0:
            line = " " + line[end + 1 :]
        start = open_half(line)
        opened = start >= 0
        kept.append(line[:start] + " " if opened else line)
    return "\n".join(kept)


def sure_words(text: str, above: str = "") -> dict[str, int]:
    """The words a source text prints for sure, with how often: its own_words outside its options, without what may print
    nothing (UNSURE_RE) and without either half of a label or option broken over two lines (broken_halves) - text's own
    lines, or the first's and the line above it (above, "" for none). Only these account for a word another line
    holds."""
    return sure_words_below(text, leaves_open(above))


def sure_words_below(text: str, opened: bool) -> dict[str, int]:
    """sure_words of text below a line that leaves the first half of a label or option open or not (opened: leaves_open),
    for a caller that reads each line above once for all the texts below it."""
    return own_words(
        UNSURE_RE.sub(lambda m: (m.group(1) or "") + " ", strip_options(broken_halves(text, opened=opened)))
    )


def ends_body(line: str) -> bool:
    """Whether a source line ends a display or a table (BODY_END_RE) and prints nothing after it: a comment, a \\label,
    a \\noindent, a space or the brace of a group around the table may follow, text may not."""
    code = strip_comment(line)
    end = BODY_END_RE.match(code)
    return end is not None and BARE_RE.fullmatch(printable(SPACE_RE.sub(" ", code[end.end() :]))) is not None


def last_words_above(lines: Sequence[str], number: int, text: str) -> int | None:
    """The line (1-based) above line number of a file whose last words are all a drag printed (text), where SyncTeX names
    line number alone for the drag and that line does not hold them; None where the line above, comments left out, ends
    with other words, or the drag printed none.

    TeX sets a paragraph's last printed line when it reads what ends the paragraph - a blank line, the next \\item, a
    formula's \\begin, an environment's \\end - and one word alone on that line has nothing beside it that SyncTeX could
    name instead. The \\end line of an environment TeX reads whole is left as it is (WHOLE_END_RE), as it stands for all
    the environment prints (rung_ladder)."""
    said = _printed(text)
    if not said or not 1 <= number <= len(lines) or WHOLE_END_RE.fullmatch(strip_comment(lines[number - 1])):
        return None
    if set(said) <= set(_printed(printable(lines[number - 1]))):
        return None
    above = number - 1
    while above and lines[above - 1].strip() and not strip_comment(lines[above - 1]).strip():
        above -= 1
    return above if above and _printed(printable(lines[above - 1]))[-len(said) :] == said else None


def whole_blocks(lines: Sequence[str], number: int) -> list[tuple[int, int]]:
    """The lines (1-based, inclusive) TeX read before it set any of them at line number of a file, so that SyncTeX names
    that line for each word they print; the block to look in first comes first, and the list is empty where line number
    is no such line.

    They are the environment that closes on the line, where TeX reads it whole (WHOLE_END_RE) or it holds the \\title,
    and all that stands above a command that prints the title (MAKES_TITLE_RE), on the line or in that environment (a
    beamer frame's \\titlepage)."""
    if not 1 <= number <= len(lines):
        return []
    code = strip_comment(lines[number - 1])
    blocks: list[tuple[int, int]] = []
    if ENV_TOK_RE.search(code):
        closing = [(a, b) for a, b, name in env_spans(lines) if b == number and name != "document"]
        blocks = [
            (a, b)
            for a, b in closing[-1:]
            if WHOLE_END_RE.fullmatch(code) or any(TITLE_RE.search(strip_comment(line)) for line in lines[a - 1 : b])
        ]
    first = blocks[0][0] if blocks else number
    if any(MAKES_TITLE_RE.search(strip_comment(line)) for line in lines[first - 1 : number]):
        blocks.append((1, number))
    return blocks


def said_once(lines: Sequence[str], blocks: Sequence[tuple[int, int]], text: str) -> tuple[int, int] | None:
    """The lines (1-based, inclusive) that write what a drag printed (text) in the first of blocks that writes it at all,
    None where it writes it twice, no block does, or the drag printed no word.

    What was printed is sought whole, the shortest words and the numbers too: its words in their order with nothing
    printed between them. Of several words the first and the last may be cut, as a box cuts them; a word alone is a word
    of its own. Where no block writes it whole - names a class sets side by side stand in commands of their own, and a
    mark is printed after them - its runs of two words or more that a block writes once are its places, all of them
    together, if they hold most of its words. A place in an option ([Short title], which a page's header prints) counts
    only where there is no other, and a word printed in capitals is sought in any case, as a class prints a name
    written otherwise."""
    said = _PRINTED_RE.findall(text)
    written = [_Written.of(lines, *block, read) for block in blocks for read in (strip_options, str)]
    for place in written if said else ():
        found = place.places(said)
        if found:
            return found[0] if len(found) == 1 else None
    return next((runs for place in written if (runs := _runs_said(place, said)) is not None), None)


@dataclass(frozen=True)
class _Written:
    """The words some lines of a file print, in order and each followed by a space (words), first the number (1-based) of
    the first of the lines, and starts where in words each line begins."""

    words: str
    first: int
    starts: Sequence[int]

    @classmethod
    def of(cls, lines: Sequence[str], first: int, last: int, read: Callable[[str], str]) -> "_Written":
        """The words lines first..last print (printable) as read takes each line."""
        words = ""
        starts: list[int] = []
        for line in lines[first - 1 : last]:
            starts.append(len(words))
            words += "".join(m.group() + " " for m in _PRINTED_RE.finditer(printable(read(line))))
        return cls(words, first, starts)

    def places(self, said: Sequence[str]) -> list[tuple[int, int]]:
        """The lines (1-based, inclusive) of each place that writes the words said in their order (said_once)."""
        asked = " ".join(f"(?i:{re.escape(w)})" if len(w) > 1 and w.isupper() else re.escape(w) for w in said)
        if len(said) == 1:
            asked = r"(?<!\S)" + asked + r"(?!\S)"
        spans = (m.span() for m in re.finditer(asked, self.words))
        return [(self._line(start), self._line(end - 1)) for start, end in spans]

    def _line(self, at: int) -> int:
        """The number of the line that holds index at of words."""
        return self.first + bisect_right(self.starts, at) - 1


def _runs_said(written: _Written, said: Sequence[str]) -> tuple[int, int] | None:
    """The lines (1-based, inclusive) from the first to the last of the runs of said, of two words or more and each as
    long as it can be, that written holds at one place, None where they hold no more than half of said's words."""
    found: list[tuple[int, int]] = []
    held = start = 0
    while start < len(said) - 1:
        end = start + 2
        while end < len(said) and written.places(said[start : end + 1]):
            end += 1
        places = written.places(said[start:end])
        if len(places) == 1:
            found += places
            held += end - start
        start = end if places else start + 1
    return (min(a for a, _ in found), max(b for _, b in found)) if held * 2 > len(said) else None


_PRINTED_RE = re.compile(r"[^\W_]+")  # a word or a number, the shortest too


def _printed(text: str) -> list[str]:
    """The words and numbers of a text in order, in lower case, the shortest too."""
    return [m.group().lower() for m in _PRINTED_RE.finditer(text)]


def leaves_paragraph(lines: Iterable[str]) -> bool:
    """Whether source lines that follow each other may hold more than the text of one paragraph: an \\item, a heading,
    either end of an environment, or a line that prints no text of its own (BARE_RE: a blank one, a picture)."""
    return any(
        ITEM_RE.match(line)
        or SECTION_RE.match(line)
        or ENV_TOK_RE.search(line)
        or BARE_RE.fullmatch(printable(strip_options(line)))
        for line in lines
    )


def dragged_body(
    printed: Mapping[str, int],
    lines: Sequence[str],
    lo: int,
    hi: int,
    named: Collection[int],
    lent: Mapping[int, str],
) -> tuple[int, int] | None:
    """The part of SyncTeX's range lo..hi (1-based, inclusive) in the display or table the drag is on, the innermost of
    nested ones, or None when it is on none or no \\end line of one is in the range.

    TeX sets a display when it reads its \\end line, and a tabularx after all of its rows, so SyncTeX names that line
    (ends_body) for all of the body, and a body of symbols prints no word that says so. Where the box lies does: it is
    on the body when every line of the range that SyncTeX names for what the box prints is the body's. named is those
    lines (limn.pins.location.source.named_lines); a box around the text, a picture or another display beside the body
    has one that is not. Nor is the \\begin line the body's: TeX has set nothing of it there, and a macro that ends the
    text above may have read on to that line.

    A box that goes on into the text is on no body alone. SyncTeX may name the last words of the text by the body, so
    that is told by a word token too (printed_words): one that the drag printed, that a line of the range outside the
    body may print, and that the body holds neither as a word nor as a command. A shorter word tells nothing: a_n prints
    as "an". lent is what the macros print that a line calls, by the line's number (macro_calls): words of that line,
    though the lines are read as they are written for where a body ends."""
    within = [k for k in named if lo <= k <= hi]
    if not within or hi > len(lines) or not any(ends_body(lines[k - 1]) for k in range(lo, hi + 1)):
        return None
    bodies = [
        (first, last)
        for first, last, name in env_spans(lines)
        if lo <= last <= hi
        and BODY_ENV_RE.fullmatch(name)
        and ends_body(lines[last - 1])
        and all(first < k <= last for k in within)
    ]
    if not bodies:
        return None
    first, last = max(bodies)
    body = keyless("\n".join(strip_comment(line) for line in lines[first - 1 : last]))
    body += "".join("\n" + lent[k] for k in range(first, last + 1) if k in lent)
    held = own_words(body).keys() | word_counts(body).keys()
    beside = (
        own_words(source_of(lines, k) + "\n" + lent.get(k, "")) for k in range(lo, hi + 1) if not first <= k <= last
    )
    if any(w in printed and w not in held for words in beside for w in words):
        return None
    return max(first, lo), last


def drop_closing_lines(
    tw: TokenWeights,
    printed: Mapping[str, int],
    lines: Sequence[str],
    lo: int,
    hi: int,
    named: Collection[int] = (),
) -> tuple[int, int]:
    """SyncTeX's range lo..hi (1-based, inclusive) without the lines at its ends that the drag is not on.

    LuaTeX's SyncTeX names the space at the end of a paragraph's last printed line, and the gap below it, by the line
    that ended the paragraph - the blank line after it, the next \\item, the \\end of its list or the \\begin of one that
    follows - and scatters other points onto such lines further off, \\end{document} among them. A drag across a last line
    came back with that line too, and the paragraph rung widened from it ran on into the next block (observed: a
    heading, a figure, a whole list, and a list above the heading box a drag was on, saved at 0%).

    The lines beside a display or a table that the drag is on go before this is asked (dragged_body).

    named is the lines SyncTeX names for what the box prints (limn.pins.location.source.named_lines), empty when that
    is not known. An end line that is not one of them, while the rest of the range holds one, was named for white space:
    the gap between two printed lines or the end of a short one, which SyncTeX names by whatever TeX set near it, a
    picture at the top of the column among them. It goes, unless a line beyond it is one of them - the last line of a
    block that TeX read whole is named for all of the block, a verbatim's \\end - or it holds a word the drag printed
    more often than the lines of the rest print it for sure - the points of a box may miss a line it holds. It is asked
    of the lines that what follows leaves, which holds for the ends of a range whose named lines are not known as well.

    printed is every word token of the drag's printed text with its count (printed_words). A line drawing a picture
    (PICTURE_RE) never goes, nor one holding a weighed word (tw). An end line with nothing printable but options
    (printable, BARE_RE: blank, a comment, a bare \\begin, \\end or \\item) goes unless it holds a word the drag
    printed. A line with something in math prints symbols though its commands print no word (math_spans: \\alpha in an
    equation, opened in the range or above it): as the range's last line it stays, the drag having gone on into the
    equation, and as its first line it goes like any such line, as SyncTeX may name a drag on the paragraph below an
    equation for the equation. A line goes otherwise only on three counts together: it holds a word the drag did not
    print, every word the drag printed that it holds is accounted for by the rest of the range, and another line of
    the range is the drag's - it holds a weighed word, or every word it has was printed. The lines
    that ended the drag's paragraph follow it, so the range's first line goes on these counts only when it holds no word
    the drag printed: one that does is where the drag begins, though a line below repeats the word (a caption the
    paragraph under the figure quotes). A blank or \\end line (WITHOUT_TEXT_RE) stays when the line above it holds,
    outside options and a heading's title (HEADING_RE: no paragraph, though a run-in \\paragraph's body after it is), a
    word the drag printed more often than the rest of the range prints it for sure (sure_words) - from the first line of
    an argument one of its lines closes, every time it holds the word counted: it ended that line's paragraph, and
    SyncTeX named it for the paragraph's last word (a drag on "more." came back from the blank line after it to an [h!]
    figure's picture). A blank first line so kept hands the range to the line above it, which the paragraph rung would
    not widen to from a blank edge (para_bounds); it only adds that line, as trace_range defaults to the paragraph rung
    where the line's environment would leave out the rest. The range takes in no other line outside SyncTeX's. A word
    printed n times is accounted for by n other lines printing it for sure (sure_words): a line may hold a word twice
    and print one of them, and an option (OPTION_RE: [colback=white], [scale=.7], written after a space or not) may
    print nothing; a bracket in prose or after a command that takes none, an \\item's label or a citation's note prints.
    What may or may not print (UNSURE_RE: a bibliography label, a bracket starting a line; broken_halves: either half
    of one broken over two lines) counts for the line holding it and accounts for no other line's word, so reading it
    either way keeps a line rather than losing the drag's. So a line of common words the drag printed stays though its weights left them out, the next item goes
    though it shares a common word with the drag's item, and a file too small to weigh any word still loses the next
    item it never printed. One line always stays, so a lone \\end line naming a table's cells or a title is weighed as
    it came, and a range none of whose lines is the drag's is left whole for the text path to judge.
    A range outside the file is returned as it is (compute_levels clamps).

    A command may print an argument that looks like a key or path (PRINTED_ARG_RE: \\url, \\path, \\texttt, a run-in
    \\textbf{Baseline:}): what in it looks like a key or path never makes a line foreign, but those the drag printed are
    the line's own, so a line holding only such an argument stays when the drag printed it; one glued to a letter prints
    with it as one word, nested or not (Open\\texttt{FOAM}, \\textbf{\\emph{Open}}\\texttt{FOAM}), but for \\citetext's,
    which sits in the citation's parentheses. The keys a reference, citation or bibliography command names and the file
    a command reads print nothing, however they are spelled (KEY_COMMAND_RE: \\label{pipeline}, though a \\label is
    often named after its figure, \\parencites(see {(online)})(){smith}{jones}, whose notes print); in any other command
    an argument is a key only by its colon, slash or extension (KEY_ARG_RE). The words of an argument the line closes,
    and a picture in it, are the line's own too (source_of): SyncTeX names the line for all of them, so a two-line
    caption's second line stays when the drag printed only the first."""
    if not 1 <= lo <= hi <= len(lines):
        return lo, hi
    texts = [printable(line) for line in lines[lo - 1 : hi]]
    counts = [word_counts(text) for text in texts]
    # What SyncTeX names each line for: the line with the argument it closes (source_of).
    sources = [source_of(lines, i) for i in range(lo, hi + 1)]
    # Every word a line may print, the keys and paths its commands print included: those the drag printed are the line's.
    loose = [own_words(text) for text in sources]
    # The words of what SyncTeX names each line for, outside options (which may print nothing): the drag begins there.
    firm = [own_words(strip_options(text)) for text in sources]
    starts = [source_start(lines, i) for i in range(lo, hi + 1)]
    # The number of the line each line of the range is read below (lines_above, 0 for none).
    aboves = lines_above(lines, lo, hi)
    found_above: dict[int, int] = {}
    # Whether a line leaves a bracket open, by its number: comment lines in a row are all read below one line.
    found_open: dict[int, bool] = {}

    def opened_above(number: int) -> bool:
        """Whether the line above line number (line_above), a line of the range or one a line of the range is named
        for, leaves the first half of a label or option open (leaves_open). The line is taken from aboves for a line of
        the range and found once for one above it, and each line is read once in this call."""
        if number >= lo:
            above = aboves[number - lo]
        else:
            if number not in found_above:
                found_above[number] = line_above(lines, number)
            above = found_above[number]
        if above not in found_open:
            found_open[above] = above > 0 and leaves_open(lines[above - 1])
        return found_open[above]

    # Whether anything that prints in math sits in math on each line of the range (range_math), and on a line asked
    # about (in_math), found when first asked.
    math: list[bool] = []
    found_math: dict[int, bool] = {}

    def range_math() -> list[bool]:
        """Whether anything that prints in math sits in math on each line of the range (math_spans), read once in this
        call. Math open at the range's first line is read from the first line of its paragraph, as math spans no blank
        line, and a line above the range without a delimiter (MATH_MARK_RE) is not parsed unless a key left open above
        holds it; where the paragraph runs on more than MATH_REACH lines above the range, no line is read and none is in
        math."""
        if not math:
            first = lo
            while first > 1 and first > lo - MATH_REACH and lines[first - 2].strip():
                first -= 1
            if first > 1 and lines[first - 2].strip():
                math.extend([False] * (hi - lo + 1))
            else:
                closer = ""
                for line in lines[first - 1 : lo - 1]:
                    if closer.startswith(KEY_OPEN) or MATH_MARK_RE.search(line):
                        closer = math_spans(line, closer)[0]
                for line in lines[lo - 1 : hi]:
                    closer, held = math_spans(line, closer)
                    math.append(held)
        return math

    def in_math(i: int) -> bool:
        """Whether anything that prints in math sits in math on line i of the range (range_math), found once for each
        line in this call. A line that would hold nothing in math were all of it in math (UNCLOSED) reads no other
        line."""
        if i not in found_math:
            found_math[i] = math_spans(lines[i - 1], UNCLOSED)[1] and range_math()[i - lo]
        return found_math[i]

    # The words a line prints for sure (sure_words): they account for the drag's words on other lines.
    sure = [sure_words_below(lines[i - 1], opened_above(i)) for i in range(lo, hi + 1)]

    def held(rest: range) -> dict[str, int]:
        """Every word the lines of rest print for sure with how often: each line once, from the first line of what
        SyncTeX names any of them for (source_start) to the last (sure_words)."""
        if not rest:
            return {}
        first = min(starts[j - lo] for j in rest)
        return sure_words_below("\n".join(lines[first - 1 : rest.stop - 1]), opened_above(first))

    holds = [any(t in text for t, _ in tw) for text in texts]
    foreign = [any(w not in printed for w in c) for c in counts]
    drags = [holds[k] or (bool(counts[k]) and not foreign[k]) for k in range(len(texts))]
    # What each line is on its own (closes, stays, bare), by its number: the loop below asks again about a line it keeps
    # at one end while it trims the other, and a line is read once in this call.
    found_closes: dict[int, bool] = {}
    found_stays: dict[int, bool] = {}
    found_bare: dict[int, bool] = {}

    def closes(i: int) -> bool:
        """Whether line i is blank or an \\end line (WITHOUT_TEXT_RE), outside its comment."""
        if i not in found_closes:
            found_closes[i] = WITHOUT_TEXT_RE.fullmatch(strip_comment(lines[i - 1])) is not None
        return found_closes[i]

    def stays(i: int) -> bool:
        """Whether line i of the range never goes: it holds a weighed word, or what SyncTeX names it for draws a
        picture (PICTURE_RE)."""
        if i not in found_stays:
            k = i - lo
            found_stays[i] = holds[k] or PICTURE_RE.search(strip_comment(sources[k])) is not None
        return found_stays[i]

    def bare(i: int) -> bool:
        """Whether line i of the range holds no word the drag printed and nothing printable but options (BARE_RE)."""
        if i not in found_bare:
            mine = any(w in printed for w in loose[i - lo])
            found_bare[i] = not mine and BARE_RE.fullmatch(printable(strip_options(lines[i - 1]))) is not None
        return found_bare[i]

    def ends_above(i: int, rest: range) -> bool:
        """Whether line i, blank or an \\end line, ended the paragraph above it for a word the drag printed there: the
        line above holds, outside options and a heading's title (HEADING_RE, which is no paragraph), a word the drag
        printed more often than the lines of rest print it for sure (held), every time they hold it counted."""
        if i < 2 or not closes(i):
            return False
        above = own_words(strip_options(HEADING_RE.sub(" ", source_of(lines, i - 1))))
        rest_words = held(rest)
        return any(w in printed and rest_words.get(w, 0) < printed[w] for w in above)

    def prints_none(i: int, rest: range) -> bool:
        """Whether line i, an end of the range left, prints nothing of the drag's (bare) and is none of the lines that
        never go (stays). A last line in math is where the drag went on; a first line may be where SyncTeX names a drag
        below it for."""
        return bare(i) and not stays(i) and not (i >= rest.stop and in_math(i))

    def beside(i: int, rest: range) -> bool:
        """Whether line i, an end of the range left, was named for white space alone: SyncTeX names a line of rest for
        what the box prints but neither line i nor one beyond it, and the lines of rest print every word of line i that
        the drag printed, as often as it did."""
        if ends_above(i, rest):
            return False
        if prints_none(i, rest):
            return True
        if not any(j in named for j in rest):
            return False
        first, last = min(named), max(named)
        if first <= i <= last or (i == first - 1 and not lines[i].strip()):
            return False  # a blank line is named for the last word of the paragraph above it
        rest_words = held(rest)
        return all(rest_words.get(w, 0) >= printed[w] for w in loose[i - lo] if w in printed)

    def goes(i: int, rest: range) -> bool:
        """Whether line i, an end of the range left, is not the drag while the lines of rest stay."""
        k = i - lo
        if stays(i) or ends_above(i, rest):
            return False
        if prints_none(i, rest):
            return True
        mine = [w for w in loose[k] if w in printed]
        if i < rest.start and any(w in printed for w in firm[k]):
            return False
        accounted = all(sum(1 for j in rest if w in sure[j - lo]) >= printed[w] for w in mine)
        return foreign[k] and accounted and any(drags[j - lo] for j in rest)

    def without(a: int, b: int, gone: Callable[[int, range], bool]) -> tuple[int, int]:
        """a..b without the lines at its ends that are gone while the rest stays; one line is left at least."""
        while a < b:
            if gone(b, range(a, b)):
                b -= 1
            elif gone(a, range(a + 1, b + 1)):
                a += 1
            else:
                break
        return a, b

    a, b = without(lo, hi, goes)
    # The named lines only take more off what is left: a line SyncTeX names stays where it would without them.
    if named:
        a, b = without(a, b, beside)
    if a > 1 and not lines[a - 1].strip() and ends_above(a, range(a + 1, b + 1)):
        a -= 1
    return a, b


def expand_block(lines: Sequence[str], lo: int, hi: int, envs: Sequence[str]) -> tuple[int, int, BlockKind]:
    """Expands the selected lines to the enclosing environment named in envs (--float-envs) or paragraph boundary. Used to determine the default level.

    An environment must be closed by a \\end of the same name - without matching the name, the selection
    leaks into an adjacent float (observed: selecting one table pulled in 109 lines). A \\begin or \\end in a comment
    opens and closes nothing."""
    n = len(lines)
    if not n:
        return lo, hi, "none"
    code = [strip_comment(line) for line in lines]
    lo, hi = max(1, min(lo, n)), max(lo, min(hi, n))
    alt = "|".join(re.escape(e) for e in envs)
    b_re = re.compile(r"\\begin\{(" + alt + r")(\*?)\}")
    e_re = re.compile(r"\\end\{(" + alt + r")(\*?)\}")

    for i in range(lo - 1, -1, -1):
        if e_re.search(code[i]) and i < lo - 1:
            break
        m = b_re.search(code[i])
        if not m:
            continue
        env = m.group(1) + m.group(2)
        close = re.compile(r"\\end\{" + re.escape(env) + r"\}")
        opens = re.compile(r"\\begin\{" + re.escape(env) + r"\}")
        depth = 0
        for j in range(i + 1, n):
            if opens.search(code[j]):
                depth += 1
            if close.search(code[j]):
                if depth:
                    depth -= 1
                    continue
                return i + 1, j + 1, "float" if m.group(1) in FLOAT_KINDS else "block"
        break

    a, b = para_bounds(lines, lo, hi)
    return a, b, "paragraph"


_PARAGRAPH_BREAKS = frozenset({r"\par", r"\newpage", r"\clearpage", r"\cleardoublepage"})


def _paragraph_edges(line: str) -> tuple[bool, bool]:
    """Whether a command separates this line from the preceding or following line, respectively.

    A leading break starts new text, a trailing break ends the current text, and a standalone break does both.
    A break between words cannot split a source line. Skip escaped commands, literal arguments and comments.
    """
    if "\\" not in line:
        return False, False
    code = _candidate_code(line).strip()
    pos = 0
    before = after = False
    while token := CONTROL_TOKEN_RE.search(code, pos):
        if token[0] in _PARAGRAPH_BREAKS:
            before |= token.start() == 0
            after = token.end() == len(code)
        pos = _after_literal(code, token)
    return before, after


def para_bounds(lines: Sequence[str], lo: int, hi: int, *, verbatim: bool = False) -> tuple[int, int]:
    """Expand lo..hi (1-based, inclusive) up to blank lines, headings and explicit paragraph or page breaks.

    Only the two outer edges may grow. A break inside the selected range never removes selected lines.
    In a verbatim environment commands are printed literally.
    """

    def edges(number: int) -> tuple[bool, bool]:
        """Return the boundaries before and after the given source line. A blank stops both directions."""
        line = lines[number - 1]
        if not line.strip():
            return True, True
        return (False, False) if verbatim else _paragraph_edges(line)

    a, b = lo, hi
    while a > 1 and not edges(a)[0] and not SECTION_RE.match(lines[a - 2]) and not edges(a - 1)[1]:
        a -= 1
    while b < len(lines) and not edges(b)[1] and not SECTION_RE.match(lines[b]) and not edges(b + 1)[0]:
        b += 1
    return a, b


def title_line(lines: Sequence[str], spans: Sequence[tuple[int, int, str]]) -> int:
    """The line (1-based) down to which a file gives its front matter, 0 for none: the last command that prints the title
    (MAKES_TITLE_RE) or the \\end of an environment that holds the \\title, and the line above the document's \\begin
    where neither is. spans are the file's environments (env_spans)."""
    code = [strip_comment(line) for line in lines]
    made = [n for n, line in enumerate(code, 1) if MAKES_TITLE_RE.search(line)]
    made += [b for a, b, name in spans if name != "document" and any(map(TITLE_RE.search, code[a - 1 : b]))]
    return max(made or [a - 1 for a, _b, name in spans if name == "document"], default=0)


def command_piece(lines: Sequence[str], first: int, number: int) -> tuple[int, int] | None:
    """The lines (1-based, inclusive) of the commands, with their options and arguments, that line number holds a part
    of, where nothing else is written on them; None where text stands beside a command there. first is a line at or
    above number that no group opened above it runs on to.

    A title, an author and an affiliation are such commands: each is set by itself, though no blank line parts them."""
    start = first
    while start <= number:
        end, depth = start, brace_depth(lines[start - 1])[0]
        while depth > 0 and end < len(lines):
            depth += brace_depth(lines[end])[0]
            end += 1
        if number <= end:
            beside = _outside_groups("\n".join(strip_comment(line) for line in lines[start - 1 : end]))
            written = COMMAND_RE.sub("", strip_options(beside)).strip(" \t\n*")
            return (start, end) if beside.lstrip().startswith("\\") and not written else None
        start = end + 1
    return None


def _outside_groups(code: str) -> str:
    """A source text without its groups in braces, each left as an empty one; an escaped brace is left out too."""
    kept: list[str] = []
    depth = 0
    for char in re.sub(r"\\[{}]", " ", code):
        if char == "}":
            depth = max(depth - 1, 0)
        elif not depth and char != "{":
            kept.append(char)
        depth += char == "{"
    return "".join(kept)


def heading_piece(lines: Sequence[str], number: int) -> tuple[int, int] | None:
    """The lines (1-based, inclusive) of the heading line number holds a part of, down to the \\label lines right below
    it; None where that line is no heading's, or the heading is run in with the text after it."""
    first = number
    while first > 1 and lines[first - 1].strip() and not SECTION_RE.match(lines[first - 1]):
        first -= 1
    heads = SECTION_RE.match(lines[first - 1]) and not RUN_IN_HEADING_RE.match(lines[first - 1])
    piece = command_piece(lines, first, first) if heads else None
    if piece is None:
        return None
    last = piece[1]
    while last < len(lines) and LABEL_LINE_RE.fullmatch(strip_comment(lines[last])):
        last += 1
    return (first, last) if number <= last else None


def _own_piece(
    lines: Sequence[str], spans: Sequence[tuple[int, int, str]], a: int, b: int, lo: int, hi: int
) -> tuple[int, int]:
    """The paragraph a..b around the lines lo..hi without what is set apart from them though no blank line parts it: what
    stands above a heading that lo is on, and below it where it is set on lines of its own (heading_piece) that hold hi
    too; and in the front matter
    (title_line) the commands above lo's and below hi's (command_piece). The line that prints the title stands for all
    of it, and keeps the paragraph."""
    heading = heading_piece(lines, lo)
    if heading is not None:
        return heading[0], (heading[1] if hi <= heading[1] else b)
    if SECTION_RE.match(lines[lo - 1]):
        return lo, b
    end = title_line(lines, spans)
    if hi > end or MAKES_TITLE_RE.search(strip_comment(lines[hi - 1])):
        return a, b
    above, below = command_piece(lines, a, lo), command_piece(lines, a, hi)
    return (above[0] if above else a), (min(b, below[1]) if below else b)


def item_bounds(
    lines: Sequence[str], spans: Sequence[tuple[int, int, str]], first: int, last: int, lo: int, hi: int
) -> tuple[int, int] | None:
    """The lines of the list items lo..hi are on, where first..last (1-based, inclusive) is the inside of the
    environment that holds them and spans are the file's environments (env_spans): from the \\item line that heads lo's
    item to the line before the first \\item below hi, or to last. Each \\item starts a paragraph in LaTeX, so a drag on
    one item is not on the next.

    An \\item inside an environment nested in first..last (a list inside an item) heads an item of that list, not of
    this one; a line that opens one with \\item before its \\begin is this list's. None when no \\item of this
    environment's own is at or above lo: first..last is not a list, or lo is above its first item."""
    inner = [(a, b) for a, b, _name in spans if first <= a and b <= last]

    def heads_item(k: int) -> bool:
        """Whether line k starts an item of this environment's own."""
        return ITEM_RE.match(lines[k - 1]) is not None and not any(a < k <= b for a, b in inner)

    start = next((k for k in range(lo, first - 1, -1) if heads_item(k)), None)
    if start is None:
        return None
    stop = next((k - 1 for k in range(hi + 1, last + 1) if heads_item(k)), last)
    return start, stop


def is_list(lines: Sequence[str], spans: Sequence[tuple[int, int, str]], k: int) -> bool:
    """Whether spans[k] (env_spans, in its order) is a list: not a verbatim block, with an \\item line of its own
    strictly between its \\begin and \\end lines. An \\item on those two lines is not read. One inside an environment
    nested in it is that environment's, also where the two open on one line: env_spans lists an environment when it
    closes, inner ones first, so a span listed before k and lying within k's lines is nested in it."""
    first, last, name = spans[k]
    if name in VERBATIM_ENVS:
        return False
    inner = [(a, b) for a, b, _name in spans[:k] if first <= a and b <= last]
    return any(
        ITEM_RE.match(lines[j - 1]) is not None and not any(a < j <= b for a, b in inner)
        for j in range(first + 1, last)
    )


def left_open(lines: Sequence[str], a: int, b: int) -> bool:
    """Whether lines a to b - 1 (1-based) leave open a group in braces they open. A brace closing a group opened above
    line a does not cancel one opened after it (} goes on\\footnote{ leaves the note open)."""
    depth = low = 0
    for i in range(a, b):
        opens, closes = brace_depth(lines[i - 1])
        low = min(low, depth - closes)
        depth += opens
    return depth > low


def closes_above(lines: Sequence[str], a: int, b: int) -> bool:
    """Whether lines a to b - 1 (1-based) close a group in braces opened above line a (} goes on. closes the
    \\parbox{ a list above it sits in, also one opened above the paragraph's first line)."""
    depth = 0
    for i in range(a, b):
        opens, closes = brace_depth(lines[i - 1])
        if depth - closes < 0:
            return True
        depth += opens
    return False


def ends_paragraph(lines: Sequence[str], spans: Sequence[tuple[int, int, str]], k: int, lo: int, start: int) -> bool:
    """Whether spans[k] (env_spans, in its order) is a list that ends the paragraph a drag from line lo is in, or
    starts it after its \\end, that paragraph's text running from line start (1-based) on: a list (is_list) not set
    inline (INLINE_LISTS), on lines of its own (its \\begin first on its line and its \\end last but for a comment, no
    other \\begin or \\end of its name on either line), outside every group in braces opened from line start on
    (left_open) and, for a list above line lo, every group opened above the line after its \\end that a brace from
    there to line lo closes (closes_above), and with every environment around it but document opening above line lo
    and closing below it, none of them a verbatim block.

    So a list inside a box set in the text that the drag starts outside, or on the line it opens or closes (a
    minipage), inside a list the drag starts outside, or in a command's argument opened or closed in the paragraph
    (\\parbox{..}{..}, \\footnote{..}) is part of it, and one a verbatim block holds is text it prints. One with text
    before its \\begin or after its \\end, or another list of its name opening or closing on those lines, cannot be cut
    from it by whole lines. A drag inside such a box or argument is in a paragraph of its own there, which a list in it
    ends, or starts after it, the same way."""
    first, last, name = spans[k]
    if name in INLINE_LISTS or not is_list(lines, spans, k):
        return False
    own = r"\\(begin|end)\{%s\}" % re.escape(name)
    head, tail = strip_comment(lines[first - 1]), strip_comment(lines[last - 1])
    alone = (
        re.match(r"\s*\\begin\{%s\}" % re.escape(name), head) is not None
        and re.findall(own, head) == ["begin"]
        and re.search(r"\\end\{%s\}\s*$" % re.escape(name), tail) is not None
        and re.findall(own, tail) == ["end"]
    )
    if not alone or left_open(lines, start, first) or (last < lo and closes_above(lines, last + 1, lo + 1)):
        return False
    around = [(a, b, name) for a, b, name in spans[k + 1 :] if a <= first and last <= b and name != "document"]
    return all(a < lo < b and name not in VERBATIM_ENVS for a, b, name in around)


def trim_comments(lines: Sequence[str], a: int, b: int) -> tuple[int, int]:
    """Trims leading/trailing pure-comment lines (starting with %). Does nothing if every line is a comment.

    In a manuscript where one paragraph is one line, this stops a trailing TODO comment from becoming the tail of the pin range and its anchor."""
    x, y = a, b
    while x <= y and is_comment(lines[x - 1]):
        x += 1
    while y >= x and is_comment(lines[y - 1]):
        y -= 1
    return (a, b) if x > y else (x, y)


def env_spans(lines: Sequence[str]) -> list[tuple[int, int, str]]:
    """(start line, end line, name) - every environment paired up by matching name and depth. A \\begin inside a comment is ignored."""
    stack: list[tuple[str, int]] = []
    spans: list[tuple[int, int, str]] = []
    for i, ln in enumerate(lines):
        for m in ENV_TOK_RE.finditer(strip_comment(ln)):
            name = m.group(2).strip()
            if m.group(1) == "begin":
                stack.append((name, i + 1))
                continue
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == name:
                    spans.append((stack[k][1], i + 1, name))
                    del stack[k:]
                    break
    return spans


def end_document_at(line: str) -> int:
    """Where line's code ends the document environment - an \\end{document} as env_spans reads it (ENV_TOK_RE) - or -1.
    A \\verb's text (from the character after it, after a star, to that character's next use) and the line's comment
    (from an unescaped %) are no code. It takes time linear in the line's length."""
    i = 0
    while i < len(line):
        char = line[i]
        if char == "%":
            return -1
        if char != "\\":
            i += 1
            continue
        if line.startswith("verb", i + 1) and not line[i + 5 : i + 6].isalpha():
            at = i + 6 if line[i + 5 : i + 6] == "*" else i + 5
            close = line.find(line[at : at + 1], at + 1) if at < len(line) else -1
            if close < 0:
                return -1
            i = close + 1
            continue
        token = ENV_TOK_RE.match(line, i)
        if token is not None and token.group(1) == "end" and token.group(2).strip() == "document":
            return i
        # A backslash escapes the character after it, a backslash or a % included.
        i += 2
    return -1


def document_body(lines: Sequence[str], spans: Sequence[tuple[int, int, str]]) -> tuple[int, int] | None:
    """The lines (1-based, inclusive) a paragraph of the document body may hold, from spans (env_spans): those between
    \\begin{document} and \\end{document}, and the \\begin or \\end line too when text of the body shares it (after
    the \\begin, before the \\end). None when lines have no document body - an \\input chapter, or a pair that is only
    printed: one whose \\begin is not the first thing on its line (\\verb|\\begin{document}|), whose \\end is no code
    of its line (end_document_at: in a \\verb's text, which env_spans pairs with the real \\begin), or that lies inside
    another environment (a verbatim block showing a file)."""
    for a, b, name in spans:
        if name != "document" or any(c <= a and b <= d and (c, d) != (a, b) for c, d, _name in spans):
            continue
        opened = re.match(r"\s*\\begin\{\s*document\s*\}(.*)", strip_comment(lines[a - 1]))
        if opened is None:
            continue
        closing = lines[b - 1]
        cut = end_document_at(closing)
        if cut < 0:
            continue
        first = a if opened.group(1).strip() else a + 1
        last = b if closing[:cut].strip() else b - 1
        return first, last
    return None


def snippet(lines: Sequence[str], lo: int, hi: int, cap: int = 80) -> str:
    """Lines lo..hi (1-based, inclusive) numbered in a 5-wide column; beyond cap lines, a Korean "(N줄 더)" tail."""
    chunk = lines[lo - 1 : hi]
    extra = len(chunk) - cap
    if extra > 0:
        chunk = chunk[:cap]
    out = "\n".join("%5d  %s" % (lo + k, t) for k, t in enumerate(chunk))
    return out + ("\n      ... (%d줄 더)" % extra if extra > 0 else "")


def find_level(levels: Sequence[Level], key: str) -> Level | None:
    """The ladder level named key, or the level that absorbed it (its "merged" list); None when neither exists."""
    for lv in levels:
        if lv["level"] == key or key in lv.get("merged", ()):
            return lv
    return None


def compute_levels(lines: Sequence[str], raw_lo: int, raw_hi: int, envs: Sequence[str]) -> dict[str, Any]:
    """The range ladder as an answer's fields: rung_ladder's rungs, the name of the default rung, its lines and the
    kind - what a pick's body and GET /api/snippet?levels=1 carry.

    A caller that works with the rungs themselves takes rung_ladder instead: read back out of this mapping every rung
    is Any, and a rung's own line numbers are what the snippet asks its marks by (limn.pins.location.range)."""
    levels, default, kind = rung_ladder(lines, raw_lo, raw_hi, envs)
    return {"levels": levels, "default_level": default["level"], "lo": default["lo"], "hi": default["hi"], "kind": kind}


def holding_default(lines: Sequence[str], raw_lo: int, raw_hi: int, envs: Sequence[str]) -> tuple[Level, str]:
    """The default rung and kind (rung_ladder) for a default that must hold raw_lo..raw_hi: rung_ladder's own where it
    does, else the paragraph rung, which always does - where rung_ladder's is the environment that closes on raw_lo."""
    levels, default, kind = rung_ladder(lines, raw_lo, raw_hi, envs)
    if default["lo"] <= raw_lo <= raw_hi <= default["hi"]:
        return default, kind
    para = find_level(levels, "para")
    assert para is not None  # rung_ladder always adds the paragraph rung
    return para, "paragraph" if para["level"] == "para" else kind


_END_ALONE_RE = re.compile(r"\s*\\end\{[^{}]*\}\s*")


def rung_ladder(lines: Sequence[str], raw_lo: int, raw_hi: int, envs: Sequence[str]) -> tuple[list[Level], Level, str]:
    """The range ladder as values: every rung, the default rung, and the kind.

    The rungs are the dragged line / the paragraph (trailing comments excluded) / the enclosing environments,
    innermost to outermost, up to 3 levels. envs are the float environments (--float-envs) a selection expands to by
    default. In a list the paragraph rung never runs past the items the drag is on (item_bounds), and it is the default
    there, the list being the environment rung above it. A drag on an environment's \\end line alone defaults to that
    environment: TeX sets one it reads whole (a beamer frame) at that line, which tells none of its paragraphs.

    Snippets are included up front so the client can switch levels without a server round trip. There is no
    section level - that would easily produce hundred-line ranges, against the "hand over only a line range" principle."""
    n = len(lines)
    raw_lo = max(1, min(raw_lo, n))
    raw_hi = max(raw_lo, min(raw_hi, n))
    levels: list[Level] = []

    def add(level: str, lo: int, hi: int, label: str, env: str | None = None) -> None:
        """Append a rung, or replace the rung with the same range and list the replaced name under merged."""
        item: Level = {
            "level": level,
            "lo": lo,
            "hi": hi,
            "label": label,
            "n": hi - lo + 1,
            "snippet": snippet(lines, lo, hi),
        }
        if env:
            item["env"] = env
        for i, old in enumerate(levels):  # levels with the same range are merged (keeping the later name)
            if (old["lo"], old["hi"]) == (lo, hi):
                item["merged"] = old.get("merged", []) + [old["level"]]
                levels[i] = item
                return
        levels.append(item)

    add("raw", raw_lo, raw_hi, "드래그한 줄")
    spans = env_spans(lines)
    encl = sorted(
        (s for s in spans if s[0] <= raw_lo <= s[1] and s[2] != "document"), key=lambda s: (s[1] - s[0], -s[0])
    )
    verbatim = any(name in VERBATIM_ENVS for _, _, name in encl)
    pa, pb = para_bounds(lines, raw_lo, raw_hi, verbatim=verbatim)
    # Nor does it leave the document body. document is no environment rung, but the preamble above its \begin line
    # and its \end line are no paragraph's: with no blank line in the preamble, the first paragraph reached back to
    # \documentclass, and the last one took in \end{document}.
    body = document_body(lines, spans)
    if body and body[0] - 1 <= raw_lo and raw_hi <= body[1] + 1:
        pa, pb = max(pa, body[0]), min(pb, body[1])
    item = None
    if encl:
        # A paragraph never crosses the innermost enclosing environment. If the drag is strictly inside that
        # environment, the \begin/\end lines are also excluded - otherwise a "paragraph" inside a table would
        # swallow \end{table*} and the line after it, drifting out of sync with the environment (observed: L187-L270).
        ea, eb = encl[0][0], encl[0][1]
        if ea < raw_lo and raw_hi < eb:
            ea, eb = ea + 1, eb - 1
            # Nor, in a list, the item the drag is on: the whole list is the environment rung above it. A verbatim
            # block's \item lines are text it prints, and head no item.
            if encl[0][2] not in VERBATIM_ENVS:
                item = item_bounds(lines, spans, ea, eb, raw_lo, raw_hi)
            if item:
                ea, eb = item
        pa, pb = max(pa, ea), min(pb, eb)
        if pa > pb:
            pa, pb = raw_lo, raw_hi
    # Also never half-overlaps an environment outside the drag (a paragraph right after \end{table*} was
    # swallowing the table's tail). An environment fully contained in the paragraph (an equation with no
    # blank-line break) is left as-is, but for a list: LaTeX ends a paragraph where a list in its text begins and
    # starts a new one after it (ends_paragraph), so the paragraph right before one, with no blank line between, stops
    # there, and the text right after one starts after it.
    start = pa
    for k, (a, b, name) in enumerate(spans):
        if name == "document" or a <= raw_lo <= b:
            continue
        if b < raw_lo and pa <= b and (a < pa or ends_paragraph(lines, spans, k, raw_lo, start)):
            pa = b + 1
        elif a > raw_hi and a <= pb and (pb < b or ends_paragraph(lines, spans, k, raw_lo, start)):
            pb = a - 1
    pa, pb = min(pa, raw_lo), max(pb, raw_hi)
    pa, pb = _own_piece(lines, spans, pa, pb, raw_lo, raw_hi) if not verbatim else (pa, pb)
    pa, pb = trim_comments(lines, pa, pb)
    add("para", pa, pb, "문단")
    # If the outer environment wraps the inner one by exactly one line on each side (a single tabular inside
    # a minipage), treat them as the same block - listing the inner one separately would waste a ladder
    # rung on an almost-identical range. The outer name is kept.
    encl = [s for i, s in enumerate(encl) if not any(o[0] == s[0] - 1 and o[1] == s[1] + 1 for o in encl[i + 1 :])]
    for k, (a, b, name) in enumerate(encl[:3]):
        key = "env" if k == 0 else "env%d" % (k + 1)
        suffix = "" if k == 0 else (" (바깥)" if k == 1 else " (바깥 2)")
        add(key, a, b, "환경 %s%s" % (name, suffix), env=name)

    ea, eb, kind = expand_block(lines, raw_lo, raw_hi, envs)
    # A drag on a list's items defaults to them, even where the list or a box around it is a float environment.
    if item:
        kind = "paragraph"
    default: Level | None = None
    if kind in ("float", "block"):
        for lv in levels:
            if lv["level"].startswith("env") and (lv["lo"], lv["hi"]) == (ea, eb):
                default = lv
                break
        if default is None:
            default = next((lv for lv in levels if lv["level"].startswith("env")), None)
    elif encl and raw_lo == raw_hi and _END_ALONE_RE.fullmatch(strip_comment(lines[raw_lo - 1])):
        default, kind = find_level(levels, "env"), "block"
    if default is None:
        default = find_level(levels, "para")
        kind = "paragraph"
    # "para" was added above; a later rung with the same range keeps it in its merged list, so find_level() finds it.
    assert default is not None
    if not default["level"].startswith("env") and kind != "paragraph":
        kind = "paragraph"
    return levels, default, kind


# ---------------------------------------------------------------- Choosing a selection's range

# How a selection's range was found: SyncTeX's answer for the box, the rendered text's tokens (by_text), or - on a
# figure document - its build's element map (limn.builds.figure_map, pins/location/figure.py). bib: the printed text of
# a bibliography named the entry (entry_service.entry_at).
Via: TypeAlias = Literal["synctex", "text", "map", "typst", "hwp", "word", "bib"]
VIAS: tuple[Via, ...] = get_args(Via)
WEAK_SCORE = 0.3  # below this a weighed selection's best range is flagged as a weak match
PART_SCORE_MAX = 0.99  # the most that a match says of itself whose selection may hold words of another file
SPLIT_MARGIN = 0.12  # two paths scoring closer than this that land apart are flagged as disagreeing


@dataclass(frozen=True)
class Traced:
    """The range a selection traces to (trace_range): the path that won, its raw lines and score (0-1), and the range
    ladder around them (compute_levels: the default rung's lo/hi and kind, every rung, the default's name).

    score is None when there was nothing to weigh, a picture's region or words so common they name no place: no measure,
    not a 0% match. weak is set when the region's text was weighed but the best score is below WEAK_SCORE. split, only when not weak,
    names the winner's and the loser's first lines when both paths scored within SPLIT_MARGIN and the loser's line lies
    outside the chosen range - the two paths point at different places. When the text path won and no such loser is
    named, split names the text answer's first line and another place outside the chosen range that holds the drag's
    words about as well (text_rival): the words point at two places. The caller, which knows the page, names
    a far place the box prints as well (resolve._beside_far). by_macro says that part of score is the text of
    macros the range calls (MacroCalls), which prints alike wherever they are called (stands_beside)."""

    via: Via
    raw_lo: int
    raw_hi: int
    score: float | None
    lo: int
    hi: int
    kind: str
    levels: list[Level]
    default_level: str
    weak: bool
    split: tuple[int, int] | None
    by_macro: bool = False


def draws_picture(lines: Sequence[str], synctex: tuple[int, int]) -> bool:
    """Whether SyncTeX's range is one line that holds a picture and nothing else. It names a picture's words by that line
    alone, and the words live in the picture's own file, so the source's words tell nothing about the place. A longer range
    or a line with anything more holds text as well, which the text path may rightly correct."""
    lo, hi = synctex
    return (
        lo == hi
        and 0 < lo <= len(lines)
        and PICTURE_LINE_RE.fullmatch(strip_comment(lines[lo - 1]).strip()) is not None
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


# ---------------------------------------------------------------- Words printed by a macro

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
_MATH_NAME_RE = re.compile(r"(?:" + MATH_ENVS + r"|IEEEeqnarray(?:box)?)\*?")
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
    break (_paragraph_edges) or a line break, before the braces that close a group or after them: a title page sets
    each of its lines so ({\\Large \\degree \\par}, {\\Large \\degree}\\\\[2mm])."""
    if not line.strip() or _OWN_LINE_RE.match(line):
        return True, True
    code = strip_comment(line).rstrip("} \t")
    before, after = _paragraph_edges(code)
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
    too large reaches the texts above and below at its edges, not at its middle."""
    lo, hi = max(1, synctex[0]), min(synctex[1], len(lines))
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
    there = macros_of([line for file in defined for line in _codes(file)])
    macros = [*macros_of(_codes(lines)), *there]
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


def stands_beside(lines: Sequence[str], lo: int, hi: int, beside: str) -> bool:
    """Whether the text lines lo..hi (1-based, inclusive) stand in (text_around) writes a word that the page prints in
    the drag or beside it (beside), outside math, whose symbols are no words to look for; True when it writes none, or
    when beside is empty: the page's words could not be read.

    A name set by a macro prints alike wherever the macro is called, and SyncTeX names a page's header for the line TeX
    was reading when it put the page out: only the words around the name tell the paragraph from the header. Lines
    within one formula write none, though a sentence goes on around it."""
    top, bottom = text_around(lines, lo)[0], text_around(lines, hi)[1]
    math = [(a, b) for a, b, name in env_spans(lines) if a <= bottom and top <= b and _MATH_NAME_RE.fullmatch(name)]
    math += formula_spans(lines, top, bottom)
    if any(a <= lo and hi <= b for a, b in math):
        return True
    code = " ".join(keyless(lines[n - 1]) for n in range(top, bottom + 1) if not any(a <= n <= b for a, b in math))
    own = {m.group().lower() for m in _HELD_RE.finditer(COMMAND_RE.sub(" ", code))}
    return not own or not beside or not own.isdisjoint(m.group().lower() for m in _HELD_RE.finditer(beside))


def _with_words(lines: Sequence[str], words: Mapping[int, str]) -> list[str]:
    """lines with each line that words names by its number (1-based) without its comment and followed by those words."""
    return [strip_comment(line) + " " + words[n] if n in words else line for n, line in enumerate(lines, 1)]


def goes_beyond(tw: TokenWeights, lines: Sequence[str], named: Collection[int], default: tuple[int, int]) -> bool:
    """Whether a box goes on out of default, the lines (1-based, inclusive) of its answer's default rung: SyncTeX names
    lines outside it for what the box prints (named), and those hold more of the drag's words tw than it does, or as much
    beside it as would place a drag on its own (WEAK_SCORE) - the second of two minipages set side by side."""
    outside = [line for line in named if not default[0] <= line <= default[1]]
    if not outside:
        return False
    first, last = min(outside), max(outside)
    inside = score_range(tw, lines, *default)
    if inside < score_range(tw, lines, first, last):
        return True
    return score_range(tw, lines, min(first, default[0]), max(last, default[1])) - inside >= WEAK_SCORE


def known_range(
    lines: Sequence[str],
    lo: int,
    hi: int,
    envs: Sequence[str],
    held: Callable[[int, int], float],
    also: int | None = None,
    is_part: bool = False,
) -> Traced:
    """The range ladder around lines lo..hi that every word of a selection is known to come from: nothing is weighed, so
    no match is weak. held answers the share of the selection's letters that come from a range of lines, the score of
    each rung. also: the first line of another place the selection is on; split names it where the default range does
    not hold it. is_part: whether the selection may hold words of another file: then the match is weak, and no score says
    that these lines hold all of it, unless a line of this file is named already."""
    levels, _, _ = rung_ladder(lines, lo, hi, envs)
    for level in levels:
        level["score"] = round(held(*_ends(level)), 2)
    default, kind = holding_default(lines, lo, hi, envs)
    first, last = _ends(default)
    split = None if also is None or first <= also <= last else (lo, also)
    weak = is_part and split is None
    score = min(held(first, last), PART_SCORE_MAX) if weak else held(first, last)
    return Traced("synctex", lo, hi, score, first, last, kind, levels, _name(default), weak, split)


def _ends(level: Mapping[str, object]) -> tuple[int, int]:
    """The first and the last line of a rung, which rung_ladder always puts in."""
    first, last = level["lo"], level["hi"]
    assert is_int(first) and is_int(last)
    return first, last


def _name(level: Mapping[str, object]) -> str:
    """What a rung is called, which rung_ladder always puts in."""
    return str(level["level"])


def trace_range(
    tw: TokenWeights,
    lines: Sequence[str],
    synctex: tuple[int, int] | None,
    envs: Sequence[str],
    printed: Mapping[str, int] | None = None,
    *,
    by_words: bool = True,
    named: Collection[int] = (),
    called: MacroCalls = NO_CALLS,
) -> Traced | None:
    """Pit SyncTeX's range (lo, hi in lines, or None when it gave none) and the text's range (by_text, searched near
    SyncTeX's line) against each other on equal footing and expand the better one into the range ladder. Treating
    either as a conditional fallback would leave no way to catch SyncTeX being silently wrong (inside minipage/tabular).
    On a tie SyncTeX normally wins. When the text range starts with a run-in heading and ends just above SyncTeX's
    range, the text range wins if its own lines hold more of the weighted words. TeX sets the heading in the line
    SyncTeX names by the body below it. None when neither path gives a range.

    SyncTeX's answer is its range without the lines at its ends that the drag is not on (drop_closing_lines), judged by
    tw and printed, every word of the drag's text (printed_words); without printed, the weighed words stand for it. The
    paths still compete on SyncTeX's range as it came: a line dropped there may hold the drag's words in a comment or a
    label key (observed: the picture's own words), and scoring the narrower range would hand a figure's pin to a
    paragraph that repeats them. Only the picture test reads the narrower range: a picture line and the closing lines
    around it is a picture. The line above SyncTeX's range that drop_closing_lines may take in only adds a line: where
    the default it gives would leave out the rest of the range, the default is the paragraph rung, which holds it all.
    named, for that, is the lines SyncTeX names for what the drag prints (named_lines); without it a box around a
    display of symbols may be answered with the text beside it, and one around a line of text with the figure in the
    column beside it.

    A line of SyncTeX's range that calls a macro is weighed with the text called gives it as well as its own
    (macro_calls). drop_closing_lines judges a line of running text with it too, and one of a display or a table that the
    middle of the drag is on: the line that calls the dragged name, or a formula written in macros alone, is the drag's,
    and the paragraph beside it is not. Such a word tells the drag's line only where one text of the range prints it: one
    that several call tells no more than a word common in the file.

    by_words=False leaves SyncTeX alone in the contest, for a range the caller knows the drag's words cannot be in
    (a generated bibliography's print command, bibliography_command): a sentence elsewhere that repeats them would
    take the pin with a full score. The default is then that range itself, measured on its own lines: the paragraph
    rung or a neighbouring line could hold a sentence that repeats the words and lend the answer its score."""
    cands: list[tuple[Via, int, int, float]] = []
    trimmed = None
    if synctex:
        # SyncTeX's ends that the drag is not on (the line that closed its paragraph) would widen the ladder past it.
        words = printed if printed is not None else {t: 1 for t, _ in tw}
        everywhere = {**called.prose, **called.alone, **called.displays}
        first, last = dragged_body(words, lines, *synctex, named, everywhere) or synctex
        body = {n: text for n, text in called.displays.items() if n in called.middle}
        prints = {**called.prose, **called.alone, **body}
        printing = [*called.prose.values(), *called.alone.values(), *set(body.values())]
        telling = [(t, w) for t, w in tw if sum(t in text for text in printing) <= 1]
        whole = _with_words(lines, prints) if prints else lines
        # SyncTeX names the text beside a display or a table by its \end line too: there named tells of the body alone.
        by_body = any(BODY_END_RE.match(strip_comment(line)) for line in lines[max(0, synctex[0] - 1) : synctex[1]])
        trimmed = drop_closing_lines(telling, words, whole, first, last, () if by_body else named)
    # On a picture SyncTeX is sure, and the picture's words matching some sentence elsewhere would only take the pin away.
    picture = trimmed is not None and draws_picture(lines, trimmed)
    codes: list[str] = []
    texts: list[str] = []
    if tw and not picture:
        codes = [""] * len(lines)
        texts = [""] * len(lines)
        for index, code, original in text_candidate_lines(lines):
            codes[index] = code
            texts[index] = original
    lent: dict[int, str] = {}
    if codes and trimmed:
        lending = {**called.prose, **called.displays}
        lent = {n: text for n, text in lending.items() if trimmed[0] <= n <= trimmed[1]}
    written = texts
    if lent:
        codes, texts = ([line + " " + lent.get(n, "") for n, line in enumerate(own, 1)] for own in (codes, texts))
    if synctex and trimmed:
        sync_score = score_range(tw, texts, *synctex)
        cands.append(("synctex", trimmed[0], trimmed[1], sync_score))
    alt = None if picture or not by_words else by_text(tw, codes, synctex[0] if synctex else None)
    if alt:
        cands.append(("text", alt[0], alt[1], alt[2]))
    if not cands:
        return None
    # The stable sort keeps SyncTeX first on a tie. For a run-in heading and its body, compare the source words
    # without the neighboring lines: the body scored for the heading words immediately above it.
    cands.sort(key=lambda c: -c[3])
    if (
        alt is not None
        and synctex is not None
        and len(cands) == 2
        and cands[0][3] == cands[1][3]
        and alt[1] + 1 == synctex[0]
        and RUN_IN_HEADING_RE.match(codes[alt[0] - 1])
        and score_range(tw, codes, alt[0], alt[1], include_neighbors=False)
        > score_range(tw, texts, *synctex, include_neighbors=False)
    ):
        cands.reverse()
    via, raw_lo, raw_hi, best = cands[0]
    lad = compute_levels(lines, raw_lo, raw_hi, envs)
    # SyncTeX's range starts above SyncTeX's answer only where it took in the line above a kept blank first line, the
    # paragraph that line ended (drop_closing_lines); that may only add the line. Where that line closes an environment,
    # the environment's rung would be the default without the lines below it, so the paragraph rung, which holds every
    # line of the range, is the default, as on main. So it is where the box goes on out of the environment its range begins
    # in (goes_beyond).
    rung: tuple[int, int] = (lad["lo"], lad["hi"])
    beyond = goes_beyond(tw, texts, [line for line in named if raw_lo <= line <= raw_hi], rung)
    if via == "synctex" and synctex and (raw_lo < synctex[0] or beyond):
        default, kind = holding_default(lines, raw_lo, raw_hi, envs)
        lad["default_level"], lad["lo"], lad["hi"], lad["kind"] = default["level"], default["lo"], default["hi"], kind
    lo, hi = lad["lo"], lad["hi"]
    # The paths compete on their raw lines; each rung then says how much of the drag is in its own lines, as the person can
    # choose any, and the answer gives the default's: SyncTeX names a table's cells by its \\end line, whose words are the rows
    # above it, so the raw line alone would say 0% of a table holding every word.
    measured = bool(tw) and not picture
    if not by_words:
        # The command's own lines are the default, and every rung is measured on them alone: no line of the manuscript
        # holds a generated entry's words, and a sentence in the paragraph or next to it would lend them its score.
        lo, hi = max(1, min(raw_lo, len(lines))), max(1, min(raw_hi, len(lines)))
        texts = [text if lo <= number <= hi else "" for number, text in enumerate(texts, 1)]
        own = find_level(rung_ladder(lines, raw_lo, raw_hi, envs)[0], "raw")
        assert own is not None
        lad["default_level"], lad["kind"] = own["level"], "paragraph"
    for level in lad["levels"]:
        level["score"] = round(score_range(tw, texts, level["lo"], level["hi"]), 2) if measured else None
    score = score_range(tw, texts, lo, hi) if measured else None
    weak = score is not None and score < WEAK_SCORE
    # If both expand into the same block, the two paths haven't actually diverged - no disagreement.
    split = (
        (cands[0][1], cands[1][1])
        if not weak
        and len(cands) == 2
        and abs(cands[0][3] - cands[1][3]) < SPLIT_MARGIN
        and not (lo <= cands[1][1] <= hi)
        else None
    )
    # The text path's answer is no surer than the other place in the file that holds the drag's words as well; nor is
    # SyncTeX's answer on lines whose code holds none of them as words, scored by the line beside it (a sentence after
    # \\maketitle) - a comment there, or a longer word holding their letters, says nothing about the place - nor one
    # whose code lacks a word printed in capitals: a word the source writes in two cases stays as printed and matches
    # no line, so the rest of the words decide, and another heading may hold them as well. A print command's entry
    # (by_words=False) is no file's words, so no sentence elsewhere is another place for it.
    held = [any(_holds_word(t, code) for code in codes[raw_lo - 1 : raw_hi]) for t, _ in tw] if via == "synctex" else []
    if (
        by_words
        and split is None
        and not weak
        and score is not None
        and (
            (via == "text" and alt is not None)
            or (
                via == "synctex"
                and (not any(held) or any(t.isupper() and not h for (t, _), h in zip(tw, held, strict=True)))
            )
        )
    ):
        rival = text_rival(tw, codes, (min(raw_lo, lo), max(raw_hi, hi)), score)
        if rival is not None:
            split = (raw_lo, rival)
    here = Traced(via, raw_lo, raw_hi, score, lo, hi, lad["kind"], lad["levels"], lad["default_level"], weak, split)
    # Without a macro's text the default holds less of the drag: the caller checks that the drag is there (stands_beside).
    by_macro = bool(lent) and score is not None and score_range(tw, written, lo, hi) < score
    return replace(here, by_macro=by_macro)


# ---------------------------------------------------------------- Words printed from another file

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
# A command that sets an image: the words an image prints are in the PDF image, in no manuscript file. Group 1 is the
# \string or \noexpand that writes the command's name instead, None when absent.
IMAGE_RE = re.compile(
    r"(?:(\\(?:string|noexpand))[ \t]*)?"
    r"\\(?:includegraphics|includepdf|includesvg|includeinkscape|includestandalone|epsfig|epsfbox|psfig|pgfimage)"
    r"(?![A-Za-z@])"
)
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


def prints_no_word(lines: Sequence[str], lo: int, hi: int) -> bool:
    """Whether lines lo..hi (1-based, inclusive) print no word of their own: what of each line may print (printable)
    holds no word token, and its code sets no image (IMAGE_RE). \\maketitle, \\begin{abstract}, a macro alone on its
    line and \\end{tikzpicture} print what is defined or drawn elsewhere; a line of prose prints its own words, and
    \\includegraphics the words of its image."""
    return all(
        TOKEN_RE.search(printable(lines[n - 1])) is None
        and all(m.group(1) is not None for m in IMAGE_RE.finditer(strip_comment(lines[n - 1])))
        for n in range(max(1, lo), min(hi, len(lines)) + 1)
    )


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


def _codes(lines: Sequence[str]) -> list[str]:
    """Each line's code as the text path reads it (text_candidate_lines), "" for a line TeX skips."""
    codes = [""] * len(lines)
    for index, code, _original in text_candidate_lines(lines):
        codes[index] = code
    return codes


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
    codes = _codes(answer.lines)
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


# ---------------------------------------------------------------- Anchors


def anchor_of(lines: Sequence[str], lo: int, hi: int, marker: str = "%") -> dict[str, str | int]:
    """Captures the head/tail text of the block a pin points at (whole-line comments - lines starting with marker,
    comment_marker() of the pin's file - are skipped).

    Storing only line numbers means every pin drifts the moment the manuscript is edited once. The whole
    point of this tool is "an agent edits the manuscript", so a design where editing kills the pins is
    unusable. Comments are skipped because a TODO comment is a line about to be deleted - anchoring to it
    would kill the pin first.

    head_off/tail_off are the distance from lo to the head line, and from the tail line to hi. Without
    these, a pin that deliberately included comment lines at its edges would silently shrink on the first
    line-matching pass (observed: L7-L9 -> L10-L11)."""
    idx = [i for i in range(lo - 1, min(hi, len(lines))) if lines[i].strip()]
    body = [i for i in idx if not is_comment(lines[i], marker)] or idx
    if not body:
        return {}
    return {
        "head": norm(lines[body[0]]),
        "tail": norm(lines[body[-1]]),
        "head_off": body[0] - (lo - 1),
        "tail_off": (hi - 1) - body[-1],
    }


def anchor_holds(anchor: Mapping[str, Any], lo: int, nlines: Sequence[str]) -> bool:
    """Is the anchor's head line still where the pin's lo says (line lo + head_off, 1-based), by an anchor line's
    matching (_line_is: the whole norm()-ed line, or its first 40 characters for a head of 12 or more)? head_off that is not an integer in
    0..9999 counts as 0, like a legacy anchor. False for a missing head or a line outside nlines."""
    return _line_is(anchor.get("head"), lo + anchor_offset(anchor.get("head_off")), nlines)


def anchor_stands(anchor: Mapping[str, object] | None, lo: int, hi: int, lines: Sequence[str]) -> bool:
    """Are a stored pin's lines lo..hi of lines (a file's lines, as read or already norm()-ed) still its text: its
    anchor's head line at lo + head_off and its tail line at hi - tail_off (1-based), each by an anchor line's
    matching (_line_is: the whole norm()-ed line, or its first 40 characters for a line of 12 or more)? Only those two lines are
    normalised, so a listing can ask it for every pin of a long file. The gate a stored pin passes before its mark is
    measured (docs/handbook/domain.md §줄 핀의 상자 — 범위가 차지하는 영역).

    Line matching follows only open pins, and a lost anchor keeps its old lo..hi, so a closed or lost pin's numbers
    can name text the pin never held; the mark of those numbers would sit on it. The head alone does not tell: a head
    line that recurs across a manuscript can land on a stored lo by chance, and the tail then names other text. False
    for no anchor, a head or tail that is missing, empty or not a string, and a line outside lines; an offset that is
    not an int in 0..9999 counts as 0, as everywhere an anchor is read (anchor_offset)."""
    if anchor is None:
        return False
    return _line_is(anchor.get("head"), lo + anchor_offset(anchor.get("head_off")), lines) and _line_is(
        anchor.get("tail"), hi - anchor_offset(anchor.get("tail_off")), lines
    )


def _line_is(needle: object, line: int, lines: Sequence[str]) -> bool:
    """Is 1-based line `line` of lines the anchor line needle: that line norm()-ed (norm is idempotent, so lines may
    already be) equal to it, or holding its partial_key? False for a needle that is not a non-empty string and for a line outside
    lines."""
    i = line - 1
    if not isinstance(needle, str) or not needle or not 0 <= i < len(lines):
        return False
    text, key = norm(lines[i]), partial_key(needle)
    return text == needle or (key is not None and key in text)


def partial_key(needle: str) -> str | None:
    """The part of an anchor line that may match inside a norm()-ed line of the file: its first 40 characters when
    it has 12 or more, else None - a shorter line only matches a whole line (anchor_holds, anchor_stands, and the
    re-sync's search in limn.pins.location.position)."""
    return needle[:40] if len(needle) >= 12 else None


def anchor_offset(v: object) -> int:
    """A stored anchor's head_off/tail_off - how far its first/last non-comment line sits from lo/hi - when it is an int
    in 0..9999, else 0 (a legacy anchor has none, and a bad value must not move the pin)."""
    return v if is_int(v) and 0 <= v < 10000 else 0


# ---------------------------------------------------------------- Where a pin's file is (docs/adr/0006-relative-pin-paths.md)


def _posix_parts(path: str) -> list[str]:
    """The components of a POSIX path string, without empty and '.' parts ('/a//b/./c' -> ['a', 'b', 'c'])."""
    return [p for p in path.split("/") if p not in ("", ".")]


def file_tails(file: str) -> list[str]:
    """The relative tails of an absolute path, longest first: '/p/s/x.tex' -> ['p/s/x.tex', 's/x.tex', 'x.tex']. A tail
    with a '..' part is left out, so no candidate can climb above the root it is joined to."""
    parts = _posix_parts(file)
    return ["/".join(parts[k:]) for k in range(len(parts)) if ".." not in parts[k:]]


def pin_rel_path(
    file: str, file_rel: object, under_root: str | None, exists: Callable[[str], bool], scope: str = ""
) -> str | None:
    """Where a stored line pin's file lives now, relative to the manuscript root - the one rule of ADR-0006 §2.

    1. under_root: the stored absolute `file` relative to the current root when it lies under it (the caller resolves
       symlinks, as 0.3.0's in_tree() did). It wins even if the file is gone - a known location is never re-guessed.
    2. file_rel (stored since 0.3.2), when it is a non-empty relative path without '..' parts and the stored `file`
       ends with it. The server writes the two together; 0.3.1 or 0.3.0 relocating a pin changes only `file`, and the
       mismatch drops the stale value. A longer tail of `file` that exists wins (the root was widened, e.g. paper/ ->
       the repository); otherwise file_rel itself, even if that file is gone - no shorter guess.
    3. For older records, the longest tail of `file` (file_tails) that exists under scope - the pin's document folder
       relative to the root ('' = the whole root, the only case before issue #24). Each tail is joined to scope, so a
       same-named file of another document is never picked and a document folder renamed with its --doc spec is still
       found. A scope with a '..' part finds nothing. Rules 1 and 2 are recorded facts and are not scoped.
    None when nothing matches: the pin is outside the tree. `exists` answers for paths relative to the root and is
    expected to accept only files that resolve inside it; the caller supplies it (this module reads no files). The
    same rule places the paths recorded in a closed pin's `changes` (ADR-0005), which have no file_rel."""
    if under_root is not None:
        return under_root
    tails = file_tails(file)
    if isinstance(file_rel, str) and file_rel and not file_rel.startswith("/"):
        rel, parts = _posix_parts(file_rel), _posix_parts(file)
        n = len(rel)
        if n and ".." not in rel and len(parts) > n and parts[-n:] == rel:
            longer = [t for t in tails if len(_posix_parts(t)) > n]
            return next((t for t in longer if exists(t)), "/".join(rel))
    base = _posix_parts(scope)
    if ".." in base:
        return None
    return next((c for c in ("/".join(base + [t]) for t in tails) if exists(c)), None)
