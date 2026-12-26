"""The build's first step copies the manuscript into the build folder; a failed copy must stop the build.

Compiling an incomplete or stale copy would publish a PDF that no longer matches the manuscript while
reporting success, so a copy failure has to end the build before latexmk runs.

Run: uv run pytest -q src/limn/builds/tests/test_build_copy.py
"""

import contextlib
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from limn.builds import latex_build, manuscript_copy_service
from limn.builds.answer import build_failure_log
from limn.builds.values import CopyFailed
from limn.platform import files as files_module

from helpers import Base, ps, set_config
from helpers_folder_names import another_name

# run_logged's result if latexmk ran and produced nothing - keeps a regressed build on the assertion path.
NO_PDF = (1, "", False)

FAILING_RSYNC = """#!/bin/sh
echo "rsync: [sender] send_files failed to open \\"main.tex\\": Permission denied (13)" >&2
echo "rsync error: some files/attrs were not transferred (code 23)" >&2
exit 23
"""


class ManuscriptCopy(Base):
    """What compile_tex does when copying the manuscript into the build folder goes wrong."""

    def setUp(self):
        """Put an rsync on PATH that fails the way a partial transfer does (exit 23)."""
        super().setUp()
        self.bin = tempfile.TemporaryDirectory()
        rsync = Path(self.bin.name) / "rsync"
        rsync.write_text(FAILING_RSYNC, encoding="utf-8")
        rsync.chmod(0o755)
        path = self.bin.name + os.pathsep + os.environ.get("PATH", "")
        env = mock.patch.dict(os.environ, {"PATH": path})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        """Remove the fake rsync."""
        self.bin.cleanup()
        super().tearDown()

    def test_build_stops_before_latexmk_when_rsync_fails(self):
        """A non-zero rsync exit fails the build with the copy error and never compiles the partial copy."""
        with mock.patch.object(latex_build, "run_logged", return_value=NO_PDF) as compile_step:
            res = ps.APP.build_requests.compile(ps.APP.docs[0])
        compile_step.assert_not_called()
        self.assertIsInstance(res, CopyFailed)
        log = build_failure_log(res)
        self.assertTrue(log.startswith("원고 사본을 만들지 못했습니다"), log)

    def test_copy_error_names_the_rsync_exit_and_its_last_message(self):
        """The build log shows why the copy failed so the owner can fix permissions or disk space."""
        with mock.patch.object(latex_build, "run_logged", return_value=NO_PDF):
            res = ps.APP.build_requests.compile(ps.APP.docs[0])
        self.assertIsInstance(res, CopyFailed)
        self.assertIn("23", res.error)
        self.assertIn('failed to open "main.tex": Permission denied', build_failure_log(res))
        self.assertIn("some files/attrs were not transferred", build_failure_log(res))

    def test_a_copy_past_its_time_says_the_limit_and_what_to_do(self):
        """A folder with too much beside the manuscript: the log names the seconds and the files to move away, not the
        command line of rsync."""
        (Path(self.bin.name) / "rsync").write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
        with mock.patch.object(manuscript_copy_service, "COPY_TIMEOUT_S", 1):
            res = ps.APP.build_requests.compile(ps.APP.docs[0])
        self.assertIsInstance(res, CopyFailed)
        log = build_failure_log(res)
        self.assertIn("1초 안에 끝나지 않았습니다", log)
        self.assertIn("원고 폴더 밖으로", log)
        self.assertNotIn("--checksum", log)


class VanishingFiles(unittest.TestCase):
    """Files that are gone when the copy reaches them: an editor saves, or a person's own git tidies .git up."""

    def setUp(self):
        """A manuscript of two files and a .git folder, and a build folder with a file the manuscript no longer has."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.src, self.dest = self.root / "원고", self.root / "build"
        for name in ("main.tex", "part.tex", ".git/config", ".git/objects/ab"):
            (self.src / name).parent.mkdir(parents=True, exist_ok=True)
            (self.src / name).write_text(name, encoding="utf-8")
        self.dest.mkdir()
        (self.dest / "removed.tex").write_text("old", encoding="utf-8")

    def copy(self, vanish: str, times: int) -> str | None:
        """copy_manuscript with a real rsync that meets, in its first passes, the file vanish listed and gone; what the
        copy failed with."""
        real = shutil.which("rsync")
        if real is None:
            self.skipTest("rsync not available")
        count, fake = self.root / "count", self.root / "rsync"
        fake.write_text(
            "#!/bin/sh\n"
            'echo pass >> "%s"\n'
            'if [ "$(wc -l < "%s")" -gt %d ]; then exec "%s" "$@"; fi\n'
            '"%s" --exclude "/%s" "$@"\n'
            """echo 'file has vanished: "%s"' >&2\n"""
            "echo 'rsync warning: some files vanished before they could be transferred (code 24)' >&2\nexit 24\n"
            % (count, count, times, real, real, vanish, self.src / vanish),
            encoding="utf-8",
        )
        fake.chmod(0o755)
        with mock.patch.object(shutil, "which", return_value=str(fake)):
            return self.failure()

    def failure(self) -> str | None:
        """What copy_manuscript fails with, or None."""
        try:
            manuscript_copy_service.copy_manuscript(self.src, self.dest, self.root / "state")
        except manuscript_copy_service.ManuscriptCopyError as e:
            return str(e)
        return None

    def test_a_file_saved_during_the_copy_is_copied_as_it_was_saved(self):
        """An editor replaced part.tex between the listing and the copy: the copy has the new file, and none that the
        manuscript no longer has."""
        self.assertIsNone(self.copy("part.tex", 1))
        self.assertEqual(tree(self.dest), tree(self.src))

    def test_a_repository_tidied_all_the_time_does_not_stop_the_build(self):
        """Files of .git vanish in every pass: the manuscript is whole, so the copy stands."""
        self.assertIsNone(self.copy(".git/objects/ab", 99))
        self.assertEqual(tree(self.dest), tree(self.src) - {".git/objects/ab"})

    def test_a_manuscript_file_that_goes_on_vanishing_fails_the_copy(self):
        """No pass had part.tex: a build without it would show a manuscript nobody wrote."""
        self.assertIn("part.tex", self.copy("part.tex", 99) or "")

    def test_the_copy_without_rsync_is_made_again_too(self):
        """A file listed and then gone, with the fallback; a link that leads nowhere still fails the copy."""
        real = manuscript_copy_service._copy_ignore

        def saving(*args):
            """The real rule of what is left out, with an editor that deletes part.tex once the folder is listed and
            puts it back before the next pass."""
            if not (self.src / "part.tex").exists():
                (self.src / "part.tex").write_text("saved", encoding="utf-8")
                return real(*args)
            rule = real(*args)

            def left_out(folder, names):
                """Delete the file after the listing."""
                (self.src / "part.tex").unlink(missing_ok=True)
                return rule(folder, names)

            return left_out

        with mock.patch.object(shutil, "which", return_value=None):
            with mock.patch.object(manuscript_copy_service, "_copy_ignore", side_effect=saving):
                self.assertIsNone(self.failure())
            self.assertEqual((self.dest / "part.tex").read_text(encoding="utf-8"), "saved")
            (self.src / "nowhere.tex").symlink_to("gone.tex")
            self.assertIn("nowhere.tex", self.failure() or "")


def tree(root: Path) -> set[str]:
    """Every file under root as a POSIX path relative to it."""
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


class StateFolderCopy(unittest.TestCase):
    """copy_manuscript leaves out the state folder when --state-dir puts it inside the copied folder: people.json,
    tokens.json and the logs are not manuscript, and the build folder usually lies in it (the copy would nest itself
    one level deeper on every build). Each case runs with rsync and with the copytree fallback."""

    def setUp(self):
        """A manuscript with main.tex and a same-named folder deeper down (sub/limn-state/keep.tex), which is
        manuscript and must be copied."""
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name).resolve() / "ms"
        (self.src / "sub" / "limn-state").mkdir(parents=True)
        (self.src / "main.tex").write_text("x\n", encoding="utf-8")
        (self.src / "sub" / "limn-state" / "keep.tex").write_text("k\n", encoding="utf-8")

    def tearDown(self):
        """Remove the manuscript."""
        self.tmp.cleanup()

    def state_at(self, rel: str) -> Path:
        """A state folder at src/rel holding people.json, tokens.json and audit.jsonl."""
        state = self.src / rel
        state.mkdir(parents=True)
        for name in ("people.json", "tokens.json", "audit.jsonl"):
            (state / name).write_text("{}\n", encoding="utf-8")
        return state

    def copies(self, state: Path, dest: Path):
        """Copy twice into dest with rsync (when installed) and then without it -> [(how, files in dest)]."""
        out = []
        ways = [("copytree", None)]
        if shutil.which("rsync"):
            ways.insert(0, ("rsync", shutil.which("rsync")))
        for how, rsync in ways:
            shutil.rmtree(dest, ignore_errors=True)
            dest.mkdir(parents=True)
            with mock.patch.object(shutil, "which", return_value=rsync):
                manuscript_copy_service.copy_manuscript(self.src, dest, state)
                manuscript_copy_service.copy_manuscript(self.src, dest, state)
            out.append((how, tree(dest)))
        return out

    def test_the_state_folder_and_the_build_folder_in_it_are_not_copied(self):
        """State at <ms>/limn-state with the build folder inside it: the copy holds the manuscript (the deeper
        same-named folder included) and nothing of the state folder, however often it runs."""
        state = self.state_at("limn-state")
        for how, files in self.copies(state, state / "build"):
            self.assertEqual(files, {"main.tex", "sub/limn-state/keep.tex"}, how)

    def test_a_state_folder_given_under_another_name_is_not_copied(self):
        """--state-dir spelled as the disk opens the folder but not as its parent lists it: the copy meets the listed
        name, and leaves that folder out."""
        state = self.state_at("limn-state")
        with another_name(state, "Limn-State", listed=False) as other:
            for how, files in self.copies(other, Path(self.tmp.name) / "build"):
                self.assertEqual(files, {"main.tex", "sub/limn-state/keep.tex"}, how)

    def test_a_nested_state_folder_whose_name_has_pattern_characters_is_not_copied(self):
        """State at <ms>/sub/st[a]te*? - rsync must read the name literally: that folder is left out, and sub/state-x,
        which the name read as a pattern would match, is copied."""
        state = self.state_at("sub/st[a]te*?")
        (self.src / "sub" / "state-x").mkdir()
        (self.src / "sub" / "state-x" / "b.tex").write_text("b\n", encoding="utf-8")
        for how, files in self.copies(state, Path(self.tmp.name) / "build"):
            self.assertEqual(files, {"main.tex", "sub/limn-state/keep.tex", "sub/state-x/b.tex"}, how)

    def test_a_link_into_the_state_folder_copies_none_of_it(self):
        """A linked folder that leads into the state folder brings none of its files into the copy (rsync copies the
        link itself; the fallback follows links, so it must skip the folder's contents)."""
        state = self.state_at("limn-state")
        (self.src / "figs").symlink_to(state, target_is_directory=True)
        for how, files in self.copies(state, Path(self.tmp.name) / "build"):
            self.assertFalse({f for f in files if f.endswith((".json", ".jsonl"))}, how)
            self.assertIn("main.tex", files, how)

    def test_a_link_that_spells_the_way_into_the_state_folder_otherwise_copies_none_of_it(self):
        """A link names the folder, or a file of it, as it was typed; the disk opens the state folder all the same. The
        fallback copies what a link leads to, so none of these may bring a file of the state folder."""
        state = self.state_at("limn-state")
        with another_name(state, "Limn-State", listed=False) as folder, another_name(self.src, "MS", False) as root:
            for name, target in (
                ("figs", folder),
                ("far", root / "limn-state"),
                ("one.json", folder / "people.json"),
                ("two.json", state / "people.json"),
            ):
                with self.subTest(link=name):
                    (self.src / name).symlink_to(target)
                    with mock.patch.object(shutil, "which", return_value=None):
                        dest = Path(self.tmp.name) / name
                        manuscript_copy_service.copy_manuscript(self.src, dest, state)
                    self.assertEqual(tree(dest), {"main.tex", "sub/limn-state/keep.tex"})
                    (self.src / name).unlink()

    def test_a_link_out_of_the_document_folder_into_the_state_folder_copies_none_of_it(self):
        """A document in a sub-folder of the manuscript, and a state folder beside it or outside the manuscript: the
        state folder is not in the copied folder, but links of the document lead there."""
        for state in (self.state_at("limn-state"), self.state_at("../state")):
            with self.subTest(state=state.name):
                paper = Path(tempfile.mkdtemp(dir=self.src))
                (paper / "main.tex").write_text("x\n", encoding="utf-8")
                (paper / "figs").symlink_to(state)
                (paper / "t.json").symlink_to(state / "tokens.json")
                dest = Path(self.tmp.name) / ("build-" + state.name)
                with mock.patch.object(shutil, "which", return_value=None):
                    manuscript_copy_service.copy_manuscript(paper, dest, state)
                self.assertEqual(tree(dest), {"main.tex"})

    def test_a_state_folder_that_holds_the_manuscript_takes_nothing_from_the_copy(self):
        """--state-dir may be a folder above the manuscript; the manuscript's files are copied all the same."""
        for how, files in self.copies(self.src.parent, Path(self.tmp.name) / "build"):
            self.assertEqual(files, {"main.tex", "sub/limn-state/keep.tex"}, how)

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_file_the_system_does_not_answer_for_stops_the_copy(self):
        """A manuscript folder that lists its files but does not let them be looked at: the copy fails, and never ends
        without them, wherever the state folder stands."""
        closed = self.src / "sub" / "limn-state"
        states = (self.state_at("limn-state"), self.state_at("../state"))
        closed.chmod(0o444)
        try:
            for state in states:
                with (
                    self.subTest(state=str(state.relative_to(self.src.parent))),
                    mock.patch.object(shutil, "which", return_value=None),
                    self.assertRaises(manuscript_copy_service.ManuscriptCopyError),
                ):
                    manuscript_copy_service.copy_manuscript(self.src, Path(self.tmp.name) / "build", state)
        finally:
            closed.chmod(0o755)

    def test_a_state_folder_the_system_does_not_answer_for_is_not_copied(self):
        """The system refuses to say which folder stands there: the copy with rsync leaves out the name the run gave, and
        the copy that follows links stops instead of guessing."""
        state = self.state_at("limn-state")
        with mock.patch.object(files_module, "_standing_at", side_effect=PermissionError(13, "denied")):
            self.assertEqual(files_module.state_in_source(self.src, state), (("limn-state",),))
            self.assertEqual(files_module.state_in_source(self.src, self.src.with_name("state")), ())
            with (
                mock.patch.object(shutil, "which", return_value=None),
                self.assertRaises(manuscript_copy_service.ManuscriptCopyError),
            ):
                manuscript_copy_service.copy_manuscript(self.src, Path(self.tmp.name) / "build", state)

    def test_a_state_folder_outside_the_manuscript_changes_nothing(self):
        """With the state folder elsewhere (the default), a folder named like it inside the manuscript is copied."""
        state = Path(self.tmp.name) / "state"
        state.mkdir()
        (self.src / "limn-state").mkdir()
        (self.src / "limn-state" / "a.tex").write_text("a\n", encoding="utf-8")
        for how, files in self.copies(state, state / "build"):
            self.assertEqual(files, {"main.tex", "limn-state/a.tex", "sub/limn-state/keep.tex"}, how)


class LinkedSourceCopy(unittest.TestCase):
    """The build runs in a copy, so that it never writes into the author's folders. A manuscript may hold relative links to
    files and folders beside it (sections -> ../shared)."""

    def test_nothing_is_written_through_a_relative_link_that_leaves_the_manuscript(self):
        """\\include{sections/intro} writes sections/intro.aux next to the file it reads, a converted figure lands next to
        its .eps, and TeX may open any file to write: none of it reaches a file or folder of the author's, also when the
        link leads back into the manuscript."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve() / "repo"
            for name in ("shared/intro.tex", "paper/main.tex", "paper/real/one.tex", "refs.bib"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(name, encoding="utf-8")
            (repo / "paper" / "sections").symlink_to("../shared", target_is_directory=True)
            (repo / "paper" / "back").symlink_to("../paper/real", target_is_directory=True)
            (repo / "paper" / "refs.bib").symlink_to("../refs.bib")
            for how, rsync in (("rsync", shutil.which("rsync")), ("copytree", None)):
                if how == "rsync" and rsync is None:
                    continue
                dest = Path(tmp) / how / "deeper" / "build"
                dest.mkdir(parents=True)
                before = {name: (repo / name).read_text(encoding="utf-8") for name in tree(repo)}
                with self.subTest(how=how), mock.patch.object(shutil, "which", return_value=rsync):
                    manuscript_copy_service.copy_manuscript(repo / "paper", dest, Path(tmp) / "state")
                    for name in ("sections/intro.aux", "sections/intro.tex", "back/one.aux", "refs.bib"):
                        with contextlib.suppress(FileNotFoundError):
                            (dest / name).write_text("written by the build", encoding="utf-8")
                    self.assertEqual({n: (repo / n).read_text(encoding="utf-8") for n in tree(repo)}, before)

    def test_the_copy_of_a_read_only_manuscript_can_be_written_and_made_again(self):
        """LaTeX writes beside its sources and BibTeX over a committed .bbl, so the folders and files of the copy are this
        account's to write whatever the manuscript's allow, and the next copy takes out what the manuscript no longer
        has. The manuscript's own modes stay, those of a file that a link leads to as well."""
        for how, rsync in (("rsync", shutil.which("rsync")), ("copytree", None)):
            if how == "rsync" and rsync is None:
                continue
            with tempfile.TemporaryDirectory() as tmp, self.subTest(how=how):
                paper, dest = Path(tmp).resolve() / "paper", Path(tmp) / "state" / "build"
                (paper / "parts").mkdir(parents=True)
                dest.mkdir(parents=True)
                for name in ("main.tex", "main.bbl", "parts/one.tex", "parts/two.tex"):
                    (paper / name).write_text(name, encoding="utf-8")
                    (paper / name).chmod(0o444)
                (paper / "alias.tex").symlink_to("main.tex")
                (paper / "same.tex").symlink_to(paper / "main.tex")
                with mock.patch.object(shutil, "which", return_value=rsync):
                    for left in (["one.tex", "two.tex"], ["one.tex"]):
                        paper.chmod(0o555)
                        (paper / "parts").chmod(0o555)
                        manuscript_copy_service.copy_manuscript(paper, dest, Path(tmp) / "state")
                        self.assertEqual((paper / "parts").stat().st_mode & 0o777, 0o555)
                        self.assertEqual(sorted(p.name for p in (dest / "parts").iterdir()), left)
                        self.assertEqual((paper / "main.tex").stat().st_mode & 0o777, 0o444)
                        for name in ("main.aux", "main.bbl"):
                            (dest / name).write_text("written by the build", encoding="utf-8")
                        (dest / "parts" / "one.aux").write_text("written by the build", encoding="utf-8")
                        paper.chmod(0o755)
                        (paper / "parts").chmod(0o755)
                        (paper / "parts" / "two.tex").unlink(missing_ok=True)

    def test_a_read_only_manuscript_is_copied_again_when_a_file_vanished_meanwhile(self):
        """The first pass breaks off with folders as closed as the manuscript's; the next one takes them out all the same."""
        with tempfile.TemporaryDirectory() as tmp:
            paper, dest = Path(tmp).resolve() / "paper", Path(tmp) / "state" / "build"
            (paper / "parts").mkdir(parents=True)
            dest.mkdir(parents=True)
            (paper / "parts" / "one.tex").write_text("one", encoding="utf-8")
            (paper / "parts").chmod(0o555)
            passes: list[Path] = []
            whole = shutil.copytree

            def copytree(src: Path, *rest: object, **options: object) -> object:
                """shutil.copytree, which calls itself for each folder; its first pass says of one file that it is gone."""
                done = whole(src, *rest, **options)
                if src == paper:
                    passes.append(src)
                if src == paper and len(passes) == 1:
                    error = (str(paper / "gone.tex"), str(dest / "gone.tex"), "[Errno 2] No such file or directory")
                    raise shutil.Error([error])
                return done

            with mock.patch.object(shutil, "which", return_value=None), mock.patch.object(shutil, "copytree", copytree):
                try:
                    manuscript_copy_service.copy_manuscript(paper, dest, Path(tmp) / "state")
                finally:
                    for folder in (paper / "parts", dest / "parts"):
                        folder.chmod(0o755)
            self.assertEqual(len(passes), 2)
            self.assertEqual((dest / "parts" / "one.tex").read_text(encoding="utf-8"), "one")

    def test_a_link_inside_the_manuscript_stays_a_link_with_and_without_rsync(self):
        """A file read by two names is one file in the copy too, so a place on its page is found by either name. A folder's
        link to the folder it stands in is no endless copy. What a link outside leads to is still copied without rsync."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp).resolve() / "repo"
            paper = repo / "paper"
            for name in ("shared/intro.tex", "paper/body.tex", "paper/parts/one.tex", "paper/diff/old.tex"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(name, encoding="utf-8")
            inside = {"alias.tex": "body.tex", "parts/up.tex": "../body.tex", "same": "parts", "parts/loop": "../parts"}
            others = {
                "old.tex": "diff/old.tex",
                "outside.tex": "../shared/intro.tex",
                "whole.tex": str(paper / "body.tex"),
            }
            for name, text in (inside | others).items():
                (paper / name).symlink_to(text)
            for how, rsync in (("rsync", shutil.which("rsync")), ("copytree", None)):
                if how == "rsync" and rsync is None:
                    continue
                dest = Path(tmp) / how / "build"
                dest.mkdir(parents=True)
                with self.subTest(how=how), mock.patch.object(shutil, "which", return_value=rsync):
                    for _ in range(2):
                        manuscript_copy_service.copy_manuscript(paper, dest, Path(tmp) / "state")
                        self.assertEqual({name: os.readlink(dest / name) for name in inside}, inside)
                    if how == "copytree":
                        for name in others:
                            self.assertFalse((dest / name).is_symlink(), name)
                            self.assertEqual((dest / name).read_text(), (paper / name).read_text())


class StateFolderBuild(Base):
    """compile_tex hands the run's state folder to the copy: a build of an instance whose --state-dir lies inside the
    manuscript never copies it."""

    def test_a_build_leaves_the_state_folder_out_of_its_copy(self):
        """With C.state = <ms>/limn-state (people.json in it), the build copy holds main.tex and no state file."""
        set_config(state=self.src / "limn-state")
        ps.APP.C.state.mkdir()
        (ps.APP.C.state / "people.json").write_text("{}\n", encoding="utf-8")
        with mock.patch.object(latex_build, "run_logged", return_value=NO_PDF):
            ps.APP.build_requests.compile(ps.APP.docs[0])
        files = tree(ps.APP.docs[0].build)
        self.assertIn("main.tex", files)
        self.assertFalse([f for f in files if "people.json" in f or f.startswith("limn-state")], files)


if __name__ == "__main__":
    unittest.main()
