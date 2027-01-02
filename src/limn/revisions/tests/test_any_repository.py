"""The changes view on repositories that are not the usual one: other object names, a history git cannot read, a history
that is not all here, and a long one.

Every case makes its own small Git repository and asks the routes, as the viewer does.

Run: uv run pytest -q src/limn/revisions/tests/test_any_repository.py
"""

import contextlib
import resource
import shutil
import subprocess
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

from limn.platform import files
from limn.platform.git import git as ask_git, run_git
from limn.revisions import comparison, comparison_spec, git_service, pathspec_service, window_service

from helpers import ps
from helpers_access import AccessBase


class AnyRepository(AccessBase):
    """A manuscript folder in which each test makes the repository it is about."""

    def setUp(self):
        """No repository yet."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")

    def git(self, *args: str, cwd: Path | None = None) -> str:
        """Run a fixture git command, in the manuscript folder unless told otherwise; its stdout, stripped."""
        done = subprocess.run(["git", *args], cwd=cwd or self.src, capture_output=True, text=True, check=True)
        return done.stdout.strip()

    def init(self, *options: str) -> None:
        """Make the manuscript folder a repository whose objects stay loose, one file each."""
        self.git("init", "-q", "-b", "main", *options)
        for name, value in (("user.name", "Alice"), ("user.email", "alice@example.com"), ("gc.auto", "0")):
            self.git("config", name, value)

    def commits(self, count: int) -> list[str]:
        """Commit count versions of main.tex, each with one more line; the commits, newest first."""
        made: list[str] = []
        for number in range(count):
            self.main.write_text(self.main.read_text(encoding="utf-8") + "%% edit %d\n" % number, encoding="utf-8")
            self.git("add", "main.tex")
            self.git("commit", "-qm", "edit %d" % number)
            made.insert(0, self.git("rev-parse", "HEAD"))
        return made


class Sha256Names(AnyRepository):
    """A repository made with --object-format=sha256, whose commit ids have 64 digits."""

    def setUp(self):
        """Four commits; the first pin is closed with the second newest, by the first digits of its id."""
        super().setUp()
        try:
            self.init("--object-format=sha256")
        except subprocess.CalledProcessError:
            self.skipTest("this git has no SHA-256 repositories")
        self.ids = self.commits(4)

    def test_the_history_and_its_pages_name_the_commits(self):
        """The list has every commit with its parents, and a page goes on after one of them."""
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual((code, listed["available"]), (200, True))
        self.assertEqual([row["id"] for row in listed["revisions"]], self.ids)
        self.assertEqual([row["parents"] for row in listed["revisions"]], [[old] for old in self.ids[1:]] + [[]])
        code, page = self.call("GET", "/api/revisions?limit=1&before=" + self.ids[1])
        self.assertEqual((code, [row["id"] for row in page["revisions"]], page["more"]), (200, [self.ids[2]], True))
        code, refused = self.call("GET", "/api/revisions?before=" + self.ids[1][:-1])
        self.assertEqual((code, refused.get("reason")), (400, "bad_commit"))

    def test_a_commit_and_a_range_show_their_lines(self):
        """One commit's diff and the diff of two commits carry the lines each added."""
        code, one = self.call("GET", "/api/revision-diff?commit=" + self.ids[0])
        self.assertEqual(code, 200, one)
        self.assertIn("+% edit 3", one["diff"])
        self.assertNotIn("+% edit 2", one["diff"])
        code, both = self.call("GET", "/api/revision-diff?commit=%s&base=%s" % (self.ids[0], self.ids[2]))
        self.assertEqual((code, both.get("commits"), both.get("commit_ids")), (200, 2, self.ids[:2]), both)
        self.assertIn("+% edit 2", both["diff"])

    def test_a_pin_finds_its_commit_and_its_lines(self):
        """A close reference finds the commit by its first digits or by the whole id, and the pin owns the lines."""
        line = len(self.main.read_text(encoding="utf-8").splitlines())
        for ref in (self.ids[0][:9], self.ids[0]):
            pin = self.add(lo=line, hi=line, note="n")
            code, closed = self.call("POST", "/api/pins/%d/close" % pin, {"reply": "done", "ref": ref})
            self.assertEqual(code, 200, closed)
            code, shown = self.call("GET", "/api/revision-diff?pin=%d" % pin)
            self.assertEqual((code, shown.get("id")), (200, self.ids[0]), shown)
            self.assertNotEqual(shown["scope"]["source"], "none", shown)

    def test_a_comparison_pdf_has_its_two_sides(self):
        """The comparison of a commit names its first parent as the old side."""
        spec = comparison_spec.revision_spec(ps.APP.docs[0], self.ids[1], None, ps.APP.revision_context())
        self.assertIsInstance(spec, comparison.RevisionSpec)
        self.assertEqual((spec.base, spec.head), (self.ids[2], self.ids[1]))


class HistoryGitDoesNotList(AnyRepository):
    """A repository whose history git cannot list says so, and never that the manuscript has no commits."""

    def setUp(self):
        """Six commits, each object in its own file."""
        super().setUp()
        self.init()
        self.ids = self.commits(6)

    def assert_unread(self, reason: str) -> None:
        """The list says that there is no history to show and why, and a commit asked for by name is refused as
        unreadable instead of being called none of the document's."""
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual((code, listed), (200, {"available": False, "revisions": [], "reason": reason}))
        code, paged = self.call("GET", "/api/revisions?limit=5")
        self.assertEqual((code, paged), (200, listed))
        code, refused = self.call("GET", "/api/revision-diff?commit=" + self.ids[0])
        self.assertEqual((code, refused.get("reason")), (404, "diff_unreadable"), refused)

    def drop(self, name: str, text: bytes | None = None) -> Callable[[], None]:
        """Take the object name out of the repository, or put text in its place; what puts it back."""
        whole = self.git("rev-parse", name)
        at = self.src / ".git" / "objects" / whole[:2] / whole[2:]
        held = at.read_bytes()
        at.unlink()
        if text is not None:
            at.write_bytes(text)

        def put_back() -> None:
            """The object as it was."""
            at.unlink(missing_ok=True)
            at.write_bytes(held)

        return put_back

    def clone(self, *options: str) -> None:
        """Make the repository a clone of what it was, with options, that has fetched nothing more."""
        origin = Path(self.tmp.name) / "origin.git"
        (self.src / ".git").rename(origin)
        self.git("config", "core.bare", "true", cwd=origin)
        self.git("config", "uploadpack.allowFilter", "true", cwd=origin)
        copy = Path(self.tmp.name) / "copy"
        self.git("clone", "-q", "--no-checkout", *options, "file://%s" % origin, str(copy), cwd=origin)
        (copy / ".git").rename(self.src / ".git")

    def test_a_missing_or_damaged_object(self):
        """An old commit that is gone, one whose file is garbage, a folder of one, and the newest commit left empty by a
        loss of power: git fails over each while it walks the history."""
        for name, text in (("HEAD~3", None), ("HEAD~4", b"garbage"), ("HEAD~2^{tree}", None), ("HEAD", b"")):
            with self.subTest(name=name):
                put_back = self.drop(name, text)
                self.assert_unread("history_unreadable")
                put_back()

    def test_a_branch_that_lost_its_commit(self):
        """A branch whose file was left empty names no commit, which is not a branch without a commit yet."""
        (self.src / ".git" / "refs" / "heads" / "main").write_bytes(b"")
        self.assert_unread("history_unreadable")

    def test_a_comparison_does_not_call_the_commit_foreign(self):
        """The comparison PDF's state answers that the changes cannot be read, not that the commit is no recent one."""
        self.drop("HEAD~3")
        code, refused = self.call("GET", "/api/revision-build?commit=" + self.ids[0])
        self.assertEqual((code, refused.get("reason")), (404, "diff_unreadable"), refused)

    def test_a_repository_git_does_not_open(self):
        """A broken configuration stops git before it looks at any commit, as a folder of another owner does."""
        (self.src / ".git" / "config").write_text("[core\n", encoding="utf-8")
        self.assert_unread("repository_unreadable")

    def test_a_partial_clone_without_its_folders(self):
        """A clone with --filter=tree:0 has the commits and not their folders, and a read fetches none."""
        self.clone("--filter=tree:0")
        self.assert_unread("history_not_fetched")

    def test_a_history_that_takes_too_long(self):
        """git out of time is no history without commits, and the answer is asked for again next time."""
        with mock.patch.object(window_service, "GIT_TIMEOUT", 0):
            self.assert_unread("history_timeout")
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual((code, len(listed["revisions"])), (200, 6))

    def test_a_shallow_clone_says_that_it_was_cut_off(self):
        """A clone with --depth lists what it has and says that older commits are not here, until they are fetched."""
        self.clone("--depth", "2")
        for query in ("", "?limit=3"):
            code, listed = self.call("GET", "/api/revisions" + query)
            self.assertEqual((code, [row["id"] for row in listed["revisions"]]), (200, self.ids[:2]))
            self.assertIs(listed.get("shallow"), True)
        self.git("fetch", "-q", "--unshallow")
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual((code, [row["id"] for row in listed["revisions"]]), (200, self.ids))
        self.assertNotIn("shallow", listed)

    def silent(self, *words: str) -> contextlib.AbstractContextManager[object]:
        """While this is entered, the history window's git fails when one of words is among its arguments."""

        def git(args: Sequence[str], *rest: object) -> tuple[int | None, str, str]:
            """git, which ends with an error at one of words."""
            return (128, "", "fatal: no answer") if set(words) & set(args) else ask_git(args, *rest)

        return mock.patch.object(window_service, "git", git)

    def refused(self, query: str, reason: str) -> None:
        """The diff that query asks for is 404 with reason."""
        code, refused = self.call("GET", "/api/revision-diff?" + query)
        self.assertEqual((code, refused.get("reason")), (404, reason), refused)

    def test_a_merge_whose_parent_is_gone_is_unreadable_and_comes_back(self):
        """Whether a commit is a merge the list leaves out is not known while its first parent cannot be read. That is
        not remembered: once the parent is back, the same request shows the merge."""
        self.git("checkout", "-q", "-b", "topic")
        self.commits(1)
        self.git("checkout", "-q", "main")
        self.git("commit", "-q", "--allow-empty", "-m", "nothing of the manuscript")
        self.git("merge", "-q", "--no-ff", "-m", "merge topic", "topic")
        merge = self.git("rev-parse", "HEAD")
        self.git("commit", "-q", "--allow-empty", "-m", "after the merge")
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual(code, 200)
        self.assertNotIn(merge, [row["id"] for row in listed["revisions"]])
        put_back = self.drop(merge + "^1")
        self.refused("commit=" + merge, "diff_unreadable")
        put_back()
        code, shown = self.call("GET", "/api/revision-diff?commit=" + merge)
        self.assertEqual((code, shown.get("id")), (200, merge), shown)

    def test_an_unknown_id_in_a_whole_history_is_still_not_recent(self):
        """git ends an id it never heard of as it ends a commit it cannot read; the history, read to its end without the
        id, tells that it is none of it. So it is for an object that is no commit."""
        for other in ("12345678" * 5, self.git("rev-parse", "HEAD^{tree}")):
            self.refused("commit=" + other, "commit_not_recent")
            self.refused("commit=%s&base=%s" % (self.ids[0], other), "commit_not_recent")

    def test_an_unknown_id_in_a_broken_history_is_unreadable(self):
        """With an old commit gone after the window was read, nobody can say that an unknown id is not of the history."""
        self.assertEqual(self.call("GET", "/api/revisions")[0], 200)
        self.drop("HEAD~4")
        for query in ("commit=%s&base=%s" % (self.ids[0], "12345678" * 5), "commit=" + "12345678" * 5):
            with self.subTest(query):
                self.refused(query, "diff_unreadable")

    def test_a_failed_shallow_check_is_not_remembered(self):
        """Commits of a clone that may have been cut off are not kept: after a fetch the list has every one."""
        self.clone("--depth", "2")
        with self.silent("--is-shallow-repository"):
            code, listed = self.call("GET", "/api/revisions")
            self.assertEqual((code, len(listed["revisions"])), (200, 2))
        self.git("fetch", "-q", "--unshallow")
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual((code, [row["id"] for row in listed["revisions"]]), (200, self.ids))

    def list_beside(self, *before: str, after: Sequence[str] = ()) -> int:
        """How many commits the list has when git fetch with the options before ends just before it is read, and one
        with the options after just behind it."""

        def log_rows(*asked: object) -> object:
            """The list, between the two fetches."""
            if before:
                self.git("fetch", "-q", *before)
            rows = listed_rows(*asked)
            if after:
                self.git("fetch", "-q", *after)
            return rows

        listed_rows = window_service._log_rows
        with mock.patch.object(window_service, "_log_rows", log_rows):
            code, listed = self.call("GET", "/api/revisions")
        self.assertEqual(code, 200)
        return len(listed["revisions"])

    def test_a_list_read_beside_a_fetch_is_not_remembered(self):
        """A fetch that completes a shallow clone just after the list was read, or cuts a whole one off just before it,
        leaves HEAD where it is. The clone was whole at one of the two looks, and the list is cut all the same."""
        self.clone("--depth", "2")
        self.assertEqual(self.list_beside(after=["--unshallow"]), 2)
        self.assertEqual(self.list_beside("--depth", "2"), 2)
        self.git("fetch", "-q", "--unshallow")
        code, listed = self.call("GET", "/api/revisions")
        self.assertEqual((code, [row["id"] for row in listed["revisions"]]), (200, self.ids))

    def test_a_packed_branch_whose_head_cannot_be_read_has_a_history(self):
        """A branch in packed-refs has no file of its own, and is still not a branch without a commit: when git fails
        over HEAD there, the history is unread and not empty. So it is when git cannot tell the branches either."""
        self.git("pack-refs", "--all")
        self.assertFalse((self.src / ".git" / "refs" / "heads" / "main").exists())
        for words in (("--verify",), ("--verify", "for-each-ref"), ("--verify", "symbolic-ref")):
            with self.subTest(words), self.silent(*words):
                self.assert_unread("history_unreadable")


class NothingToList(AnyRepository):
    """What has no history of the manuscript stays without a reason: nothing failed."""

    def test_no_repository_and_no_commit_and_no_commit_of_it(self):
        """A folder outside Git, one beside a .git that is no repository and a repository without a commit have no
        history; a repository whose commits hold nothing of the manuscript has an empty one."""
        none = {"available": False, "revisions": []}
        self.assertEqual(self.call("GET", "/api/revisions"), (200, none))
        (self.src / ".git").mkdir()
        self.assertEqual(self.call("GET", "/api/revisions"), (200, none))
        self.init()
        self.assertEqual(self.call("GET", "/api/revisions"), (200, none))
        self.git("commit", "-q", "--allow-empty", "-m", "nothing")
        self.assertEqual(self.call("GET", "/api/revisions"), (200, {"available": True, "revisions": []}))

    def test_an_empty_window_is_not_called_a_repository_without_commits(self):
        """HEAD was read and no commit holds the manuscript. When git then answers nothing more, whether the repository
        has commits is not known, and the answer says that the history was not read."""
        self.init()
        self.git("commit", "-q", "--allow-empty", "-m", "nothing")

        def only_head(args: Sequence[str], *rest: object) -> tuple[int | None, str, str]:
            """git, which runs out of time at all but the question for HEAD."""
            return ask_git(args, *rest) if "--verify" in args else (None, "", "")

        with mock.patch.object(window_service, "git", only_head):
            unread = {"available": False, "revisions": [], "reason": "history_unreadable"}
            self.assertEqual(self.call("GET", "/api/revisions"), (200, unread))
        self.assertEqual(self.call("GET", "/api/revisions"), (200, {"available": True, "revisions": []}))


TEX_FILES = ("tex", "bib", "sty", "cls", "bst")


def cpu_of(run: Callable[[], object]) -> float:
    """The least CPU time, in seconds, that the processes run starts take, of three runs."""

    def once() -> float:
        """One run."""
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        run()
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        return after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime

    return min(once() for _ in range(3))


class LongHistory(AnyRepository):
    """What a long history costs is git's walk over it, and Limn asks for as little of it as it can."""

    def setUp(self):
        """6,000 commits, of which every 200th edits main.tex and the others one of 100 files beside it."""
        super().setUp()
        self.init()
        made = []
        for number in range(6000):
            name, text = ("main.tex" if number % 200 == 0 else "notes/%d.txt" % (number % 100)), "line %d\n" % number
            head = "commit refs/heads/main\ncommitter A <alice@example.com> %d +0000\ndata 1\nc\n" % (10**9 + number)
            made.append(head + "M 100644 inline %s\ndata %d\n%s\n" % (name, len(text), text))
        subprocess.run(["git", "fast-import", "--quiet"], cwd=self.src, input="".join(made).encode(), check=True)
        self.git("reset", "-q", "--hard")

    def log(self, paths: Sequence[str]) -> list[str]:
        """The commits git's own log lists for paths."""
        return run_git(["log", "--topo-order", "--format=%H", "HEAD", "--", *paths], self.src, 60).stdout.split()

    def test_the_list_costs_half_of_a_pattern_for_each_depth(self):
        """The commits of the manuscript's files are those of a pattern for the folder and one for the folders below it,
        for half of the time git needs for these."""
        both = [":(glob)%s*.%s" % (below, ext) for ext in TEX_FILES for below in ("", "**/")]
        paths = pathspec_service.revision_scope(ps.APP.docs[0])[1]
        self.assertEqual(self.log(paths), self.log(both))
        self.assertLess(cpu_of(lambda: self.log(paths)), 0.7 * cpu_of(lambda: self.log(both)))

    def test_a_range_walks_the_history_once(self):
        """The diff of two far commits names and counts the commits between them in one walk."""
        ids = self.log(["main.tex"])
        window = window_service.revision_window(ps.APP.docs[0], windows=ps.APP.revision_context().windows)
        self.assertEqual([row["id"] for row in window[2]], ids)
        walk = cpu_of(lambda: self.log(window[1]))
        query = "/api/revision-diff?commit=%s&base=%s" % (ids[0], ids[-1])
        self.assertEqual(self.call("GET", query)[1]["commits"], len(ids) - 1)
        self.assertLess(cpu_of(lambda: self.call("GET", query)), 1.7 * walk)


class NamesOfFiles(AnyRepository):
    """Which files are the manuscript's does not depend on how git is asked for them."""

    def test_each_name_that_ends_as_a_manuscript_file(self):
        """Files in the folder and below it count, whatever is in their names; a folder's name, another ending, another
        letter case and a dot in front do not make one."""
        self.init()
        yes = ["a.tex", "b/c/d.bib", "p[1]/x*.sty", "한글/é.cls", ":q/y.tex", "sp ace/z.bst", "f.tex/g.tex"]
        no = ["f.tex/h.txt", "i.TEX", "j.texx", ".k.tex", ".l/m.tex", "b/.n/o.bib", "tex"]
        for name in yes + no:
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            (self.src / name).write_text("x\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-qm", "all")
        paths = pathspec_service.revision_scope(ps.APP.docs[0])[1]
        listed = run_git(["log", "--format=", "--name-only", "-z", "HEAD", "--", *paths], self.src, 10).stdout
        self.assertEqual(sorted(filter(None, listed.split("\0"))), sorted([*yes, "main.tex"]))


class ASettledFolder(AnyRepository):
    """The manuscript of a home's paper, whose place is settled at the start."""

    def test_what_git_read_through_a_link_in_a_settled_folder_is_dropped(self):
        """A pull put the link there while git ran: the history may be another paper's."""
        self.init()
        (head,) = self.commits(1)
        asked = (["rev-parse", "HEAD"], self.src, 30, 1000)
        place, aside = self.src, self.src.with_name("aside")
        with mock.patch.object(files, "_held_roots", {place.resolve()}):
            self.assertEqual(git_service.read_git(*asked), head.encode() + b"\n")
            place.rename(aside)
            place.symlink_to(aside)
            self.assertIsNone(git_service.read_git(*asked))
        self.assertEqual(git_service.read_git(*asked), head.encode() + b"\n")
        place.unlink()
        aside.rename(place)
