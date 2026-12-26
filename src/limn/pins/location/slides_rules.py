"""Which slides of a deck a range of source lines prints on, and where on each, told by the words of the slide.

beamer reads a whole frame before it sets any of it, so TeX tags everything on the frame's pages with the line of its
\\end{frame}, and SyncTeX's forward search has no answer for a line inside: it gives the head or the foot of another page.
What the words of a page came from is known all the same (limn.platform.printed_lines), and a frame's pages are those that
left at one line."""

from collections.abc import Collection, Mapping, Sequence
from itertools import groupby
from typing import NewType, TypeAlias

from limn.platform.page_nodes import OnPage, WordLines
from limn.platform.text import PageNumber, SourceLine, SyncTeXInputName

# The number SyncTeX gave an input of the build.
InputTag = NewType("InputTag", int)
# A box on a slide: (x, y, w, h) in points from its top left.
Place: TypeAlias = tuple[float, float, float, float]
# The most pages a mark is looked for on. The longest frame measured in 46 public decks has 38 overlays.
SLIDES_MAX = 64
# The most boxes a mark has on one slide; more of them become one box around all.
BLOCKS_MAX = 8


def slides_of(
    left: Mapping[PageNumber, tuple[SyncTeXInputName, SourceLine]],
    opened: Sequence[PageNumber],
    own: Collection[SyncTeXInputName],
    lo: SourceLine,
    hi: SourceLine,
    last: PageNumber,
    again: Collection[SourceLine] = (),
) -> Sequence[PageNumber]:
    """The pages of a build of last pages that lines lo..hi of the input known by the names own may print on: from the
    first page that left after line lo was read to the last overlay of the frame that line hi is in, SLIDES_MAX at most.

    left is where TeX was when each page left it, the \\end{frame} of its frame, so the overlays of one frame left at one
    line; a page it does not hold is taken where it stands among the others. again are the lines of the input that print
    the frame once more (tex_blocks.again_lines). An input read inside a frame prints on that frame's pages, which leave at
    a line of the file around it: opened is, for each time the input was opened, the page that had left last before (0 for
    none), and the pages are the first to leave after it."""
    groups = [
        (at, [PageNumber(page) for page, _ in pages])
        for at, pages in groupby(
            ((page, left.get(PageNumber(page))) for page in range(1, last + 1)), key=lambda pair: pair[1]
        )
    ]
    found: list[PageNumber] = []
    if any(at is not None and at[0] in own for at, _ in groups):
        for at, pages in groups:
            if at is None:
                found += pages
            elif at[0] in own and at[1] < lo:
                found = []
            elif at[0] in own:
                found += pages
                if at[1] >= hi:
                    break
        found += [page for at, pages in groups if at is not None and at[0] in own and at[1] in again for page in pages]
    else:
        for before in opened:
            for _, pages in groups:
                if pages[-1] > before:
                    found += pages
                    break
    return sorted(set(found))[:SLIDES_MAX]


def _holds(came: WordLines, own: Collection[InputTag], lo: SourceLine, hi: SourceLine) -> bool:
    """Whether a word is of lines lo..hi of the input that the numbers own stand for, wherever it may have come from. A
    word of a table of contents is of the heading it names, which prints elsewhere, and is not."""
    return came.how != "listed" and bool(came.at) and all(tag in own and lo <= line <= hi for tag, line in came.at)


def _around(one: Place, other: Place) -> Place:
    """The smallest box that holds one and other."""
    left, top = min(one[0], other[0]), min(one[1], other[1])
    right, bottom = max(one[0] + one[2], other[0] + other[2]), max(one[1] + one[3], other[1] + other[3])
    return left, top, right - left, bottom - top


def _holds_middle(box: Place, words: Sequence[Place]) -> bool:
    """Whether the middle of one of words stands in box."""
    left, top, wide, high = box
    return any(left < x + w / 2 < left + wide and top < y + h / 2 < top + high for x, y, w, h in words)


def _joined(boxes: Sequence[Place], others: Sequence[Place]) -> list[Place]:
    """boxes, joined wherever none of others stands between two of them."""
    blocks: list[Place] = []
    for box in boxes:
        k = 0
        while k < len(blocks):
            both = _around(box, blocks[k])
            if _holds_middle(both, others):
                k += 1
            else:
                box = both
                del blocks[k]
                k = 0
        blocks.append(box)
    return blocks


def slide_blocks(
    words: Sequence[OnPage],
    came: Sequence[WordLines | None],
    own: Collection[InputTag],
    lo: SourceLine,
    hi: SourceLine,
) -> Sequence[Place]:
    """The boxes around what lines lo..hi of the input that the numbers own stand for print on a slide of these words,
    came being where each came from: one for each block of their words that no word of another line interrupts, or one
    around all of them when the blocks are more than BLOCKS_MAX. None when no word of the slide is theirs. A word of no
    known origin, a list's bullet or a symbol of a formula, neither makes a block nor interrupts one."""
    ours: list[Place] = []
    others: list[Place] = []
    for word, origin in zip(words, came, strict=True):
        if origin is not None:
            place = (word.left, word.top, word.right - word.left, word.bottom - word.top)
            (ours if _holds(origin, own, lo, hi) else others).append(place)
    blocks = _joined(ours, others)
    return blocks if len(blocks) <= BLOCKS_MAX else _joined(blocks, [])
