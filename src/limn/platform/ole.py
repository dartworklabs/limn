"""The streams of an OLE compound file, the container of a .hwp file (Microsoft's [MS-CFB]), and a copy of the file with
some of them changed.

Every number in the file is untrusted. A chain of sectors that comes back on itself ends in Unreadable and never in a
loop.
"""

import struct
from collections.abc import Mapping, Sequence
from typing import NamedTuple

from limn.platform.paragraph_parts import Unreadable

MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
LAST_REGULAR = 0xFFFFFFFA  # sector numbers above are marks: end of chain, free, a table's own sector
NO_ENTRY = 0xFFFFFFFF
FREE, END, TABLE_SECTOR, MORE_TABLES = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD, 0xFFFFFFFC
HEADER_TABLES = 109  # the sector table's sectors that the header itself lists
STORAGE, STREAM, ROOT = 1, 2, 5


class _Entry(NamedTuple):
    """One directory entry: a storage (folder), a stream (file) or the root. number is its place in the directory."""

    number: int
    name: str
    kind: int
    left: int
    right: int
    child: int
    first: int
    size: int


class Ole:
    """The streams of one compound file, by path ('BodyText/Section0')."""

    def __init__(self, raw: bytes) -> None:
        """Read the tables and the directory of raw. Unreadable when they are not those of a compound file."""
        self._raw: bytes = raw
        self._sector: int = 512
        self._cutoff: int = 0  # a stream below this size lies in the root's own stream
        self._next: list[int] = []  # the sector after each sector
        self._mini_next: Sequence[int] = ()  # the piece after each piece of the root's own stream
        self._mini: bytes = b""
        self._listing: bytes = b""  # the directory as it stands in the file
        self._entries: list[_Entry] = []
        self.streams: dict[str, _Entry] = {}
        try:
            self._open()
        except (struct.error, IndexError, UnicodeDecodeError) as error:
            raise Unreadable("the file is damaged: its OLE container does not open") from error

    def _open(self) -> None:
        """Fill the tables this object reads streams with."""
        raw = self._raw
        if raw[:8] != MAGIC:
            raise Unreadable("not a HWP 5 document")
        sector_bits, mini_bits = struct.unpack_from("<HH", raw, 30)
        if sector_bits not in (9, 12) or mini_bits != 6:
            raise Unreadable("the file is damaged: unknown OLE sector size")
        self._sector = 1 << sector_bits
        header: tuple[int, ...] = struct.unpack_from("<7I", raw, 48)
        directory, _, self._cutoff, mini_table, _, more, _ = header
        tables: list[int] = list(struct.unpack_from("<109I", raw, 76))
        entries = self._sector // 4
        block: tuple[int, ...]
        for _ in range(len(raw) // self._sector + 1):
            if more > LAST_REGULAR:
                break
            block = struct.unpack("<%dI" % entries, self._at(more))
            tables += block[:-1]
            more = block[-1]
        else:
            raise Unreadable("the file is damaged: an OLE chain never ends")
        for number in dict.fromkeys(tables):
            if number <= LAST_REGULAR:
                self._next += struct.unpack("<%dI" % entries, self._at(number))
        self._listing = listing = self._chain(directory, len(raw))
        self._entries = [_entry(at // 128, listing[at : at + 128]) for at in range(0, len(listing) - 127, 128)]
        if not self._entries or self._entries[0].kind != ROOT:
            raise Unreadable("the file is damaged: no OLE directory")
        table = self._chain(mini_table, len(raw)) if mini_table <= LAST_REGULAR else b""
        self._mini_next = struct.unpack("<%dI" % (len(table) // 4), table)
        root = self._entries[0]
        self._mini = self._chain(root.first, root.size) if root.first <= LAST_REGULAR else b""
        self.streams = self._walk(root.child)

    def _at(self, number: int) -> bytes:
        """The bytes of sector `number`. The last sector of a file may be cut short."""
        start = (number + 1) * self._sector
        block = self._raw[start : start + self._sector]
        if not block:
            raise Unreadable("the file is damaged: an OLE sector lies past its end")
        return block.ljust(self._sector, b"\0")

    def _chain(self, first: int, size: int) -> bytes:
        """At most size bytes of the sectors chained from first."""
        blocks: list[bytes] = []
        seen: set[int] = set()
        number, wanted = first, size
        while number <= LAST_REGULAR and wanted > 0:
            if number in seen:
                raise Unreadable("the file is damaged: an OLE chain comes back on itself")
            seen.add(number)
            blocks.append(self._at(number))
            wanted -= self._sector
            number = self._next[number]
        return b"".join(blocks)[:size]

    def _walk(self, first: int) -> dict[str, _Entry]:
        """Every stream below the root. An entry is visited once, so a tree that comes back on itself ends."""
        found: dict[str, _Entry] = {}
        seen: set[int] = set()
        waiting = [(first, "")]
        while waiting:
            number, folder = waiting.pop()
            if number == NO_ENTRY or number in seen:
                continue
            seen.add(number)
            entry = self._entries[number]
            waiting += [(entry.left, folder), (entry.right, folder)]
            if entry.kind == STORAGE:
                waiting.append((entry.child, folder + entry.name + "/"))
            elif entry.kind == STREAM:
                found[folder + entry.name] = entry
        return found

    def read(self, name: str) -> bytes:
        """The bytes of the stream at path name. Unreadable when it is missing, damaged or shorter than it says."""
        entry = self.streams.get(name)
        if entry is None:
            raise Unreadable("the file is damaged: %s is missing" % name)
        if entry.size > len(self._raw):
            raise Unreadable("the file is damaged: %s is longer than the file" % name)
        try:
            data = self._chain(entry.first, entry.size) if entry.size >= self._cutoff else self._small(entry)
        except IndexError as error:
            raise Unreadable("the file is damaged: %s cannot be read" % name) from error
        if len(data) < entry.size:
            raise Unreadable("the file is damaged: %s is cut short" % name)
        return data

    def _small(self, entry: _Entry) -> bytes:
        """The bytes of a stream below the cutoff size, which lies in 64-byte pieces of the root's own stream."""
        pieces: list[bytes] = []
        number = entry.first
        for _ in range((entry.size + 63) // 64):
            if number > LAST_REGULAR:
                break
            pieces.append(self._mini[number * 64 : number * 64 + 64])
            number = self._mini_next[number]
        return b"".join(pieces)[: entry.size]

    def rewritten(self, changed: Mapping[str, bytes]) -> bytes:
        """The file with the streams in changed in place of its own and every other as it is. The directory keeps its
        entries, their order and their times; only where the streams lie is written anew. Raises Unreadable."""
        out = _Sectors(self._sector)
        listing = bytearray(self._listing)
        small: list[bytes] = []
        small_next: list[int] = []
        kept = {entry.number: changed.get(name) for name, entry in self.streams.items()}
        names = {entry.number: name for name, entry in self.streams.items()}
        for entry in self._entries:
            if entry.kind != STREAM:
                continue
            data = b""  # an entry outside the tree is out of reach: it gets no place
            if entry.number in names:
                data = kept[entry.number] if names[entry.number] in changed else self.read(names[entry.number])
            assert data is not None, "a changed stream has bytes"
            if len(data) >= self._cutoff:
                first = out.put(data)
            else:
                count = (len(data) + 63) // 64
                first = len(small_next) if count else END
                small.append(data.ljust(count * 64, b"\0"))
                small_next += [*range(first + 1, first + count), END] if count else []
            struct.pack_into("<IQ", listing, entry.number * 128 + 116, first, len(data))
        mini = b"".join(small)
        struct.pack_into("<IQ", listing, 116, out.put(mini), len(mini))
        table = struct.pack("<%dI" % len(small_next), *small_next)
        table = table.ljust(-(-len(table) // self._sector) * self._sector, b"\xff")
        tables = len(table) // self._sector
        directories = (
            len(listing) // self._sector if self._sector > 512 else 0
        )  # a field the 512-byte form leaves empty
        head = struct.pack("<6I", out.put(bytes(listing)), 0, self._cutoff, out.put(table), tables, 0)
        return out.joined(self._raw[:40] + struct.pack("<I", directories), head)


class _Sectors:
    """The sectors of a compound file being written, and the table that chains them."""

    def __init__(self, size: int) -> None:
        """Sectors of size bytes, none yet."""
        self._size: int = size
        self._blocks: list[bytes] = []
        self._next: list[int] = []

    def put(self, raw: bytes) -> int:
        """Add raw as one chain: its first sector, or END for no bytes."""
        count = -(-len(raw) // self._size)
        if not count:
            return END
        first = len(self._next)
        self._blocks.append(raw.ljust(count * self._size, b"\0"))
        self._next += [*range(first + 1, first + count), END]
        return first

    def joined(self, start: bytes, middle: bytes) -> bytes:
        """The whole file. The header begins with start; middle is what it says from the directory's sector on, up to
        the first sector that lists more of the table, which is filled in here with the table itself."""
        entries = self._size // 4
        tables = more = 0
        while True:  # the table has to cover its own sectors too
            total = len(self._next) + tables + more
            wanted = -(-total // entries)
            lists = -(-max(0, wanted - HEADER_TABLES) // (entries - 1))
            if (wanted, lists) == (tables, more):
                break
            tables, more = max(wanted, tables), max(lists, more)
        first_table = len(self._next)
        first_more = first_table + tables
        chain = [*self._next, *[TABLE_SECTOR] * tables, *[MORE_TABLES] * more]
        chain += [FREE] * (tables * entries - len(chain))
        places = list(range(first_table, first_table + tables))
        listed, rest = places[:HEADER_TABLES], places[HEADER_TABLES:]
        header = start + struct.pack("<I", tables) + middle[:-4]
        header += struct.pack("<2I", first_more if more else END, more)
        header += struct.pack("<%dI" % HEADER_TABLES, *listed, *[FREE] * (HEADER_TABLES - len(listed)))
        blocks = [header.ljust(self._size, b"\0"), *self._blocks, struct.pack("<%dI" % len(chain), *chain)]
        for number in range(more):
            part = rest[number * (entries - 1) : (number + 1) * (entries - 1)]
            following = first_more + number + 1 if number + 1 < more else END
            blocks.append(struct.pack("<%dI" % entries, *part, *[FREE] * (entries - 1 - len(part)), following))
        return b"".join(blocks)


def _entry(number: int, raw: bytes) -> _Entry:
    """Directory entry `number`, of 128 bytes."""
    length = min(struct.unpack_from("<H", raw, 64)[0], 64)
    name = raw[: max(length - 2, 0)].decode("utf-16-le")
    left, right, child = struct.unpack_from("<3I", raw, 68)
    first, size = struct.unpack_from("<II", raw, 116)
    return _Entry(number, name, raw[66], left, right, child, first, size)
