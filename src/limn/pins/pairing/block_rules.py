"""Split a manuscript file's body into alignment blocks (spec §3 맞춤 블록), and read a line range as the blocks it
overlaps.

The body's lines are divided so that no line is in two blocks. A heading line is a heading block. An environment
that starts at the head of its line is one block from its \\begin line to its \\end line, and owns every line inside
it - the outermost environment owns the lines. Two kinds of environment make no block: a wrapper (WRAPPER_ENVS), whose
inside is split by the same rules, and a list (LIST_ENVS), inside which each \\item line starts an item block; their
own \\begin and \\end lines are in no block, unless body text shares the line (`\\begin{abstract}First sentence.`,
`Last sentence.\\end{abstract}`): such a line belongs to the block its text starts or ends. A list's options, a
command that reads a file, or another environment opened on the line are no body text. The remaining lines form
paragraphs, cut at blank lines and at the edges of the other blocks. Blank and comment lines start and end no block:
a comment line between two lines of one paragraph leaves it whole, as it does in TeX, and one at a paragraph's edge
stays out of it.

Alignment blocks are finer than the range ladder's paragraph (docs/handbook/domain.md §범위 사다리): display math
after text without a blank line is a block of its own here, so the two languages need not set blank lines alike.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterator, Sequence

from limn.pins.pairing.model import (
    Block,
    BlockIndex,
    BlockKind,
    BodyRange,
    EnvName,
    EnvSpan,
    FileRel,
    LineFact,
    LineNo,
    SourceLine,
    Span,
)

# Environments that carry their content like body text: they make no block, and their inside is split.
WRAPPER_ENVS: frozenset[EnvName] = frozenset(
    EnvName(name)
    for name in ("document", "abstract", "center", "flushleft", "flushright", "quote", "quotation", "frontmatter")
)
# Lists: no block of their own; each \item starts an item block. A trailing `*` of the name is ignored.
LIST_ENVS: frozenset[EnvName] = frozenset(EnvName(name) for name in ("itemize", "enumerate", "description"))
# Environments TeX places where it finds room: where one stands in the source says nothing about the text around it.
FLOAT_ENVS: frozenset[EnvName] = frozenset(
    EnvName(name)
    for name in (
        "figure",
        "table",
        "algorithm",
        "listing",
        "wrapfigure",
        "wraptable",
        "sidewaysfigure",
        "sidewaystable",
    )
)
DOCUMENT = EnvName("document")
# An \input or \include command with its braced name: a line that holds only these reads files and prints nothing of
# its own, so it ends the paragraph before it, as the file it reads usually starts one; on a wrapper's or list's own
# line it is no body text either, so the file read there is spliced where the line stands.
INPUT_COMMAND_RE = re.compile(r"\\(?:input|include)(?![A-Za-z@])[ \t]*\{[^{}]*\}")
# A wrapper's or list's opening command, at the head of its line.
_OPENING_RE = re.compile(r"^\s*\\begin\s*\{[^{}]*\}")
# Closing commands: what stands before a wrapper's \end on its last line, these taken away, is that line's body text.
_CLOSING_RE = re.compile(r"\\end\s*\{[^{}]*\}")

# Every command that may begin or end a block: an environment, a heading, a list item, a file read.
_BLOCK_COMMAND_RE = re.compile(
    r"\\(?:begin|end|part|chapter|(?:sub)*section|(?:sub)?paragraph|item|input|include)(?![A-Za-z@])"
)


def may_bound_block(line: SourceLine) -> bool:
    """Whether line, as TeX reads it, may begin or end a block of its own, wherever in the line the command stands. Text
    next to a line for which this is False, with no blank line between them, is in that line's block or is itself such
    a line."""
    return _BLOCK_COMMAND_RE.search(line) is not None


def bare(name: EnvName) -> EnvName:
    """An environment's name without its trailing `*`."""
    return EnvName(name.rstrip("*"))


def _after_list_options(text: str) -> str:
    """text without the list options ([label=...]) at its head. A bracket inside braces, nested to any depth
    (label={\\textbf{[\\arabic*]}}), or escaped by a backslash does not end an option; an option left open is text.
    Only a list takes options: a bracket after a wrapper's \\begin is printed text, as TeX prints it."""
    at = 0
    while True:
        start = at
        while start < len(text) and text[start].isspace():
            start += 1
        if start == len(text) or text[start] != "[":
            return text[at:]
        depth, end = 0, start + 1
        while end < len(text) and not (text[end] == "]" and depth == 0):
            if text[end] == "\\":
                end += 1
            elif text[end] == "{":
                depth += 1
            elif text[end] == "}" and depth > 0:
                depth -= 1
            end += 1
        if end >= len(text):
            return text[at:]
        at = end + 1


class _Splitter:
    """One file's body split into blocks: the state of one call of blocks_of."""

    def __init__(
        self,
        file: FileRel,
        lines: Sequence[SourceLine],
        facts: Sequence[LineFact],
        spans: Sequence[EnvSpan],
        floats: frozenset[EnvName],
    ) -> None:
        """Keep the file's lines and facts, and the outermost environment that starts on each line."""
        self.file: FileRel = file
        self.lines: Sequence[SourceLine] = lines
        self.facts: Sequence[LineFact] = facts
        self.floats: frozenset[EnvName] = floats
        self.starts: dict[LineNo, EnvSpan] = {}
        for span in spans:
            if span.name == DOCUMENT:
                continue
            known = self.starts.get(span.lo)
            if known is None or span.hi > known.hi:
                self.starts[span.lo] = span
        self.out: list[Block] = []
        self.run: tuple[LineNo, LineNo, BlockKind] | None = None

    def emit(self, lo: LineNo, hi: LineNo, kind: BlockKind, span: EnvSpan | None = None) -> None:
        """Add the block of lines lo..hi."""
        level = self.facts[lo - 1].level if kind == "heading" else None
        env = None if span is None else bare(span.name)
        floating = env is not None and env in self.floats
        lines = tuple(self.lines[lo - 1 : hi])
        self.out.append(Block(self.file, lo, hi, kind, level, env, floating, lines))

    def close(self) -> None:
        """End the paragraph or item being read, at its last line that is no comment."""
        if self.run is not None:
            lo, hi, kind = self.run
            self.emit(lo, hi, kind)
            self.run = None

    def extend(self, n: LineNo, kind: BlockKind) -> None:
        """Add text line n to the paragraph or item being read, or start one."""
        self.run = (n, n, kind) if self.run is None else (self.run[0], n, self.run[2])

    def environment(self, n: LineNo, hi: LineNo) -> EnvSpan | None:
        """The outermost environment that starts at the head of line n and ends by line hi."""
        span = self.starts.get(n)
        if span is None or span.hi > hi or not self.lines[n - 1].lstrip().startswith("\\begin"):
            return None
        return span

    def head_text(self, n: LineNo, is_list: bool) -> str | None:
        """The body text after a wrapper's or list's \\begin on line n (and after a list's options, when is_list), None
        when there is none, when the rest only reads files, or when it opens another environment, whose block the line
        then is not."""
        rest = _OPENING_RE.sub("", self.lines[n - 1], count=1)
        if is_list:
            rest = _after_list_options(rest)
        rest = rest.strip()
        if not INPUT_COMMAND_RE.sub("", rest).strip() or rest.startswith("\\begin"):
            return None
        return rest

    def tail_text(self, n: LineNo) -> bool:
        """Whether line n, a wrapper's or list's last line, holds body text before its \\end: more than closing
        commands and commands that read files."""
        line = self.lines[n - 1]
        closings = list(_CLOSING_RE.finditer(line))
        if not closings:
            return False
        before = _CLOSING_RE.sub("", line[: closings[-1].start()])
        return bool(INPUT_COMMAND_RE.sub("", before).strip())

    def split(self, lo: LineNo, hi: LineNo, in_list: bool, close_at_end: bool = True) -> None:
        """Split lines lo..hi into blocks; in_list: they lie inside a list, where \\item starts an item block;
        close_at_end False leaves the paragraph or item of the last lines open, for the line after hi to join."""
        n = lo
        while n <= hi:
            span = self.environment(n, hi)
            name = None if span is None else bare(span.name)
            if span is not None and span.hi > span.lo and (name in WRAPPER_ENVS or name in LIST_ENVS):
                inner = in_list or name in LIST_ENVS
                head, tail = self.head_text(span.lo, name in LIST_ENVS), self.tail_text(span.hi)
                self.close()
                if head is not None:
                    self.extend(span.lo, "item" if inner and head.startswith("\\item") else "para")
                self.split(LineNo(span.lo + 1), LineNo(span.hi - 1), inner, close_at_end=not tail)
                if tail and inner and self.facts[span.hi - 1].kind == "item":
                    self.close()
                    self.extend(span.hi, "item")
                elif tail:
                    self.extend(span.hi, "para")
                self.close()
                n = LineNo(span.hi + 1)
                continue
            if span is not None and name not in WRAPPER_ENVS and name not in LIST_ENVS:
                self.close()
                self.emit(span.lo, span.hi, "env", span)
                n = LineNo(span.hi + 1)
                continue
            fact = self.facts[n - 1]
            if fact.kind == "blank":
                self.close()
            elif fact.kind == "heading":
                self.close()
                self.emit(n, n, "heading")
            elif fact.kind == "item" and in_list:
                self.close()
                self.extend(n, "item")
            elif fact.kind != "comment":
                self.extend(n, "para")
            n = LineNo(n + 1)
        if close_at_end:
            self.close()


def blocks_of(
    file: FileRel,
    lines: Sequence[SourceLine],
    facts: Sequence[LineFact],
    spans: Sequence[EnvSpan],
    body: BodyRange,
    floats: frozenset[EnvName],
) -> tuple[Block, ...]:
    """The alignment blocks of one file's body lines (body), in order. lines and facts are the file's lines and what
    each is (1-based by position), spans its environments; floats names the floating environments, compared without
    a trailing `*`. A line outside body is in no block."""
    splitter = _Splitter(file, lines, facts, spans, floats)
    splitter.split(body.lo, body.hi, in_list=False)
    return tuple(splitter.out)


class BlockLines:
    """A document's blocks by the lines they stand on, for overlapping: made once for a document, so that placing many
    pins reads the blocks beside each and not the whole document for every one. blocks are in reading order, where the
    blocks of one file stand in the order of their lines and share none (blocks_of), whatever stands between them."""

    def __init__(self, blocks: Sequence[Block]) -> None:
        """Index blocks by file."""
        self.blocks: Sequence[Block] = blocks
        self._indices: dict[FileRel, list[BlockIndex]] = {}
        self._ends: dict[FileRel, list[LineNo]] = {}
        for i, block in enumerate(blocks):
            self._indices.setdefault(block.file, []).append(BlockIndex(i))
            self._ends.setdefault(block.file, []).append(block.hi)

    def reached(self, span: Span) -> Iterator[tuple[BlockIndex, Block]]:
        """The blocks whose first to last line meet span's lines, in order, with their indices."""
        indices = self._indices.get(span.file, [])
        for at in range(bisect.bisect_left(self._ends.get(span.file, []), span.lo), len(indices)):
            block = self.blocks[indices[at]]
            if block.lo > span.hi:
                return
            yield indices[at], block


def overlapping(by_line: BlockLines, span: Span) -> tuple[BlockIndex, ...]:
    """The blocks of by_line that share at least one text line with span, by index, in order. A blank or comment line is
    in no block (spec §3), also one a paragraph keeps whole or one inside an environment, so a span of such lines
    alone overlaps none."""
    return tuple(
        i
        for i, b in by_line.reached(span)
        if any(holds_text(b.lines[n - b.lo]) for n in range(max(b.lo, span.lo), min(b.hi, span.hi) + 1))
    )


def holds_text(line: SourceLine) -> bool:
    """Whether a block's line holds text: not blank and not only a comment (a block's lines are as TeX reads them, a
    comment already cut away, so a comment line is blank there)."""
    bare = line.strip()
    return bool(bare) and not bare.startswith("%")
