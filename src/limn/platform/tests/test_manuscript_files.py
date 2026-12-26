"""Checked manuscript reads reject path substitution without leaking file descriptors."""

import os
from pathlib import Path

import pytest

from limn.platform import files
from limn.platform.files import ManuscriptReadError, file_in_tree, tex_lines

from helpers_office import docx


def test_checked_file_refuses_leaf_symlink_substitution(tmp_path):
    """A checked regular file cannot later expose an outside secret through a symlink."""
    root = tmp_path / "manuscript"
    root.mkdir()
    source = root / "main.tex"
    source.write_text("safe\n", encoding="utf-8")
    secret = tmp_path / "secret"
    secret.write_text("secret\n", encoding="utf-8")
    checked = file_in_tree(str(source), root, tmp_path / "state")
    assert tex_lines(checked) == ["safe"]
    source.unlink()
    source.symlink_to(secret)
    assert tex_lines(checked) == []


def test_raw_path_cannot_reach_manuscript_read_sink(tmp_path):
    """A caller must acquire checked scope before reading even an existing regular path."""
    source = tmp_path / "secret"
    source.write_text("secret", encoding="utf-8")
    with pytest.raises(TypeError):
        tex_lines(source)


@pytest.mark.parametrize("replacement", ["outside", "hidden", "state"])
def test_directory_substitution_never_reads_excluded_content(tmp_path, replacement):
    """Replacing an ancestor after validation cannot redirect reads into excluded trees."""
    root = tmp_path / "manuscript"
    folder = root / "chapter"
    folder.mkdir(parents=True)
    source = folder / "main.tex"
    source.write_text("safe", encoding="utf-8")
    state = root / "state"
    target = {"outside": tmp_path / "outside", "hidden": root / ".hidden", "state": state}[replacement]
    target.mkdir()
    (target / "main.tex").write_text("secret", encoding="utf-8")
    checked = file_in_tree(str(source), root, state)
    source.unlink()
    folder.rmdir()
    folder.symlink_to(target, target_is_directory=True)
    for _ in range(20):
        assert tex_lines(checked) == []


def test_initial_internal_symlink_reads_canonical_file(tmp_path):
    """An initially safe link is resolved once; later link retargeting grants no new authority."""
    source = tmp_path / "main.tex"
    source.write_text("one\ntwo\n", encoding="utf-8")
    link = tmp_path / "alias.tex"
    link.symlink_to(source)
    checked = file_in_tree(str(link), tmp_path, tmp_path / "state")
    assert tex_lines(checked) == ["one", "two"]
    assert checked.snapshot()[1] == source.stat().st_mtime
    link.unlink()
    link.symlink_to("/etc/passwd")
    assert tex_lines(checked) == ["one", "two"]


def test_unreadable_or_removed_source_returns_empty_snapshot(tmp_path):
    """A file that is no text and a deleted one preserve the nonthrowing source-read contract."""
    source = tmp_path / "main.tex"
    source.write_bytes(b"\xff\xfe\x00")
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    assert checked.snapshot() == ([], 0.0)
    source.unlink()
    assert checked.snapshot() == ([], 0.0)


def test_checked_file_cannot_be_constructed_from_a_raw_path():
    """The public capability constructor cannot bless arbitrary filesystem authority."""
    from limn.platform.files import ManuscriptFile

    with pytest.raises(TypeError):
        ManuscriptFile()


@pytest.mark.parametrize("ancestor", [False, True])
def test_symlink_swap_during_open_is_refused(tmp_path, monkeypatch, ancestor):
    """No-follow opens stop a swap after policy checks but before the actual OS open."""
    from limn.platform import files

    root = tmp_path / "manuscript"
    folder = root / "chapter"
    folder.mkdir(parents=True)
    source = folder / "main.tex"
    source.write_text("safe", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "main.tex").write_text("secret", encoding="utf-8")
    checked = file_in_tree(str(source), root, tmp_path / "state")
    original_open = files.os.open
    swapped = False

    def swap_then_open(path, flags, *args, **kwargs):
        """Replace one real filesystem entry precisely at the OS adapter boundary."""
        nonlocal swapped
        if not swapped and path == ("chapter" if ancestor else "main.tex"):
            swapped = True
            source.unlink()
            if ancestor:
                folder.rmdir()
                folder.symlink_to(outside, target_is_directory=True)
            else:
                source.symlink_to(outside / "main.tex")
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(files.os, "open", swap_then_open)
    assert tex_lines(checked) == []
    assert swapped


def test_read_and_stat_close_every_descriptor(tmp_path, monkeypatch):
    """Success and read failure both release directory and source descriptors immediately."""
    from limn.platform import files

    source = tmp_path / "main.tex"
    source.write_text("safe", encoding="utf-8")
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    original_open = files.os.open
    opened = []

    def remember_open(*args, **kwargs):
        """Observe real OS descriptors to verify their lifetime after the sink returns."""
        descriptor = original_open(*args, **kwargs)
        opened.append(descriptor)
        return descriptor

    monkeypatch.setattr(files.os, "open", remember_open)
    assert tex_lines(checked) == ["safe"]
    assert checked.metadata().st_size == 4
    source.write_bytes(b"\xff\xfe\x00")
    assert tex_lines(checked) == []
    for descriptor in opened:
        with pytest.raises(OSError):
            files.os.fstat(descriptor)


def test_only_checked_factory_constructs_capabilities():
    """Python's constructor seal is backed by a source guard against bypass constructors."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[4] / "src" / "limn"
    for path in root.rglob("*.py"):
        if path.name.startswith("test_") or path == root / "platform/files.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            assert not (isinstance(node.func, ast.Name) and node.func.id == "ManuscriptFile"), (
                f"{path}:{node.lineno}: use file_in_tree"
            )
            if isinstance(node.func, ast.Attribute) and node.func.attr in {"__new__", "__setattr__"}:
                assert not any(isinstance(arg, ast.Name) and arg.id == "ManuscriptFile" for arg in node.args), (
                    f"{path}:{node.lineno}: do not bypass checked construction"
                )


def test_bounded_read_returns_a_small_file_with_its_signature(tmp_path):
    """A file of at most the limit is read whole, with the mtime_ns, size and inode of the file it came from, its
    st_mtime as os.stat reports it, and its identity (resolved path, device, inode, size, mtime and ctime)."""
    from limn.platform.files import BoundedBytes, FileIdentity, FileSignature

    source = tmp_path / "words.json"
    source.write_bytes(b"x" * 16)
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    found = source.stat()
    identity = FileIdentity.of(source.resolve(), found)
    assert checked.read_bounded(16) == BoundedBytes(b"x" * 16, FileSignature.of(found), found.st_mtime, identity)
    assert checked.read_bounded(16).signature == FileSignature(found.st_mtime_ns, 16, found.st_ino)
    assert identity == FileIdentity(
        str(source.resolve()), found.st_dev, found.st_ino, 16, found.st_mtime_ns, found.st_ctime_ns
    )


def test_identity_is_a_stat_that_never_opens_the_file(tmp_path, monkeypatch):
    """identity() is the identity a read of the file gives, from a stat of its name in its folder: no open of the file
    itself (only its folders are walked), no read. Mutation: open the leaf for its fstat as the reads do -> fails."""
    from limn.platform import files

    source = tmp_path / "fig.png"
    source.write_bytes(b"x" * 16)
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    opened, reads = [], []
    original_open, original_read = files.os.open, files.os.read
    monkeypatch.setattr(files.os, "open", lambda name, *a, **k: opened.append(name) or original_open(name, *a, **k))
    monkeypatch.setattr(files.os, "read", lambda fd, n: reads.append(n) or original_read(fd, n))
    got = checked.identity()
    assert "fig.png" not in opened and opened, opened
    assert reads == []
    monkeypatch.undo()
    assert got == checked.read_bounded(16).identity


def test_identity_moves_on_with_every_change_and_refuses_what_the_reads_refuse(tmp_path):
    """A rewrite at the same size with its mtime put back still gives another identity (the ctime moved on); an atomic
    replacement too (the inode). A name replaced by a link, a folder or a FIFO, or removed, has none (None), as the
    reads refuse it."""
    import time

    source = tmp_path / "fig.png"
    source.write_bytes(b"a" * 16)
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    first = checked.identity()
    before = source.stat()
    time.sleep(0.02)  # past one tick of the file system's coarse clock
    source.write_bytes(b"b" * 16)
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    second = checked.identity()
    assert second is not None and first is not None
    assert (second.size, second.mtime_ns, second.inode) == (first.size, first.mtime_ns, first.inode)
    assert second != first and second.ctime_ns != first.ctime_ns
    fresh = tmp_path / "fig.new"
    fresh.write_bytes(b"c" * 16)
    os.replace(fresh, source)
    third = checked.identity()
    assert third is not None and third.inode != first.inode
    outside = tmp_path.parent / (tmp_path.name + "-outside.png")
    outside.write_bytes(b"x")
    for make in (lambda: source.symlink_to(outside), source.mkdir, lambda: os.mkfifo(source), lambda: None):
        source.unlink() if source.is_file() or source.is_symlink() or source.is_fifo() else source.rmdir()
        make()
        assert checked.identity() is None


def test_bounded_read_refuses_a_file_larger_than_the_limit_without_reading_it(tmp_path, monkeypatch):
    """A file whose size is over the limit is OverLimit from its size alone: no byte of it is read."""
    from limn.platform import files

    source = tmp_path / "words.json"
    source.write_bytes(b"x" * 17)
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    reads = []
    original_read = files.os.read
    monkeypatch.setattr(files.os, "read", lambda fd, n: reads.append(n) or original_read(fd, n))
    assert isinstance(checked.read_bounded(16), files.OverLimit)
    assert reads == []


def test_bounded_read_stops_one_byte_past_the_limit_when_the_file_grows(tmp_path, monkeypatch):
    """A file that grows after its size was looked at is OverLimit, and at most limit + 1 bytes are read of it."""
    from limn.platform import files

    source = tmp_path / "words.json"
    source.write_bytes(b"x" * 16)
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    original_read = files.os.read
    got = []

    def grow_then_read(fd, n):
        """Append to the real file right before the first read, as a writer racing the reader would."""
        if not got:
            with open(source, "ab") as fh:
                fh.write(b"y" * 100_000)
        chunk = original_read(fd, n)
        got.append(len(chunk))
        return chunk

    monkeypatch.setattr(files.os, "read", grow_then_read)
    assert isinstance(checked.read_bounded(16), files.OverLimit)
    assert sum(got) == 17


@pytest.mark.parametrize("limit", [-1, 1.5, True, "16"])
def test_bounded_read_refuses_a_limit_that_is_not_a_count(tmp_path, limit):
    """A negative, fractional, boolean or textual limit is a caller's defect, not a read."""
    source = tmp_path / "words.json"
    source.write_bytes(b"{}")
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    with pytest.raises(ValueError):
        checked.read_bounded(limit)


def test_bounded_read_refuses_a_file_replaced_by_a_link(tmp_path):
    """A checked file later replaced by a link to an outside file reads nothing (ReadRefused), like a snapshot."""
    from limn.platform.files import ReadRefused

    root = tmp_path / "manuscript"
    root.mkdir()
    source = root / "words.json"
    source.write_bytes(b"{}")
    secret = tmp_path / "secret"
    secret.write_bytes(b"secret")
    checked = file_in_tree(str(source), root, tmp_path / "state")
    source.unlink()
    source.symlink_to(secret)
    assert checked.read_bounded(4096) == ReadRefused()
    source.unlink()
    assert checked.read_bounded(4096) == ReadRefused()


def test_checked_snapshot_distinguishes_empty_epoch_file_from_read_failure(tmp_path):
    """Even an empty file with mtime zero is valid input; decode/open failure must not fabricate that snapshot."""
    source = tmp_path / "main.tex"
    source.write_bytes(b"")
    os.utime(source, (0, 0))
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    assert checked.snapshot_checked() == ([], 0.0)
    source.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ManuscriptReadError):
        checked.snapshot_checked()
    source.unlink()
    with pytest.raises(ManuscriptReadError):
        checked.snapshot_checked()


def test_a_document_that_has_settled_is_read_once_for_each_version(tmp_path, monkeypatch):
    """A .docx is not unpacked anew at each sync pass. A version is told by its times once they are old enough to tell
    it, so a rewritten document is read again."""
    source = tmp_path / "main.docx"
    checked_reads = []
    real = files._read_bounded
    monkeypatch.setattr(files, "_read_bounded", lambda *given: checked_reads.append(1) or real(*given))
    source.write_bytes(docx("one", "two"))
    checked = file_in_tree(str(source), tmp_path, tmp_path / "state")
    assert [checked.snapshot_checked()[0] for _ in range(2)] == [["one", "two"]] * 2
    assert len(checked_reads) == 2  # written a moment ago: another write may still get the same time
    monkeypatch.setattr(files, "SETTLED_NS", -1)
    assert [checked.snapshot_checked()[0] for _ in range(3)] == [["one", "two"]] * 3
    assert len(checked_reads) == 3
    source.write_bytes(docx("three"))
    assert checked.snapshot_checked()[0] == ["three"]


def test_read_file_bounded_reads_a_regular_file_by_absolute_path(tmp_path):
    """read_file_bounded reads a file outside any manuscript tree as read_bounded reads one inside it: the bytes with
    the stamp of the descriptor they came from, OverLimit past the limit without a byte read."""
    from limn.platform.files import BoundedBytes, FileIdentity, FileSignature, OverLimit, read_file_bounded

    base = tmp_path.resolve()
    source = base / ".limn" / "claims.json"
    source.parent.mkdir()
    source.write_bytes(b"{}")
    found = source.stat()
    assert read_file_bounded(source, 2) == BoundedBytes(
        b"{}", FileSignature.of(found), found.st_mtime, FileIdentity.of(source, found)
    )
    assert isinstance(read_file_bounded(source, 1), OverLimit)


def test_read_file_bounded_tells_a_missing_file_from_a_refused_one(tmp_path):
    """A missing file or folder on the way is FileAbsent; a link at the leaf or on the way, a folder, a FIFO is
    ReadRefused - never followed, never blocking. Mutation: follow symlinks on the walk -> the linked folder reads."""
    from limn.platform.files import FileAbsent, ReadRefused, read_file_bounded

    base = tmp_path.resolve()
    assert read_file_bounded(base / ".limn" / "claims.json", 64) == FileAbsent()
    (base / ".limn").mkdir()
    assert read_file_bounded(base / ".limn" / "claims.json", 64) == FileAbsent()
    outside = base / "outside"
    outside.mkdir()
    (outside / "claims.json").write_bytes(b"{}")
    (base / ".limn" / "claims.json").symlink_to(outside / "claims.json")
    assert read_file_bounded(base / ".limn" / "claims.json", 64) == ReadRefused()
    linked = base / "linked"
    linked.symlink_to(outside)
    assert read_file_bounded(linked / "claims.json", 64) == ReadRefused()
    (base / "folder").mkdir()
    assert read_file_bounded(base / "folder", 64) == ReadRefused()
    os.mkfifo(base / "fifo")
    assert read_file_bounded(base / "fifo", 64) == ReadRefused()


def test_read_file_bounded_refuses_a_relative_path_or_a_bad_limit(tmp_path):
    """A relative path or a limit that is not a non-negative integer is the caller's defect."""
    from limn.platform.files import read_file_bounded

    with pytest.raises(ValueError):
        read_file_bounded(Path("claims.json"), 64)
    with pytest.raises(ValueError):
        read_file_bounded(tmp_path.resolve() / "claims.json", -1)
