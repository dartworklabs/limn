"""A page as the tree of boxes TeX put out, and what a word printed on it is (synctex_record reads the first,
printed_lines tells the second)."""

from dataclasses import dataclass, field
from typing import Literal, Protocol

# "[" a vertical box, "(" a horizontal one, "v" and "h" the same with nothing recorded in them, "k" a kern, "g" a glue,
# "$" the start or the end of a formula, "r" a rule, "x" the place where a run of characters ended, "f" a form.
Kind = Literal["[", "(", "v", "h", "k", "g", "$", "r", "x", "f"]


@dataclass(slots=True, eq=False)
class Node:
    """A node of a page: its kind, the input (tag) and line TeX was reading when it made the node, and its place in points
    from the page's top left: `h` across, `v` down to the baseline, `w` wide, `up` above the baseline and `down` below. A
    kern's `h` is where it ends. `late`: its line says nothing of the text beside it, as it is the one TeX was reading when
    it put the page out, and the node may have been made then, or as TeX never set it. `at`: its place in the record's order.
    `leftward`: the text of this row is read from right to left, and what it holds is in that order (leftward_rows)."""

    kind: Kind
    tag: int
    line: int
    h: float
    v: float
    w: float
    up: float
    down: float
    at: int
    parent: "Node | None"
    late: bool = False
    leftward: bool = False
    kids: list["Node"] = field(default_factory=list)

    @property
    def is_box(self) -> bool:
        """Whether the node is a box, with or without anything recorded in it."""
        return self.kind in ("[", "(", "v", "h")


@dataclass(frozen=True)
class PageRecord:
    """A page's nodes in the record's order, the outermost box first, and the inputs' names by their tag. `before` and
    `after`: the input and the line TeX was reading as it put out the pages before this one, the nearest first, and those
    after it, as far as the file read holds them."""

    nodes: tuple[Node, ...]
    names: dict[int, str]
    before: tuple[tuple[int, int], ...] = ()
    after: tuple[tuple[int, int], ...] = ()

    @property
    def shipped(self) -> tuple[int, int]:
        """The input and the line TeX was reading when it put the page out."""
        return self.nodes[0].tag, self.nodes[0].line


How = Literal["written", "called", "between", "listed", "read", "page"]


class OnPage(Protocol):
    """A word of a page: its box in points from the top left of the paper, and its text."""

    @property
    def left(self) -> float:
        """The box's left edge."""
        ...

    @property
    def top(self) -> float:
        """The box's top edge."""
        ...

    @property
    def right(self) -> float:
        """The box's right edge."""
        ...

    @property
    def bottom(self) -> float:
        """The box's bottom edge."""
        ...

    @property
    def text(self) -> str:
        """The word."""
        ...


@dataclass(frozen=True, slots=True)
class WordLines:
    """Where a word came from: `at`, the (input, line) pairs it may have come from, in reading order, one when that is
    sure; and how that is known: its text is written there ("written"), the text of a macro that is called there
    ("called"), or it stands between what is ("between"), as a citation's number or a symbol does. One that TeX set as it
    put the page out, a page number or a head no line holds, is of no line ("page"). A word of a table of contents or
    another list is of the heading that its entry names ("listed"), and `by` are the lines whose command prints the list.
    One of a file that is not the manuscript's own, such as a bibliography another program wrote, is of that input, and
    the line is the first that its paragraph was read at ("read").
    `text`: the number of the list of text it is one word of, a paragraph or a line of its own; `seat`: its place in the
    order the page was put out in."""

    at: tuple[tuple[int, int], ...]
    how: How
    text: int = 0
    seat: tuple[int, float] = (0, 0.0)
    by: tuple[tuple[int, int], ...] = ()
