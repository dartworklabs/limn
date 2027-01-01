"""A build of a sealed run through the server: the copy it compiles, the command it does not run and the turn it waits for.

Run: uv run pytest -q src/limn/builds/tests/test_sealed_build.py
"""

import threading
import time
import unittest
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from limn.builds import assemble_builds, latex_build, mapped_build
from limn.builds.service import BuildRequests
from limn.builds.values import BuildAborted, CopyFailed, FinishedBuild
from limn.platform.build_turns import BuildTurns
from limn.runtime.documents import Doc

from helpers import Base, ps, req, split_resp

# run_logged's result when latexmk ran and produced nothing
NO_PDF = (1, "", False)


class SealedBuild(Base):
    """One LaTeX document of a run that the composition root assembled as sealed, or with turns to wait for."""

    def requests(self, **options: object) -> BuildRequests:
        """The build service of a run assembled with these options."""
        app = ps.APP
        built = assemble_builds(lambda: app.C, lambda: None, lambda: app.docs, lambda: "T", **options)
        return built.commands._requests

    def files(self) -> set[str]:
        """The names in the build copy of the document."""
        build = ps.APP.docs[0].build
        return {p.relative_to(build).as_posix() for p in build.rglob("*")}

    def test_only_a_sealed_run_compiles_a_sealed_copy(self):
        """The repository and a link out of the paper are in the ordinary copy and not in the sealed one."""
        (self.src / ".git").mkdir()
        (self.src / ".git" / "config").write_text("a token", encoding="utf-8")
        (self.src.parent / "other.tex").write_text("another paper", encoding="utf-8")
        (self.src / "other.tex").symlink_to("../other.tex")
        with mock.patch.object(latex_build, "run_logged", return_value=NO_PDF):
            self.requests().build_all(ps.APP.docs[0])
            self.assertLessEqual({".git/config", "other.tex"}, self.files() | {"other.tex"})
            self.requests(sealed=True).build_all(ps.APP.docs[0])
        self.assertIn("main.tex", self.files())
        self.assertFalse({".git", ".git/config", "other.tex"} & self.files())

    def test_a_sealed_run_builds_nothing_a_link_leads_to(self):
        """The folder was the manuscript's own at startup. A link that a pull puts in its place leads to the other papers:
        also when it is the pull of this very build, and for a compiler with a line map."""
        doc, secret = ps.APP.docs[0], self.src.parent / "secret"
        secret.mkdir()
        (secret / "main.tex").write_text("another paper", encoding="utf-8")
        typst = Doc("t", "", "typst", self.src / "t", self.src / "t" / "main.typ", paths=ps.APP.C.paths)
        (self.src / "t").mkdir()
        (self.src / "t" / "main.typ").write_text("mine", encoding="utf-8")
        typst.dir.mkdir(parents=True)

        @contextmanager
        def pulls() -> Generator[None, None, None]:
            """Put the links in place."""
            for folder in (self.src / "t", self.src):
                folder.rename(folder.with_name(folder.name + "-was"))
                folder.symlink_to(secret)
            yield

        sealed = self.requests(sealed=True)
        taken = latex_build.compile_tex(doc, sealed.config(), pulls, False, lambda _: None, lambda _: None)
        self.assertIsInstance(taken, CopyFailed)
        for one in (doc, typst):
            self.assertTrue(one.strays())
            self.assertIsInstance(sealed.build_all(one), CopyFailed)
        mapped = mapped_build.compile_typst(typst, sealed.config(), None, lambda _: None)
        self.assertIsInstance(mapped, CopyFailed)
        self.assertNotIn("another paper", "".join(p.read_text("utf-8") for p in doc.build.rglob("*.tex")))

    def test_what_strays(self):
        """A link within the manuscript is no way out of it; its repository's own files are."""
        folder = self.src / "paper"
        folder.mkdir()
        (folder / "main.tex").write_text("x", encoding="utf-8")
        doc = Doc("p", "", "tex", folder, folder / "main.tex", paths=ps.APP.C.paths)
        self.assertFalse(doc.strays())
        folder.rename(self.src / "moved")
        for target, strays in (("moved", False), (".git/x", True), ("..", True), ("/etc", True)):
            folder.symlink_to(target)
            self.assertEqual(doc.strays(), strays, target)
            folder.unlink()

    def test_a_sealed_run_runs_no_build_command(self):
        """--doc-build runs a program of the repository on this machine as this account."""
        figs = self.src / "figs"
        figs.mkdir()
        (figs / "build.sh").write_text("#!/bin/sh\ntouch '%s'\n" % (self.src / "ran"), encoding="utf-8")
        (figs / "build.sh").chmod(0o755)
        doc = Doc(
            "fig", "", "figure", figs, figs / "map.json", paths=ps.APP.C.paths, build_command=Path("figs/build.sh")
        )
        doc.dir.mkdir(parents=True)
        sealed = self.requests(sealed=True)
        self.assertFalse(sealed.command_due(doc))
        sealed.build_all(doc)
        self.assertFalse((self.src / "ran").exists())
        self.assertTrue(self.requests().command_due(doc))
        self.requests().build_all(doc)
        self.assertTrue((self.src / "ran").exists())

    def test_a_build_holds_its_turn_while_it_runs_and_gives_it_back_when_it_fails(self):
        """Nothing but the build is inside: the state it leaves is written after the turn is free."""
        seen: list[str] = []

        @contextmanager
        def turn() -> Generator[None, None, None]:
            """Note when the turn is taken and given back, and what the document says it is doing."""
            seen.append("taken while " + str(ps.APP.docs[0].bstate["state"]))
            try:
                yield
            finally:
                seen.append("given back while " + str(ps.APP.docs[0].bstate["state"]))

        def compiled(*args: object) -> FinishedBuild:
            """A build that breaks."""
            seen.append("built")
            raise RuntimeError("broken")

        with mock.patch.object(latex_build, "compile_tex", compiled):
            result = self.requests(turn=turn).build_all(ps.APP.docs[0])
        self.assertIsInstance(result, BuildAborted)
        self.assertEqual(seen, ["taken while running", "built", "given back while running"])
        self.assertEqual(ps.APP.docs[0].bstate["state"], "fail")

    def test_pages_pins_and_the_build_state_are_answered_while_a_build_waits_for_its_turn(self):
        """All turns are taken by other papers: nobody who reads or writes a pin in this one notices."""
        folder = self.src.parent / "turns"
        doc = ps.APP.docs[0]
        requests = self.requests(turn=BuildTurns(folder, 1).turn)
        built: list[object] = []
        with (
            mock.patch.object(latex_build, "compile_tex", side_effect=RuntimeError("broken")),
            BuildTurns(folder, 1).turn(),
        ):
            waiting = threading.Thread(target=lambda: built.append(requests.build_all(doc)), daemon=True)
            waiting.start()
            limit = time.monotonic() + 20
            while len(list(folder.glob("*.turn"))) < 2:
                self.assertLess(time.monotonic(), limit)
                time.sleep(0.01)
            pid = self.add(note="written while the build waits")
            self.assertEqual(self.pin(pid)["note"], "written while the build waits")
            for path in ("/api/pins", "/api/build", "/api/docs"):
                status = split_resp(self.talk(req("GET", path)))[0]
                self.assertEqual(status, 200, path)
            self.assertEqual(built, [])
        waiting.join(20)
        self.assertEqual(len(built), 1)


if __name__ == "__main__":
    unittest.main()
