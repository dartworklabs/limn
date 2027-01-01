"""The tree rule judged against bounds taken once is the tree rule (limn.platform.files).

tree_bounds resolves a tree's root and state folder once; part_within and file_within then judge a path without
resolving the two folders again. The judgments must be the ones tree_part and file_in_tree gave before the bounds
existed, for every path: these tests hold them to a reference that resolves all three paths on every call, over a
tree with every kind of place the rule refuses (a link out of the tree, a link into a dot folder, a state folder
inside the root, a link loop, a missing file).

Run: uv run pytest -q src/limn/platform/tests/test_tree_bounds.py
"""

import ast
import contextlib
import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from hypothesis import given, settings, strategies as st

from limn.platform import files
from limn.platform.files import (
    PATH_MAX_CHARS,
    BadPath,
    ManuscriptFile,
    NotAFile,
    OutsideTree,
    TreeBounds,
    file_in_tree,
    file_within,
    in_state_folder,
    part_within,
    state_in_source,
    state_in_tree,
    tree_bounds,
    tree_part,
)
from limn.platform.git import run_git

from helpers_folder_names import another_name


def reference_part(p: Path, root: Path, state: Path) -> Path | None:
    """The tree rule as it stood before bounds: the root, the path and the state folder resolved on every call. The
    oracle for tree_part and part_within; it shares no code with them."""
    try:
        base = root.resolve()
        real = p.resolve()
        rel = real.relative_to(base)
        held = state.resolve()
    except (ValueError, OSError, RuntimeError):
        return None
    if any(part.startswith(".") for part in rel.parts):
        return None
    if held.is_relative_to(base) and real.is_relative_to(held):
        return None
    return rel


def reference_file(p: object, root: Path, state: Path) -> tuple[str, Path | None, Path | None]:
    """file_in_tree as it stood before bounds, as (outcome name, shown path, resolved path): the oracle for
    file_in_tree and file_within, built on reference_part alone."""
    if not isinstance(p, str) or not p or "\x00" in p or len(p) > PATH_MAX_CHARS:
        return "BadPath", None, None
    q = Path(p)
    if not q.is_absolute():
        q = root / q
    rel = reference_part(q, root, state)
    if rel is None:
        return "OutsideTree", None, None
    out = root / rel
    try:
        resolved, base, held = out.resolve(), root.resolve(), state.resolve()
        if reference_part(resolved, base, held) is None:
            return "OutsideTree", None, None
        if not resolved.is_file():
            return "NotAFile", None, None
    except (OSError, RuntimeError, ValueError):
        return "OutsideTree", None, None
    return "ManuscriptFile", out, resolved


def judged(found: ManuscriptFile | BadPath | OutsideTree | NotAFile) -> tuple[str, Path | None, Path | None]:
    """A file judgment in reference_file's form, so the two compare as values."""
    if isinstance(found, ManuscriptFile):
        return "ManuscriptFile", found.path, found._resolved
    return type(found).__name__, None, None


# Every name a path of the fixture tree is made of, plus two that exist nowhere and the parent step.
PARTS = (
    "main.tex",
    "sections",
    "intro.tex",
    "gone.tex",
    ".git",
    "config",
    ".env",
    "limn-state",
    "audit.jsonl",
    "to-git",
    "to-state",
    "to-outside",
    "to-sections",
    "to-secret",
    "to-main",
    "loop-a",
    "loop-b",
    "secret.tex",
    "nowhere",
    "..",
)


# A folder name no file system resolves: Path.resolve raises ValueError for an embedded NUL on every platform, where a
# link loop raises on some Python versions and resolves to itself on others.
UNRESOLVABLE = Path("/limn-test\x00unresolvable")


class Tree(unittest.TestCase):
    """One manuscript tree with every kind of place the rule judges, and a folder beside it that is outside."""

    @classmethod
    def setUpClass(cls):
        """Build the tree once: files, dot folders, a state folder inside the root, links in every direction."""
        cls.tmp = tempfile.TemporaryDirectory()
        top = Path(cls.tmp.name).resolve()
        cls.root = top / "ms"
        cls.outside = top / "outside"
        cls.state_inside = cls.root / "limn-state"
        cls.state_beside = top / "state"
        for folder in (cls.root / "sections", cls.root / ".git", cls.state_inside, cls.outside, cls.state_beside):
            folder.mkdir(parents=True)
        for file in (
            cls.root / "main.tex",
            cls.root / "sections" / "intro.tex",
            cls.root / ".git" / "config",
            cls.root / ".env",
            cls.state_inside / "audit.jsonl",
            cls.outside / "secret.tex",
        ):
            file.write_text("x\n", encoding="utf-8")
        os.symlink(cls.root / ".git", cls.root / "to-git")
        os.symlink(cls.state_inside, cls.root / "to-state")
        os.symlink(cls.outside, cls.root / "to-outside")
        os.symlink(cls.root / "sections", cls.root / "to-sections")
        os.symlink(cls.outside / "secret.tex", cls.root / "to-secret")
        os.symlink(cls.root / "main.tex", cls.root / "to-main")
        os.symlink(cls.root / "loop-b", cls.root / "loop-a")
        os.symlink(cls.root / "loop-a", cls.root / "loop-b")
        cls.linked_root = top / "ms-link"
        os.symlink(cls.root, cls.linked_root)

    @classmethod
    def tearDownClass(cls):
        """Remove the tree."""
        cls.tmp.cleanup()

    def trees(self):
        """The (root, state) pairs judged: the state folder inside the root and beside it, the root named through a
        link, a state folder that is the root itself, a root and a state folder that are a link loop, and a root and
        a state folder that cannot be resolved (UNRESOLVABLE)."""
        return (
            (self.root, self.state_inside),
            (self.root, self.state_beside),
            (self.linked_root, self.state_inside),
            (self.root, self.root),
            (self.root / "loop-a", self.state_beside),
            (self.root, self.root / "loop-a"),
            (UNRESOLVABLE, self.state_beside),
            (self.root, UNRESOLVABLE),
        )


class BoundsAgreeWithTheRule(Tree):
    """Against bounds or without, a path gets the judgment the rule gave before bounds existed."""

    @settings(max_examples=300, deadline=None)
    @given(
        parts=st.lists(st.sampled_from(PARTS), min_size=0, max_size=4),
        base=st.sampled_from(("root", "outside", "relative")),
        tree=st.integers(min_value=0, max_value=7),
    )
    def test_a_path_is_judged_as_before(self, parts, base, tree):
        """Any path made of the tree's names - under the root, under the folder beside it, or relative - is in or out
        of the tree, and a file or a refusal, exactly as the reference says, with bounds taken once and without."""
        root, state = self.trees()[tree]
        start = {"root": root, "outside": self.outside, "relative": Path()}[base]
        path = start.joinpath(*parts)
        bounds = tree_bounds(root, state)
        absolute = path if path.is_absolute() else root / path
        want_part = reference_part(absolute, root, state)
        self.assertEqual(tree_part(absolute, root, state), want_part)
        self.assertEqual(None if bounds is None else part_within(absolute, bounds), want_part)
        named = str(path)
        want_file = reference_file(named, root, state)
        self.assertEqual(judged(file_in_tree(named, root, state)), want_file)
        self.assertEqual(judged(file_within(named, bounds)), want_file)

    def test_the_refused_places_are_refused(self):
        """The places the rule exists for, by name: none of them is in the tree or a file of it, and the plain files
        are - so the property above is not comparing two functions that refuse everything."""
        root, state = self.root, self.state_inside
        bounds = tree_bounds(root, state)
        refused = (
            root / ".git" / "config",
            root / ".env",
            root / "to-git" / "config",
            root / "limn-state" / "audit.jsonl",
            root / "to-state" / "audit.jsonl",
            root / "to-outside" / "secret.tex",
            root / "to-secret",
            self.outside / "secret.tex",
            root / "sections" / ".." / ".." / "outside" / "secret.tex",
        )
        for path in refused:
            with self.subTest(path=str(path.relative_to(self.root.parent))):
                self.assertIsNone(part_within(path, bounds))
                self.assertIsInstance(file_within(str(path), bounds), OutsideTree)
        for path, rel in (
            (root / "main.tex", "main.tex"),
            (root / "to-main", "main.tex"),
            (root / "to-sections" / "intro.tex", "sections/intro.tex"),
        ):
            with self.subTest(path=path.name):
                self.assertEqual(part_within(path, bounds), Path(rel))
                found = file_within(str(path), bounds)
                self.assertIsInstance(found, ManuscriptFile)
                self.assertEqual(found.path, root / rel)
        self.assertIsInstance(file_within(str(root / "gone.tex"), bounds), NotAFile)

    def test_a_root_named_through_a_link_shows_its_files_under_that_name(self):
        """A judged file is shown as the root the run names joined with its part, not as the resolved root: the path
        an answer carries is the one the run registered, while the handle reads the resolved one."""
        for named in (self.linked_root / "main.tex", self.root / "main.tex", Path("main.tex")):
            with self.subTest(named=str(named)):
                found = file_within(str(named), tree_bounds(self.linked_root, self.state_inside))
                self.assertEqual(judged(found), reference_file(str(named), self.linked_root, self.state_inside))
                self.assertEqual(found.path, self.linked_root / "main.tex")
                self.assertEqual(found._resolved, self.root / "main.tex")

    def test_unusable_names_are_bad_paths_whatever_the_bounds(self):
        """A name that is no usable path is BadPath before the tree is looked at, with bounds or with none."""
        bounds = tree_bounds(self.root, self.state_inside)
        for name in (None, 7, "", "a\x00b", "x" * (PATH_MAX_CHARS + 1), ["main.tex"]):
            with self.subTest(name=repr(name)[:20]):
                self.assertIsInstance(file_within(name, bounds), BadPath)
                self.assertIsInstance(file_within(name, None), BadPath)

    def test_a_tree_that_cannot_be_resolved_has_no_bounds_and_holds_nothing(self):
        """A root or a state folder that cannot be resolved gives no bounds, and then every path is outside the tree -
        also when the root alone would have placed it."""
        for root, state in ((UNRESOLVABLE, self.state_beside), (self.root, UNRESOLVABLE)):
            with self.subTest(root=root.name, state=state.name):
                self.assertIsNone(reference_part(self.root / "main.tex", root, state))
                self.assertIsNone(tree_bounds(root, state))
                self.assertIsNone(tree_part(self.root / "main.tex", root, state))
                self.assertIsInstance(file_within(str(self.root / "main.tex"), None), OutsideTree)


class BoundsAreOneMoment(unittest.TestCase):
    """Bounds describe the tree when they were taken; what is read is judged again when it is read."""

    def setUp(self):
        """A root with one file and a folder beside it holding a file that is not the manuscript's."""
        self.tmp = tempfile.TemporaryDirectory()
        top = Path(self.tmp.name).resolve()
        self.root, self.outside, self.state = top / "ms", top / "outside", top / "state"
        for folder in (self.root, self.outside, self.state):
            folder.mkdir()
        (self.root / "main.tex").write_text("manuscript\n", encoding="utf-8")
        (self.outside / "secret.tex").write_text("secret\n", encoding="utf-8")

    def tearDown(self):
        """Remove the folders."""
        self.tmp.cleanup()

    def test_a_file_replaced_by_a_link_after_the_judgment_is_not_read(self):
        """A file judged inside the tree and then replaced by a link to a file outside it gives no line of that
        file: the handle reads through no-follow descriptors, whatever bounds it was judged against."""
        found = file_within(str(self.root / "main.tex"), tree_bounds(self.root, self.state))
        self.assertEqual(found.snapshot()[0], ["manuscript"])
        (self.root / "main.tex").unlink()
        os.symlink(self.outside / "secret.tex", self.root / "main.tex")
        self.assertEqual(found.snapshot()[0], [])
        self.assertIsNone(found.metadata())

    def test_a_path_is_resolved_at_each_judgment_even_against_old_bounds(self):
        """Only the two folders of bounds are remembered: a file that becomes a link out of the tree is refused by
        the next judgment against the same bounds."""
        bounds = tree_bounds(self.root, self.state)
        self.assertIsInstance(file_within(str(self.root / "main.tex"), bounds), ManuscriptFile)
        (self.root / "main.tex").unlink()
        os.symlink(self.outside / "secret.tex", self.root / "main.tex")
        self.assertIsInstance(file_within(str(self.root / "main.tex"), bounds), OutsideTree)
        self.assertIsNone(part_within(self.root / "main.tex", bounds))


class OneFolderUnderTwoNames(unittest.TestCase):
    """The state folder is left out of the tree under every name the disk opens it by, not only the one the run gave."""

    def setUp(self):
        """A manuscript ms whose state folder has a letter with an accent, and a plain file beside it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "ms"
        self.state = self.root / "limn-\u00e9tat"
        self.state.mkdir(parents=True)
        (self.state / "people.json").write_text("{}\n", encoding="utf-8")
        (self.root / "main.tex").write_text("text\n", encoding="utf-8")

    def assert_left_out(self, named: Path, root: Path, state: Path) -> None:
        """named is no path of the tree and no file of it, judged with bounds and without; main.tex is both."""
        bounds = tree_bounds(root, state)
        self.assertIsNotNone(bounds)
        self.assertIsNone(tree_part(named, root, state))
        self.assertIsNone(part_within(named, bounds))
        self.assertIsInstance(file_in_tree(str(named), root, state), OutsideTree)
        self.assertIsInstance(file_within(str(named), bounds), OutsideTree)
        self.assertEqual(tree_part(root / "main.tex", root, state), Path("main.tex"))
        self.assertIsInstance(file_in_tree("main.tex", root, state), ManuscriptFile)

    def test_a_file_of_the_state_folder_is_refused_under_the_other_name(self):
        """Another letter case and a decomposed accent: a path that names the folder so, and a run whose --state-dir did,
        both leave the folder and its files out."""
        for name in ("LIMN-\u00c9TAT", "limn-e\u0301tat"):
            with self.subTest(name=ascii(name)), another_name(self.state, name) as other:
                for named in (other, other / "people.json", other / "gone.json"):
                    self.assert_left_out(named, self.root, self.state)
                self.assert_left_out(self.state / "people.json", self.root, other)

    def test_a_state_folder_given_through_another_name_of_the_root_is_in_the_tree(self):
        """--manuscript and --state-dir may spell the folder above differently; the state folder still stands in it."""
        with another_name(self.root, "MS") as other:
            self.assert_left_out(self.state / "people.json", self.root, other / self.state.name)

    def test_the_parts_are_named_as_the_folders_list_them(self):
        """A copy or a walk of the tree meets listed names, so those are what it must leave out."""
        (inside,) = state_in_tree(self.root, self.state)
        listed = inside.listed_parts()
        there = [name for name in os.listdir(self.root) if os.path.samefile(self.root / name, self.state)]
        self.assertEqual(listed, tuple(there))
        with another_name(self.state, "LIMN-\u00c9TAT", listed=False) as other:
            self.assertEqual([place.listed_parts() for place in state_in_tree(self.root, other)], [listed])

    def test_a_state_folder_elsewhere_takes_nothing_from_the_tree(self):
        """Beside the root or above it: no part of the tree, whatever stands on the way up."""
        for held in (self.root.with_name("state"), self.root.parent):
            self.assertEqual(state_in_tree(self.root, held), ())

    def test_a_path_the_system_does_not_answer_for_is_refused(self):
        """No permission to look at what stands on the way: the path may be in the state folder, so it is not read."""
        bounds = tree_bounds(self.root, self.state)
        with mock.patch.object(files, "_standing_at", side_effect=PermissionError(13, "denied")):
            self.assertIsNone(part_within(self.root / "main.tex", bounds))
            self.assertIsNone(tree_bounds(self.root, self.state))

    def test_a_folder_nobody_may_look_into_is_the_manuscripts_when_the_state_folder_is_elsewhere(self):
        """No path below such a folder opens a file, of the state folder or of another: it is a path of the tree, so a pin
        in it keeps its place. With the state folder in the tree the path is refused."""
        elsewhere = self.root.with_name("state")
        elsewhere.mkdir()
        closed = self.root / "closed"
        closed.mkdir()
        named = closed / "a.tex"
        closed.chmod(0)
        self.addCleanup(closed.chmod, 0o755)
        if os.access(closed, os.X_OK):
            self.skipTest("the account looks into every folder")
        self.assertEqual(tree_part(named, self.root, elsewhere), Path("closed/a.tex"))
        self.assertFalse(in_state_folder(self.root, elsewhere)(named))
        self.assertIsNone(tree_part(named, self.root, self.state))

    def test_a_dot_name_behind_a_character_some_disks_leave_out_is_a_dot_name(self):
        """HFS+ opens .git for a name that starts with a zero-width character or a byte order mark, too."""
        for unseen in ("\u200c", "\u200f", "\u202a", "\u206a", "\ufeff", "\u200d\ufeff"):
            for hidden in (unseen + ".git/config", "sections/" + unseen + ".env"):
                with self.subTest(hidden=ascii(hidden)):
                    self.assertIsNone(tree_part(self.root / hidden, self.root, self.state))
        self.assertEqual(tree_part(self.root / "a\u200c.tex", self.root, self.state), Path("a\u200c.tex"))


class StateFolderMountedIntoTheTree(unittest.TestCase):
    """Linux can mount the state folder a second time, inside the manuscript. The tree leaves it out there as well."""

    def setUp(self):
        """A manuscript ms, a state folder beside it, and the folder in ms it is mounted on."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.root, self.state = self.top / "ms", self.top / "state"
        self.at = self.root / "a b" / "st"
        for folder in (self.at, self.state):
            folder.mkdir(parents=True)
        (self.state / "people.json").write_text("{}\n", encoding="utf-8")
        (self.root / "main.tex").write_text("text\n", encoding="utf-8")

    @contextlib.contextmanager
    def mounted(self, source: Path, *places: Path):
        """What the system answers with source mounted on each of places: source's files stand there, and the table names
        the place with a space as an octal escape. (A mount of the test's own needs rights a test run does not have.)"""
        real, table = os.lstat, self.top / "mountinfo"
        row = "36 22 8:1 %s %s rw,relatime - ext4 /dev/sda1 rw"
        rows = [row % (source, str(at).replace(" ", "\\040")) for at in places]
        table.write_text("\n".join(["22 1 8:1 / / rw - ext4 /dev/sda1 rw", *rows, ""]), encoding="utf-8")

        def lstat(path, *args, **kwargs):
            """lstat of the mounted folder for a path in it."""
            named = Path(os.fsdecode(path))
            at = next((at for at in places if named.is_relative_to(at)), None)
            return real(path if at is None else source / named.relative_to(at), *args, **kwargs)

        with mock.patch.object(files, "MOUNT_TABLE", table), mock.patch.object(os, "lstat", lstat):
            yield

    def test_a_file_of_the_mounted_state_folder_is_refused(self):
        """Its path below the root is no path of the tree, and the manuscript's own file still is."""
        with self.mounted(self.state, self.at):
            for named in (self.at, self.at / "people.json", self.at / "gone.json"):
                self.assertIsNone(tree_part(named, self.root, self.state), named)
                self.assertIsInstance(file_in_tree(str(named), self.root, self.state), OutsideTree)
                self.assertTrue(in_state_folder(self.root, self.state)(named), named)
            self.assertEqual(tree_part(self.root / "main.tex", self.root, self.state), Path("main.tex"))
            self.assertFalse(in_state_folder(self.root, self.state)(self.root / "main.tex"))

    def test_a_copy_is_told_where_it_is_mounted(self):
        """By name, for what leaves the folder out by name - when the folder above it is what is mounted, too."""
        with self.mounted(self.state, self.at):
            self.assertEqual(state_in_source(self.root, self.state), (("a b", "st"),))
        with self.mounted(self.top, self.at):
            self.assertEqual(state_in_source(self.root, self.state), (("a b", "st", "state"),))

    def test_a_copy_is_told_every_place_the_folder_stands(self):
        """Mounted twice, or in the manuscript already and mounted there once more: each place holds its files."""
        second = self.root / "again"
        second.mkdir()
        with self.mounted(self.state, self.at, second):
            self.assertEqual(state_in_source(self.root, self.state), (("a b", "st"), ("again",)))
        inside = self.root / "limn-state"
        inside.mkdir()
        with self.mounted(inside, self.at):
            self.assertEqual(state_in_source(self.root, inside), (("limn-state",), ("a b", "st")))

    def test_another_folder_mounted_in_the_tree_takes_nothing_from_it(self):
        """What is mounted is not the state folder, or it is mounted beside the manuscript."""
        other = self.top / "other"
        other.mkdir()
        for source, at in ((other, self.at), (self.state, self.top / "ms2")):
            with self.subTest(at=at.name), self.mounted(source, at):
                self.assertEqual(state_in_source(self.root, self.state), ())
                self.assertEqual(tree_part(self.at / "a.tex", self.root, self.state), Path("a b/st/a.tex"))


class BoundsComeFromTheirFactory(unittest.TestCase):
    """Bounds are made by tree_bounds alone, so the folders in them are always ones it resolved."""

    def test_direct_construction_is_refused(self):
        """Calling the class raises: bounds naming folders nobody resolved cannot be made by mistake."""
        with self.assertRaises(TypeError):
            TreeBounds()

    def test_only_the_platform_module_constructs_bounds(self):
        """No module but limn.platform.files calls TreeBounds or builds one around its constructor: a source guard,
        as for ManuscriptFile, since Python cannot seal the class."""
        root = Path(__file__).resolve().parents[2]
        for path in root.rglob("*.py"):
            if path.name.startswith("test_") or path == root / "platform" / "files.py":
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call):
                    continue
                self.assertFalse(
                    isinstance(node.func, ast.Name) and node.func.id == "TreeBounds",
                    "%s:%d: use tree_bounds" % (path, node.lineno),
                )
                if isinstance(node.func, ast.Attribute) and node.func.attr in {"__new__", "__setattr__"}:
                    self.assertFalse(
                        any(isinstance(arg, ast.Name) and arg.id == "TreeBounds" for arg in node.args),
                        "%s:%d: do not bypass tree_bounds" % (path, node.lineno),
                    )


if __name__ == "__main__":
    unittest.main()


class ASettledFolder(unittest.TestCase):
    """The manuscript of a home's paper stays where it is (hold_root): a link in its place, or on the way to it, is not
    followed by any reading below it nor by git."""

    def setUp(self) -> None:
        """Two papers in one folder, each a repository with a file of the same name; the first is settled."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.top = Path(folder.name).resolve()
        for name in ("mine", "hidden"):
            part = self.top / name / "paper"
            part.mkdir(parents=True)
            (part / "main.tex").write_text(name)
            run_git(["init", "-q"], part, 30)
        self.root = self.top / "mine" / "paper"
        held = mock.patch.object(files, "_held_roots", set[Path]())
        held.start()
        self.addCleanup(held.stop)

    def readings(self) -> list[object]:
        """What each way to read the folder gives; an error by its kind."""
        said: list[object] = [files.read_below(self.root, "main.tex", 100)]
        ways: list[Callable[[], object]] = [
            lambda: files.stat_below(self.root, self.root / "main.tex").st_size,
            lambda: run_git(["rev-parse", "--is-inside-work-tree"], self.root, 30).stdout,
        ]
        for way in ways:
            try:
                said.append(way())
            except OSError:
                said.append(None)
        return said

    def test_a_link_in_its_place_or_above_it_is_followed_by_nothing(self) -> None:
        """Before it came and after it went everything is read. A folder that is not settled is read through a link."""
        mine, hidden = [b"mine", 4, "true\n"], [b"hidden", 6, "true\n"]
        for name in ("mine/paper", "mine"):
            place = self.top / name
            target = self.top / name.replace("mine", "hidden")
            for settled in (False, True):
                with self.subTest(name=name, settled=settled):
                    files._held_roots.clear()
                    if settled:
                        files.hold_root(self.root)
                    self.assertEqual(self.readings(), mine)
                    place.rename(self.top / "aside")
                    place.symlink_to(target)
                    self.assertEqual(self.readings(), [None] * 3 if settled else hidden)
                    place.unlink()
                    (self.top / "aside").rename(place)
                    self.assertEqual(self.readings(), mine)
