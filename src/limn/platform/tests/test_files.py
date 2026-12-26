"""Keep atomic state-file replacement clean and private on success and failure, and let the bundled-library name
guard (vendor_file) answer only a file of its folder with an admitted suffix."""

import contextlib
import errno
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given, settings, strategies as st

from limn.platform import files


class AtomicWrite(unittest.TestCase):
    """A failed write leaves the old state file intact and no partial temporary file behind."""

    def setUp(self):
        """Create a private state directory and an existing file to protect during replacement."""
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "tokens.json"
        self.path.write_text("old", encoding="utf-8")

    def tearDown(self):
        """Remove the temporary state directory."""
        self.tmp.cleanup()

    def test_fsync_failure_closes_descriptor_and_removes_partial_file(self):
        """An fsync error propagates while the original survives and the secret temp file is removed."""
        descriptors = []

        def fail_fsync(fd):
            """Capture the descriptor passed to fsync before simulating a storage failure."""
            descriptors.append(fd)
            raise OSError("fsync failed")

        with (
            mock.patch.object(files.os, "fsync", side_effect=fail_fsync),
            self.assertRaisesRegex(OSError, "fsync failed"),
        ):
            files.atomic_write(self.path, "new secret", mode=0o600)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(self.path.parent.glob(".tokens.json.tmp*")), [])
        self.assertEqual(len(descriptors), 1)
        with self.assertRaises(OSError):
            os.fstat(descriptors[0])

    def test_replace_failure_preserves_original_and_temporary_file_mode(self):
        """A replacement error propagates after a private temp write and leaves no temp file."""
        observed = []

        def fail_replace(src, dst):
            """Observe the completed temp file before simulating a failed atomic replacement."""
            temp = Path(src)
            observed.append((temp.read_text(encoding="utf-8"), temp.stat().st_mode & 0o777, Path(dst)))
            raise OSError("replace failed")

        with (
            mock.patch.object(files.os, "replace", side_effect=fail_replace),
            self.assertRaisesRegex(OSError, "replace failed"),
        ):
            files.atomic_write(self.path, "new secret", mode=0o600)
        self.assertEqual(observed, [("new secret", 0o600, self.path)])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(self.path.parent.glob(".tokens.json.tmp*")), [])

    def test_success_replaces_content_with_requested_private_mode(self):
        """A successful replacement writes the requested bytes at mode 0600."""
        files.atomic_write(self.path, "new secret\n", mode=0o600)
        self.assertEqual(self.path.read_bytes(), b"new secret\n")
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_chmod_failure_closes_unwrapped_descriptor(self):
        """An error before the fd becomes a file object still closes it and removes its temp file."""
        descriptors = []

        def fail_chmod(fd, mode):
            """Capture the private temporary descriptor before simulating a mode-setting error."""
            descriptors.append(fd)
            raise OSError("chmod failed")

        with (
            mock.patch.object(files.os, "fchmod", side_effect=fail_chmod),
            self.assertRaisesRegex(OSError, "chmod failed"),
        ):
            files.atomic_write(self.path, "new secret", mode=0o600)
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(self.path.parent.glob(".tokens.json.tmp*")), [])
        self.assertEqual(len(descriptors), 1)
        with self.assertRaises(OSError):
            os.fstat(descriptors[0])


# A bundled library's folder for VendorLeafNames: two files it serves, a record it does not, a slice under a subfolder, a
# link to a served file beside it, a link to a file outside the folder and a link to the record; and a file beside the folder.
FONT_SUFFIXES = (".woff2", ".css")
NAME_PARTS = st.sampled_from(
    ["a", "b", "x", "font", ".", "..", "/", "%2e", "%2f", "\\", "woff2", "css", "md", "-", "_", " ", "\x00"]
)


class Settling(unittest.TestCase):
    """A written file outlives a loss of power: its content is flushed, and then the folder that holds its name."""

    def setUp(self):
        """An empty folder, and the list of what was flushed and renamed in it, in order."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        self.done: list[str] = []

    @contextlib.contextmanager
    def recorded(self, refusal: int | None = None):
        """Record the flushes of files and folders and the renames; a flush of a folder fails with refusal."""
        real = os.replace

        def flush(descriptor: int) -> None:
            """Record what the descriptor is."""
            if stat.S_ISDIR(os.fstat(descriptor).st_mode):
                self.done.append("folder")
                if refusal is not None:
                    raise OSError(refusal, os.strerror(refusal))
            else:
                self.done.append("file")

        def move(source, target):
            """Record the rename and make it."""
            self.done.append("name")
            real(source, target)

        with mock.patch.object(os, "fsync", flush), mock.patch.object(os, "replace", move):
            yield

    def test_a_replacement_is_flushed_before_its_name_and_the_folder_after(self):
        """atomic_write returns only when content and name last; settled=False leaves the folder to a later write."""
        with self.recorded():
            files.atomic_write(self.folder / "a", "x")
            files.atomic_write(self.folder / "b", "x", settled=False)
        self.assertEqual(self.done, ["file", "name", "folder", "file", "name"])

    def test_each_file_of_a_set_lasts_before_the_next_one_changes(self):
        """The order of a set is an order on the disk too: a later file never lasts without the earlier ones."""
        with self.recorded():
            files.replace_files({self.folder / "a": b"x", self.folder / "b": "y"})
        self.assertEqual([step for step in self.done if step != "file"][-4:], ["name", "folder", "name", "folder"])

    def test_a_file_system_without_a_flush_of_folders_still_saves(self):
        """What such a mount answers is no failure of the write: the names are kept in its own time."""
        for code in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):
            with self.subTest(errno.errorcode[code]), self.recorded(code):
                files.atomic_write(self.folder / "a", str(code))
                self.assertEqual((self.folder / "a").read_text(), str(code))

    def test_a_failing_disk_is_an_error(self):
        """Nobody may be told that the file is saved when the disk could not keep its name."""
        with self.recorded(errno.EIO), self.assertRaises(OSError):
            files.atomic_write(self.folder / "a", "x")

    def test_a_filled_folder_is_flushed_file_by_file_and_then_its_folders(self):
        """settle_tree follows no link and leaves out what is no file."""
        (self.folder / "inner").mkdir()
        for name in ("a", "inner/b"):
            (self.folder / name).write_text(name)
        (self.folder / "link").symlink_to("nowhere")
        os.mkfifo(self.folder / "pipe")
        with self.recorded():
            files.settle_tree(self.folder)
        self.assertEqual(self.done, ["file", "file", "folder", "folder"])


class ReplaceFiles(unittest.TestCase):
    """replace_files changes a set of files together or, when one replacement fails, none of them."""

    def setUp(self):
        """A state folder with two files to replace and the name of one that is not there yet."""
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = Path(self.tmp.name)
        self.first, self.second, self.new = (self.state / name for name in ("a.jsonl", "b.md", "a.bak"))
        self.first.write_text("old a", encoding="utf-8")
        self.second.write_text("old b", encoding="utf-8")

    def left(self):
        """Every entry of the state folder with its text, mode and time of change."""
        found = {path.name: (path.read_text(encoding="utf-8"), path.stat()) for path in self.state.iterdir()}
        return {name: (text, info.st_mode, info.st_mtime_ns) for name, (text, info) in found.items()}

    def test_the_set_is_replaced_or_restored_with_and_without_hard_links(self):
        """On a file system without hard links (exFAT, many network and FUSE mounts) the files are replaced as on any
        other; on both a failure at the last file puts the earlier ones back, and no working folder stays behind."""
        texts = {self.new: b"kept", self.first: "new a", self.second: "new b"}
        no_links = OSError(errno.EPERM, os.strerror(errno.EPERM))
        real = os.replace

        def failing(source, target):
            """Replaces a file, except the last of the set."""
            if Path(target) == self.second:
                raise OSError("disk full")
            real(source, target)

        for name, link in (("links", os.link), ("no links", mock.Mock(side_effect=no_links))):
            with self.subTest(name), mock.patch.object(files.os, "link", link):
                before = self.left()
                with mock.patch.object(files.os, "replace", failing), self.assertRaisesRegex(OSError, "disk full"):
                    files.replace_files(texts)
                self.assertEqual(self.left(), before)
                files.replace_files(texts)
                texts_now = {name: text for name, (text, _, _) in self.left().items()}
                self.assertEqual(texts_now, {"a.bak": "kept", "a.jsonl": "new a", "b.md": "new b"})
                self.new.unlink()


def library(root: Path) -> Path:
    """Make the folder and its neighbours under root; return the folder."""
    base = root / "lib"
    (base / "sub").mkdir(parents=True)
    (base / "a.woff2").write_bytes(b"wOF2")
    (base / "font.css").write_text("@font-face{}", encoding="utf-8")
    (base / "README.md").write_text("record", encoding="utf-8")
    (base / "sub" / "b.woff2").write_bytes(b"wOF2")
    (root / "secret.css").write_text("secret", encoding="utf-8")
    (base / "same.woff2").symlink_to(base / "a.woff2")
    (base / "out.css").symlink_to(root / "secret.css")
    (base / "record.css").symlink_to(base / "README.md")
    return base


class UnfinishedWrites(unittest.TestCase):
    """unfinished_writes names what a killed writer left in a folder, and nothing else that lies there."""

    KILLED_WRITER = """
import os, sys
from pathlib import Path
from limn.platform import files
os.replace = lambda *_: os._exit(9)
folder = Path(sys.argv[1])
if sys.argv[2] == "one":
    files.atomic_write(folder / "people.json", "new")
files.replace_files({folder / "pins.jsonl": b"new", folder / "pins.md": b"new"})
"""

    def test_the_files_of_killed_writers_are_named_and_no_others(self):
        """Processes that end right before their replacement leave one temporary file (atomic_write) and one working
        folder (replace_files): exactly those two are named. State files, a lock, a link and names that only
        resemble a temporary one are not, and a folder that is not there has none."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            kept = ["people.json", ".people.lock", "pins.jsonl", "a.tmp1.2", ".a.tmp1", ".b.tmp1.2x", ".tmp1.2"]
            for name in kept:
                (folder / name).write_text("kept", encoding="utf-8")
            (folder / ".maintenance-notes").mkdir()
            (folder / ".link.tmp1.2").symlink_to(folder / "pins.jsonl")
            before = set(folder.iterdir())
            for write in ("one", "set"):
                ended = subprocess.run([sys.executable, "-c", self.KILLED_WRITER, tmp, write], timeout=60, check=False)
                self.assertEqual(ended.returncode, 9)
            left = set(folder.iterdir()) - before
            self.assertEqual(sorted(path.is_dir() for path in left), [False, True])
            self.assertEqual(set(files.unfinished_writes(folder)), left)
            self.assertEqual(files.unfinished_writes(folder / "missing"), ())


class BelowARoot(unittest.TestCase):
    """opened_below and stat_below: a regular file named below a folder, and no link on the way to it."""

    def setUp(self):
        """A folder root holding a/b/plain.txt, and a folder beside it with a file of the same name."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.root, self.beside = self.top / "root", self.top / "beside"
        self.file = self.root / "a" / "b" / "plain.txt"
        self.file.parent.mkdir(parents=True)
        self.file.write_text("inside")
        self.beside.mkdir()
        (self.beside / "plain.txt").write_text("outside")

    def assert_refused(self, path: Path) -> None:
        """Neither opens nor answers for path."""
        with self.assertRaises(OSError), files.opened_below(self.root, path):
            pass
        with self.assertRaises(OSError):
            files.stat_below(self.root, path)

    def test_a_plain_file_is_opened_and_answered_for(self):
        """The descriptor is the file's, and the stat is the one the system gives; the root may be reached by a link."""
        linked = self.top / "linked"
        linked.symlink_to(self.root)
        for root in (self.root, linked):
            path = root / "a" / "b" / "plain.txt"
            with files.opened_below(root, path) as opened:
                self.assertEqual(os.read(opened, 100), b"inside")
            self.assertTrue(os.path.samestat(files.stat_below(root, path), self.file.stat()))

    def test_a_link_in_the_place_of_the_file_or_of_a_folder_is_refused(self):
        """Whatever it leads to, the file and each folder below the root must be there themselves."""
        self.file.unlink()
        self.file.symlink_to(self.beside / "plain.txt")
        self.assert_refused(self.file)
        self.file.unlink()
        self.file.parent.rmdir()
        self.file.parent.symlink_to(self.beside)
        self.assertEqual(self.file.read_text(), "outside")
        self.assert_refused(self.file)

    def test_what_is_no_regular_file_below_the_root_is_refused(self):
        """A folder, a FIFO (which would keep an open waiting), a missing name, and a name that leaves the root."""
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        for path in (
            self.root / "a",
            fifo,
            self.root / "none",
            self.beside / "plain.txt",
            self.root / "../beside/plain.txt",
        ):
            with self.subTest(path=path.name):
                self.assert_refused(path)


class VendorLeafNames(unittest.TestCase):
    """vendor_file(base, name, suffixes) is the name guard of GET /vendor/<library>/<name>: a request's name is either
    one regular file directly in base whose real name ends in an admitted suffix, or None."""

    def setUp(self):
        """A library folder (library()) in a fresh temporary directory."""
        self.tmp = tempfile.TemporaryDirectory()
        self.base = library(Path(self.tmp.name))

    def tearDown(self):
        """Remove the temporary directory."""
        self.tmp.cleanup()

    def test_a_leaf_name_with_an_admitted_suffix_is_its_file(self):
        """The served files by their names, and a link to one of them inside the folder, are that file - its resolved
        path, as vendor_file returns (on macOS the temporary folder itself lies behind /var -> /private/var)."""
        for name, want in (("a.woff2", "a.woff2"), ("font.css", "font.css"), ("same.woff2", "a.woff2")):
            with self.subTest(name=name):
                self.assertEqual(files.vendor_file(self.base, name, FONT_SUFFIXES), (self.base / want).resolve())

    def test_every_other_name_is_none(self):
        """A suffix not admitted (the record, a .mjs asked of the font folder), a subpath, a path out of the folder, an
        encoded name, a link out of the folder or to a record, a missing file or folder, and a non-string are None."""
        for name in (
            "README.md",
            "a.woff2.md",
            "sub/b.woff2",
            "../secret.css",
            "..%2fsecret.css",
            "%61.woff2",
            ".font.css",
            "out.css",
            "record.css",
            "missing.css",
            "font.CSS",
            "",
            None,
            b"a.woff2",
        ):
            with self.subTest(name=name):
                self.assertIsNone(files.vendor_file(self.base, name, FONT_SUFFIXES))
        self.assertIsNone(files.vendor_file(self.base, "a.woff2", (".mjs",)))
        self.assertIsNone(files.vendor_file(self.base / "nowhere", "a.woff2", FONT_SUFFIXES))

    @settings(max_examples=300, deadline=None)
    @given(st.lists(NAME_PARTS, max_size=6).map("".join) | st.text(max_size=24))
    def test_any_name_is_a_served_file_of_the_folder_or_none(self, name):
        """Whatever the name, the answer is None or a regular file whose parent is the folder itself and whose real
        suffix is admitted - never a file in a subfolder, outside the folder or with another suffix."""
        got = files.vendor_file(self.base, name, FONT_SUFFIXES)
        if got is not None:
            self.assertEqual(got.parent, self.base.resolve())
            self.assertIn(got.suffix, FONT_SUFFIXES)
            self.assertTrue(got.is_file())
            self.assertNotIn("/", name)
