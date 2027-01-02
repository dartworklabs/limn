"""The source line each word of a page came from, by the order TeX read, made and printed it in.

SyncTeX names no line for a character. It names one for the kerns, glues, formulas and boxes around it: the line TeX was
reading when it made each. A word is found among them (word_spots), those tell between which two places of the reading
order it was read (read_windows), and the words of a paragraph are laid on what is written there in the order they are
printed in (word_laying). The proof, and what it takes for granted, are in docs/adr/0107-lines-by-reading-order.md.

Nothing is guessed: a word whose place cannot be told is answered with every line it may be on, and one of the page's
head or foot, which TeX sets while it reads something else, with none.
"""

import re
from bisect import bisect_left
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import chain, islice, pairwise
from pathlib import PurePath

from limn.platform.copied_files import ReadWord, copied
from limn.platform.kept_texts import beside_slide, lines_of_head
from limn.platform.leftward_rows import read_leftwards
from limn.platform.page_nodes import Node, OnPage, PageRecord, WordLines
from limn.platform.read_windows import TELLING, Bounds, Window, in_order
from limn.platform.right_to_left import has_leftward, printed_rows, turned_stretches
from limn.platform.tex_order import ReadingOrder
from limn.platform.tex_reader import Atoms, folded
from limn.platform.tex_words import LISTS
from limn.platform.unspaced_words import reworded
from limn.platform.word_laying import LONE_WEIGHT_MAX, WHOLE_PAGE, Laying, PlacedWord, choices, claimed, is_number
from limn.platform.word_matches import APART_WEIGHT_MIN, Match, runs_in, weight_alone, weight_of, word_for_word
from limn.platform.word_spots import LEVEL_GAP, Spot, boxes_around, spotted

WORD_SPACE = 0.9  # the widest space between two words of one text, in heights of a word
COPIED_SHARE = (
    0.8  # of the words of a paragraph another file prints, how many the manuscript holds where it is from there
)

LINES_APART_MAX = 200  # how many lines a word of another file may be on for them to be looked at one by one

SYLLABLE_SPACE = 0.25  # the narrowest space before a Korean word, in widths of a syllable

ENTRY_WEIGHT_MIN = 5.0  # what an entry of a list weighs at least that is found as a whole in the source

MISSING_SHARE = 0.25  # of a slide's words, how many without a row of the record may be told by their neighbours


def _nearest(kids: Sequence[Node], before: int, after: int) -> Iterator[Node]:
    """The nearest of kids at or before the number `before`, and at or after `after`, that are of a telling kind."""
    yield from islice((kid for kid in reversed(kids[: before + 1]) if kid.kind in TELLING and not kid.late), 1)
    yield from islice((kid for kid in kids[after:] if kid.kind in TELLING and not kid.late), 1)


@dataclass(frozen=True, slots=True)
class _OfAnother:
    """Words of one paragraph (their numbers) that a file which is not the manuscript's prints, that file's number among
    the inputs, and the line of it. since: the first line of that file that a node of the paragraph names; for one whose
    nodes name none but the line that ended it, the line before that. read: for each word the lines of that file it may
    be on, the likeliest first, none for one that may be on more than LINES_APART_MAX. rows: the row each word is printed
    in."""

    input: int
    line: int
    words: tuple[int, ...]
    since: int
    read: tuple[tuple[int, ...], ...]
    rows: tuple[int, ...]


def _line(row: Node) -> Node:
    """The row of a paragraph that row is, or that holds it."""
    return next(box for box in boxes_around(row) if box.parent is None or box.parent.kind != "(")


def _labels(box: Node) -> bool:
    """Whether box is what a line of text begins with, or in that: where the number of a note or of an item stands."""
    inner = False
    for one, outer in pairwise(boxes_around(box)):
        if outer.kind != "(":
            break
        kids = [kid for kid in outer.kids if kid.kind not in "kg$"]
        # The box of the number itself may hold nothing that the record tells; one before it is a paragraph's indent.
        if one is not next(iter(kids), None) and one is not next(
            (kid for kid in kids if kid.kids or not kid.is_box), None
        ):
            return False
        inner = True
    return inner


def _since(word: OnPage, spot: Spot) -> int:
    """The kid of its row that word was read after, by its number. The glue before a Hangul syllable or a Chinese letter is
    made when TeX has read the one after it too: before a particle that ends its line, `$x$이`, it names the next line."""
    if len(word.text) != 1 or weight_of(word.text) < LONE_WEIGHT_MAX:
        return spot.before
    return spot.joined(SYLLABLE_SPACE * (word.right - word.left))


def _placed(
    words: Sequence[OnPage],
    bounds: Bounds,
    spots: Sequence[Spot | None],
    others: Iterable[_OfAnother],
) -> list[PlacedWord]:
    """The words of a page that stand somewhere (spots), that no other file prints (others), and that can be told a
    window."""
    record = bounds.record
    shipped = None if bounds.shipped is None else bounds.shipped.last
    placed: list[PlacedWord] = []
    here: list[tuple[int, Spot | None]] = []  # the words that are not another file's
    skipped = {index for other in others for index in other.words}
    for index, (word, spot) in enumerate(zip(words, spots, strict=True)):
        if index in skipped:
            continue
        here.append((index, spot))
        if spot is None:
            continue
        row, loose = spot.row, spot.before < 0 < spot.after == len(spot.row.kids)
        text = folded(word.text)
        at = (row.at, float(index)) if loose else (spot.at, spot.left)
        if (told := bounds.window(row, _since(word, spot), spot.after)) is not None:
            unit = -1 - row.at if loose else told[1]
            line = _line(row)
            opens, counts = bool(line.kids) and line.kids[0].is_box, text.isdigit() and _labels(row)
            level = (round(word.bottom), word.bottom) if loose else (row.at, row.v)
            behind = None if loose else spot.behind
            placed.append(PlacedWord(index, text, unit, *level, at, told[0], False, line.at, opens, counts, behind))
        elif shipped is not None:
            level = -len(record.nodes) - 1 - round(row.v)  # one line of the head: XeTeX may give each word a box
            window = Window(shipped, shipped)
            placed.append(PlacedWord(index, text, level, level, row.v, (0, word.left), window, furniture=True))
    whole = bounds.of_page()
    if whole is not None and 2 * sum(not word.furniture for word in placed) < len(here):
        return list(_placed_on_whole(words, here, whole))
    return placed


def _read_at(spot: Spot, bounds: Bounds) -> tuple[tuple[int, int], tuple[int, ...]] | None:
    """The input that is not the manuscript's from which TeX read the word at spot, with the line the first node beside it
    names, and the lines the word may be on, the likeliest first, none when they are more than LINES_APART_MAX; None when no
    node tells of such an input. What ends a row is made as the next line is read, or as the paragraph ends."""
    kids = spot.row.kids
    before = next(filter(None, map(bounds.foreign, _nearest(kids, spot.before, len(kids)))), None)
    after = next(filter(None, map(bounds.foreign, _nearest(kids, -1, spot.after))), None)
    if before is None and after is None:
        ended = bounds.foreign(spot.row)
        return None if ended is None else (ended, (ended[1] - 1, ended[1]))
    if all(kid.kind in ("k", "g", "r") for kid in kids[spot.after :]):
        if before is not None:
            return before, (before[1], before[1] + 1)
        return (after, (after[1] - 1, after[1])) if after is not None else None
    if before is None or after is None or before[0] != after[0] or not before[1] <= after[1]:
        known = before or after
        return None if known is None else (known, (known[1],))
    apart = after[1] - before[1]
    return before, () if apart >= LINES_APART_MAX else tuple(range(after[1], before[1] - 1, -1))


def _of_other_files(bounds: Bounds, spots: Sequence[Spot | None]) -> list[_OfAnother]:
    """The words that a file which is not the manuscript's prints, paragraph by paragraph: those made as TeX read one, and
    all of a paragraph half of whose words were."""
    paragraphs: dict[int, list[int]] = {}
    rows: dict[int, list[Node]] = {}
    read: dict[int, tuple[int, int]] = {}
    lines: dict[int, tuple[int, ...]] = {}
    printed: dict[int, int] = {}
    for index, spot in enumerate(spots):
        if spot is not None:
            row = _line(spot.row)
            whole = bounds.paragraph(row)  # with the boxes in it, such as an entry's number
            rows[whole[0].at], printed[index] = whole, row.at
            paragraphs.setdefault(whole[0].at, []).append(index)
            if (found := _read_at(spot, bounds)) is not None:
                read[index], lines[index] = found
    out: list[_OfAnother] = []
    for at, words in paragraphs.items():
        made = [index for index in words if index in read]
        if made:
            number, line = read[made[0]]
            told = [found for row in rows[at] for kid in row.kids if (found := bounds.foreign(kid)) is not None]
            ended = rows[at][0].line
            since = min((here for tag, here in told if tag == number and here != ended), default=ended - 1)
            told_of = tuple(words if 2 * len(made) >= len(words) else made)
            out.append(
                _OfAnother(
                    number,
                    line,
                    told_of,
                    since,
                    tuple(lines.get(each, (line,)) for each in told_of),
                    tuple(printed[each] for each in told_of),
                )
            )
    return out


def _read_back(
    words: Sequence[OnPage], bounds: Bounds, others: Iterable[_OfAnother]
) -> Iterator[tuple[int, WordLines]]:
    """The words of the paragraphs that a file prints which is not the manuscript's and no list of its headings, by their
    number. One that the manuscript holds word for word in one place, or nearly so, was written to that file from there:
    a note that is printed among the references or at the end. Any other is that file's, and so is a word of such a text
    that may be on too many lines of the file to say which of the manuscript's it is on."""
    order = bounds.order
    files: dict[int, list[_OfAnother]] = {}
    for other in others:
        if PurePath(bounds.record.names.get(other.input, "")).suffix not in LISTS:
            files.setdefault(other.input, []).append(other)
    for paragraphs in files.values():
        texts = {index: -1 - other.words[0] for other in paragraphs for index in other.words}
        read = [
            ReadWord(index, folded(words[index].text), row, lines)
            for other in paragraphs
            for index, row, lines in zip(other.words, other.rows, other.read, strict=True)
            if lines
        ]
        found = list(copied(read, order.source))
        for index, at, is_sure in found:
            yield index, WordLines(at, "written" if is_sure else "between", texts[index], (0, float(index)))
        if not found:
            yield from _read_paragraphs(words, order, paragraphs)
            continue
        for other in paragraphs:
            for index, lines in zip(other.words, other.read, strict=True):
                if not lines:
                    yield index, WordLines(((other.input, other.since),), "read", texts[index], (0, float(index)))


@dataclass(frozen=True)
class _Found:
    """A text of a page beside the source (_found): its words, each with the numbers of the printed runs it has letters
    of, and the stretches of them that stand in the source."""

    wording: Sequence[tuple[str, tuple[int, ...]]]
    matches: Sequence[Match]

    def written(self) -> float:
        """What the words weigh, but for the numbers."""
        return sum(weight_alone(run) for run, _ in self.wording if not run.isdigit())

    def share(self) -> float:
        """How much the words weigh that the source holds, as a share of written; with nothing written, that is all."""
        written = self.written()
        return sum(match.weight for match in self.matches) / written if written else 1.0


def _read_paragraphs(
    words: Sequence[OnPage], order: ReadingOrder, paragraphs: Iterable[_OfAnother]
) -> Iterator[tuple[int, WordLines]]:
    """The words of paragraphs that a file prints which holds no lines of the manuscript as they are (_read_back)."""
    for other in paragraphs:
        printed = [(index, run) for index in other.words for run in runs_in(folded(words[index].text))]
        found = _found([run for _, run in printed], order.atoms)
        laid: dict[int, set[int]] = {}
        held = 0.0
        for match in found.matches:
            for path in match.places:
                for (_, numbers), atom in zip(found.wording[match.start :], path, strict=False):
                    for number in numbers:
                        laid.setdefault(printed[number][0], set()).add(order.atoms.places[atom])
            held += match.weight if len(match.places) == 1 else 0.0
        every = sorted({place for places in laid.values() for place in places})
        copied = bool(every) and held >= COPIED_SHARE * found.written()
        for index in other.words:
            seat = (0, float(index))
            if copied:
                places = sorted(laid.get(index, every))
                how = "written" if index in laid and len(places) == 1 else "between"
                yield index, WordLines(order.named(places), how, -1 - other.words[0], seat)
            else:
                yield index, WordLines(((other.input, other.since),), "read", -1 - other.words[0], seat)


def _found(runs: Sequence[str], atoms: Atoms, least: float = APART_WEIGHT_MIN) -> _Found:
    """The runs of a text and where they stand in the source word for word (word_for_word): as the page gives them, or as
    words of the source (reworded) where more of the text is found so."""
    ways: list[_Found] = []
    for wording in (
        [(run, (number,)) for number, run in enumerate(runs)],
        reworded(runs, atoms, range(len(atoms.texts))),
    ):
        if not ways or wording != ways[0].wording:
            pairs = [[(atom, weight_alone(run)) for atom in atoms.where.get(run, ())] for run, _ in wording]
            ways.append(_Found(wording, list(word_for_word(pairs, atoms, least=least))))
    return max(ways, key=_Found.share)


# A label in one: 제3장, 第3章, 第三章, A1.
_LABEL_RE = re.compile(r"[제第]?\d+[^\W\d_a-z]|第[〇零一二三四五六七八九十百]{1,5}[章节節回部编編篇讲講課课]|[a-z]\d+")
# What counts a heading in Korean (장, 절, 부 ...) and the heading behind it, by where in an entry the two stand.
_GLUED_RE = {0: re.compile(r"(제\d+[가-힣])([가-힣].*)"), 2: re.compile(r"([가-힣])([가-힣].*)")}


def _label(runs: Sequence[str], numbers: Collection[str]) -> int:
    """How many of the runs an entry of a list begins with may be what the class calls its heading: Chapter 3, Appendix C,
    제3장, 제 3 장. None where it begins with the number, or with a word that no number follows. numbers: what the entry
    prints as a class prints a number, in digits or capitals."""
    if len(runs) < 2:
        return 0
    first, second = runs[:2]
    if _LABEL_RE.fullmatch(first):
        return 1
    if first.isdigit() or second not in numbers or not is_number(second):
        return 0
    return 3 if first in ("제", "第") and len(runs) > 2 and len(runs[2]) == 1 else 2


def _parted(runs: Sequence[str], known: Collection[str]) -> list[str]:
    """The runs of an entry of a list, with a Korean label parted from a heading that the class prints right behind it (제 2
    장본론, 제2장본론), unless one of the headings (known) holds the two as one."""
    for at in (0, 2):
        glued = None if len(runs) <= at or runs[at] in known else _GLUED_RE[at].fullmatch(runs[at])
        if glued and (not at or (runs[0] == "제" and is_number(runs[1]))):
            return [*runs[:at], *glued.groups(), *runs[at + 1 :]]
    return list(runs)


def _entry_texts(entry: Sequence[OnPage], order: ReadingOrder) -> list[str]:
    """The runs of an entry of a list, as the headings and captions of the source have them where they hold them: a label
    parted from the heading glued to it (_parted), and the letters of a script without spaces as its words (reworded)."""
    runs = _parted([run for word in entry for run in runs_in(folded(word.text))], order.listed.where)
    return [run for run, _ in reworded(runs, order.listed, range(len(order.listed.texts)), least=1)]


def _heading_places(
    printed: Sequence[str], texts: Sequence[str], chosen: Sequence[tuple[str, Sequence[int]]], order: ReadingOrder
) -> list[int]:
    """The places of the heading that an entry is of, whose words are printed and whose runs are texts: those of the atoms
    chosen for some of the runs where they hold more than half of what the entry says beside its label, else where the
    source holds the entry word for word (_whole_text)."""
    letters = sum(len(run) for run, _ in chosen if not run.isdigit())
    places = sorted({order.listed.places[atom] for _, atoms in chosen for atom in atoms})
    if 2 * letters > sum(len(run) for run in texts if not run.isdigit()):
        return places
    numbers = {folded(run) for text in printed for run in runs_in(text) if run.isdigit() or run.isupper()}
    label, held = _label(texts, numbers), {run for run, _ in chosen}
    said = sum(len(run) for at, run in enumerate(texts) if not run.isdigit() and (at >= label or run in held))
    # Vitamin C Model may be a label and a heading, or a heading that the source holds as it is.
    return _whole_text(texts, order) or (places if 2 * letters > said else [])


def _entries(words: Sequence[OnPage], bounds: Bounds, others: Iterable[_OfAnother]) -> Iterator[tuple[int, WordLines]]:
    """The words of a table of contents or another list by their number, and the headings or captions that the entries
    are of. TeX wrote each entry as a line of a file as it read the heading, so the entries of a page are laid on the
    headings' words together, in the order of their lines; what an entry says beside its heading, a number, a dot, is of
    that heading too."""
    order = bounds.order
    inputs: dict[int, dict[int, list[int]]] = {}
    for other in others:
        if PurePath(bounds.record.names.get(other.input, "")).suffix in LISTS:
            inputs.setdefault(other.input, {}).setdefault(other.line, []).extend(other.words)
    for number, lines in inputs.items():
        by = order.named(order.lists.get(PurePath(bounds.record.names[number]).suffix, ()))
        entries = [sorted(lines[line]) for line in sorted(lines)]
        runs = [_entry_texts([words[index] for index in entry], order) for entry in entries]
        pairs = [
            [(atom, weight_alone(run)) for atom in order.listed.where.get(run, ())] for entry in runs for run in entry
        ]
        placed, _ = choices(pairs, len(order.listed.texts), lambda _, atom: order.listed.before(atom))
        laid = iter(placed)
        for entry, texts in zip(entries, runs, strict=True):
            chosen = [(run, atoms) for run, atoms in zip(texts, islice(laid, len(texts)), strict=True) if atoms]
            places = _heading_places([words[index].text for index in entry], texts, chosen, order)
            at = order.named(places) or by
            for index in entry if at else ():
                yield index, WordLines(at, "listed", -1 - entry[0], (0, float(index)), by)


def _whole_text(runs: Sequence[str], order: ReadingOrder) -> list[int]:
    """The places where the source holds an entry word for word, but for its numbers: one that a command wrote to the list
    which no table here knows. None when it holds less than COPIED_SHARE of it."""
    atoms = order.atoms
    found = _found(runs, atoms, ENTRY_WEIGHT_MIN)
    runs, matches = [run for run, _ in found.wording], found.matches
    held = sum(len(run) for match in matches for run in runs[match.start :][: match.size] if not run.isdigit())
    if not held or held < COPIED_SHARE * sum(len(run) for run in runs if not run.isdigit()):
        return []
    return sorted({atoms.places[atom] for match in matches for path in match.places for atom in path})


def _placed_on_whole(
    words: Sequence[OnPage], here: Sequence[tuple[int, Spot | None]], whole: Window
) -> Iterator[PlacedWord]:
    """The words `here` of a page that TeX read whole before it printed any of it: one unit, in the record's order, or in
    the page's where the record has no row for many of them (_beside_recorded)."""
    spots = _beside_recorded([words[index] for index, _ in here], [spot for _, spot in here])
    recorded = all(spot is not None for spot in spots)
    for (index, _), spot in zip(here, spots, strict=True):
        word = words[index]
        text = folded(word.text)
        if recorded and spot is not None:
            yield PlacedWord(index, text, WHOLE_PAGE, spot.row.at, spot.row.v, (spot.at, spot.left), whole)
        else:
            yield PlacedWord(index, text, WHOLE_PAGE, round(word.bottom), word.bottom, (index, 0.0), whole)


def _beside_recorded(words: Sequence[OnPage], spots: Sequence[Spot | None]) -> Sequence[Spot | None]:
    """spots, those of words, where each of the few that the record has no row for, a slide's exponents, stands behind the
    word before it on the page. As they are where those are more than a few, or the first word is one. The page's order is
    no way out for the rest: it takes two matrices beside each other row by row."""
    missing = sum(spot is None for spot in spots)
    if not missing or spots[0] is None or missing > MISSING_SHARE * len(spots):
        return spots
    out: list[Spot | None] = []
    for word, spot in zip(words, spots, strict=True):
        near = out[-1] if out else None
        out.append(replace(near, left=word.left) if spot is None and near is not None else spot)
    return out


def _blocks(
    words: Sequence[OnPage], placed: Sequence[PlacedWord], spots: Sequence[Spot | None], bounds: Bounds
) -> Iterator[list[PlacedWord]]:
    """The words of a page that TeX read whole, block by block: a column's rows, or where the record has no row for some
    (LuaTeX) each stretch of a row that has no wide gap."""
    rows = [spot.row for word in placed if (spot := spots[word.index]) is not None]
    if len(rows) == len(placed):
        blocks: dict[int, list[PlacedWord]] = {}
        for word, row in zip(placed, rows, strict=True):
            line = _line(row)
            blocks.setdefault(bounds.paragraph(line)[0].at, []).append(word)
        for block in blocks.values():
            yield sorted(block, key=lambda word: word.order)
        return
    by = {word.index: word for word in placed}
    for level in _levels(placed):
        row = sorted((word.index for word in level), key=lambda index: words[index].left)
        yield from ([by[index] for index in run] for run in _close_runs(words, row))


def printed_lines(words: Sequence[OnPage], record: PageRecord, order: ReadingOrder) -> tuple[WordLines | None, ...]:
    """Where each of a page's words came from, None for one that no row or box of the record holds (the words of an image).
    record is the page's, and order that of the build's inputs."""
    out: list[WordLines | None] = [None] * len(words)
    rows = printed_rows(words) if any(has_leftward(word.text) for word in words) else []
    record, rows = read_leftwards(record, words, rows)
    bounds, spots = Bounds(record, order), spotted(words, record, turned_stretches(words, rows))
    others = _of_other_files(bounds, spots)
    for index, lines in chain(_entries(words, bounds, others), _read_back(words, bounds, others)):
        out[index] = lines
    placed = _placed(words, bounds, spots, others)
    if placed and placed[0].unit == WHOLE_PAGE:
        blocks = list(_blocks(words, placed, spots, bounds))
        if bounds.ends_document():
            foreign = {word.index for block in blocks if not _is_held(block, order) for word in block}
            placed = [word for word in placed if word.index not in foreign]
            blocks = [block for block in blocks if block[0].index not in foreign]
            if not placed:
                return tuple(out)
        beside = beside_slide(order, blocks, placed[0].window)
        for index, lines in beside.items():
            out[index] = lines
        placed = [word for word in placed if word.index not in beside]
    _lay(placed, order, out)
    _lay(_between_rows(placed, spots, order, out), order, out)
    if placed and placed[0].unit == WHOLE_PAGE:
        frame = list(_frame(placed, out, placed[0].window.last))
        _lay(frame, order, out)
        kept = {word.row for word in frame if (at := out[word.index]) is not None and at.at}
        for word in frame:
            if word.row not in kept:
                out[word.index] = None  # as likely a formula as a page number
    _tell_heads(words, placed, out)
    return tuple(out)


def _is_held(words: Iterable[PlacedWord], order: ReadingOrder) -> bool:
    """Whether the manuscript holds words, a text of a page, word for word or nearly so."""
    return _found([run for word in words for run in runs_in(word.text)], order.atoms).share() >= COPIED_SHARE


def _between_rows(
    placed: Sequence[PlacedWord], spots: Sequence[Spot | None], order: ReadingOrder, out: Sequence[WordLines | None]
) -> Iterator[PlacedWord]:
    """The words of each text of which a word is not told one line (out), with narrower windows: TeX puts the rows of a
    column in it in their order, so what a row prints was read no earlier than the words of the rows above it there and no
    later than those of the rows below. Texts whose windows this leaves as they were are not among them."""
    columns: dict[int, dict[int, list[PlacedWord]]] = {}
    for word in placed:
        spot = spots[word.index]
        if word.furniture or spot is None:
            continue
        line = _line(spot.row)
        if line.parent is not None and line.parent.kind == "[" and line.kind == "(":
            columns.setdefault(line.parent.at, {}).setdefault(line.at, []).append(word)
    loose = {word.unit for word in placed if (at := out[word.index]) is not None and len(at.at) > 1}
    changed: dict[int, Window] = {}
    for column in columns.values():
        rows = [column[at] for at in sorted(column)]
        known = [_known_places(row, order, out) for row in rows]
        held = [number for number, places in enumerate(known) if places]
        kept = in_order([min(known[number]) for number in held])
        for number, row in enumerate(rows):
            at = bisect_left(held, number)
            under = at + (at < len(held) and held[at] == number)
            if row[0].unit not in loose or not 0 < at <= under < len(held) or not (kept[at - 1] and kept[under]):
                continue
            above, below = held[at - 1], held[under]
            first, last = max(known[above]), min(known[below])
            if not (order.literal[first] and order.literal[last]):
                continue
            first += rows[above][0].unit != row[0].unit
            last -= rows[below][0].unit != row[0].unit
            for word in row:
                window = Window(max(word.window.first, first), min(word.window.last, last))
                if window != word.window and window.first <= window.last:
                    changed[word.index] = window
    units = {word.unit for word in placed if word.index in changed}
    for word in placed:
        if word.unit in units:
            yield replace(word, window=changed.get(word.index, word.window))


def _known_places(row: Iterable[PlacedWord], order: ReadingOrder, out: Sequence[WordLines | None]) -> list[int]:
    """The places that words of a row are sure to have been read at as TeX set them there: not those of a text it kept."""
    places: list[int] = []
    for word in row:
        told = out[word.index]
        if told is not None and told.how == "written" and len(told.at) == 1:
            first, last = order.first(*told.at[0]), order.last(*told.at[0])
            if first is not None and last is not None and word.window.first <= first and last <= word.window.last:
                places += (first, last)
    return places


def _tell_heads(words: Sequence[OnPage], placed: Iterable[PlacedWord], out: list[WordLines | None]) -> None:
    """Put into out where the words of a head or a foot came from that no line holds, where they stand a word's space from
    one that a line does: the "CHAPTER 1." before a chapter's title. A number at the end of the row is the page's."""
    rows: dict[int, list[int]] = {}
    for word in placed:
        if word.furniture:
            rows.setdefault(word.unit, []).append(word.index)
    for row in rows.values():
        row.sort(key=lambda index: words[index].left)
        for run in _close_runs(words, row):
            while run and words[run[0]].text.isdigit() and run[0] == row[0]:
                del run[0]
            while run and words[run[-1]].text.isdigit() and run[-1] == row[-1]:
                del run[-1]
            known = [index for index in run if (at := out[index]) is not None and at.at]
            for index in run if known else ():
                here, near = out[index], out[min(known, key=lambda each: abs(each - index))]
                if here is not None and not here.at and near is not None:
                    out[index] = replace(near, how="between", seat=here.seat)


def _close_runs(words: Sequence[OnPage], row: Sequence[int]) -> Iterator[list[int]]:
    """The words of a row, from left to right, cut where more than a word's space parts two."""
    run: list[int] = []
    for index in row:
        if run and words[index].left - words[run[-1]].right > WORD_SPACE * (words[index].bottom - words[index].top):
            yield run
            run = []
        run.append(index)
    yield run


def _lay(words: Iterable[PlacedWord], order: ReadingOrder, out: list[WordLines | None]) -> None:
    """Put where each of words came from into out, unit by unit."""
    units: dict[int, list[PlacedWord]] = {}
    for word in words:
        units.setdefault(word.unit, []).append(word)
    for unit in units.values():
        unit.sort(key=lambda word: word.order)
    laid = {number: Laying(order, unit) for number, unit in units.items() if not unit[0].furniture}
    claims = claimed([text for _, laying in sorted(laid.items()) for text in laying.texts])
    for number, unit in units.items():
        told = laid[number].lines(claims) if number in laid else lines_of_head(order, unit)
        for word, lines in zip(unit, told, strict=True):
            out[word.index] = replace(lines, text=word.unit, seat=word.order)


def _frame(words: Sequence[PlacedWord], out: Sequence[WordLines | None], shipped: int) -> Iterator[PlacedWord]:
    """Of a page whose nodes tell nothing, the words of its head and foot: the rows above and below those of which half at
    least is written where the page was read."""
    rows = _levels(words)
    body = [row[0].baseline for row in rows if 2 * _written(row, out) >= sum(len(word.text) for word in row)]
    for level, row in enumerate(rows, WHOLE_PAGE + 1):
        if not body or not min(body) <= row[0].baseline <= max(body):
            window = Window(shipped, shipped)
            yield from (replace(word, unit=level, row=level, window=window, furniture=True) for word in row)


def _levels(words: Iterable[PlacedWord]) -> list[list[PlacedWord]]:
    """words by the level they stand at, from the top: a box within a row, such as the name between two brackets, is at
    that row's."""
    levels: list[list[PlacedWord]] = []
    for word in sorted(words, key=lambda word: word.baseline):
        if levels and word.baseline - levels[-1][-1].baseline < LEVEL_GAP:
            levels[-1].append(word)
        else:
            levels.append([word])
    return levels


def _written(words: Iterable[PlacedWord], out: Sequence[WordLines | None]) -> int:
    """How many letters those of words have that the source holds."""
    return sum(len(word.text) for word in words if (at := out[word.index]) is not None and at.how != "between")
