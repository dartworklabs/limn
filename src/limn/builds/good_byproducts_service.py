"""What the last good build left in the copy, for the build after a failed one.

A failed build, or one with LaTeX errors, clears its byproducts, so that nothing of a broken run is read again. The
build of the corrected manuscript would then start without a single cross-reference and run TeX three or four times,
where the edit before the mistake took one. So the byproducts are read before latexmk runs, and those a good build left
come back once the manuscript is another one: the copy is then as if the failed build had never run.

They come back once. What made the first build fail may have been a byproduct itself, as the .aux of a package that the
manuscript no longer loads: if a build that has them back fails too it is made once more from nothing
(limn.builds.latex_build), and the same manuscript built again starts cold as ever. They
are held in memory only (limn.runtime.documents.GoodMemo)."""

import contextlib
import os
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath

from limn.builds.document_store import BuildDoc
from limn.platform.files import folder_below, read_below
from limn.runtime.documents import GoodByproducts

HELD_MAX = 32 << 20  # bytes of one document's byproducts; with more the build after a failed one starts cold
_LARGE = (".pdf", ".xdv", ".dvi", ".ps")  # made anew by any run


def hold(D: BuildDoc, kept: Iterable[str], styles: tuple[str, ...], cold: str, taken: bytes) -> None:
    """Read the byproducts among kept (paths below the build copy) that a good build left there, right before latexmk
    changes them. styles and cold are what the recipe of the pages on screen says of them, taken the signature of the manuscript about to be built."""
    files: dict[str, bytes] = {}
    room = HELD_MAX
    for rel in kept:
        if rel.endswith(_LARGE):
            continue
        data = read_below(D.build, rel, HELD_MAX)
        if data is None:
            continue
        room -= len(data)
        if room < 0:
            return
        files[rel] = data
    if files:
        D.good.held = GoodByproducts(files, styles, cold, taken)


def give_back(D: BuildDoc, files: Mapping[str, bytes], kept: Iterable[str]) -> None:
    """Write those of files that are among kept into the build copy, following no link below it. A file that is there
    already stays, and one that cannot be written is left out: latexmk makes it anew."""
    for rel in kept:
        if rel not in files:
            continue
        path = D.build / PurePosixPath(rel)
        with contextlib.suppress(OSError), folder_below(D.build, path.parent) as folder:
            made = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=folder)
            with os.fdopen(made, "wb") as file:
                file.write(files[rel])
