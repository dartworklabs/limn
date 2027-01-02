"""Recognize only static inline Markdown pictures whose source context is unambiguous."""

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

from limn.platform.images import ASSET_PATH_MAX, asset_suffix
from limn.platform.text import split_lines

MAX_PATHS = 64
# Repeating a short destination can otherwise expand a 1 MiB source to a much larger JSON answer.
MAX_REFS = 1024
_INLINE = re.compile(r"!\[[^\[\]\\`<>!]*\]\(([\w./+-]+)\)")
_FENCE = re.compile(r" {0,3}(?:(?:[-*+]|[0-9]{1,9}[.)])[ \t]+)?(`{3,}|~{3,})")
_RAW = re.compile(r"<(pre|script|style|textarea)(?:\s|>|$)", re.I)
_BLOCKS = (("<!--", "-->"), ("<?", "?>"), ("<![cdata[", "]]>"), ("<!", ">"))


class Reference(NamedTuple):
    """One admitted occurrence with both tree-relative and repository-relative coordinates."""

    line: int
    path: str
    git_path: str


class References(NamedTuple):
    """Occurrences in source order and whether some exceeded the per-side budget."""

    items: list[Reference]
    limited: bool


def _ordinary_lines(text: str) -> Iterator[tuple[int, str]]:
    """Skip front matter, fences, indented blocks, HTML and ambiguous inline paragraphs.

    An inline code span or a reference title can cross lines within a paragraph, so discard the
    whole paragraph if its markup is ambiguous. Explicit block delimiters take priority.
    """
    fence = ""
    until = ""
    paragraph: list[tuple[int, str]] = []
    ambiguous = False
    for line, raw in enumerate(split_lines(text), 1):
        stripped = raw.strip(" \t")
        lower = stripped.lower()
        if line == 1 and stripped.lstrip("\ufeff") == "---":
            until = "yaml"
            continue
        if until:
            if (
                (until == "yaml" and raw.rstrip(" \t") in ("---", "..."))
                or (until == "blank" and not stripped)
                or (until not in ("yaml", "blank") and until in lower)
            ):
                until = ""
            continue
        if fence:
            if raw.lstrip(" ").startswith(fence) and not raw.startswith("    ") and not stripped.strip(fence[0]):
                fence = ""
            continue
        opening = _FENCE.match(raw)
        if not stripped or opening or lower.startswith("<") or stripped.startswith("$$"):
            if not ambiguous:
                yield from paragraph
            paragraph.clear()
            ambiguous = False
            if opening:
                fence = opening[1]
            elif stripped.startswith("$$"):
                until = "" if "$$" in stripped[2:] else "$$"
            elif lower.startswith("<"):
                tag = _RAW.match(lower)
                end = (
                    f"</{tag[1]}>" if tag else next((end for start, end in _BLOCKS if lower.startswith(start)), "blank")
                )
                until = "" if end != "blank" and end in lower else end
            continue
        if (
            raw.startswith("    ")
            or raw.lstrip(" ").startswith("\t")
            or "](" in _INLINE.sub("", raw)
            or any(c in raw for c in ("`", "<", ">", "\\", "$"))
            or re.match(r" {0,3}\[.*\]:", raw)
        ):
            ambiguous = True
        elif "![" in raw:
            paragraph.append((line, raw))
    if not ambiguous:
        yield from paragraph


def _path(folder: Path, raw: str) -> Path | None:
    """Normalize a document-relative path without ever leaving the registered manuscript."""
    if raw.startswith("/") or len(raw) > ASSET_PATH_MAX or asset_suffix(raw) is None:
        return None
    at = folder
    for part in raw.split("/"):
        if part == ".":
            continue
        if part == ".." and at.parts:
            at = at.parent
        elif not part or part.startswith("."):
            return None
        else:
            at /= part
    return at


def references(text: str, main: Path, root: Path, in_state: Callable[[Path], bool], repo: Path) -> References:
    """Resolve provable one-line references lexically in the registered tree and the same Git repository. A reference to
    a path in_state says is in the state folder is none."""
    if not main.is_relative_to(root):
        return References([], False)
    folder = main.parent.relative_to(root)
    found: list[Reference] = []
    paths: set[Path] = set()
    limited = False
    for line, raw in _ordinary_lines(text):
        for match in _INLINE.finditer(raw):
            path = _path(folder, match[1])
            if path is None or not (root / path).is_relative_to(repo):
                continue
            if in_state(root / path):
                continue
            rel = path.as_posix()
            if len(rel) > ASSET_PATH_MAX or re.search(r"[\x00-\x1f\x7f\\]", rel) or asset_suffix(rel) is None:
                continue
            if len(found) >= MAX_REFS:
                return References(found, True)
            if path not in paths and len(paths) >= MAX_PATHS:
                limited = True
                continue
            paths.add(path)
            found.append(Reference(line, rel, (root / path).relative_to(repo).as_posix()))
    return References(found, limited)
