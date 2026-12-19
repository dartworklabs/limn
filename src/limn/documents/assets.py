"""An image of the manuscript tree that a browser-drawn document shows: GET /api/asset (docs/adr/0030-markdown-tree-images-and-document-links.md).

A Markdown document may show the images its source names by a relative path. The viewer resolves that path against the
document's own path, and asks for the result here: a path relative to the manuscript tree (--manuscript), already
normalized - forward slashes, no '.' or '..' part, no empty part, no dot-named part - with one of the image suffixes
ASSET_TYPES lists. This route never resolves a document-relative path or reads Markdown; it checks what it is
given, then reads it through the same checked handle every file route uses (limn.platform.files.file_in_tree: inside the
tree with links resolved, no dot-named part, not the state folder, a regular file, opened no-follow at every step).

What it sends is only what the suffix says it is: the bytes must start as that format starts (asset_kind), the media
type comes from the suffix (never from the bytes or a system table), and every answer carries nosniff, a
Content-Security-Policy of its own (ASSET_POLICY: opened on its own, an SVG is an inert document of an opaque origin)
and Cross-Origin-Resource-Policy: same-origin (another site cannot embed it to learn whether a file exists or how large
it is). An image over ASSET_MAX_BYTES is refused without being read, and a raster image whose header gives it more than
ASSET_MAX_PIXELS pixels is refused before any browser decodes it (raster_size: a few kilobytes of PNG can stand for a
picture whose decoded pixels take gigabytes). An SVG has no such size: a browser rasterizes it at the size it is drawn.

The ETag is a hash of the content (ADR-0030 D6). A run remembers the tag of each image it read under the identity of
the descriptor it read (AssetTags: path, device, inode, size, mtime and ctime), so a revalidation of an image that has
not changed since is a stat and a 304, never a read of the file; any change to the file is a new identity and a new read.

Nothing here writes: one bounded read of one checked descriptor, and a bounded map in memory
(docs/adr/0027-get-write-guard.md).
"""

import hashlib
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeAlias

from limn.platform.files import BoundedBytes, FileIdentity, ManuscriptFile, OverLimit, ReadRefused
from limn.platform.images import (
    ASSET_CACHE as ASSET_CACHE,
    ASSET_MAX_BYTES,
    ASSET_MAX_PIXELS,
    ASSET_PATH_MAX,
    ASSET_POLICY as ASSET_POLICY,
    ASSET_RESOURCE_POLICY as ASSET_RESOURCE_POLICY,
    ASSET_TYPES,
    AssetNotImage,
    AssetTooLarge,
    AssetTooManyPixels,
    asset_kind as asset_kind,
    asset_suffix,
    image_error,
    raster_size as raster_size,
)

# The most images (by resolved path and suffix) one run keeps the content tag of (AssetTags), far more than a document
# shows at once. Past it the least recently asked is dropped, and its next revalidation reads and hashes it again.
ASSET_TAGS_MAX = 1024
# How long after its last change (its ctime) an image's tag is not kept: a file system's clock ticks coarsely (a few ms
# on Linux, 2 s on FAT), and two writes within one tick can leave one size, mtime and ctime - the second one's content
# would then be answered with the first one's tag. A tag is kept only for a file left alone this long before the read.
ASSET_TAG_SETTLE_NS = 2_000_000_000

_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


@dataclass(frozen=True)
class AssetPathRefused:
    """The path is not one the viewer sends: not a string, empty or too long, absolute, with a backslash or a control
    character, with an empty, '.', '..' or dot-named part, or without an image suffix of ASSET_TYPES."""

    why: str


@dataclass(frozen=True)
class AssetPath:
    """A tree-relative image path as the viewer sends it (asset_path) and its suffix in lower case (a key of
    ASSET_TYPES)."""

    rel: str
    suffix: str


@dataclass(frozen=True)
class AssetBytes:
    """The image's bytes, its media type (from its suffix), an entity tag of its content and the identity of the
    descriptor they were read from (AssetTags keeps the tag under it)."""

    data: bytes
    media: str
    etag: str
    identity: FileIdentity


@dataclass(frozen=True)
class AssetUnreadable:
    """The checked handle gave no bytes: removed, replaced by a link or something that is not a regular file."""


AssetRead: TypeAlias = AssetBytes | AssetTooLarge | AssetTooManyPixels | AssetNotImage | AssetUnreadable


def asset_path(raw: object) -> AssetPath | AssetPathRefused:
    """raw and its suffix when it is a tree-relative image path the viewer sends, else why not. Pure.

    The viewer normalizes before it asks, so a path with anything to normalize did not come from it and is refused
    rather than repaired: no leading '/', no backslash or control character, no empty, '.' or '..' part, no part
    starting with '.' (.git, .env - the tree check refuses them too), at most ASSET_PATH_MAX characters, and a suffix of
    ASSET_TYPES in any case."""
    if not isinstance(raw, str) or not raw or len(raw) > ASSET_PATH_MAX:
        return AssetPathRefused("empty or too long")
    if raw.startswith("/") or "\\" in raw or _CONTROL.search(raw):
        return AssetPathRefused("absolute, backslash or control character")
    parts = raw.split("/")
    if any(part in ("", ".", "..") or part.startswith(".") for part in parts):
        return AssetPathRefused("empty, '.', '..' or dot-named part")
    suffix = asset_suffix(raw)
    if suffix is None:
        return AssetPathRefused("not an image suffix")
    return AssetPath(raw, suffix)


def read_asset(
    file: ManuscriptFile, suffix: str, limit: int = ASSET_MAX_BYTES, pixels: int = ASSET_MAX_PIXELS
) -> AssetRead:
    """The image in the checked manuscript file `file`, of the format `suffix` names: at most limit bytes in one bounded
    read of its no-follow descriptor. AssetBytes when they start as that format does and, for a raster format, its header
    gives a size of at most `pixels` pixels; AssetNotImage when they do not start so or a raster header gives no size,
    AssetTooManyPixels above `pixels`, AssetTooLarge above limit (nothing past the size is read), AssetUnreadable when the
    handle refuses. Writes nothing."""
    match file.read_bounded(limit):
        case BoundedBytes(data=data, identity=identity):
            error = image_error(data, suffix, pixels)
            if error is not None:
                return error
            tag = '"%s"' % hashlib.blake2b(data, digest_size=12).hexdigest()
            return AssetBytes(data, ASSET_TYPES[suffix], tag, identity)
        case OverLimit(signature=signature):
            return AssetTooLarge(max(signature.size, limit + 1), limit)
        case ReadRefused():
            return AssetUnreadable()


@dataclass
class AssetTags:
    """One run's content tags of the tree images it has sent, so that the revalidation of an unchanged image is a stat
    and a 304 (GET /api/asset with If-None-Match), not a read and a hash of up to ASSET_MAX_BYTES.

    keep(read, suffix) remembers the tag of an image read (AssetBytes) under the identity of the descriptor it was read
    from (FileIdentity: resolved path, st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns), keyed by that path and the
    suffix it was asked under (the suffix decides the checks its bytes passed). known(file, suffix) answers that tag
    only while a no-follow stat of the file (ManuscriptFile.identity, the file not opened) gives the same identity: a
    file written again - at its old size, its mtime put back - has a new ctime and is read again. The tag stays a hash
    of the content (ADR-0030 D6); this only skips a read whose hash is known. A read of a file changed less than
    settle_ns before it is not kept (ASSET_TAG_SETTLE_NS: the file system's clock may not have ticked between two
    writes). At most `limit` entries, the least recently used dropped first; nothing is written (ADR-0027). Request
    threads share it under one lock, held only to look an entry up or publish one, never across a stat or a read.
    `read` is the read a request no tag answers makes (read_asset); a test gives one that records what was read."""

    limit: int = ASSET_TAGS_MAX
    settle_ns: int = ASSET_TAG_SETTLE_NS
    clock: Callable[[], int] = time.time_ns
    read: Callable[[ManuscriptFile, str], AssetRead] = read_asset
    _held: OrderedDict[tuple[str, str], tuple[FileIdentity, str]] = field(default_factory=OrderedDict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def known(self, file: ManuscriptFile, suffix: str) -> str | None:
        """The content tag of `file` as last read under `suffix`, when its identity now is the one that read had; else
        None (never read, dropped, changed, or no longer a regular file). One stat; the file is not opened."""
        now = file.identity()
        if now is None:
            return None
        key = (now.path, suffix)
        with self._lock:
            held = self._held.get(key)
            if held is None or held[0] != now:
                return None
            self._held.move_to_end(key)
            return held[1]

    def keep(self, read: AssetBytes, suffix: str) -> None:
        """Remember read's tag under its identity and suffix, unless the file changed less than settle_ns before now."""
        if read.identity.ctime_ns > self.clock() - self.settle_ns:
            return
        key = (read.identity.path, suffix)
        with self._lock:
            self._held[key] = (read.identity, read.etag)
            self._held.move_to_end(key)
            while len(self._held) > self.limit:
                self._held.popitem(last=False)

    def __len__(self) -> int:
        """How many entries are held."""
        with self._lock:
            return len(self._held)
