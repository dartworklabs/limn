"""Read one LaTeX document's files in reading order and split them into alignment blocks (spec §3 맞춤 블록, 한도).

The main file is read first; a file it reads with \\input or \\include is read where that line stands and its blocks
are spliced there, recursively, as TeX reads them. What follows an input is the existing LaTeX parser's judgment
(limn.pins.location.mapping.input_names_by_line, bound in limn.pins.application): an input in a comment, in an \\iffalse
branch, written with \\string, or named by a macro is not followed. Only inputs of the body are followed, and not one
inside an environment block, which owns its lines: a preamble input defines, a figure's input draws.

Names resolve as the pick path resolves them (limn.pins.location.resolve._inputs_read): the first name TeX tries that
is a file in the manuscript tree, relative to the main file's folder. A name outside the tree is not read. Each file
is read once, so an input cycle ends. At most FILES_MAX files are read - the document is then `partial` - and at
most TEXT_MAX bytes in all, past which the document is TooLarge. A file that cannot be read as UTF-8 text, or that
is gone by the time it is read, makes the document Unreadable.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from limn.pins.pairing.block_rules import INPUT_COMMAND_RE, BlockLines, blocks_of
from limn.pins.pairing.model import (
    Block,
    BodyRange,
    EnvName,
    EnvSpan,
    FileRel,
    HeadingLevel,
    LineFact,
    LineNo,
    SourceLine,
    TooLarge,
)
from limn.platform.files import (
    BadPath,
    BoundedBytes,
    FileIdentity,
    ManuscriptFile,
    NotAFile,
    OutsideTree,
    OverLimit,
    ReadRefused,
    file_in_tree,
)
from limn.platform.text import split_lines, split_lines_with_ends

FILES_MAX = 64  # files one document reads; past it the rest is not followed and the read is partial
TEXT_MAX = 4 * 1024 * 1024  # bytes one document reads in all; past it the document is too large to align


@dataclass(frozen=True)
class LatexParser:
    """The existing LaTeX parser's functions (limn.pins.location.mapping), bound in limn.pins.application; raw types,
    as mapping has them."""

    env_spans: Callable[[Sequence[str]], list[tuple[int, int, str]]]
    document_body: Callable[[Sequence[str], Sequence[tuple[int, int, str]]], tuple[int, int] | None]
    candidate_lines: Callable[[Sequence[str]], Iterator[tuple[int, str, str]]]
    input_names_by_line: Callable[[Sequence[str], Sequence[tuple[int, int]]], dict[int, list[tuple[str, ...]]]]
    heading_level: Callable[[str], int | None]  # 0 part ... 5 paragraph, 6 subparagraph; None for no heading line
    is_item: Callable[[str], bool]
    is_comment: Callable[[str], bool]


@dataclass(frozen=True)
class Reached:
    """One name the document read a file by, and the identity of the file it led to then."""

    name: Path
    identity: FileIdentity


@dataclass(frozen=True)
class ReadDoc:
    """A document read in reading order: its blocks, the identity of every file read (main file first), each file's
    lines by its path below the manuscript root, and whether a file was left unread at the file limit. absent: the
    names TeX would have tried first that were no file when the document was read - one that appears there changes
    what the document reads. reached: every name a file was reached by (the main file's path, an input's name in its
    folder) with the identity of the file it led to - a file reached twice, read once, is listed under both names - so
    a name that is a symlink pointed elsewhere changes what is read though no file read changed. git_lines: for each
    file whose lines git counts otherwise (git_lines_of), the git line each line stands in; no other file is named."""

    blocks: tuple[Block, ...]
    files: tuple[FileIdentity, ...]
    lines: Mapping[FileRel, tuple[SourceLine, ...]]
    partial: bool
    absent: tuple[Path, ...] = ()
    reached: tuple[Reached, ...] = ()
    git_lines: Mapping[FileRel, tuple[LineNo, ...]] = field(default_factory=dict[FileRel, tuple[LineNo, ...]])

    @cached_property
    def by_line(self) -> BlockLines:
        """The blocks by the lines they stand on, indexed once for a document: a listing asks for every pin."""
        return BlockLines(self.blocks)


@dataclass(frozen=True)
class Unreadable:
    """A file of the document could not be read as UTF-8 text, or was gone when it was read."""


def git_lines_of(text: str) -> tuple[LineNo, ...]:
    """The line of git (1-based, ended by LF alone) each line split_lines gives of text stands in; empty when the
    two count alike, as they do without a lone CR, the one line end git does not know."""
    ends = text.count("\n") + (not text.endswith("\n") and text != "")
    pieces = split_lines_with_ends(text)
    if len(pieces) == ends:
        return ()
    before = itertools.accumulate((piece.endswith("\n") for piece in pieces), initial=1)
    return tuple(LineNo(n) for n, _piece in zip(before, pieces, strict=False))


class _Reader:
    """One read of one document: the files read so far and what they hold."""

    def __init__(self, main: Path, root: Path, state: Path, floats: frozenset[EnvName], parser: LatexParser) -> None:
        """Start a read of the document whose main file is main, in the manuscript tree root."""
        self.folder: Path = main.parent
        self.root: Path = root
        self.state: Path = state
        self.floats: frozenset[EnvName] = floats
        self.parser: LatexParser = parser
        self.blocks: list[Block] = []
        self.files: list[FileIdentity] = []
        self.reached: list[Reached] = []
        self.ways: set[Reached] = set()
        self.lines: dict[FileRel, tuple[SourceLine, ...]] = {}
        self.git_lines: dict[FileRel, tuple[LineNo, ...]] = {}
        self.seen: set[str] = set()
        self.absent: list[Path] = []
        self.followed: set[tuple[str, ...]] = set()
        self.used: int = 0
        self.partial: bool = False

    def reach(self, way: Reached) -> None:
        """Keep way - a name and the file it led to - once: a name written many times leading to one file is one way,
        while another name to that file is kept too."""
        if way not in self.ways:
            self.ways.add(way)
            self.reached.append(way)

    def read(self, file: ManuscriptFile, name: Path) -> TooLarge | Unreadable | None:
        """Read file - reached by name - and add its blocks with those of the files it reads spliced in, unless it was
        read already (its name is still kept in reached) or the file limit is reached (then the read is partial)."""
        known = file.identity()
        if known is None:
            return Unreadable()
        if known.path in self.seen:
            self.reach(Reached(name, known))
            return None
        if len(self.files) >= FILES_MAX:
            self.partial = True
            return None
        match file.read_bounded(TEXT_MAX - self.used):
            case OverLimit():
                return TooLarge()
            case ReadRefused():
                return Unreadable()
            case BoundedBytes() as got:
                pass
        try:
            text = got.data.decode("utf-8")
        except UnicodeDecodeError:
            return Unreadable()
        self.used += len(got.data)
        self.seen.add(known.path)
        self.seen.add(got.identity.path)
        self.files.append(got.identity)
        self.reach(Reached(name, got.identity))
        rel = FileRel(file.path.relative_to(self.root).as_posix())
        raw = split_lines(text)
        self.lines[rel] = tuple(SourceLine(line) for line in raw)
        counted = git_lines_of(text)
        if counted:
            self.git_lines[rel] = counted
        return self.split(rel, raw)

    def split(self, rel: FileRel, raw: Sequence[str]) -> TooLarge | Unreadable | None:
        """Split one file's lines into blocks, following the inputs of its body where they stand."""
        own, by_line = _file_blocks(rel, raw, self.floats, self.parser)
        owned = {n for b in own if b.kind == "env" for n in range(b.lo, b.hi + 1)}
        at = 0
        for n, names in by_line.items():
            if n in owned:
                continue
            while at < len(own) and own[at].lo <= n:
                self.blocks.append(own[at])
                at += 1
            failed = self.follow(names)
            if failed is not None:
                return failed
        self.blocks.extend(own[at:])
        return None

    def follow(self, names: Sequence[tuple[str, ...]]) -> TooLarge | Unreadable | None:
        """Read the files one input line names: for each, the first name TeX tries that is a file in the tree. Names
        followed already are not looked up again: they lead to the file read then, which is read once."""
        for tried in names:
            if tried in self.followed:
                continue
            self.followed.add(tried)
            for name in tried:
                match file_in_tree(str(self.folder / name), self.root, self.state):
                    case ManuscriptFile() as file:
                        failed = self.read(file, self.folder / name)
                        if failed is not None:
                            return failed
                        break
                    case NotAFile():
                        self.absent.append(self.folder / name)
                        continue
                    case BadPath() | OutsideTree():
                        break
        return None


def _fact(line: str, code: str, reads: bool, parser: LatexParser) -> LineFact:
    """What one line is: blank (or a line that only reads files), a comment (or a line TeX skips), a heading, an item
    line, or text."""
    if not line.strip() or (reads and not INPUT_COMMAND_RE.sub("", code).strip()):
        return LineFact("blank")
    if parser.is_comment(line) or not code.strip():
        return LineFact("comment")
    level = parser.heading_level(code)
    if level is not None:
        return LineFact("heading", HeadingLevel(level))
    if parser.is_item(code):
        return LineFact("item")
    return LineFact("text")


def _file_blocks(
    rel: FileRel, raw: Sequence[str], floats: frozenset[EnvName], parser: LatexParser
) -> tuple[tuple[Block, ...], Mapping[int, Sequence[tuple[str, ...]]]]:
    """The blocks of one file's lines, and the names its body's lines read files by, by line."""
    code = [""] * len(raw)
    for index, candidate, _original in parser.candidate_lines(raw):
        code[index] = candidate
    found = parser.env_spans(code)
    spans = [EnvSpan(LineNo(lo), LineNo(hi), EnvName(name)) for lo, hi, name in found]
    edges = parser.document_body(code, found) or (1, len(raw))
    body = BodyRange(LineNo(edges[0]), LineNo(edges[1]))
    by_line = parser.input_names_by_line(raw, [(body.lo, body.hi)])
    facts = [_fact(line, code[n - 1], n in by_line, parser) for n, line in enumerate(raw, 1)]
    return blocks_of(rel, [SourceLine(line) for line in code], facts, spans, body, floats), by_line


def file_blocks(
    rel: FileRel, lines: Sequence[SourceLine], floats: frozenset[EnvName], parser: LatexParser
) -> tuple[Block, ...]:
    """The blocks of the lines of one file alone, whatever files it reads: an old version of a file, say."""
    return _file_blocks(rel, lines, floats, parser)[0]


def read_document(
    main: Path, root: Path, state: Path, floats: frozenset[EnvName], parser: LatexParser
) -> ReadDoc | TooLarge | Unreadable:
    """The blocks of the LaTeX document whose main file is main, in the manuscript tree root whose state folder is
    state, read in reading order with parser; floats names the floating environments. Never writes."""
    reader = _Reader(main, root, state, floats, parser)
    match file_in_tree(str(main), root, state):
        case ManuscriptFile() as file:
            failed = reader.read(file, main)
        case BadPath() | OutsideTree() | NotAFile():
            return Unreadable()
    if failed is not None:
        return failed
    return ReadDoc(
        tuple(reader.blocks),
        tuple(reader.files),
        dict(reader.lines),
        reader.partial,
        tuple(reader.absent),
        tuple(reader.reached),
        dict(reader.git_lines),
    )
