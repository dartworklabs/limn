"""The lines at the edges of SyncTeX's range that the drag did not take: TeX names the line that closes a paragraph for
all of it, so the lines whose words the drag does not hold are taken off (drop_closing_lines)."""

import re
from bisect import bisect_right
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from limn.pins.location.tex_blocks import env_spans
from limn.pins.location.tex_lines import (
    BARE_RE,
    BODY_END_RE,
    BODY_ENV_RE,
    ENV_TOK_RE,
    HEADING_RE,
    ITEM_RE,
    KEY_OPEN,
    MAKES_TITLE_RE,
    MATH_MARK_RE,
    MATH_REACH,
    PICTURE_RE,
    SECTION_RE,
    SPACE_RE,
    TITLE_RE,
    UNCLOSED,
    UNSURE_RE,
    WHOLE_END_RE,
    WITHOUT_TEXT_RE,
    keyless,
    line_above,
    lines_above,
    printable,
    source_of,
    source_start,
    strip_comment,
    strip_options,
)
from limn.pins.location.tex_math import broken_halves, leaves_open, math_spans
from limn.pins.location.tex_words import TokenWeights, own_words, word_counts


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
