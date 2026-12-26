"""Which source lines hold the words of a drag: the lines TeX reads, the share of the words that a range of them holds,
the best range for the words (by_text) and another place that holds them about as well (text_rival)."""

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TypeAlias

from limn.pins.location.tex_lines import (
    COMMAND_RE,
    ENV_TOK_RE,
    IMAGE_RE,
    JOINS_RE,
    LITERAL_ARG_RE,
    PRINTED_ARG_RE,
    VERBATIM_ENVS,
    joined,
    keyless,
    printable,
    strip_comment,
    unnamed,
    unwrap,
)

# A word token worth weighting: a Hangul word of 2+ syllables, a Latin word of 4+ letters, or a decimal number.
TOKEN_RE = re.compile(r"[가-힣]{2,}|[A-Za-z]{4,}|\d+\.\d+")
# A number as a table prints it, and what held_share reads of a drag's text: such a number, or three letters or more.
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
HELD_RE = re.compile(_NUMBER_RE.pattern + r"|[^\W\d_]{3,}")
# A word token of the selected text and its rarity weight (features.pins.location.source.TokenCache.weights()).
TokenWeights: TypeAlias = Sequence[tuple[str, float]]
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


def after_literal(line: str, token: re.Match[str]) -> int:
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


def candidate_code(line: str) -> str:
    """The line without its comment; a line whose percent signs are all escaped is given as it is."""
    if "%" not in line:
        return line
    if "\\" not in line:
        return line.partition("%")[0]
    pos = 0
    while token := CONTROL_TOKEN_RE.search(line, pos):
        if token[0] == "%":
            return line[: token.start()]
        pos = after_literal(line, token)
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
                pos = after_literal(line, token)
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
        code = line if row in verbatim else candidate_code(line)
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
    counts wherever its letters appear, or with whole_words only as a word of its own (holds_word): the re-sync,
    choosing among places by an old quote, must not take heat for wheat."""
    if not tw:
        return 0.0
    slack = int(include_neighbors)
    blob = " ".join(lines[max(0, lo - 1 - slack) : hi + slack])
    held = sum(w for t, w in tw if (holds_word(t, blob) if whole_words else t in blob))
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


def holds_word(token: str, text: str) -> bool:
    """Whether text holds token as a word of its own: a Latin word not inside a longer Latin word or identifier (Amber
    in Ambergris, Vole in Voles, Sensor in Sensor2), any other token not inside a Latin word. A Korean word may carry
    its particle (거리는) and follow a digit (3차원), so only Latin letters bound it."""
    bound = _LATIN_BOUND if token.isascii() and token.isalpha() else "A-Za-z"
    return re.search(f"(?<![{bound}])" + re.escape(token) + f"(?![{bound}])", text) is not None


def text_rival(tw: TokenWeights, lines: Sequence[str], chosen: tuple[int, int], score: float) -> int | None:
    """The first line (1-based) of another place in lines that holds the drag's weighed words about as well as the
    answer, or None. chosen is the answer's lines, every line its range takes in, and score the answer's score.

    A place is a run of lines outside chosen that each hold a weighed word as a word of its own (holds_word), as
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

    held = [outside(n) and any(holds_word(t, ln) for t, _ in tw) for n, ln in enumerate(lines, 1)]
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
        found = sum(w for t, w in tw if holds_word(t, blob)) / total
        if score - found < SPLIT_MARGIN and (best is None or found > best[0]):
            best = (found, lo)
        start = end + 1
    return None if best is None else best[1]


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
    asked = {m.group().lower() for m in HELD_RE.finditer(text)}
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


PART_SCORE_MAX = 0.99  # the most that a match says of itself whose selection may hold words of another file
SPLIT_MARGIN = 0.12  # two paths scoring closer than this that land apart are flagged as disagreeing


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


def read_codes(lines: Sequence[str]) -> list[str]:
    """Each line's code as the text path reads it (text_candidate_lines), "" for a line TeX skips."""
    codes = [""] * len(lines)
    for index, code, _original in text_candidate_lines(lines):
        codes[index] = code
    return codes
