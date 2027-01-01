"""Tell, before `limn update --ref` installs an older version, what that version cannot do with the documents and pins here.

The old versions are as they are, so what each lacks is written down here once, by the release that first had it.
"""

import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from limn.administration.older_version_parse import Version, open_paragraph_pins, release, separator_pins
from limn.runtime.documents import MAP_SUFFIX, PARAGRAPH_KINDS, TEXT_SUFFIXES
from limn.runtime.paths import PinFiles

PARAGRAPHS_SERVED: Version = (0, 6, 0)  # HWP and Word files
FIGURES_SERVED: Version = (0, 3, 8)
# The release that first serves a document by its suffix. An older one does not start with such a document in its settings.
FIRST_SERVED: Mapping[str, Version] = {
    **dict.fromkeys(TEXT_SUFFIXES, (0, 4, 51)),
    ".md": (0, 4, 48),
    ".typ": (0, 4, 78),
    **dict.fromkeys(PARAGRAPH_KINDS, PARAGRAPHS_SERVED),
}
HOMES_SERVED: Version = (0, 9, 0)  # limn home: an older one finds no manuscript in such a config and does not start
# From this release until paragraphs can be read, an open pin on a HWP or Word file fails every write to any pin.
WRITES_STOP: Version = (0, 4, 50)
# The first release that ends a line of the pin files at LF only. An older one reads a pin with a line separator whole as
# limn.pins.store writes it, but writes the character raw itself, and then reads two broken lines and drops the pin.
SEPARATORS_KEPT: Version = (0, 5, 1)


def dotted(version: Version) -> str:
    """0.6.0 for (0, 6, 0)."""
    return "%d.%d.%d" % version


def first_served(path: str) -> Version:
    """The release that first serves a document of this path's kind."""
    low = path.lower()
    if low.endswith(MAP_SUFFIX):
        return FIGURES_SERVED
    return max((first for suffix, first in FIRST_SERVED.items() if low.endswith(suffix)), default=(0, 1, 0))


def _numbers(pins: Iterable[int]) -> str:
    """#2, #5"""
    return ", ".join("#%d" % number for number in pins)


def _text(path: Path) -> str:
    """The text of a pin file, or nothing when there is none to read."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def in_the_way(target: Version, name: str, state: Path, documents: Iterable[tuple[str, str]]) -> list[str]:
    """One line for each thing of the instance that the target release cannot take, with what to do about it first. documents
    are the keys and paths of its settings."""
    files = PinFiles(state)
    pins = _text(files.pins_jsonl)
    lines: list[str] = []
    stopping = open_paragraph_pins(pins) if WRITES_STOP <= target < PARAGRAPHS_SERVED else []
    if stopping:
        lines.append(
            "%s: it saves no pin at all while pins on HWP or Word files are open (%s) - close or delete them"
            % (name, _numbers(stopping))
        )
    lost = separator_pins(pins + "\n" + _text(files.dropped)) if target < SEPARATORS_KEPT else []
    if lost:
        lines.append(
            "%s: it loses pins that hold a Unicode line separator, U+2028, U+2029 or U+0085 (%s) - keep a copy of their text"
            % (name, _numbers(lost))
        )
    for key, path in documents:
        first = first_served(path)
        if first > target:
            lines.append(
                "%s: it does not start with the document %s (%s needs %s) - limn doc remove %s %s"
                % (name, key, path.rsplit("/", 1)[-1], dotted(first), name, key)
            )
    return lines


def main(argv: Sequence[str]) -> int:
    """`limn update` calls this with <ref> <installed version> and, for each instance, its name, state folder, DOCS, MAIN and KIND: 1,
    and what is in the way on stderr, when ref is an older release that cannot take what is here; 0 otherwise."""
    ref, installed, *settings = argv
    target, now = release(ref), release(installed)
    if target is None or now is None or target >= now:
        return 0
    lines: list[str] = []
    for i in range(0, len(settings), 5):
        name, state, listed, only, kind = settings[i : i + 5]
        if kind:
            if target < HOMES_SERVED:
                lines.append(
                    "%s: it does not start a home of many papers (that needs %s)" % (name, dotted(HOMES_SERVED))
                )
            continue
        entries = [entry.partition("=") for entry in listed.split(";")] if listed else []
        documents = [(key, rest.partition(":")[2]) for key, _, rest in entries] or [("main", only)]
        lines += in_the_way(target, name, Path(state), documents)
    if not lines:
        return 0
    print("limn: %s cannot go on with everything that is here:" % dotted(target), file=sys.stderr)
    for line in lines:
        print("  " + line, file=sys.stderr)
    return 1
