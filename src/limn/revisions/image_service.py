"""Request-bounded Git reads for Markdown pictures. No working-tree fallback or client paths."""

import re
import time
from collections.abc import Callable, Iterator, Sequence, Set
from pathlib import Path
from typing import NamedTuple, TypeAlias, final

from limn.platform.files import in_state_folder
from limn.platform.images import ASSET_MAX_BYTES, AssetTooLarge, asset_suffix
from limn.platform.text import name_among
from limn.revisions.image_parse import References, references
from limn.revisions.refusal_values import DiffFailed
from limn.runtime.documents import Doc

RECENT = 100
OUTPUT_MAX = 16 * 1024 * 1024
SECONDS_MAX = 5
GitRead: TypeAlias = Callable[[Sequence[str], Path, float, int], bytes | None]


class Entry(NamedTuple):
    """A regular Git blob, identified without reading its contents. size is None when git has no contents for it here, as in
    a partial clone."""

    oid: str
    size: int | None


class Image(NamedTuple):
    """An authorized blob and the registered path whose suffix determines its media type."""

    path: str
    data: bytes


class MissingImage(NamedTuple):
    """The chosen side has no such readable reference."""


ImageRead: TypeAlias = Image | AssetTooLarge | MissingImage


def _changes(raw: bytes, main: str) -> Iterator[tuple[str, set[str] | None]]:
    """Pair each log header with regular image additions, deletions and replacements vs its first parent.

    Raw records consist of a metadata token and one literal pathname, both NUL terminated (renames off).
    Only consider picture-only rows when the source is identical on both sides.
    """
    tokens = iter(raw.split(b"\0"))
    header = ""
    changed: set[str] = set()
    same = True
    for token in tokens:
        if not token:
            continue
        if not token.lstrip(b"\n").startswith(b":"):
            if header:
                yield header, changed if same else None
            header, changed, same = token.decode("utf-8", "replace"), set[str](), True
            continue
        fields = token.lstrip(b"\n:").split()
        if len(fields) != 5:
            raise ValueError("unexpected raw history record")
        old, new, before, after, _ = fields
        name = next(tokens, b"").decode("utf-8", "surrogateescape")
        if name == main:
            same = False
        elif before != after and old in _MODES and new in _MODES and asset_suffix(name) is not None:
            changed.add(name)
    if header:
        yield header, changed if same else None


_MODES = (b"000000", b"100644", b"100755")


@final
class ImageReads:
    """One Markdown request's immutable coordinates, Git budget and partial-result signal."""

    def __init__(self, doc: Doc, read: GitRead, source_limit: int) -> None:
        """Bind checks to the registered document and share one deadline across the image queries."""
        self.doc = doc
        self.read = read
        self.source_limit = source_limit
        self.left = OUTPUT_MAX
        self.deadline = time.monotonic() + SECONDS_MAX
        self.limited = False
        self.unread = False  # git did not give something asked of it, so what was not found may be there

    def _git(self, repo: Path, args: list[str], limit: int) -> bytes | None:
        """Charge a bounded Git call to this request and stop on timeout or excessive output."""
        seconds = self.deadline - time.monotonic()
        if seconds > 0 and self.left > 0:
            data = self.read(args, repo, seconds, min(limit, self.left))
            if data is not None:
                self.left -= len(data)
                return data
        self.limited = self.unread = True
        self.left = 0
        return None

    def _entries(self, repo: Path, sha: str, paths: set[str]) -> dict[str, Entry]:
        """Look up all literal paths in one tree. A link, gitlink, directory or missing entry never yields a blob.
        An entry comes back under the path it was asked by, however git spells it (limn.platform.text.name_among)."""
        if not paths:
            return {}
        args = ["ls-tree", "-lz", "--full-tree", sha, "--", *(":(literal)" + p for p in paths)]
        raw = self._git(repo, args, 512 * 1024)
        entries: dict[str, Entry] = {}
        for item in (raw or b"").split(b"\0"):
            meta, _, name = item.partition(b"\t")
            path = name_among(name.decode("utf-8", "surrogateescape"), paths)
            if path is not None:
                match = re.fullmatch(rb"100(?:644|755) blob ([0-9a-f]{40,64}) +([0-9]+|BAD)", meta)
                if match:
                    entries[path] = Entry(match[1].decode("ascii"), None if match[2] == b"BAD" else int(match[2]))
        return entries

    def _refs(self, repo: Path, text: str) -> References:
        """Apply the same source and path rules for discovery, metadata and individual reads."""
        doc = self.doc
        try:
            in_state = in_state_folder(doc.registered_manuscript, doc.paths.state.resolve())
        except (OSError, RuntimeError):  # no telling what the state folder holds: no image is shown
            self.limited = True
            return References([], True)
        refs = references(text, doc.registered_main, doc.registered_manuscript, in_state, repo)
        self.limited |= refs.limited
        return refs

    def recent(self, repo: Path, head: str, pathspec: Sequence[str], listed: Set[str]) -> list[tuple[str, bool]]:
        """The id of each of the RECENT newest commits of head and whether it is a picture change of the document: it
        leaves the text of its first parent as it was, changes a picture that text refers to, and the commit the text
        is of (_text_of) is one of listed, the ids of the text history of pathspec. Reading a picture change shows its
        text, so one that a merge left out of the history brings none. One bounded raw log, which reads no message and
        no author; a candidate's unchanged Markdown blob is read only once per content id.

        The log is given the commits one by one: --first-parent then chooses only what a merge is compared with, not which
        commits are listed (--diff-merges=first-parent, which says that alone, needs git 2.31)."""
        main = self.doc.registered_main.relative_to(repo).as_posix()
        newest = self._git(repo, ["rev-list", "--topo-order", f"-{RECENT}", head, "--"], 8192)
        args = [
            "log",
            "--no-walk=unsorted",
            "--first-parent",
            "-m",
            "--raw",
            "-z",
            "--no-renames",
            "--no-abbrev",
            "--no-ext-diff",
            "--no-textconv",
            "--no-notes",
            "--no-decorate",
            "--no-show-signature",
            "--encoding=UTF-8",  # what git prints is turned into the set encoding whole, the ids too
            "--format=%H %P",
            *(newest or b"").decode("ascii").split(),
            "--",
        ]
        raw = self._git(repo, args, 4 * 1024 * 1024) if newest else None
        read: list[tuple[str, str, set[str] | None]] = []  # id, first parent or "", pictures if the text is unchanged
        try:
            for header, changed in _changes(raw or b"", main):
                sha, _, parents = header.partition(" ")
                read.append((sha, parents.split(" ")[0], changed))
        except ValueError:
            self.limited = self.unread = True
            return []
        # A commit that leaves the document as in its first parent has the text of that parent, and the text is of the
        # same commit. So every line of such commits is asked about once, where it ends, however many branches join it.
        unchanged = {sha: first for sha, first, changed in read if changed is not None}
        known: dict[str, set[str]] = {}
        paths: dict[str, set[str]] = {}
        texts: dict[str, str] = {}
        rows: list[tuple[str, bool]] = []
        for sha, _, changed in read:
            included = False
            if changed:
                end = sha
                while unchanged.get(end):
                    end = unchanged[end]
                if end not in paths:
                    paths[end] = self._paths_at(repo, end, main, known)
                if not paths[end].isdisjoint(changed):
                    if end not in texts:
                        texts[end] = self._text_of(repo, end, pathspec)
                    included = texts[end] in listed
            rows.append((sha, included))
        return rows

    def _text_of(self, repo: Path, sha: str, pathspec: Sequence[str]) -> str:
        """The commit the document's text at sha is of, as git's history of pathspec from sha has it; "" when there is
        none or git cannot tell."""
        found = self._git(repo, ["rev-list", "-1", sha, "--", *pathspec], 64)
        return (found or b"").decode("ascii").strip()

    def _paths_at(self, repo: Path, sha: str, main: str, known: dict[str, set[str]]) -> set[str]:
        """Read and parse each distinct unchanged source at most once during candidate discovery."""
        entry = self._entries(repo, sha, {main}).get(main)
        if entry is None:
            return set()
        if entry.size is None:
            self.limited = self.unread = True
            return set()
        if entry.size > self.source_limit:
            return set()
        if entry.oid not in known:
            blob = self._git(repo, ["cat-file", "blob", entry.oid], self.source_limit)
            try:
                refs = self._refs(repo, (blob or b"").decode("utf-8"))
            except UnicodeDecodeError:
                return set()
            known[entry.oid] = {ref.git_path for ref in refs.items}
        return known[entry.oid]

    def span(self, repo: Path, span: str) -> set[str]:
        """Return the bounded range membership used to count image-only rows."""
        raw = self._git(repo, ["rev-list", "--topo-order", f"-{RECENT}", span], 8192)
        return set((raw or b"").decode("ascii").split())

    def metadata(self, repo: Path, sha: str, text: str) -> dict[str, object]:
        """Describe each occurrence by id and availability, leaving actual decoding checks to the byte read."""
        refs = self._refs(repo, text)
        entries = self._entries(repo, sha, {ref.git_path for ref in refs.items})
        items: list[dict[str, object]] = []
        for number, ref in enumerate(refs.items, 1):
            entry = entries.get(ref.git_path)
            status = "ok"
            if entry is None:
                status = "asset_unreadable" if self.left == 0 else "file_not_found"
            elif entry.size is None:
                status, entry = "asset_unreadable", None
            elif entry.size > ASSET_MAX_BYTES:
                status = "asset_too_large"
            items.append(
                {
                    "line": ref.line,
                    "path": ref.path,
                    "ref": number,
                    "oid": entry.oid if entry else None,
                    "status": status,
                }
            )
        return {"images": items, **({"images_limited": True} if refs.limited or self.left == 0 else {})}

    def asset(self, repo: Path, sha: str, text: str, number: int) -> ImageRead | DiffFailed:
        """Reparse this side, then read only the selected regular file and only within the common byte cap. DiffFailed when
        git did not say whether the side has it, or did not give all of it."""
        refs = self._refs(repo, text).items
        if not 1 <= number <= len(refs):
            return MissingImage()
        ref = refs[number - 1]
        entry = self._entries(repo, sha, {ref.git_path}).get(ref.git_path)
        if not entry:
            return DiffFailed() if self.left == 0 else MissingImage()
        if entry.size is None:
            return DiffFailed()
        if entry.size > ASSET_MAX_BYTES:
            return AssetTooLarge(entry.size, ASSET_MAX_BYTES)
        data = self._git(repo, ["cat-file", "blob", entry.oid], ASSET_MAX_BYTES)
        if data is None or len(data) != entry.size:
            return DiffFailed()
        return Image(ref.path, data)
