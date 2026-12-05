"""The instance manager's document-claims command (instances.sh claims_py, docs/adr/0058-document-claims.md): the
service's `command`, given the server's own document selection (serve_documents.pick_documents and served_files), so
the documents `limn add`, `limn doc add`, `limn start`, `limn status`, `limn snippet` and `limn run` judge are the
ones the server will serve - a --doc in EXTRA_ARGS among them."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

from limn.administration.document_claims_service import command
from limn.administration.serve_documents import RunDocuments, pick_documents, served_files
from limn.platform.never import assert_never
from limn.runtime.startup import StartupRefused


def served_documents(
    manuscript: Path, specs: Sequence[str], main: str | None
) -> list[tuple[str, Path]] | StartupRefused:
    """The (key, main file) documents a server with these arguments serves, or why it would refuse them."""
    picked = pick_documents(manuscript, specs, main)
    match picked:
        case StartupRefused():
            return picked
        case RunDocuments():
            return served_files(picked)
        case _:
            assert_never(picked)


def main(argv: Sequence[str]) -> int:
    """`command` over the server's document selection: the exit status instances.sh acts on."""
    return command(argv, served_documents)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
