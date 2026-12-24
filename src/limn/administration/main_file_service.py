"""Tell a manuscript's main file from its other sources: what the server detects without --main, and what `limn doctor`
looks for below the folder it is given."""

import re
from pathlib import Path

# Preserve a pair of backslashes or an escaped percent, then discard an unescaped percent through the end of its line.
TEX_COMMENT_RE = re.compile(r"(\\\\|\\%)|%[^\n]*")


def latex_text(path: Path, limit: int) -> str | None:
    """The first `limit` characters of a LaTeX source without its comments, or None when it cannot be read."""
    try:
        if not path.is_file():
            return None
        with path.open(encoding="utf-8", errors="ignore") as source:
            return TEX_COMMENT_RE.sub(r"\1", source.read(limit))
    except OSError:
        return None


def has_document_class(path: Path) -> bool:
    """Whether the start of a file (its preamble) holds a \\documentclass outside a comment, as a LaTeX main does."""
    return r"\documentclass" in (latex_text(path, 20000) or "")


def main_candidates(src: Path) -> list[Path]:
    """Prefer top-level LaTeX document classes, falling back to visible Typst files."""
    cands = [path for path in sorted(src.glob("*.tex")) if not path.name.startswith(".") and has_document_class(path)]
    return cands or [
        p for p in sorted(src.glob("*.typ")) if not p.name.startswith(".") and not p.is_symlink() and p.is_file()
    ]
