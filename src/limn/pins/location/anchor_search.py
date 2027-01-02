"""Where a pin's anchor - the text of its first and last line - stands in a file, told apart from look-alikes
(find_anchor)."""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from limn.pins.location.followed_lines import reflowed
from limn.pins.location.likeness import words_of_line
from limn.pins.location.line_anchors import anchor_offset, partial_key
from limn.pins.location.line_diff import Passage
from limn.pins.location.tex_lines import strip_comment
from limn.pins.location.tex_words import TokenWeights, score_range
from limn.platform.text import without_mark

#
# After a restart, for a pin matched on another version, a lost pin or a moved checkout there is no copy to diff
# against, and the anchor is looked up in the file. A head line that recurs (\begin{figure}[t]) does not say which one
# is the pin's; the candidates are told apart by the drag's words or by the pin still standing where it was, and a pin
# that cannot be told apart is lost (ADR-0064 D4-D6).

# The drag's words a candidate must hold (score_range) to be chosen, and how far it must lead the next candidate.
QUOTE_SCORE = 0.5
QUOTE_LEAD = 0.2
# The fewest weighted words a quote chooses by: one word names no place, as a pick's by_text needs two.
QUOTE_WORDS = 2
# The least half-width of the window the tail is looked for in around where the head puts it.
TAIL_WINDOW = 10
_BEGIN_RE = re.compile(r"\\begin\{([^}]+)\}")
_END_RE = re.compile(r"\\end\{([^}]+)\}")
_ENV_LINE_RE = re.compile(r"\\(?:begin|end)\{[^}]*\}")


@dataclass(frozen=True)
class Found:
    """The anchor was found at lo..hi. exact means the anchor can be taken again without changing what it names:
    both ends matched as they are, or the entire anchored passage matched across new line breaks."""

    lo: int
    hi: int
    exact: bool


def find_anchor(
    anchor: Mapping[str, object],
    lo: int,
    hi: int,
    nlines: Sequence[str],
    lines: Sequence[str],
    weights: TokenWeights,
    stale: bool,
) -> Found | None:
    """Where the pin at lo..hi with anchor is in the file whose lines are lines (nlines norm()-ed), or None: lost.

    When the anchor holds the entire passage (one or two lines), a unique reflow precedes partial edge matches
    for a pin not already lost. Otherwise the candidates are the lines equal to the head. Without one, a pin not
    yet lost tries the first 40 characters of a head that names its place at its old place only - elsewhere they
    may start another paragraph, and those of \\begin{figure} start \\begin{figure}[t] - and then the lines equal to
    its tail. Each candidate's range ends at the \\end that pairs with a \\begin head, else at the tail found within max(TAIL_WINDOW, d)
    lines of where the head puts it (d: the old head-to-tail distance), else at the old length.

    weights are the drag's words (the pin's quote; empty when the pin has none to use), counted as whole words. With
    QUOTE_WORDS of them or more, a candidate scoring QUOTE_SCORE that leads the next by QUOTE_LEAD is chosen, else one
    exact head that names its place (its words were edited). With fewer, as without them, one exact head that names
    its place is taken; a tail alone only when it names its place and is the only one; and a head that names nothing
    (\\begin{figure}[t]) only where the anchor's head and tail still stand as they are at lo..hi. A lost pin (stale)
    comes back only on a head equal to its own with its tail found as it is too, even where its quote chose it: its
    old place may hold other text by now, and a copy of its block made before its text was edited is the one place
    left with its old head, which no other candidate contests. A range cut shorter than its anchor (its tail line would come before
    its head line) is lost: its anchor no longer says where it is."""
    head, tail = anchor_text(anchor.get("head")), anchor_text(anchor.get("tail"))
    ho, to = anchor_offset(anchor.get("head_off")), anchor_offset(anchor.get("tail_off"))
    reach = (hi - to) - (lo + ho)
    if reach < 0:  # the range was cut shorter than its anchor: its lines no longer say where the range is
        return None
    shape = _Shape(head, tail, ho, to, reach, hi - lo, _env_of(head, tail))
    kind = "exact"
    heads = [i for i, t in enumerate(nlines) if head and t == head]
    if (
        not stale
        and not ho
        and not to
        and (
            (reach == 0 and head == tail and not heads)
            or (reach == 1 and not any(i + 1 < len(nlines) and nlines[i + 1] == tail for i in heads))
        )
    ):
        reflow = reflowed([head] if reach == 0 else [head, tail], Passage(nlines))
        if reflow == "ambiguous":
            return None
        if reflow is not None:
            return Found(*reflow, True)
    old = lo + ho - 1
    key = partial_key(head) if head else None
    if not heads and not stale and key is not None and _strong(head) and 0 <= old < len(nlines) and key in nlines[old]:
        heads, kind = [old], "partial"
    if heads:
        found = [_from_head(shape, nlines, h, kind == "exact") for h in heads]
    elif tail and not stale:
        found, kind = [_from_tail(shape, len(nlines), t) for t, text in enumerate(nlines) if text == tail], "tail"
    else:
        found = []
    if not found:
        return None
    one = found[0] if kind == "exact" and len(found) == 1 and _strong(head) and (found[0].exact or not stale) else None
    if len(weights) >= QUOTE_WORDS:
        scored = sorted(
            (
                (score_range(weights, lines, f.lo, f.hi, include_neighbors=False, whole_words=True), n)
                for n, f in enumerate(found)
            ),
            reverse=True,
        )
        best, runner_up = scored[0][0], scored[1][0] if len(scored) > 1 else 0.0
        if best >= QUOTE_SCORE and best - runner_up >= QUOTE_LEAD:
            chosen = found[scored[0][1]]
            return chosen if chosen.exact or not stale else None  # a lost pin needs its tail as it is, quote or not
        return one
    if kind == "tail":
        return found[0] if len(found) == 1 and _strong(tail) else None
    if kind == "partial" or one is not None:
        return found[0]
    return Found(lo, hi, True) if not stale and _stands_as_it_was(shape, lo, hi, nlines) else None


@dataclass(frozen=True)
class _Shape:
    """What find_anchor knows of the pin's range: its anchor lines and offsets, the head-to-tail distance, the
    range's length less one, and the environment a \\begin head and its \\end tail name (None otherwise)."""

    head: str
    tail: str
    head_off: int
    tail_off: int
    reach: int
    span: int
    env: str | None


def _from_head(shape: _Shape, nlines: Sequence[str], h: int, exact: bool) -> Found:
    """The range of a candidate head on line h (0-based): to its paired \\end, or to the tail within the window, or the
    old length."""
    if shape.env is not None:
        t = _env_end(nlines, h, shape.env)
    else:
        k = max(TAIL_WINDOW, shape.reach)
        aim = h + shape.reach
        near = [j for j in range(max(h, aim - k), min(len(nlines), aim + k + 1)) if _matches(shape.tail, nlines[j])]
        as_is = [j for j in near if nlines[j] == shape.tail]  # a tail as it is before one by its first 40 characters
        t = min(as_is or near, key=lambda j: abs(j - aim)) if near else None
    new_lo = max(1, h + 1 - shape.head_off)
    new_hi = t + 1 + shape.tail_off if t is not None else new_lo + shape.span
    new_hi = max(new_lo, min(len(nlines), new_hi))
    return Found(new_lo, new_hi, exact and t is not None and nlines[t] == shape.tail)


def _from_tail(shape: _Shape, size: int, t: int) -> Found:
    """The range of a candidate tail on line t (0-based), the head the old distance above it."""
    new_lo = max(1, t - shape.reach + 1 - shape.head_off)
    return Found(new_lo, max(new_lo, min(size, t + 1 + shape.tail_off)), False)


def _stands_as_it_was(shape: _Shape, lo: int, hi: int, nlines: Sequence[str]) -> bool:
    """Whether the anchor's head and tail are at lo..hi as they are, not only by their first 40 characters: a longer
    head of another block (\\begin{figure}[t] for \\begin{figure}) holds those."""
    h, t = lo + shape.head_off - 1, hi - shape.tail_off - 1
    return (
        bool(shape.head and shape.tail)
        and 0 <= h < len(nlines)
        and 0 <= t < len(nlines)
        and (nlines[h], nlines[t]) == (shape.head, shape.tail)
    )


def anchor_text(value: object) -> str:
    """An anchor line as stored, without the byte order mark that releases through 0.8.3 stored with a file's first line,
    or "" for a value that is not a string."""
    match value:
        case str():
            return without_mark(value)
        case object():
            return ""


def _matches(needle: str, text: str) -> bool:
    """An anchor line's matching on one line, as anchor_holds and anchor_stands match (line_anchors._line_is): equal, or
    holding the first 40 characters of a needle of 12 or more."""
    key = partial_key(needle) if needle else None
    return bool(needle) and (text == needle or (key is not None and key in text))


def _env_of(head: str, tail: str) -> str | None:
    """The environment a head starting with \\begin{X} and a tail that is \\end{X} name, else None."""
    begin, end = _BEGIN_RE.match(head), _END_RE.fullmatch(tail)
    return begin.group(1) if begin and end and begin.group(1) == end.group(1) else None


def _env_end(nlines: Sequence[str], h: int, name: str) -> int | None:
    """The line (0-based) of the \\end{name} that closes the \\begin{name} on line h, counting nested ones and not
    those in a comment."""
    depth = 0
    for j in range(h, len(nlines)):
        code = strip_comment(nlines[j])
        depth += sum(1 for m in _BEGIN_RE.finditer(code) if m.group(1) == name)
        depth -= sum(1 for m in _END_RE.finditer(code) if m.group(1) == name)
        if depth <= 0:
            return j
    return None


def _strong(line: str) -> bool:
    """Whether a line names its place by itself: a word is left outside \\begin/\\end, [...] options and command
    names. \\begin{figure}[t] and \\centering name nothing; a caption or a sentence does."""
    return bool(words_of_line(_ENV_LINE_RE.sub(" ", line)))


def no_weights(_quote: str) -> TokenWeights:
    """No words to weigh a quote by: the default of a caller that has no file version to weigh it in."""
    return ()
