"""The build's first step copies the manuscript into the build folder; a failed copy must stop the build.

Compiling an incomplete or stale copy would publish a PDF that no longer matches the manuscript while
reporting success, so a copy failure has to end the build before latexmk runs.

Run: uv run pytest -q src/limn/builds/tests/test_build_copy.py
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from limn.builds import artifacts as build, engine as build_engine
from limn.builds.answer import build_failure_log
from limn.builds.artifacts import CopyFailed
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
        with mock.patch.object(build_engine, "run_logged", return_value=NO_PDF) as compile_step:
            res = ps.APP.build_requests.compile(ps.APP.docs[0])
        compile_step.assert_not_called()
        self.assertIsInstance(res, CopyFailed)
        log = build_failure_log(res)
        self.assertTrue(log.startswith("원고 사본을 만들지 못했습니다"), log)

    def test_copy_error_names_the_rsync_exit_and_its_last_message(self):
        """The build log shows why the copy failed so the owner can fix permissions or disk space."""
        with mock.patch.object(build_engine, "run_logged", return_value=NO_PDF):
            res = ps.APP.build_requests.compile(ps.APP.docs[0])
        self.assertIsInstance(res, CopyFailed)
        self.assertIn("23", res.error)
        self.assertIn("some files/attrs were not transferred", build_failure_log(res))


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
            with mock.patch.object(build.shutil, "which", return_value=rsync):
                build_engine.copy_manuscript(self.src, dest, state)
                build_engine.copy_manuscript(self.src, dest, state)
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
                    with mock.patch.object(build.shutil, "which", return_value=None):
                        dest = Path(self.tmp.name) / name
                        build_engine.copy_manuscript(self.src, dest, state)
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
                with mock.patch.object(build.shutil, "which", return_value=None):
                    build_engine.copy_manuscript(paper, dest, state)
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
                    mock.patch.object(build.shutil, "which", return_value=None),
                    self.assertRaises(build_engine.ManuscriptCopyError),
                ):
                    build_engine.copy_manuscript(self.src, Path(self.tmp.name) / "build", state)
        finally:
            closed.chmod(0o755)

    def test_a_state_folder_the_system_does_not_answer_for_is_not_copied(self):
        """The system refuses to say which folder stands there: the copy with rsync leaves out the name the run gave, and
        the copy that follows links stops instead of guessing."""
        state = self.state_at("limn-state")
        with mock.patch.object(files_module, "_standing_at", side_effect=PermissionError(13, "denied")):
            self.assertEqual(build.state_in_source(self.src, state), ("limn-state",))
            self.assertIsNone(build.state_in_source(self.src, self.src.with_name("state")))
            with (
                mock.patch.object(build.shutil, "which", return_value=None),
                self.assertRaises(build_engine.ManuscriptCopyError),
            ):
                build_engine.copy_manuscript(self.src, Path(self.tmp.name) / "build", state)

    def test_a_state_folder_outside_the_manuscript_changes_nothing(self):
        """With the state folder elsewhere (the default), a folder named like it inside the manuscript is copied."""
        state = Path(self.tmp.name) / "state"
        state.mkdir()
        (self.src / "limn-state").mkdir()
        (self.src / "limn-state" / "a.tex").write_text("a\n", encoding="utf-8")
        for how, files in self.copies(state, state / "build"):
            self.assertEqual(files, {"main.tex", "limn-state/a.tex", "sub/limn-state/keep.tex"}, how)


class LinkedSourceCopy(unittest.TestCase):
    """A manuscript may read shared files through symlinks (figs -> ../results/figs). The build folder lies elsewhere, so
    a relative link copied as it stands would lead nowhere there."""

    def setUp(self):
        """paper/ with a file, a folder and a chain linked relatively out of it, and a link that stays inside."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.src = self.top / "repo" / "paper"
        shared = self.top / "repo" / "results" / "figs"
        shared.mkdir(parents=True)
        (self.src / "sec").mkdir(parents=True)
        (self.src / "main.tex").write_text("x\n", encoding="utf-8")
        (self.top / "repo" / "refs.bib").write_text("shared bib\n", encoding="utf-8")
        (shared / "a.txt").write_text("figure\n", encoding="utf-8")
        (self.src / "sec" / "refs.bib").symlink_to("../../refs.bib")
        (self.src / "figs").symlink_to("../results/figs", target_is_directory=True)
        (self.src / "bib").symlink_to("sec/refs.bib")
        (self.src / "main-link.tex").symlink_to("main.tex")
        self.dest = self.top / "state" / "deeper" / "build"
        self.dest.mkdir(parents=True)

    def copy(self) -> None:
        """Run the build's copy."""
        build_engine.copy_manuscript(self.src, self.dest, self.top / "state")

    def test_a_relative_link_out_of_the_manuscript_leads_to_its_file_in_the_copy(self):
        """Every file the author's own latexmk reads through a link can be read in the copy too, at each copy."""
        for how, rsync in (("rsync", shutil.which("rsync")), ("copytree", None)):
            if how == "rsync" and rsync is None:
                continue
            with self.subTest(how=how), mock.patch.object(build.shutil, "which", return_value=rsync):
                for _ in range(2):
                    self.copy()
                    self.assertEqual((self.dest / "sec" / "refs.bib").read_text(encoding="utf-8"), "shared bib\n")
                    self.assertEqual((self.dest / "bib").read_text(encoding="utf-8"), "shared bib\n")
                    self.assertEqual((self.dest / "figs" / "a.txt").read_text(encoding="utf-8"), "figure\n")

    @unittest.skipUnless(shutil.which("rsync"), "only rsync keeps links")
    def test_a_link_inside_the_manuscript_leads_to_the_copied_file(self):
        """The build compiles its copy: a link between two manuscript files must not read the original behind it. A
        link to a file that is not there stays broken and does not stop the build."""
        (self.src / "gone.tex").symlink_to("../missing/gone.tex")
        self.copy()
        self.assertEqual((self.dest / "main-link.tex").resolve(), self.dest / "main.tex")
        self.assertFalse((self.dest / "gone.tex").exists())

    @unittest.skipUnless(shutil.which("rsync"), "only rsync keeps links")
    def test_a_relative_link_into_the_state_folder_leads_to_none_of_it(self):
        """The state folder (tokens.json, people.json) is never manuscript, wherever it stands: a link to it, to a file
        of it or to a link that ends there reads nothing in the copy, while the other links out still work."""
        inside = self.src / "limn-state"
        for state in (self.top / "state", inside):
            state.mkdir(exist_ok=True)
            (state / "tokens.json").write_text("{}\n", encoding="utf-8")
        (self.top / "repo" / "way").symlink_to("../state")
        (self.src / "folder").symlink_to("../../state")
        (self.src / "one.json").symlink_to("../../state/tokens.json")
        (self.src / "chain").symlink_to("../way")
        (self.src / "back").symlink_to("../paper/limn-state")
        for state, names in (
            (self.top / "state", ("folder/tokens.json", "one.json", "chain/tokens.json")),
            (inside, ("back/tokens.json",)),
        ):
            build_engine.copy_manuscript(self.src, self.dest, state)
            for name in names:
                with self.subTest(state=state.name, link=name):
                    self.assertTrue((self.src / name).exists())
                    self.assertFalse((self.dest / name).exists())
            self.assertEqual((self.dest / "figs" / "a.txt").read_text(encoding="utf-8"), "figure\n")


class StateFolderBuild(Base):
    """compile_tex hands the run's state folder to the copy: a build of an instance whose --state-dir lies inside the
    manuscript never copies it."""

    def test_a_build_leaves_the_state_folder_out_of_its_copy(self):
        """With C.state = <ms>/limn-state (people.json in it), the build copy holds main.tex and no state file."""
        set_config(state=self.src / "limn-state")
        ps.APP.C.state.mkdir()
        (ps.APP.C.state / "people.json").write_text("{}\n", encoding="utf-8")
        with mock.patch.object(build_engine, "run_logged", return_value=NO_PDF):
            ps.APP.build_requests.compile(ps.APP.docs[0])
        files = tree(ps.APP.docs[0].build)
        self.assertIn("main.tex", files)
        self.assertFalse([f for f in files if "people.json" in f or f.startswith("limn-state")], files)


if __name__ == "__main__":
    unittest.main()
