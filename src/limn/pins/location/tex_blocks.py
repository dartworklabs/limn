"""The block around a range of source lines - environment, paragraph, title, heading, item - and the ladder of ranges a
drag offers (compute_levels), from its own lines to the environments around them."""

import re
from collections.abc import Sequence
from typing import Literal, TypeAlias, TypedDict

from limn.pins.location.mark_boxes import PieceWire
from limn.pins.location.tex_lines import (
    COMMAND_RE,
    ENV_TOK_RE,
    INLINE_LISTS,
    ITEM_RE,
    LABEL_LINE_RE,
    MAKES_TITLE_RE,
    RUN_IN_HEADING_RE,
    SECTION_RE,
    TITLE_RE,
    VERBATIM_ENVS,
    brace_depth,
    is_comment,
    strip_comment,
    strip_options,
)
from limn.pins.location.tex_words import CONTROL_TOKEN_RE, after_literal, candidate_code

FLOAT_KINDS = ("figure", "table", "algorithm")
# What block expansion found around a selection (expand_block()): a float environment (FLOAT_KINDS), another listed
# environment, the paragraph - or nothing, for an empty file. compute_levels() answers it as the pick's `kind`.
BlockKind: TypeAlias = Literal["float", "block", "paragraph", "none"]


class _Rung(TypedDict):
    """The fields every rung of the range ladder has (a TypedDict base, since 3.10 has no NotRequired)."""

    level: str
    lo: int
    hi: int
    label: str
    n: int
    snippet: str


class Level(_Rung, total=False):
    """One rung of the range ladder as an answer carries it, its keys in the order they were put in (rung_ladder): its
    name, the lines lo..hi, what the viewer calls it, how many lines it has and their text. env names the environment of
    an environment rung, merged the names of the rungs with the same lines, score the share of a drag's words in its
    lines (None when nothing was weighed), and boxes where its lines print, left out when there is no answer."""

    env: str
    merged: list[str]
    score: float | None
    boxes: list[PieceWire]


class Ladder(TypedDict):
    """The range ladder as an answer's fields: every rung, the name of the default rung, its lines and the kind."""

    levels: list[Level]
    default_level: str
    lo: int
    hi: int
    kind: str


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


def paragraph_edges(line: str) -> tuple[bool, bool]:
    """Whether a command separates this line from the preceding or following line, respectively.

    A leading break starts new text, a trailing break ends the current text, and a standalone break does both.
    A break between words cannot split a source line. Skip escaped commands, literal arguments and comments.
    """
    if "\\" not in line:
        return False, False
    code = candidate_code(line).strip()
    pos = 0
    before = after = False
    while token := CONTROL_TOKEN_RE.search(code, pos):
        if token[0] in _PARAGRAPH_BREAKS:
            before |= token.start() == 0
            after = token.end() == len(code)
        pos = after_literal(code, token)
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
        return (False, False) if verbatim else paragraph_edges(line)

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


def compute_levels(lines: Sequence[str], raw_lo: int, raw_hi: int, envs: Sequence[str]) -> Ladder:
    """The range ladder as an answer's fields: rung_ladder's rungs, the name of the default rung, its lines and the
    kind - what a pick's body and GET /api/snippet?levels=1 carry."""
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
    return levels, default, kind


_FRAME_RE = re.compile(r"\\begin\s*\{frame\}")
_FRAME_LABEL_RE = re.compile(r"\blabel\s*=\s*\{?([^],}]+)")
_AGAIN_RE = re.compile(r"\\againframe[^{%]*\{([^}]+)\}")


def again_lines(lines: Sequence[str], lo: int) -> frozenset[int]:
    """The lines (1-based) that print the beamer frame around line lo once more: every \\againframe of the label that
    stands on the line of its \\begin{frame}."""
    for line in range(min(lo, len(lines)), 0, -1):
        begun = _FRAME_RE.search(lines[line - 1])
        if begun is not None:
            label = _FRAME_LABEL_RE.search(lines[line - 1], begun.end())
            if label is None:
                break
            calls = ((n, _AGAIN_RE.search(text)) for n, text in enumerate(lines, 1))
            return frozenset(n for n, call in calls if call is not None and call[1].strip() == label[1].strip())
    return frozenset()
