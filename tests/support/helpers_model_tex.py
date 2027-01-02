"""A small model of how TeX sets a page and what SyncTeX records of it, for tests of the search for a word's line.

It keeps the three facts the search rests on (docs/adr/0107-lines-by-reading-order.md): TeX reads its file from the first
line to the last, a node of a horizontal list carries the line being read as the node is made, and what is made as a
paragraph is closed carries the closing line. The place where a run of letters ended carries any line at all, as SyncTeX
stamps it with the last one it wrote. The model knows the line each word is written on, so a test can hold an answer
against it without running TeX.
"""

import gzip
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from itertools import count

LETTER = 5.0  # points a letter is wide
SPACE = 3.0
LEADING = 12.0
LEFT = 72.0
WIDTH = 300.0
_SP = 72 / 72.27 / 65536  # points of SyncTeX's unit


@dataclass(frozen=True)
class Word:
    """A printed word: its box in points from the page's top left, its text, and the lines it may be said to be written
    on, none for one that no line writes."""

    left: float
    top: float
    right: float
    bottom: float
    text: str
    truth: frozenset[int]


@dataclass
class Item:
    """A node of a horizontal list, or a word, which SyncTeX does not record: the kind of the node ("w" for a word, "p" for
    a picture, of whose words it records nothing), the line it was made at, its text, the lines the word is written on, how
    wide it is, and what a box holds."""

    kind: str
    line: int
    text: str = ""
    truth: frozenset[int] = frozenset()
    width: float = 0.0
    held: "list[Item]" = field(default_factory=list)

    @property
    def wide(self) -> float:
        """How far the item moves what comes after it."""
        spaces = SPACE * len(self.held) if self.kind == "p" else 0.0
        return sum(item.wide for item in self.held) + spaces if self.held else self.width


@dataclass
class Paragraph:
    """A paragraph as its list was made, the line that closed it, and the vertical box it stands in: the number of a float
    or None for the text itself, with the line that closed that."""

    items: list[Item]
    closed: int
    box: int | None = None


class Sheet:
    """A page being put out: the record's text and the words on it. begins: its kerns are recorded where they begin, as
    LuaTeX does; strays: the lines the ends of runs carry, in turn."""

    def __init__(self, shipped: int, strays: Sequence[int], *, begins: bool = False) -> None:
        """shipped: the line TeX is reading as the page leaves."""
        self.shipped: int = shipped
        self.words: list[Word] = []
        self._begins: bool = begins
        self._strays: Sequence[int] = strays or (shipped,)
        self._down: float = 72.0
        self._out: list[str] = []
        self._ends: int = 0

    def _node(self, kind: str, line: int, h: float, v: float, size: tuple[float, ...] = ()) -> None:
        """Record a node: its size is its width, and for a box what it is above and below its baseline."""
        at = f"{round(h / _SP)},{round(v / _SP)}"
        wide = "".join((":", ",".join(str(round(value / _SP)) for value in size))) if size else ""
        self._out.append(f"{kind}1,{line}:{at}{wide}")

    def _set(self, items: Sequence[Item], h: float, v: float) -> float:
        """Record the items of a row or a box from h on; where they end."""
        for item in items:
            if item.kind == "w":
                self.words.append(Word(h, v - 8, h + item.width, v + 2, item.text, item.truth))
                self._node("x", self._strays[self._ends % len(self._strays)], h + item.width, v)
                self._ends += 1
            elif item.kind == "(":
                self._node("(", item.line, h, v, (item.wide, 8.0, 2.0))
                self._set(item.held, h, v)
                self._out.append(")")
            elif item.kind == "p":
                self._node("(", item.line, h, v, (item.wide, 8.0, 2.0))
                self._out.append(")")
                left = h
                for word in item.held:
                    self.words.append(Word(left, v - 8, left + word.width, v + 2, word.text, word.truth))
                    left += word.width + SPACE
            elif item.kind == "k":
                self._node("k", item.line, h if self._begins else h + item.width, v, (item.width,))
            elif item.kind == "g":
                self._node("g", item.line, h + item.width, v)  # TeX records a space where it ends
            else:
                self._node(item.kind, item.line, h, v)
            h += item.wide
        return h

    def _rows(self, paragraph: Paragraph) -> None:
        """Break a paragraph into rows. The space at a break is gone, and each row ends in one made at the closing line."""
        rows: list[list[Item]] = [[]]
        for item in paragraph.items:
            if item.kind == "g" and sum(each.wide for each in rows[-1]) > WIDTH - 60:
                rows.append([])
            else:
                rows[-1].append(item)
        for row in rows:
            self._down += LEADING
            self._node("(", paragraph.closed, LEFT, self._down, (WIDTH, 8.0, 2.0))
            end = self._set(row, LEFT, self._down)
            self._node("g", paragraph.closed, max(end, LEFT + WIDTH), self._down)
            self._out.append(")")

    def put(self, paragraphs: Sequence[Paragraph]) -> None:
        """Put the page out: the paragraphs in this order down the page, then a foot with the page's number."""
        self._node("[", self.shipped, 0.0, 0.0, (600.0, 800.0, 0.0))
        self._node("[", self.shipped, LEFT, 0.0, (WIDTH, 700.0, 0.0))
        box: int | None = None
        for paragraph in [*paragraphs, None]:
            now = None if paragraph is None else paragraph.box
            if box is not None and now != box:
                self._out.append("]")
            if now is not None and now != box:
                self._node("[", now, LEFT, self._down, (WIDTH, 700.0, 0.0))
            box = now
            if paragraph is not None:
                self._down += LEADING / 2
                self._rows(paragraph)
        self._out.append("]")
        self._node("(", self.shipped, LEFT, 760.0, (WIDTH, 8.0, 2.0))
        self._node("g", self.shipped, 200.0, 760.0)
        self._set([Item("w", self.shipped, "7", width=LETTER)], 200.0, 760.0)
        self._out += [")", "]"]

    def synctex(self) -> bytes:
        """The SyncTeX file of the one page."""
        head = (
            "SyncTeX Version:1\nInput:1:/copy/main.tex\nMagnification:1000\nUnit:1\nX Offset:0\nY Offset:0\nContent:\n"
        )
        return gzip.compress((head + "{1\n" + "\n".join(self._out) + "\n}1\nPostamble:\n").encode())


class Writer:
    """Writes a manuscript and, as it goes, makes the lists TeX would make of it."""

    def __init__(self, counts_from: int = 1) -> None:
        """A manuscript with a class, the macro \\kept (prints "macro text") and nothing else yet. counts_from: the first
        number that TeX counts."""
        self.source: list[str] = [
            "\\documentclass{article}",
            "\\newcommand{\\kept}{macro text}",
            "\\begin{document}",
            "",
        ]
        self.floats: list[Paragraph] = []
        self.text: list[Paragraph] = []
        self.notes: list[Paragraph] = []
        self._numbers: Iterator[int] = count(counts_from)

    @property
    def line(self) -> int:
        """The number of the line being written."""
        return len(self.source)

    def write(self, code: str) -> None:
        """Go on writing on the last line."""
        self.source[-1] += code

    def word(self, text: str) -> Item:
        """Write a word."""
        self.write(text)
        return Item("w", self.line, text, frozenset({self.line}), LETTER * len(text))

    def space(self, *, breaks: bool) -> Item:
        """Write a space, or go to the next line: TeX reads the end of a line as a space of that line."""
        made = Item("g", self.line, width=SPACE)
        if breaks:
            self.source.append("")
        else:
            self.write(" ")
        return made

    def command(self, name: str) -> list[Item]:
        """Write something that prints no word of its line: \\ref (a number), \\kept (a macro's words), a formula."""
        line = self.line
        if name == "ref":
            self.write("\\ref{a}")
            number = str(next(self._numbers))
            return [Item("w", line, number, frozenset({line}), LETTER * len(number))]
        if name == "kept":
            self.write("\\kept{}")
            words = [Item("w", line, text, frozenset({line, 2}), LETTER * len(text)) for text in ("macro", "text")]
            return [words[0], Item("g", line, width=SPACE), words[1]]
        self.write("$x$")
        return [Item("$", line), Item("w", line, "x", frozenset({line}), LETTER), Item("$", line)]

    def name(self, texts: Sequence[str]) -> list[Item]:
        """Write \\nameref, which prints these words, a title's: words that other lines may write too."""
        self.write("\\nameref{a}")
        words = [Item("w", self.line, text, frozenset({self.line}), LETTER * len(text)) for text in texts]
        spaces = [Item("g", self.line, width=SPACE) for _ in texts]
        return [item for pair in zip(words, spaces, strict=True) for item in pair][:-1]

    def _paragraph(self, texts: Sequence[tuple[str, bool]]) -> list[Item]:
        """Write the words of a paragraph of an argument, each followed by a space or, where its flag says so, by the end of
        the line."""
        items = [item for text, breaks in texts for item in (self.word(text), self.space(breaks=breaks))][:-1]
        if texts[-1][1]:
            self.source.pop()  # nothing follows the last word on a line of its own
        self.source[-1] = self.source[-1].rstrip(" ")
        return items

    def _argument(self, texts: Sequence[tuple[str, bool]], *, whole: bool) -> list[Item]:
        """Write the words of a command's argument and close it. whole: the command reads its argument to the end before it
        sets any of it, so every node carries that line."""
        items = self._paragraph(texts)
        self.write("}")
        for item in items if whole else ():
            item.line = self.line
        return items

    def note(
        self, texts: Sequence[tuple[str, bool]], *, whole: bool, below: Sequence[Sequence[tuple[str, bool]]] = ()
    ) -> Item:
        """Write a footnote: its mark is printed here, in a box, and its text, whose words may be on lines of their own,
        below. whole: as LaTeX's own \\footnote reads it. below: its paragraphs after the first, each behind an empty line."""
        opened = self.line
        self.write("\\footnote{")
        made: list[Paragraph] = []
        for number, words in enumerate((texts, *below)):
            if number:
                self.source += ["", ""]
                made[-1].closed = self.line - 1
            indent = [Item("(", self.line, width=2 * SPACE)] if number else []
            made.append(Paragraph([*indent, *self._paragraph(words)], self.line))
        self.write("}")
        if whole:
            for paragraph in made:
                paragraph.closed = self.line
                for item in paragraph.items:
                    item.line = self.line
        number, where = str(next(self._numbers)), frozenset(range(opened, self.line + 1))
        label = Item("(", self.line if whole else opened, held=[Item("w", opened, number, where, LETTER)])
        made[0].items.insert(0, label)
        self.notes += made
        return Item("(", opened, held=[Item("w", opened, number, where, LETTER)])

    def boxed(self, items: Sequence[Item]) -> Item:
        """The items in an \\hbox that is closed on this line."""
        return Item("(", self.line, held=list(items))

    def close(self, items: list[Item], *, box: int | None = None) -> Paragraph:
        """End the paragraph that items are the list of with a blank line, or where the float it is in ends."""
        self.source.append("")
        paragraph = Paragraph(items, self.line, box)
        (self.text if box is None else self.floats).append(paragraph)
        self.source.append("")
        return paragraph

    def figure(
        self,
        texts: Sequence[tuple[str, bool]],
        *,
        numbered: bool = True,
        name: Sequence[str] = ("Figure",),
        appendix: str = "",
        picture: Sequence[str] | None = None,
    ) -> None:
        """Write a float with a caption, which TeX reads whole; it is put at the top of the page. numbered: whether a class
        prints its number after the name, as LaTeX's own do, behind the letter of an appendix. picture: the words in the
        picture that stands above the caption, on a line of its own; None for no picture."""
        self.write("\\begin{figure}")
        made = len(self.floats)
        if picture is not None:
            self.source.append("\\includegraphics{plan}")
            drawn = [Item("w", self.line, text, frozenset({self.line}), LETTER * len(text)) for text in picture]
            self.floats.append(Paragraph([Item("p", self.line, held=drawn)], self.line))
        self.source.append("\\caption{")
        begun = self.line
        items = self._argument(texts, whole=True)
        closed = self.line
        self.source += ["\\end{figure}", ""]
        words = (*name, f"{appendix}{next(self._numbers)}") if numbered else name
        label: list[Item] = []
        for word in words:
            label += [Item("w", closed, word, frozenset({begun}), LETTER * len(word)), Item("g", closed, width=SPACE)]
        self.floats.append(Paragraph([*label, *items], closed))
        for paragraph in self.floats[made:]:
            paragraph.box = self.line - 1

    def page(self, strays: Sequence[int], *, begins: bool = False) -> Sheet:
        """The page TeX puts out at \\end{document}: the floats, the text, the notes."""
        self.write("\\end{document}")
        sheet = Sheet(self.line, strays, begins=begins)
        sheet.put([*self.floats, *self.text, *self.notes])
        return sheet
