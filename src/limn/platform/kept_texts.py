"""Finds what a page prints beside its text, in what the manuscript holds: the words of its head and foot, and of the bars
of a slide.

TeX sets them as it puts the page out, whatever it reads then, so no node around them tells a line. Their text does: most
are a title, an author or a heading, which TeX keeps (ReadingOrder.moved). docs/adr/0107-lines-by-reading-order.md.
"""

from collections.abc import Iterator, Mapping, Sequence

from limn.platform.page_nodes import WordLines
from limn.platform.read_windows import Window
from limn.platform.tex_order import ReadingOrder
from limn.platform.tex_reader import Atoms
from limn.platform.word_laying import PlacedWord
from limn.platform.word_matches import Match, Pair, runs_in, weight_alone, word_for_word

HEAD_LINES_MAX = 4  # the lines that may each hold the words of a page's head, where none of them is one TeX keeps


def _frame_ending(order: ReadingOrder, last: int) -> range:
    """The atoms of the slide that ends at the place last, by the source line it begins on; none where that begins no
    slide."""
    first = order.opened[last]
    lines = order.source.files.get(order.tags[first], ())
    begins = lines[order.lines[first] - 1] if order.lines[first] <= len(lines) else ""
    return order.atoms.between(first, last) if "{frame}" in begins else range(0)


def _own_line(runs: Sequence[tuple[int, str]], atoms: Atoms, among: range) -> Match | None:
    """Where one line in `among` prints these runs, each with the number of its word, and no word more, as the line of a
    slide's title does; None where none does."""
    texts = [run for _, run in runs]
    found: list[tuple[int, ...]] = []
    for atom in atoms.where.get(texts[0], ()) if texts else ():
        if atom in among:
            line = tuple(each for each in atoms.between(atoms.places[atom], atoms.places[atom]) if atoms.texts[each])
            if [atoms.texts[each] for each in line] == texts:
                found.append(line)
    return Match(0, tuple(found), sum(map(weight_alone, texts))) if found else None


def _in_slide(runs: Sequence[tuple[int, str]], atoms: Atoms, among: range) -> list[Match]:
    """Where the code of a slide, the atoms in `among`, holds these runs word for word; one word alone, where it is all that
    a line prints."""
    found = _matches(runs, atoms, among)
    own = None if found else _own_line(runs, atoms, among)
    return found if own is None else [own]


def lines_of_head(order: ReadingOrder, words: Sequence[PlacedWord]) -> Iterator[WordLines]:
    """Where the words of a page's head or foot came from: what TeX keeps for it - a title, a heading - and else any text
    read by then that holds them word for word, on HEAD_LINES_MAX lines at most. Of no line where neither does: a page's
    number. A slide's title stands there too. Where the slide's own code holds more of the words than what TeX keeps, a
    section of nearly the title's name, they are the slide's; where it holds as much, they may be either's."""
    runs = [(number, run) for number, word in enumerate(words) for run in runs_in(word.text)]
    last = max(word.window.last for word in words)
    found: list[dict[int, bool]] = [{} for _ in words]  # by place written at, whether a macro's text
    known: set[int] = set()
    framed = _in_slide(runs, order.atoms, _frame_ending(order, last))
    holds = sum(match.weight for match in _matches(runs, order.moved, range(len(order.moved.texts))))
    if framed and sum(match.weight for match in framed) >= holds:
        for match in framed:
            for path in match.places:
                for at, atom in enumerate(path, match.start):
                    found[runs[at][0]][order.atoms.written[atom]] = order.atoms.lent[atom]
                    if match.weight > holds:
                        known.add(at)
    for atoms, once in ((order.moved, False), (order.atoms, True)):
        pairs = [
            [(atom, weight_alone(run)) for atom in atoms.where.get(run, ()) if atoms.places[atom] <= last]
            for _, run in runs
        ]
        for match in word_for_word([[] if at in known else pair for at, pair in enumerate(pairs)], atoms):
            named = {order.named(sorted({atoms.written[atom] for atom in path})) for path in match.places}
            if once and len(named) > HEAD_LINES_MAX:
                continue
            for path in match.places:
                for at, atom in enumerate(path, match.start):
                    known.add(at)
                    found[runs[at][0]][atoms.written[atom]] = atoms.lent[atom]
    for written in found:
        at = order.named(sorted(written))
        lent = all(written.values())
        yield WordLines(at, "page" if not at else "called" if lent else "between" if len(at) > 1 else "written")


def _matches(runs: Sequence[tuple[int, str]], atoms: Atoms, among: range) -> list[Match]:
    """Where runs, each with the number of its word, stand word for word in those of atoms that are `among`."""
    pairs: list[list[Pair]] = [
        [(atom, weight_alone(run)) for atom in atoms.where.get(run, ()) if atom in among] for _, run in runs
    ]
    return list(word_for_word(pairs, atoms))


def beside_slide(order: ReadingOrder, blocks: Sequence[Sequence[PlacedWord]], slide: Window) -> dict[int, WordLines]:
    """Of the blocks of a slide - the words of a paragraph, or of one row - those that a bar beside it prints, and where the
    words came from, by their number: a block whose words TeX keeps, a heading of any page or the title, where the code of
    the slide does not hold them as well. Where both do, and more blocks say the same, one of them is the slide's, and it
    is not known which: they are told both."""
    out: dict[int, WordLines] = {}
    both: dict[frozenset[int], list[tuple[Sequence[PlacedWord], Mapping[int, set[int]]]]] = {}
    here = order.atoms.between(slide.first, slide.last)
    for block in blocks:
        runs = [(number, run) for number, word in enumerate(block) for run in runs_in(word.text)]
        kept = _matches(runs, order.moved, range(len(order.moved.texts)))
        framed = _in_slide(runs, order.atoms, here)
        holds, frames = sum(match.weight for match in kept), sum(match.weight for match in framed)
        if 2 * holds < sum(weight_alone(run) for _, run in runs) or holds < frames or not holds:
            continue
        found: dict[int, set[int]] = {}
        for atoms, matches in ((order.moved, kept), (order.atoms, framed if holds == frames else ())):
            for match in matches:
                for path in match.places:
                    for at, atom in enumerate(path, match.start):
                        found.setdefault(runs[at][0], set()).add(atoms.written[atom])
        if holds > frames:
            out.update(_told(order, block, found))
        else:
            same = frozenset(atom for match in framed for path in match.places for atom in path)
            both.setdefault(same, []).append((block, found))
    for alike in both.values():
        for block, places in alike if len(alike) > 1 else ():
            out.update(_told(order, block, places))
    return out


def _told(
    order: ReadingOrder, block: Sequence[PlacedWord], found: Mapping[int, set[int]]
) -> Iterator[tuple[int, WordLines]]:
    """The words of block by their number, each with the lines its places `found` name; one without, such as a number, with
    those of the word nearest to it that has some."""
    for number, word in enumerate(block):
        places = found.get(number) or found[min(found, key=lambda each: abs(each - number))]
        at = order.named(sorted(places))
        how = "written" if number in found and len(at) == 1 else "between"
        yield word.index, WordLines(at, how, -1 - block[0].index, word.order)
