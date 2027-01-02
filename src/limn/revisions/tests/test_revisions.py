"""limn.revisions through the server: manuscript history, the pin-scoped diff, comparison builds in the sandbox, and
the outline of a revision's snapshot, over the server's revision context and its HTTP routes.

The modules' boundaries, the refusal values and the attribution rules of pin scoping are src/limn/pins/tests/test_scope.py. Here the revision services run against a real temporary git repository wired as server.py wires
them (revision_context), and the routes are driven through the handler; the classes at the end are the pin-scoped
source diff and comparison PDF of v0.3 (issue #9, docs/adr/0005-pin-scoped-changes.md).

Run: uv run pytest src/limn/revisions/tests/test_revisions.py
"""

import contextlib
import errno
import fcntl
import hashlib
import itertools
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from limn.builds import document_build_queries, page_publication_service
from limn.documents import reads as limn_meta
from limn.pins.lifecycle import input as lifecycle_input
from limn.pins.lifecycle.rules import CloseRequest
from limn.pins.location.line_anchors import anchor_of
from limn.revisions import (
    close_ref_service,
    commit_scope,
    comparison,
    comparison_spec,
    execution as revision_execution,
    git_service,
    history_access_service,
    input as revision_input,
    jobs as revision_jobs,
    pathspec_service,
    range_service,
    refusal_values,
    scope as scoping,
    source_diff,
    window_service,
)
from limn.revisions.answer import scope_http_error
from limn.revisions.scope import ScopeMeta
from limn.revisions.status_parse import FailedComparison, IdleComparison, ReadyComparison
from limn.revisions.window_service import revision_history
from limn.runtime.documents import Doc
from limn.security.access import LOCAL_ACTOR
from limn.web.errors import InputRejected

from helpers import (
    TEX,
    Base,
    extract_js_fn,
    find_pin,
    minimal_pdf,
    needs_tex,
    ps,
    records,
    req,
    revision_spec,
    run_node,
    set_config,
    split_resp,
    write_records,
)
from helpers_access import REPO_NEW as NEW, REPO_OLD as OLD, AccessBase, ScopedRepo, join_revision_workers, talk_to
from helpers_authority import post_authority

# The revision modules that ask git, through limn.platform.git's git() or the bounded git_exec().
GIT_READERS = (
    close_ref_service,
    commit_scope,
    comparison_spec,
    git_service,
    history_access_service,
    pathspec_service,
    range_service,
    source_diff,
    window_service,
)

# Issue #162 (synthetic): a short reply letter. Its opening paragraph is running text; the second sits in a macro that
# typesets its argument after a label, the third in a macro that sets its argument, a list, in a quote.
REPLY_LETTER = r"""\documentclass{article}
\newcommand{\reply}[1]{\par\noindent\textbf{Reply:}\ \normalsize #1\par}
\newcommand{\revised}[1]{%
  \begin{quote}
    \textbf{Revised}\par
    \itshape #1
  \end{quote}}
\begin{document}
The opening paragraph thanks the editor for an oldopening reading.

\reply{The second paragraph answers the first comment with oldsecond evidence.}

\revised{\begin{itemize}
\item The third paragraph lists one oldthird change.
\end{itemize}}
\end{document}
"""

# A macro whose argument is a label, not text: marking inside it would not compile.
SEE_ALSO = r"""\documentclass{article}
\newcommand{\see}[1]{see Section~\ref{#1}}
\begin{document}
\section{Alpha}\label{sec:alpha}
\section{Beta}\label{sec:beta}
The paragraph mentions oldopening words, \see{sec:alpha}.
\end{document}
"""


class ManuscriptRevisions(Base):
    """Revision endpoints return scoped source changes and reject unrelated commits."""

    def setUp(self):
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.secret = self.repo / "other" / "private.tex"
        self.secret.parent.mkdir()
        self.secret.write_text("private text\n", encoding="utf-8")
        for cmd in (
            ["git", "init", "--quiet"],
            ["git", "config", "user.email", "t@example.com"],
            ["git", "config", "user.name", "T"],
            ["git", "add", "ms/main.tex", "other/private.tex"],
            ["git", "commit", "--quiet", "-m", "first"],
        ):
            subprocess.run(cmd, cwd=self.repo, check=True, capture_output=True)
        self.first = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        self.main.write_text(TEX + "New manuscript sentence.\n", encoding="utf-8")
        self.secret.write_text("hidden change\n", encoding="utf-8")
        for cmd in (
            ["git", "add", "ms/main.tex", "other/private.tex"],
            ["git", "commit", "--quiet", "-m", "manuscript update"],
        ):
            subprocess.run(cmd, cwd=self.repo, check=True, capture_output=True)
        self.latest = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()

    def test_latest_revision_diff_is_real_and_scoped(self):
        history = window_service.revision_history(ps.APP.docs[0])
        self.assertTrue(history["available"])
        self.assertEqual(history["revisions"][0]["id"], self.latest)
        d = ps.APP.revision_requests.diff(ps.APP.docs[0], self.latest)
        self.assertIn("New manuscript sentence.", d["diff"])
        self.assertNotIn("hidden change", d["diff"])
        self.assertNotIn("other/private.tex", d["diff"])
        self.assertFalse(d["truncated"])

    def test_a_view_only_document_has_no_history_even_beside_committed_sources(self):
        """A PDF in the body's own folder shows no revisions: the changes view belongs to documents that show
        revisions, not to any file that happens to sit in a Git repository."""
        pdf = self.src / "review.pdf"
        pdf.write_bytes(b"%PDF-1.4\n")
        rv = Doc("rv", "리뷰", "pdf", src=self.src, main=pdf, paths=ps.APP.C.paths)
        self.assertEqual(window_service.revision_history(rv), {"available": False, "revisions": []})
        self.assertTrue(window_service.revision_history(ps.APP.docs[0])["available"])

    def test_http_revision_endpoints(self):
        code, _, raw = split_resp(self.talk(req("GET", "/api/revisions")))
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["revisions"][0]["id"], self.latest)
        code, _, raw = split_resp(self.talk(req("GET", "/api/revision-diff?commit=" + self.latest)))
        self.assertEqual(code, 200)
        self.assertIn("New manuscript sentence.", json.loads(raw)["diff"])
        code, _, _ = split_resp(self.talk(req("GET", "/api/revision-diff?commit=HEAD")))
        self.assertEqual(code, 400)

    def git(self, *args: str) -> str:
        """Run git in the repository; returns its stdout (a failure raises)."""
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def merge_of_two_tex_branches(self) -> str:
        """A --no-ff merge of a branch that edits main.tex into a line that added ms/side.tex: the merge tree differs
        from both parents, so the history lists it, yet `git show` gives it a combined diff that is empty."""
        trunk = self.git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.git("checkout", "--quiet", "-b", "feature")
        self.main.write_text(TEX + "New manuscript sentence.\nMerged-in branch sentence.\n", encoding="utf-8")
        self.git("commit", "--quiet", "-am", "branch edit")
        self.git("checkout", "--quiet", trunk)
        (self.src / "side.tex").write_text("Trunk side file.\n", encoding="utf-8")
        self.git("add", "ms/side.tex")
        self.git("commit", "--quiet", "-m", "trunk adds side.tex")
        self.git("merge", "--quiet", "--no-ff", "-m", "merge feature", "feature")
        return self.git("rev-parse", "HEAD").strip()

    def test_a_merge_commit_diff_is_against_its_first_parent(self):
        """The source diff of a merge is the first-parent diff, like the comparison PDF (it was empty: `git show`
        gives a merge a combined diff)."""
        merge = self.merge_of_two_tex_branches()
        self.assertIn(merge, [r["id"] for r in window_service.revision_history(ps.APP.docs[0])["revisions"]])
        code, _, raw = split_resp(self.talk(req("GET", "/api/revision-diff?commit=" + merge)))
        self.assertEqual(code, 200)
        out = json.loads(raw)
        self.assertEqual(out["diff"], self.git("diff", "--no-renames", merge + "^1", merge, "--", "ms/"))
        self.assertIn("+Merged-in branch sentence.", out["diff"])
        self.assertIn("+++ b/ms/main.tex", out["diff"])
        self.assertNotIn("Trunk side file.", out["diff"])  # the first parent already had it
        self.assertEqual(out["diff"].count("diff --git"), 1)
        self.assertFalse(out["truncated"])

    def test_a_normal_commit_and_the_root_commit_keep_their_diffs(self):
        """A one-parent commit is diffed against its parent, a root commit against nothing, as before."""
        d = ps.APP.revision_requests.diff(ps.APP.docs[0], self.latest)
        self.assertIn("+New manuscript sentence.", d["diff"])
        self.assertEqual(d["diff"].count("diff --git"), 1)
        root = ps.APP.revision_requests.diff(ps.APP.docs[0], self.first)
        self.assertIn("--- /dev/null", root["diff"])
        self.assertIn("+\\documentclass{article}", root["diff"])
        self.assertNotIn("New manuscript sentence.", root["diff"])

    def test_rejects_arbitrary_commit_and_bad_id(self):
        """Only a full SHA-1 parses (400 bad_commit otherwise), and only a commit in the document's recent list is read:
        even a name that got past the parser is never handed to git."""
        for commit in ("HEAD", "--help"):
            self.assertEqual(
                revision_input.parse_commit(commit), InputRejected("올바른 커밋 ID가 아닙니다.", "bad_commit")
            )
        for commit in ("HEAD", "a" * 40, "--help"):
            self.assertEqual(ps.APP.revision_requests.diff(ps.APP.docs[0], commit), refusal_values.CommitNotRecent())

    def test_shared_build_root_keeps_document_histories_separate(self):
        heads = {"ms": self.main}
        for key in ("hl", "cl"):
            path = self.repo / key / (key + ".tex")
            path.parent.mkdir()
            path.write_text("\\documentclass{article}\n" + key + "\n", encoding="utf-8")
            subprocess.run(
                ["git", "add", str(path.relative_to(self.repo))], cwd=self.repo, check=True, capture_output=True
            )
            subprocess.run(
                ["git", "commit", "--quiet", "-m", key + " update"], cwd=self.repo, check=True, capture_output=True
            )
            heads[key] = path
        docs = [Doc(k, k, src=self.repo, main=path, paths=ps.APP.C.paths) for k, path in heads.items()]
        for d in docs:
            history = window_service.revision_history(d)
            self.assertTrue(history["available"])
            self.assertEqual(
                history["revisions"][0]["subject"], "manuscript update" if d.key == "ms" else d.key + " update"
            )
        hl_head = window_service.revision_history(docs[1])["revisions"][0]["id"]
        self.assertEqual(ps.APP.revision_requests.diff(docs[0], hl_head), refusal_values.CommitNotRecent())

    def test_main_path_outside_document_source_is_unavailable(self):
        bad = Doc("bad", "bad", src=self.src, main=self.secret, paths=ps.APP.C.paths)
        self.assertFalse(window_service.revision_history(bad)["available"])
        link = self.src / "linked.tex"
        link.symlink_to(self.secret)
        linked = Doc("linked", "linked", src=self.src, main=link, paths=ps.APP.C.paths)
        self.assertFalse(window_service.revision_history(linked)["available"])

    def large_revision(self):
        """Commit a real UTF-8 change exceeding the production response limit."""
        self.main.write_text(TEX + "한" * scoping.REVISION_DIFF_MAX + "\n", encoding="utf-8")
        subprocess.run(["git", "add", "ms/main.tex"], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "commit", "--quiet", "-m", "large update"], cwd=self.repo, check=True, capture_output=True
        )
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()

    def test_caps_large_diff(self):
        """A real large diff is truncated at the byte limit with complete UTF-8 output."""
        d = ps.APP.revision_requests.diff(ps.APP.docs[0], self.large_revision())
        self.assertTrue(d["truncated"])
        self.assertLessEqual(len(d["diff"].encode("utf-8")), scoping.REVISION_DIFF_MAX + 3)

    def test_large_diff_stops_the_git_process_group(self):
        """A truncated streamed diff terminates Git's whole session, including any subprocess it started."""
        commit = self.large_revision()
        processes = []
        open_git = source_diff.open_git

        def observed_git(args, cwd):
            """Run the real owned process adapter and retain its OS handle for the exit oracle."""
            process = open_git(args, cwd)
            processes.append(process)
            return process

        with mock.patch.object(source_diff, "open_git", side_effect=observed_git):
            result = ps.APP.revision_requests.diff(ps.APP.docs[0], commit)

        self.assertTrue(result["truncated"])
        self.assertEqual([process.poll() for process in processes], [-signal.SIGKILL])

    def test_timed_out_diff_stops_the_git_process_group(self):
        """A silent streamed Git process that exceeds its deadline is stopped as a group and reported unavailable. The
        history window is read before, so the short deadline is the diff's alone."""
        ps.APP.revision_requests.history(ps.APP.docs[0])

        def silent_git(_args, _cwd):
            """Start a silent command in a fresh session to exercise the stream deadline."""
            return subprocess.Popen(
                ["sleep", "10"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

        with (
            mock.patch.object(source_diff, "GIT_TIMEOUT", 0.05),
            mock.patch.object(source_diff, "open_git", side_effect=silent_git),
            mock.patch.object(source_diff.os, "killpg", wraps=os.killpg) as kill_group,
        ):
            result = ps.APP.revision_requests.diff(ps.APP.docs[0], self.latest)

        self.assertEqual(result, refusal_values.DiffUnavailable())
        kill_group.assert_called_once()

    def test_revision_spec_uses_first_parent_and_rejects_root(self):
        spec = revision_spec(self.latest)
        self.assertEqual((spec.base, spec.head), (self.first, self.latest))
        self.assertEqual(revision_spec(self.first), refusal_values.NoParent())

    def test_revision_snapshot_uses_git_and_rejects_symlinks(self):
        self.main.write_text("uncommitted secret")
        dest = self.repo / "snapshot"
        spec = revision_spec(self.latest)
        revision_execution.revision_snapshot(spec, spec.head, dest)
        self.assertIn("New manuscript sentence.", (dest / "main.tex").read_text())
        self.assertFalse((dest / "other").exists())
        (self.src / "escape.tex").symlink_to(self.secret)
        for cmd in (["git", "add", "ms/escape.tex"], ["git", "commit", "-qm", "link"]):
            subprocess.run(cmd, cwd=self.repo, check=True, capture_output=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        self.assertEqual(
            revision_execution.revision_snapshot(revision_spec(head), head, self.repo / "bad-snapshot"),
            refusal_values.StepFailed("unsafe_snapshot"),
        )

    def test_outline_uses_only_current_pdf_aux_and_balanced_tex_groups(self):
        current = ps.APP.C.state / "pages-20260924010000"
        current.mkdir()
        (ps.APP.C.state / "pages.cur").write_text(current.name)
        (current / "main.aux").write_text(
            r"\@writefile{toc}{\contentsline {section}{\numberline {2}A \textbf{nested {title}} \& B}{iv}{section.2}}"
            + "\n"
            + r"\@writefile{toc}{\contentsline {subsection}{\numberline {2.1}Use \texorpdfstring{$x^2$}{x squared}}{8}{subsection.2.1}}"
            + "\n"
        )
        ps.APP.C.build.mkdir()
        (ps.APP.C.build / "main.aux").write_text("wrong next build")
        data = limn_meta.outline_labels(ps.APP.docs[0], document_build_queries())
        self.assertEqual(data["build"], current.name)
        self.assertEqual(
            data["labels"],
            [
                {"number": "2", "title": "A nested title & B", "page": "iv", "level": "section", "anchor": "section.2"},
                {
                    "number": "2.1",
                    "title": "Use x squared",
                    "page": "8",
                    "level": "subsection",
                    "anchor": "subsection.2.1",
                },
            ],
        )

    def test_outline_missing_snapshot_does_not_read_mutable_build(self):
        ps.APP.C.build.mkdir()
        (ps.APP.C.build / "main.aux").write_text(
            r"\@writefile{toc}{\contentsline {section}{\numberline {9}Stale}{1}{section.9}}"
        )
        self.assertEqual(limn_meta.outline_labels(ps.APP.docs[0], document_build_queries())["labels"], [])

    def _wait_revision(self):
        """The comparison's status once its worker thread has ended (join_revision_workers), read once."""
        join_revision_workers(self)
        status = ps.APP.revision_requests.status(ps.APP.docs[0], self.latest)
        self.assertNotEqual(status["state"], "running", status)
        return status

    def test_async_revision_http_deduplicates_caches_and_preserves_current_build(self):
        """A second POST joins the running build, the PDF is served once ready and cached, the manuscript, its build
        marker and state stay as they were, and a commit git no longer lists is refused even with a cached PDF."""
        entered, release = threading.Event(), threading.Event()
        original = self.main.read_bytes()
        marker = ps.APP.C.state / "pages.cur"
        marker.write_text("pages-20260924000000")
        before = dict(ps.APP.docs[0].bstate)
        calls = []

        def compile(spec, jobdir, timeout):
            calls.append(spec)
            entered.set()
            release.wait(3)
            (jobdir / "revision.pdf").write_bytes(b"%PDF-1.4\nrevision")
            return comparison.ComparisonBuilt(["test warning"])

        body = json.dumps({"commit": self.latest}).encode()
        request = req("POST", "/api/revision-build", body, {"Content-Type": "application/json"})
        with mock.patch.object(revision_execution, "revision_compile", side_effect=compile):
            try:
                code, _, raw = split_resp(self.talk(request))
                self.assertEqual(code, 202)
                self.assertEqual(json.loads(raw)["base"], self.first)
                self.assertTrue(entered.wait(2))
                self.assertEqual(split_resp(self.talk(request))[0], 202)
                self.assertEqual(split_resp(self.talk(req("GET", "/api/revision-pdf?commit=" + self.latest)))[0], 404)
            finally:
                release.set()
                status = self._wait_revision()
            self.assertEqual(status["state"], "ready")
            self.assertEqual(status["warnings"], ["test warning"])
            self.assertEqual(split_resp(self.talk(request))[0], 200)
            self.assertEqual(len(calls), 1)
        code, headers, pdf = split_resp(self.talk(req("GET", "/api/revision-pdf?commit=" + self.latest)))
        self.assertEqual((code, headers["content-type"], pdf), (200, "application/pdf", b"%PDF-1.4\nrevision"))
        self.assertEqual(self.main.read_bytes(), original)
        self.assertEqual(marker.read_text(), "pages-20260924000000")
        self.assertEqual(ps.APP.docs[0].bstate, before)
        with mock.patch.object(
            window_service.WindowCache, "rows", return_value=[]
        ):  # the window lists nothing: no commit may be read
            self.assertEqual(split_resp(self.talk(req("GET", "/api/revision-pdf?commit=" + self.latest)))[0], 404)
            self.assertEqual(
                ps.APP.revision_requests.status(ps.APP.docs[0], self.latest), refusal_values.CommitNotRecent()
            )

    def test_revision_failure_has_no_pdf_and_can_retry(self):
        """A retry publishes its new compiler outcome instead of reusing a cached failure."""
        with mock.patch.object(
            revision_execution,
            "revision_compile",
            side_effect=[refusal_values.StepFailed("timeout"), refusal_values.StepFailed("size")],
        ):
            ps.APP.revision_requests.start(
                ps.APP.docs[0],
                self.latest,
                authority=post_authority(ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]),
            )
            status = self._wait_revision()
            self.assertEqual((status["state"], status["reason"]), ("error", "timeout"))
            self.assertEqual(
                ps.APP.revision_requests.pdf(ps.APP.docs[0], self.latest), refusal_values.RevisionNotReady()
            )
            ps.APP.revision_requests.start(
                ps.APP.docs[0],
                self.latest,
                authority=post_authority(ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]),
            )
            retried = self._wait_revision()
            self.assertEqual((retried["state"], retried["reason"]), ("error", "size_limit"))
            self.assertEqual(
                ps.APP.revision_requests.pdf(ps.APP.docs[0], self.latest), refusal_values.RevisionNotReady()
            )

    def test_revision_requests_enforce_origin_allowlist_and_field_validation(self):
        body = json.dumps({"commit": self.latest}).encode()
        set_config(allow=frozenset({"allowed@example.com"}))
        code, _, _ = split_resp(
            self.talk(
                req(
                    "POST",
                    "/api/revision-build",
                    body,
                    {"Content-Type": "application/json", "Tailscale-User-Login": "stranger@example.com"},
                )
            )
        )
        self.assertEqual(code, 403)
        set_config(allow=frozenset())
        code, _, _ = split_resp(
            self.talk(
                req(
                    "POST",
                    "/api/revision-build",
                    body,
                    {"Content-Type": "application/json", "Origin": "https://evil.example"},
                )
            )
        )
        self.assertEqual(code, 403)
        for bad in ({"commit": []}, {"commit": "HEAD"}, {"commit": self.latest, "command": "evil"}):
            code, _, _ = split_resp(
                self.talk(
                    req("POST", "/api/revision-build", json.dumps(bad).encode(), {"Content-Type": "application/json"})
                )
            )
            self.assertEqual(code, 400)
        self.assertEqual(split_resp(self.talk(req("GET", "/api/revision-build?commit=HEAD")))[0], 400)

    def test_revision_source_limits_and_gitlinks_are_rejected(self):
        spec = revision_spec(self.latest)
        with mock.patch.object(revision_execution, "REVISION_FILE_MAX", 1):
            self.assertEqual(
                revision_execution.revision_snapshot(spec, self.latest, self.repo / "large"),
                refusal_values.StepFailed("snapshot_size"),
            )
        for cmd in (
            ["git", "update-index", "--add", "--cacheinfo", "160000," + self.first + ",ms/sub"],
            ["git", "commit", "-qm", "add submodule"],
        ):
            subprocess.run(cmd, cwd=self.repo, check=True, capture_output=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        self.assertEqual(
            revision_execution.revision_snapshot(spec, head, self.repo / "submodule-snapshot"),
            refusal_values.StepFailed("unsafe_snapshot"),
        )

    def commit_files(self, files: dict[str, bytes]) -> str:
        """Commits files under the build root; the commit."""
        for name, data in files.items():
            path = self.repo / "ms" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        subprocess.run(["git", "add", "ms"], cwd=self.repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-qm", "files"], cwd=self.repo, check=True, capture_output=True)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()

    def snapshot_files(self, commit: str, name: str = "snapshot"):
        """The files a snapshot of commit wrote under the build root with their sizes, or its failure. A blank file, zeros,
        is said as its size negated."""
        dest = self.repo / name
        got = revision_execution.revision_snapshot(revision_spec(self.latest), commit, dest)
        if got:
            return got
        files = {p.relative_to(dest).as_posix(): p for p in dest.rglob("*") if p.is_file()}
        return {k: -p.stat().st_size if not p.read_bytes().strip(b"\0") else p.stat().st_size for k, p in files.items()}

    def test_a_build_root_past_the_limits_keeps_only_what_is_named_of_its_pdfs_and_pictures(self):
        """Past comparison PDFs fill the folder: past the limits one no source names stands as a blank file of its size. Those
        named by name, by stem and by a path, with a name a word cannot hold, and every other kind of file are written
        whole."""
        tex = rb"\includegraphics[width=2cm]{images/plot.pdf}\includegraphics{stem}\input{part.tex}"
        head = self.commit_files(
            {
                "main.tex": tex,
                "part.tex": rb"\includegraphics{deep/in part}",
                "images/plot.pdf": b"used",
                "stem.PNG": b"used",
                "deep/in part.pdf": b"used",
                "data.bin": b"\0not named but not a picture",
                "diff/old_diff.pdf": b"x" * 4096,
                "diff/older.png": b"x" * 4096,
            }
        )
        kept = {
            "data.bin": 28,
            "deep/in part.pdf": 4,
            "diff/old_diff.pdf": -4096,
            "diff/older.png": -4096,
            "images/plot.pdf": 4,
            "main.tex": len(tex),
            "part.tex": 30,
            "stem.PNG": 4,
        }
        with mock.patch.object(revision_execution, "REVISION_TREE_MAX", 4096):
            self.assertEqual(self.snapshot_files(head), kept)
        with mock.patch.object(revision_execution, "REVISION_FILE_MAX", 4095):
            self.assertEqual(self.snapshot_files(head, "by-file"), kept)

    def test_too_many_files_are_refused_as_before(self):
        """A blank file is still a file: the count of files is the limit it was, whatever they hold."""
        head = self.commit_files({"main.tex": b"text", "a.pdf": b"x", "b.pdf": b"x"})
        with mock.patch.object(revision_execution, "REVISION_FILES_MAX", 2):
            self.assertEqual(self.snapshot_files(head), refusal_values.StepFailed("snapshot_size"))

    def test_a_build_root_within_the_limits_is_written_whole(self):
        """A name found in the sources is a guess, so it is used only where the whole would be refused: a picture named by a
        macro comes along in a folder that fits."""
        tex = rb"\includegraphics{fig\thepage}"
        head = self.commit_files({"main.tex": tex, "fig1.pdf": b"used"})
        self.assertEqual(self.snapshot_files(head), {"fig1.pdf": 4, "main.tex": len(tex)})

    def test_a_snapshot_of_many_files_starts_few_git_processes(self):
        """A process for each file made a folder of hundreds of figures cost seconds a side, and its 60 seconds on a busy
        machine. Files are read many at a time and each still gets its own bytes: an empty one, two alike, one without a
        final newline, a binary one, and one past what a single read takes, whose neighbours are read apart from it."""
        files = {"part%02d.tex" % n: b"part %d\n" % n for n in range(40)}
        files |= {
            "empty.tex": b"",
            "copy.tex": files["part07.tex"],
            "open.tex": b"no newline",
            "a.bin": bytes(range(256)),
        }
        files |= {"main.tex": b"text\n", "big.dat": b"\0big" * 1024}
        head = self.commit_files(files)
        dest = self.repo / "snapshot"
        spec = revision_spec(self.latest)
        with (
            mock.patch.object(revision_execution, "SNAPSHOT_READ_MAX", 4096),
            mock.patch.object(git_service, "git_exec", wraps=git_service.git_exec) as asked,
        ):
            self.assertIsNone(revision_execution.revision_snapshot(spec, head, dest))
        self.assertEqual({p.name: p.read_bytes() for p in dest.iterdir()}, files)
        self.assertLessEqual(asked.call_count, 5)  # the list of files, and the files in at most four reads

    def test_a_snapshot_refuses_a_file_git_cannot_read_whole(self):
        """An object whose stored file is cut short (a full disk) is a step failure, not a short or a shifted snapshot."""
        damaged = os.urandom(8192)
        head = self.commit_files({"main.tex": b"text\n", "damaged.png": damaged, "other.tex": b"other\n"})
        oid = self.git("rev-parse", head + ":ms/damaged.png").strip()
        stored = self.repo / ".git" / "objects" / oid[:2] / oid[2:]
        kept = stored.read_bytes()[:4096]
        stored.unlink()
        stored.write_bytes(kept)
        self.assertEqual(self.snapshot_files(head), refusal_values.StepFailed("snapshot_blob"))

    def test_a_build_root_stays_refused_where_the_named_files_are_past_the_limits(self):
        """What the build reads is not left out: named files over the limit refuse the snapshot, as does a source over it."""
        head = self.commit_files({"main.tex": rb"\includegraphics{big}", "big.pdf": b"x" * 4096})
        with mock.patch.object(revision_execution, "REVISION_TREE_MAX", 4096):
            self.assertEqual(self.snapshot_files(head), refusal_values.StepFailed("snapshot_size"))
        head = self.commit_files({"main.tex": b"y" * 8192, "big.pdf": b"x"})
        with mock.patch.object(revision_execution, "REVISION_TREE_MAX", 4096):
            self.assertEqual(self.snapshot_files(head, "source"), refusal_values.StepFailed("snapshot_size"))

    def test_the_new_side_keeps_what_the_old_side_and_a_pins_blocks_name(self):
        """latexdiff can carry a deleted figure into the new side, and a pin's blocks write text over the old side: what those
        name is real in the new side's snapshot, what nothing names is blank."""
        self.commit_files(
            {
                "main.tex": rb"\includegraphics{old_picture}",
                "old_picture.pdf": b"old",
                "scoped.pdf": b"scoped",
                "diff/past.pdf": b"x" * 8192,
            }
        )
        head = self.commit_main("no picture\n", "drop the picture")
        sizes: dict[str, int] = {}

        def built(spec, work, jobdir, timeout, text_commands, log):
            """Instead of latexdiff and latexmk: what the new side holds."""
            new = work / "new"
            sizes.update(
                {p.relative_to(new).as_posix(): len(p.read_bytes().strip(b"\0")) for p in new.rglob("*") if p.is_file()}
            )
            return []

        writes = [scoping.ScopeWrite("main.tex", rb"\includegraphics{scoped}")]
        spec = revision_spec(head)
        for name, want, patched in (
            (False, {"scoped.pdf": 0}, spec),
            (True, {"scoped.pdf": 6}, spec._replace(scope=("x",))),
        ):
            with self.subTest(scoped=name):
                with (
                    mock.patch.object(revision_execution, "REVISION_TREE_MAX", 4096),
                    mock.patch.object(revision_execution, "plan_scope_writes", return_value=writes),
                    mock.patch.object(revision_execution, "_diff_and_build", side_effect=built),
                ):
                    revision_execution.revision_compile(patched, Path(tempfile.mkdtemp(dir=self.repo)), 30)
                self.assertEqual(
                    {**want, "old_picture.pdf": 3, "diff/past.pdf": 0},
                    {k: sizes[k] for k in (*want, "old_picture.pdf", "diff/past.pdf")},
                )

    def test_names_are_found_without_holding_a_sources_words(self):
        """Only the wanted names come back, however many other words a source has; a binary file names nothing, and a source
        too long to read in the snapshot's time is a step failure."""
        data = b"\\includegraphics[width=2cm]{images/fig1.pdf} " + b"word " * 70000
        forever = time.monotonic() + 60
        self.assertEqual(revision_execution.names_found(data, {b"fig1.pdf", b"other"}, forever), {b"fig1.pdf"})
        self.assertEqual(revision_execution.names_found(b"\0fig1.pdf", {b"fig1.pdf"}, forever), set())
        self.assertEqual(
            revision_execution.names_found(data, {b"fig1.pdf"}, time.monotonic() - 1),
            refusal_values.StepFailed("snapshot_timeout"),
        )

    def test_revision_jobs_are_bounded_and_cache_expires(self):
        """Exhausted job capacity refuses work; expired ready artifacts become idle and pruning bounds cache growth."""
        with mock.patch.object(ps.APP.RT.revision_jobs, "slots", threading.BoundedSemaphore(0)):
            self.assertEqual(
                ps.APP.revision_requests.start(
                    ps.APP.docs[0],
                    self.latest,
                    authority=post_authority(
                        ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]
                    ),
                ),
                refusal_values.AllSlotsBusy(),
            )
        spec = revision_spec(self.latest)
        root = revision_jobs.revision_cache_root(ps.APP.docs[0], create=True)
        jobdir = root / spec.key
        jobdir.mkdir()
        (jobdir / "revision.pdf").write_bytes(b"%PDF-1.4")
        status = jobdir / "status.json"
        status.write_text(json.dumps({"state": "ready"}))
        self.assertEqual(ps.APP.revision_requests.status(ps.APP.docs[0], self.latest)["state"], "ready")
        os.utime(status, (1, 1))
        self.assertEqual(ps.APP.revision_requests.status(ps.APP.docs[0], self.latest)["state"], "idle")
        for i in range(8):
            (root / ("%064x" % i)).mkdir()
        revision_jobs.revision_prune(root, spec.key, ps.APP.RT.revision_jobs.active)
        self.assertLessEqual(sum(p.is_dir() for p in root.iterdir()), comparison.REVISION_CACHE_KEEP)

    def test_corrupt_revision_cache_is_a_miss(self):
        """A status file that holds anything but a finished comparison is as good as none: the PDF can be made again. The
        deep one is what json refuses with RecursionError up to Python 3.13, within the size that is read at all; the
        last ones hold what no answer can, half a surrogate pair and a number that is not JSON."""
        spec = revision_spec(self.latest)
        root = revision_jobs.revision_cache_root(ps.APP.docs[0], create=True)
        jobdir = root / spec.key
        jobdir.mkdir()
        for content in (
            *("[]", "null", "1", "bad JSON", '{"state":"running"}', '{"state":"ready"}', "[" * 30000),
            *('{"state":"error","error":"\\ud83d"}', '{"state":"error","error":NaN}'),
        ):
            (jobdir / "status.json").write_text(content)
            self.assertEqual(ps.APP.revision_requests.status(ps.APP.docs[0], self.latest)["state"], "idle")

    def test_sandbox_is_required_and_has_no_unsandboxed_fallback(self):
        with mock.patch.object(shutil, "which", return_value=None):
            self.assertEqual(
                revision_execution.revision_sandbox(self.repo, Path("."), "latexmk", []),
                refusal_values.StepFailed("sandbox_tools"),
            )
        with self.assertRaises(ValueError):
            revision_execution.revision_sandbox(self.repo, Path("."), "sh", [])

    def test_revision_exec_bounds_output_and_time(self):
        """A command that never stops writing ends at the output limit, one that never writes at the time limit. Neither can
        end any other way: the time limit of the first stands far off, so how long its program takes to start says nothing."""
        self.assertEqual(
            git_service.revision_exec(["sh", "-c", "while :; do echo xxxxxxxxxx; done"], self.repo, 600, 100),
            refusal_values.StepFailed("size"),
        )
        self.assertEqual(
            git_service.revision_exec(["sh", "-c", "while :; do sleep 20; done"], self.repo, 0.1),
            refusal_values.StepFailed("timeout"),
        )

    def test_revision_exec_keeps_its_answer_when_the_group_holds_only_exited_processes(self):
        """The cleanup kill of the command's process group is refused with EPERM on macOS when every member has
        exited but is not reaped yet (checked: os.killpg of a group whose leader is a zombie raises PermissionError
        there, where Linux delivers or answers ESRCH). The command's result - its output, or its own refusal - is
        still what revision_exec gives. Before the fix the PermissionError escaped, and GET /api/revision-diff?pin=
        answered 500 "Operation not permitted" under load (the ScopedViewer flake)."""
        eperm = PermissionError(errno.EPERM, "Operation not permitted")
        with mock.patch.object(git_service.os, "killpg", side_effect=eperm) as killpg:
            self.assertEqual(
                git_service.revision_exec(["python3", "-c", "print('ok')"], self.repo, 10), (0, b"ok\n", b"")
            )
            self.assertEqual(
                git_service.revision_exec(["python3", "-c", "print('x' * 10000)"], self.repo, 10, 100),
                refusal_values.StepFailed("size"),
            )
        self.assertEqual(killpg.call_count, 2)

    def test_comparison_build_runs_exactly_these_sandbox_commands(self):
        """The bwrap argv of both comparison steps (latexdiff, then latexmk), byte for byte: the read-only system
        folders that exist, private /proc, /dev and /tmp, the job's work folder as /work, a cleared environment with
        only TeX's variables, then the tool's resolved path under /usr and its arguments. Pinned so that a refactor
        cannot loosen the sandbox unnoticed. The tools are placed in a /usr folder that does not exist (so resolve()
        keeps the path on every host), which of the bind sources exist is fixed, and git runs for real."""
        fake = "/usr/limn-test-sandbox"
        binds = (
            "/usr",
            "/bin",
            "/lib",
            "/lib64",
            "/etc/fonts",
            "/etc/texmf",
            "/var/lib/texmf",
            "/var/cache/fontconfig",
            "/etc/alternatives",
        )
        present = {"/usr", "/bin", "/lib", "/etc/alternatives", "/etc/fonts", "/var/lib/texmf"}
        real_which, real_exists, real_exec = shutil.which, Path.exists, git_service.revision_exec
        calls = []

        def which(name, *args, **kwargs):
            """The sandbox tools under the fake /usr folder; anything else as the host finds it."""
            return fake + "/" + name if name in ("bwrap", "latexdiff", "latexmk") else real_which(name, *args, **kwargs)

        def exists(path, *args, **kwargs):
            """The fixed set of bind sources that exist; any other path as the file system says."""
            return str(path) in present if str(path) in binds else real_exists(path, *args, **kwargs)

        def run(cmd, cwd, timeout, limit=8 * 1024 * 1024, env=None):
            """git for real; a sandboxed step recorded and answered like a successful tool."""
            if cmd[0] != fake + "/bwrap":
                return real_exec(cmd, cwd, timeout, limit, env=env)
            calls.append((cmd, cwd, timeout, env))
            if cmd[cmd.index("--") + 1].endswith("latexdiff"):
                return (0, b"\\begin{document}\\DIFaddbegin x\\DIFaddend\\end{document}", b"")
            (Path(cwd) / "new" / "pin_revision.pdf").write_bytes(b"%PDF-1.4\n")
            return (0, b"", b"")

        def sandbox(work, tool, args):
            """The expected bwrap command running tool with args on work."""
            return [
                fake + "/bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
                "--ro-bind", "/usr", "/usr", "--ro-bind", "/bin", "/bin", "--ro-bind", "/lib", "/lib",
                "--ro-bind", "/etc/alternatives", "/etc/alternatives",
                "--ro-bind", "/etc/fonts", "/etc/fonts", "--ro-bind", "/var/lib/texmf", "/var/lib/texmf",
                "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--bind", str(work), "/work",
                "--chdir", "/work/new/.",
                "--setenv", "PATH", fake + ":/usr/bin:/bin", "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8",
                "--setenv", "TEXMFVAR", "/tmp/texmf-var", "--setenv", "TEXMFCONFIG", "/tmp/texmf-config",
                "--setenv", "openin_any", "p", "--setenv", "openout_any", "p",
                "--", fake + "/" + tool,
            ] + args  # fmt: skip

        jobdir = self.repo / "job"
        jobdir.mkdir()
        with (
            mock.patch.object(shutil, "which", side_effect=which),
            mock.patch.object(Path, "exists", exists),
            mock.patch.object(git_service, "revision_exec", side_effect=run),
        ):
            built = revision_execution.revision_compile(revision_spec(self.latest), jobdir, 30)
        self.assertIsInstance(built, comparison.ComparisonBuilt)
        work = calls[0][1]
        arrays = (
            "ARRENV=tabularx;tabular;tabular[*];d?r?cases[*]?;[pbvBV]?matrix[*];[pbvBV]smallmatrix[*]?;smallmatrix[*];"
            "alignedat;[pbvBV]?NiceMatrix;[pbvBV]?NiceArray;ytableau"
        )
        latexdiff = [
            "--encoding=utf8", "--flatten", "--math-markup=off", "--add-to-config", arrays,
            "--label", self.first[:8], "--label", self.latest[:8], "/work/old/main.tex", "/work/new/main.tex",
        ]  # fmt: skip
        latexmk = [
            "-norc",
            "-pdf",
            "-no-shell-escape",
            "-interaction=nonstopmode",
            "-halt-on-error",
            "pin_revision.tex",
        ]
        self.assertEqual(
            calls,
            [
                (sandbox(work, "latexdiff", latexdiff), work, 60, {}),
                (sandbox(work, "latexmk", latexmk), work, 30, {}),
            ],
        )

    def assert_claims_freed(self):
        """No job is registered, both build slots are free, and nothing holds the document's build lock (a lock the
        server still held would refuse this second open file of the same process)."""
        jobs = ps.APP.RT.revision_jobs
        self.assertEqual(jobs.active, {})
        got = [jobs.slots.acquire(blocking=False) for _ in range(2)]
        for held in got:
            if held:
                jobs.slots.release()
        self.assertEqual(got, [True, True])
        with (revision_jobs.revision_cache_root(ps.APP.docs[0], create=True) / "build.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_UN)

    def test_a_start_that_is_refused_or_fails_frees_its_slot_and_lock(self):
        """Every way revision_start can stop after claiming a build slot - the document's lock held by another
        process, a symlinked job folder, an error while preparing the job, a thread that cannot start - gives the slot
        and the lock back and leaves no job registered; so does a worker that finished."""
        root = revision_jobs.revision_cache_root(ps.APP.docs[0], create=True)
        with (root / "build.lock").open("a") as other:
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(
                ps.APP.revision_requests.start(
                    ps.APP.docs[0],
                    self.latest,
                    authority=post_authority(
                        ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]
                    ),
                ),
                refusal_values.DocumentBusy(),
            )
        self.assert_claims_freed()
        jobdir = root / revision_spec(self.latest).key
        jobdir.symlink_to(self.repo)
        self.assertEqual(
            ps.APP.revision_requests.start(
                ps.APP.docs[0],
                self.latest,
                authority=post_authority(ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]),
            ),
            refusal_values.UnsafeCache(),
        )
        self.assert_claims_freed()
        jobdir.unlink()
        with (
            mock.patch.object(revision_jobs, "revision_prune", side_effect=OSError("disk")),
            self.assertRaises(OSError),
        ):
            ps.APP.revision_requests.start(
                ps.APP.docs[0],
                self.latest,
                authority=post_authority(ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]),
            )
        self.assert_claims_freed()
        with (
            mock.patch.object(revision_jobs.threading.Thread, "start", side_effect=RuntimeError("can't start")),
            self.assertRaises(RuntimeError),
        ):
            ps.APP.revision_requests.start(
                ps.APP.docs[0],
                self.latest,
                authority=post_authority(ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]),
            )
        self.assert_claims_freed()
        with mock.patch.object(
            revision_execution, "revision_compile", return_value=refusal_values.StepFailed("timeout")
        ):
            self.assertEqual(
                ps.APP.revision_requests.start(
                    ps.APP.docs[0],
                    self.latest,
                    authority=post_authority(
                        ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]
                    ),
                )["state"],
                "running",
            )
            self.assertEqual(self._wait_revision()["reason"], "timeout")
        self.assert_claims_freed()

    def test_outline_complex_titles_keep_alignment_and_http_build_identity(self):
        pages = ps.APP.C.state / "pages"
        pages.mkdir()
        (pages / "main.aux").write_text(
            r"\@writefile{toc}{\contentsline {section}{\numberline {1}Bad \unknown{macro}}{1}{section.1}}"
            + "\n"
            + r"\@writefile{toc}{\contentsline {section}{\protect\numberline {2}A \{literal\} title}{2}{section.2}}"
            + "\n"
            + r"\@writefile{toc}{\contentsline {section}{Unnumbered}{3}{section*.3}}"
            + "\n"
            + r"\@writefile{lof}{\contentsline {figure}{\numberline {1}Not a section}{4}{figure.1}}"
        )
        code, _, raw = split_resp(self.talk(req("GET", "/api/outline-labels")))
        self.assertEqual(code, 200)
        data = json.loads(raw)
        self.assertEqual(data["build"], "pages")
        self.assertEqual([r["number"] for r in data["labels"]], ["", "2", ""])
        self.assertEqual(data["labels"][1]["title"], "A {literal} title")
        self.assertEqual(data["labels"][0]["title"], "")

    def test_page_snapshot_keeps_aux_with_its_pdf(self):
        ps.APP.C.build.mkdir()
        pdf, aux = ps.APP.C.build / "main.pdf", ps.APP.C.build / "main.aux"
        pdf.write_bytes(b"%PDF-1.4")
        aux.write_text(r"\@writefile{toc}{\contentsline {section}{\numberline {1}Before}{1}{section.1}}")

        def render(cmd, **kwargs):
            """pdfinfo says one page; pdftoppm writes that page as a 1x1 PPM on stdout."""
            out = b"Pages: 1\n" if cmd[0] == "pdfinfo" else b"P6\n1 1\n255\n\xff\xff\xff"
            return subprocess.CompletedProcess(cmd, 0, out, b"")

        with mock.patch.object(subprocess, "run", side_effect=render):
            pages = page_publication_service.render_pages(ps.APP.docs[0], pdf, [aux], ps.APP.C.dpi)
        self.assertIsInstance(pages, Path, pages)
        (ps.APP.C.state / "pages.cur").write_text(pages.name)
        aux.write_text("changed by a failed next build")
        self.assertEqual(
            limn_meta.outline_labels(ps.APP.docs[0], document_build_queries())["labels"][0]["title"], "Before"
        )

    @needs_tex("bwrap", "latexmk")
    def test_no_process_in_the_sandbox_holds_the_servers_environment(self):
        """What the server was started with stands nowhere in the sandbox's /proc: not with the tool, and not with bwrap,
        which stays in there as the first process."""
        command = revision_execution.revision_sandbox(self.repo, Path("."), "latexmk", [])
        assert isinstance(command, list)
        (self.repo / "new").mkdir()
        ask = "for p in /proc/[0-9]*/environ; do tr '\\0' '\\n' <$p; echo; done"
        with mock.patch.dict(os.environ, {"LIMN_TEST_MARK": "of the server"}):
            said = revision_execution._in_sandbox(
                [*command[: command.index("--") + 1], "/bin/sh", "-c", ask], self.repo, 20
            )
        assert isinstance(said, tuple)
        self.assertEqual(said[0], 0)
        # yes or no alone: a failure must not print the environment it found
        self.assertEqual([name in said[1] for name in (b"openin_any=p", b"LIMN_TEST_MARK")], [True, False])

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_actual_sandbox_build_tracks_changed_input_and_preserves_sources(self):
        self.main.write_text("\\documentclass{article}\n\\begin{document}\n\\input{section}\n\\end{document}\n")
        section = self.src / "section.tex"
        section.write_text("Old sentence.\n")
        for cmd in (["git", "add", "ms"], ["git", "commit", "-qm", "split document"]):
            subprocess.run(cmd, cwd=self.repo, check=True, capture_output=True)
        section.write_text("New sentence.\n")
        for cmd in (["git", "add", "ms"], ["git", "commit", "-qm", "change included section"]):
            subprocess.run(cmd, cwd=self.repo, check=True, capture_output=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        before = {p.name: p.read_bytes() for p in self.src.iterdir()}
        dest = self.repo / "actual-job"
        dest.mkdir()
        status = revision_execution.revision_compile(revision_spec(head), dest, 30)
        self.assertIsInstance(status, comparison.ComparisonBuilt)
        text = subprocess.check_output(["pdftotext", str(dest / "revision.pdf"), "-"], text=True)
        self.assertIn("Old", text)
        self.assertIn("New", text)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.src.iterdir()})
        self.assertFalse(list(dest.glob("work-*")))

    def commit_main(self, text: str, message: str) -> str:
        """Writes text as the main file, commits it and returns the commit's full SHA-1."""
        self.main.write_text(text, encoding="utf-8")
        for cmd in (["git", "add", "ms"], ["git", "commit", "-qm", message]):
            subprocess.run(cmd, cwd=self.repo, check=True, capture_output=True)
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()

    def comparison_text(self, head: str) -> str:
        """Builds the whole-commit comparison of head in the real sandbox and returns its PDF's text; fails the test
        when the build does not succeed."""
        dest = self.repo / ("job-" + head[:8])
        dest.mkdir()
        built = revision_execution.revision_compile(revision_spec(head), dest, 60)
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        return subprocess.check_output(["pdftotext", str(dest / "revision.pdf"), "-"], text=True)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_changes_inside_the_documents_own_text_macros_are_marked_in_every_paragraph(self):
        """Issue #162: a reply letter keeps its second and third paragraphs in its own one-argument macros. latexdiff
        took each such call as one opaque token, so the comparison PDF marked only the plain first paragraph; the old
        text of the later ones was commented out and their new text drawn unmarked. Now every changed paragraph shows
        its deleted words (struck through, so the PDF's text still has them) next to the new ones."""
        self.commit_main(REPLY_LETTER, "reply letter")
        head = self.commit_main(
            REPLY_LETTER.replace("oldopening", "newopening")
            .replace("oldsecond", "newsecond")
            .replace("oldthird", "newthird"),
            "reword every paragraph",
        )
        text = self.comparison_text(head)
        for paragraph in ("opening", "second", "third"):
            with self.subTest(paragraph=paragraph):
                self.assertIn("old" + paragraph, text)
                self.assertIn("new" + paragraph, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_macro_whose_argument_is_a_label_stays_whole_and_the_comparison_still_builds(self):
        """The negative side of issue #162: marking inside an argument that is not text (here a cross-reference label)
        breaks the comparison's compile, so a macro that hands its argument to \\ref is not marked inside. The changed
        call stays latexdiff's opaque token and the comparison of the plain paragraph still builds."""
        self.commit_main(SEE_ALSO, "cross-reference")
        head = self.commit_main(
            SEE_ALSO.replace("oldopening", "newopening").replace("\\see{sec:alpha}", "\\see{sec:beta}"),
            "point at the other section",
        )
        text = self.comparison_text(head)
        self.assertIn("oldopening", text)
        self.assertIn("newopening", text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_file_left_out_answers_for_itself_and_fails_a_build_that_reads_it(self):
        """Names no source spells, past the limits. A test of whether the file exists and of its size answers as for the real
        file, so no content goes missing; reading the blank stand-in as a picture or as TeX ends in compile_failed, not in a
        wrong PDF."""
        doc = r"\documentclass{article}\usepackage{graphicx}\begin{document}%s\end{document}"
        self.commit_files({"fig1.pdf": b"x" * 8192, "fig1.svg": b"y" * 8192})
        asks = r"\IfFileExists{fig\thepage.pdf}{PRESENT}{MISSING} \ifnum\pdffilesize{fig\thepage.pdf}=8192 RIGHT\else WRONG\fi "
        self.commit_main(doc % (asks + "oldword"), "ask about it")
        head = self.commit_main(doc % (asks + "newword"), "a word")
        with mock.patch.object(revision_execution, "REVISION_TREE_MAX", 4096):
            text = self.comparison_text(head)
            for word in ("PRESENT", "RIGHT"):
                with self.subTest(word=word):
                    self.assertIn(word, text)
            for read in (r"\includegraphics{fig\thepage.pdf}", r"\InputIfFileExists{fig\thepage.svg}{}{MISSING}"):
                with self.subTest(read=read):
                    self.commit_main(doc % (read + " oldword"), "read it")
                    head = self.commit_main(doc % (read + " newword"), "a word")
                    built, _ = self.build_comparison(head)
                    self.assertEqual(built, refusal_values.StepFailed("compile_failed"))

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_folder_of_past_comparisons_with_a_bibliography_builds_its_comparison(self):
        """The manuscript folder a comparison failed on: past comparison PDFs put it past the limits, and it cites through
        BibTeX, which on Debian and Ubuntu is a link through /etc/alternatives and was missing in the sandbox. The comparison
        builds, with its old and new words and its reference list."""
        tex = "\\documentclass{article}\n\\begin{document}\noldword \\cite{tex}.\n\\bibliographystyle{plain}\n\\bibliography{refs}\n\\end{document}\n"
        self.commit_files(
            {
                "main.tex": tex.encode(),
                "refs.bib": b"@book{tex, author={Donald Knuth}, title={The TeXbook}, year={1984}, publisher={AW}}\n",
                "diff/past_comparison.pdf": b"x" * 8192,
            }
        )
        head = self.commit_main(tex.replace("oldword", "newword"), "a word")
        with mock.patch.object(revision_execution, "REVISION_TREE_MAX", 4096):
            text = self.comparison_text(head)
        for word in ("oldword", "newword", "TeXbook"):
            with self.subTest(word=word):
                self.assertIn(word, text)

    def build_comparison(self, head: str, forced: tuple[str, ...] | None = None):
        """Builds the whole-commit comparison of head in the real sandbox, in a new job folder, and returns (outcome, job
        folder). forced, when given, is the text-command list latexdiff gets instead of the classifier's
        (revision_compile's seam)."""
        dest = Path(tempfile.mkdtemp(prefix="job-", dir=self.repo))
        seam = {} if forced is None else {"text_commands_of": lambda source: forced}
        return revision_execution.revision_compile(revision_spec(head), dest, 60, **seam), dest

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_changed_program_listing_never_prints_the_marks_of_the_comparison(self):
        """In an environment that prints its text as written and that latexdiff does not know - a package's, or one the
        document defines - the comparison printed \\DIFdelbegin \\DIFdel{...} on the page as if the program held it, and no
        warning said so. The new program now stands there clean and the warnings name the environment; the running text
        around it keeps its marks."""
        doc = (
            "\\documentclass{article}\n\\usepackage{fancyvrb,listings,verbatim}\n%s\n\\begin{document}\nThe %s sentence.\n"
            "\\begin{%s}\nvalue = %s\nsame = line\n\\end{%s}\n\\end{document}\n"
        )
        for name, defined in (
            ("Verbatim", ""),
            ("program", "\\lstnewenvironment{program}{\\lstset{language=C,columns=fullflexible}}{}"),
            ("shell", "\\DefineVerbatimEnvironment{shell}{Verbatim}{fontsize=\\small}"),
            ("source", "\\newenvironment{source}{\\small\\verbatim}{\\endverbatim}"),
        ):
            with self.subTest(environment=name):
                self.commit_main(doc % (defined, "oldword", name, "before", name), name)
                built, job = self.build_comparison(
                    self.commit_main(doc % (defined, "newword", name, "after", name), "change the program")
                )
                self.assertIsInstance(built, comparison.ComparisonBuilt, built)
                text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
                self.assertNotIn("DIF", text)
                for word in ("oldword", "newword", "value = after", "same = line"):
                    self.assertIn(word, text)
                self.assertIn(revision_execution.UNMARKED_TEXT_NOTE % name, built.warnings)

    def reworded_text(self, preamble: str, body: str) -> str:
        """The text of the comparison that turns oldword into newword in a document of this preamble and body, whose every
        WORD is that word."""
        doc = "\\documentclass{article}\n" + preamble + "\n\\begin{document}\n" + body + "\n\\end{document}\n"
        self.commit_main(doc.replace("WORD", "oldword"), "first")
        return self.comparison_text(self.commit_main(doc.replace("WORD", "newword"), "a word"))

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_an_empty_line_added_to_a_listing_prints_no_sign_of_latexdiff(self):
        """latexdiff marks the lines of a verbatim or lstlisting block with "%DIF >", which its listing style hides, but not on
        a line that is empty or blank: the page then showed the sign as a line of the program."""
        doc = "\\documentclass{article}\n%s\\begin{document}\n\\begin{%s}\none\n%stwo\n\\end{%s}\n\\end{document}\n"
        for name, load in (("lstlisting", "\\usepackage{listings}\n"), ("verbatim", "")):
            for line in ("\n", "    \n", "\nnewline\n"):
                with self.subTest(environment=name, line=line):
                    self.commit_main(doc % (load, name, "", name), "first " + name + repr(line))
                    text = self.comparison_text(self.commit_main(doc % (load, name, line, name), "a line"))
                    self.assertNotIn("DIF", text)
                    for word in ("one", "two", *line.split()):
                        self.assertIn(word, "".join(text.split()))

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_only_the_chapters_the_document_sets_are_compared(self):
        """latexdiff reads \\includeonly on one line without spaces, and reads one in a comment too. With any other the
        comparison held every chapter, with the ones that are not in the document's PDF, as if they were there, or the
        changed chapter without a mark."""
        doc = "\\documentclass{article}\n%s\n\\begin{document}\n\\include{one}\n\\include{two}\n\\include{three}\n\\end{document}\n"
        for name, only, there in (
            ("lines", "\\includeonly{%\n  one,\n  % two,\n  three, % last\n}", ("oldword", "newword", "Third")),
            ("spaces", "\\includeonly{three, one}", ("oldword", "newword", "Third")),
            ("a comment", "% \\includeonly{two}", ("oldword", "newword", "Second", "Third")),
        ):
            with self.subTest(name=name):
                files = {"main.tex": (doc % only).encode(), "two.tex": b"Second.\n", "three.tex": b"Third.\n"}
                self.commit_files({**files, "one.tex": b"The %s oldword.\n" % name.encode()})
                text = self.comparison_text(self.commit_files({"one.tex": b"The %s newword.\n" % name.encode()}))
                for word in ("oldword", "newword", "Second", "Third"):
                    (self.assertIn if word in there else self.assertNotIn)(word, text)
        with self.subTest(name="another choice"):
            files = {"one.tex": b"First.\n", "two.tex": b"Second.\n", "three.tex": b"Third.\n"}
            self.commit_files({**files, "main.tex": (doc % "\\includeonly{one, two}").encode()})
            text = self.comparison_text(self.commit_files({"main.tex": (doc % "\\includeonly{one, three}").encode()}))
            for word in ("First", "Second", "Third"):
                self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_part_whose_name_a_command_gives_is_left_to_tex(self):
        """latexdiff finds no file for \\subfile{chapters/\\name}, which TeX reads. The comparison comes, and its warnings
        name the part when its change has no mark."""
        main = (
            "\\documentclass{article}\n\\usepackage{subfiles}\n\\newcommand\\name{one}\n\\begin{document}\nThe %s.\n"
            "\\subfile{chapters/\\name.tex}\n\\end{document}\n"
        )
        part = "\\documentclass[../main]{subfiles}\n\\begin{document}\nPart %s.\n\\end{document}\n"
        self.commit_files({"main.tex": (main % "oldword").encode(), "chapters/one.tex": (part % "before").encode()})
        built, job = self.build_comparison(
            self.commit_files({"main.tex": (main % "newword").encode(), "chapters/one.tex": (part % "after").encode()})
        )
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        self.assertIn(revision_execution.UNMARKED_FILES_NOTE % "chapters/one.tex", built.warnings)
        text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
        for word in ("oldword", "newword", "after"):
            self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk")
    def test_a_missing_subfile_ends_the_comparison(self):
        """latexdiff writes \\subfile{} for a \\subfile{part.tex} it does not find, which TeX passes over: the comparison
        would come without the part and without a word of it."""
        main = (
            "\\documentclass{article}\n\\usepackage{subfiles}\n\\begin{document}\nThe %s.\n"
            "\\subfile{chapters/one.tex}\n\\end{document}\n"
        )
        self.commit_files({"main.tex": (main % "oldword").encode()})
        built, _ = self.build_comparison(self.commit_files({"main.tex": (main % "newword").encode()}))
        self.assertEqual(built, refusal_values.StepFailed("diff_failed"))

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_line_goes_on_behind_an_import_that_tex_reads(self):
        """latexdiff writes a comment behind an \\import whose file it does not find, so the rest of the line was lost, with
        the closing brace when the \\import stands in a command's definition."""
        main = (
            "\\documentclass{article}\n\\usepackage{import}\n\\newcommand\\name{one}\n"
            "\\newcommand{\\fig}[1]{\\import{parts/}{#1.tex}}\n\\begin{document}\nThe %s.\n\n"
            "\\import{parts/}{\\name} Behind the import %s.\n\n\\fig{two}\n\\end{document}\n"
        )
        self.commit_files(
            {
                "main.tex": (main % ("oldword", "before")).encode(),
                "parts/one.tex": b"Part one.\n",
                "parts/two.tex": b"Part two.\n",
            }
        )
        text = self.comparison_text(self.commit_files({"main.tex": (main % ("newword", "after")).encode()}))
        for word in ("oldword", "newword", "Part one", "Part two", "Behind the import", "before", "after"):
            self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "bibtex", "pdftotext")
    def test_an_error_in_the_bibliography_is_the_manuscripts_own(self):
        """TeX meets an error of the bibliography on its second pass only. The manuscript alone was set in one, so its error
        counted as the comparison's, which did not come."""
        main = (
            "\\documentclass{article}\n\\begin{document}\nThe %s cites \\cite{a}.\n\\bibliographystyle{plain}\n"
            "\\bibliography{refs}\n\\end{document}\n"
        )
        bib = b"@book{a, author={A. Writer}, title={On \\nosuchcommand things}, publisher={P}, year=2020}\n"
        self.commit_files({"main.tex": (main % "oldword").encode(), "refs.bib": bib})
        built, job = self.build_comparison(self.commit_files({"main.tex": (main % "newword").encode()}))
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        self.assertTrue(any("nosuchcommand" in w for w in built.warnings), built.warnings)
        text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
        for word in ("oldword", "newword", "Writer"):
            self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_new_or_deleted_sentence_with_an_array_in_its_formula(self):
        """latexdiff boxes a formula with an array it knows. One sentence with any other, a package's or the document's own,
        stopped the whole comparison."""
        doc = (
            "\\documentclass{article}\n\\usepackage{mathtools}\n"
            "\\newenvironment{smat}{\\begin{smallmatrix}}{\\end{smallmatrix}}\n\\begin{document}\nThe %s environment.\n\n%s"
            "Same end.\n\\end{document}\n"
        )
        sentence = "The %s map \\(x = \\begin{%s} f & 0 \\\\ 0 & g \\end{%s} : V\\) is linear.\n\n"
        for name in ("smat", "psmallmatrix", "dcases"):
            with self.subTest(name=name):
                new = doc % (name, sentence % ("newword", name, name))
                self.commit_files({"main.tex": (doc % (name, "")).encode()})
                added = self.comparison_text(self.commit_files({"main.tex": new.encode()}))
                deleted = self.comparison_text(self.commit_files({"main.tex": (doc % (name, "")).encode()}))
                for text in (added, deleted):
                    self.assertIn("newword", text)
                    self.assertIn("linear.", text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_formula_that_starts_with_a_bracket_or_a_group_stays_whole(self):
        """latexdiff read a bracket or a group right behind the start of a display formula as arguments of an environment.
        It then wrote a command TeX does not know, so no comparison came, or kept only the last of several groups, so a
        part of an unchanged formula was missing on the page and nothing said so."""
        for formula, printed in (
            ("$$[A,B]=C$$", "[A, B] = C"),
            ("\\[[A,B]=C\\]", "[A, B] = C"),
            ("$${A}{B}{C}=D$$", "ABC = D"),
            ("\\begin{equation*}{A}{B}[C]=D\\end{equation*}", "AB[C] = D"),
            ("\\begin{align*}{A}{B}=D\\end{align*}", "AB = D"),
        ):
            with self.subTest(formula=formula):
                text = self.reworded_text("\\usepackage{amsmath}", "The WORD sentence.\n" + formula + "\nThe end.")
                for words in ("oldword", "newword", printed):
                    self.assertIn(words, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_picture_inside_another_one_stays_whole(self):
        """latexdiff ended a picture at the first \\end of that name, the inner one's. It compared what followed as running
        text and wrote it back torn, so no comparison came of a document with such a picture anywhere."""
        picture = (
            "\\begin{tikzpicture}\\node at (0,0) {\\begin{tikzpicture}\\node {inner};\\end{tikzpicture}};\n"
            "{\\node at (0,2) {behind WORD};}\\end{tikzpicture}"
        )
        text = self.reworded_text("\\usepackage{tikz}", "The WORD sentence.\n\n" + picture)
        for words in ("oldword", "newword", "inner", "behind newword"):
            self.assertIn(words, text)
        self.assertNotIn("behind oldword", text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_document_that_loads_ulem_its_own_way_is_compared(self):
        """latexdiff's preamble loads ulem with an option. A document that had loaded the package without it, or with
        another one, ended every comparison in LaTeX's "Option clash"."""
        for option in ("", "[normalbf]", "[normalem]"):
            with self.subTest(option=option):
                text = self.reworded_text("\\usepackage" + option + "{ulem}", "The \\uline{same} WORD sentence.")
                for word in ("oldword", "newword", "same"):
                    self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_the_manuscripts_own_error_does_not_cost_its_comparison(self):
        """A manuscript with a TeX error has a PDF on the screen, as TeX goes on behind the error; its comparison stopped at
        it, so no commit had a picture until the error was gone. The picture comes and its warnings name the error."""
        for name, broken, error in (
            ("unknown command", "\\gone{} ", "Undefined control sequence \\gone"),
            ("missing picture", "\\includegraphics{gone} ", "LaTeX Error: File `gone' not found."),
        ):
            with self.subTest(name=name):
                doc = (
                    "\\documentclass{article}\n\\usepackage{graphicx}\n\\begin{document}\n%sThe %s.\n\\end{document}\n"
                )
                self.commit_main(doc % (broken, "oldword"), "first")
                built, job = self.build_comparison(self.commit_main(doc % (broken, "newword"), "a word"))
                self.assertIsInstance(built, comparison.ComparisonBuilt, built)
                self.assertIn(revision_execution.OWN_ERRORS_NOTE % error, built.warnings)
                text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
                for word in ("oldword", "newword"):
                    self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_an_error_in_the_words_a_commit_took_away_does_not_cost_its_comparison(self):
        """The commit that repairs an error shows the old words, which bring the error back into the comparison. It is the old
        side's own, so the picture comes and names it."""
        doc = "\\documentclass{article}\n\\begin{document}\nThe %s.\n\\end{document}\n"
        self.commit_main(doc % "zero\u200bwidth oldword", "first")
        built, job = self.build_comparison(self.commit_main(doc % "newword", "repair"))
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        self.assertTrue(any("U+200B" in warning for warning in built.warnings), built.warnings)
        text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
        for word in ("oldword", "newword"):
            self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk")
    def test_an_error_the_marks_bring_still_ends_the_comparison(self):
        """Marks where TeX takes none are an error the manuscript does not have. Whether or not it has another one of its
        own, such a picture is not shown."""
        for own in ("", "\\gone{} "):
            with self.subTest(own=own):
                doc = "\\documentclass{article}\n\\begin{document}\n%s\\rule{%s}{1cm} The %s.\n\\end{document}\n"
                self.commit_main(doc % (own, "1cm", "oldword"), "first")
                head = self.commit_main(doc % (own, "2cm", "newword"), "a word")
                work = Path(tempfile.mkdtemp(prefix="work-", dir=self.repo))
                spec = revision_spec(head)
                for side, commit in (("old", spec.base), ("new", spec.head)):
                    self.assertIsNone(revision_execution.revision_snapshot(spec, commit, work / side))
                (work / "names.txt").write_text("rule\n")
                force = ["--append-textcmd=/work/names.txt", "--append-context2cmd=rule"]
                built = revision_execution._diff_and_build(spec, work, work, 60, force, "")
                self.assertEqual(built, refusal_values.StepFailed("compile_failed"))

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_document_whose_numbers_never_settle_is_compared(self):
        """latexmk gives up on a document that writes other references on every pass, though each pass makes a PDF."""
        flip = "\\makeatletter\\@ifundefined{flip}{\\immediate\\write\\@auxout{\\gdef\\string\\flip{}}}{}\\makeatother "
        doc = "\\documentclass{article}\n\\begin{document}\n" + flip + "The %s.\n\\end{document}\n"
        self.commit_main(doc % "oldword", "first")
        built, _ = self.build_comparison(self.commit_main(doc % "newword", "a word"))
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        self.assertIn(revision_execution.UNSETTLED_NOTE, built.warnings)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_length_in_plain_tex_is_not_torn(self):
        """latexdiff split \\vskip0.3cm behind the 0 and marked ".3cm" as new words, so a commit that added such a length
        had no comparison."""
        for length in ("\\vskip0.3cm", "\\hskip -1.5 em plus 2pt minus .5pt ", "\\kern.5\\baselineskip "):
            with self.subTest(length=length):
                doc = "\\documentclass{article}\n\\begin{document}\nThe %s\nsentence.\n\\end{document}\n"
                self.commit_main(doc % "oldword", "first")
                text = self.comparison_text(self.commit_main(doc % ("newword\n\n" + length + "more"), "a length"))
                for word in ("oldword", "newword", "more"):
                    self.assertIn(word, text)
                self.assertNotIn("Limn", text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_manuscript_with_one_file_in_another_encoding_is_compared(self):
        """One old chapter in Latin-1 among UTF-8 ones, or a stray byte, stopped latexdiff, so the manuscript had no
        comparison at all. Every file is compared and TeX reads its own bytes."""
        main = (
            "\\documentclass{article}\n\\usepackage[utf8]{inputenc}\n\\usepackage[T1]{fontenc}\n\\begin{document}\n"
            "Déjà oldword.\n\n\\inputencoding{latin1}\n\\input{one}\n\\end{document}\n"
        )
        self.commit_files({"main.tex": main.encode(), "one.tex": "Le résumé earlyword.\n".encode("latin-1")})
        files = {"main.tex": main.replace("oldword", "newword").encode()}
        files["one.tex"] = "Le résumé très lastword.\n".encode("latin-1")
        text = self.comparison_text(self.commit_files(files))
        for word in ("Déjà", "oldword", "newword", "résumé", "très", "earlyword", "lastword"):
            with self.subTest(word=word):
                self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_an_included_chapter_the_commit_lacks_is_named(self):
        """TeX only warns of an \\include it has no file for, so such a manuscript has a PDF without the chapter; it had no
        comparison. The comparison comes, and its warnings name the chapter that is not in it."""
        doc = "\\documentclass{article}\n\\begin{document}\nThe %s.\n\\include{parts/gone}\n\\end{document}\n"
        self.commit_main(doc % "oldword", "first")
        built, job = self.build_comparison(self.commit_main(doc % "newword", "a word"))
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        self.assertIn(revision_execution.MISSING_FILES_NOTE % "parts/gone.tex", built.warnings)
        text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
        for word in ("oldword", "newword"):
            self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_an_input_the_document_does_not_lack_is_left_to_tex(self):
        """latexdiff --flatten finds no file for \\input{glyphtounicode}, which TeX has in its own tree, nor for an
        \\input TeX never runs (a false branch, words set verbatim). The document is whole without them, so its
        comparison builds and shows the change."""
        doc = (
            "\\documentclass{article}\n\\input{glyphtounicode}\n\\pdfgentounicode=1\n\\begin{document}\n"
            "\\iffalse\n\\input{gone}\n\\fi\nThe %s sentence.\n"
            "\\begin{verbatim}\n\\input{chapters/one}\n\\end{verbatim}\n\\end{document}\n"
        )
        self.commit_main(doc % "oldword", "first")
        text = self.comparison_text(self.commit_main(doc % "newword", "a word"))
        for word in ("oldword", "newword", "chapters/one"):
            with self.subTest(word=word):
                self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk")
    def test_a_comparison_never_builds_without_a_file_the_document_reads(self):
        """A file the document reads and its commit does not hold ends in diff_failed, whose text names a missing file,
        and never in a PDF that is silently short of it: an \\input, and an \\input only the old side lacks, whose text
        would all look new. (An \\include is a warning to TeX: test_an_included_chapter_the_commit_lacks_is_named.)"""
        doc = "\\documentclass{article}\n\\begin{document}\n%s\n%s sentence.\n\\end{document}\n"
        for name, read, files in (
            ("input", "\\input{gone}", {}),
            ("input the old side lacks", "\\input{late}", {"late.tex": b"Written later.\n"}),
        ):
            with self.subTest(name=name):
                self.commit_main(doc % (read, "Old"), name)
                for late, data in files.items():  # commit_main adds it to the second commit
                    (self.src / late).write_bytes(data)
                head = self.commit_main(doc % (read, "New"), "reword")
                self.assertEqual(self.build_comparison(head)[0], refusal_values.StepFailed("diff_failed"))

    def included_change(self, include: str, name: str):
        """Build the comparison of a commit that rewords only the file name, which main.tex reads with include. Returns
        the outcome and the PDF's text ("" without a PDF)."""
        doc = "\\documentclass{article}\n\\newcommand\\parts{parts}\n\\begin{document}\nIntro.\n%s\n\\end{document}\n"
        self.commit_files({"main.tex": (doc % include).encode(), name: b"The oldword here.\n"})
        head = self.commit_files({name: b"The newword here.\n"})
        built, job = self.build_comparison(head)
        pdf = job / "revision.pdf"
        text = subprocess.check_output(["pdftotext", str(pdf), "-"], text=True) if pdf.exists() else ""
        return built, text

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_changed_file_only_tex_finds_is_named_as_unmarked(self):
        """latexdiff does not put these files' text into what it compares, but TeX reads them: their new text is in the
        PDF without a mark. The warnings say so for the file by name, and no longer that nothing is there to mark."""
        for include, name in (
            ("\\input{\\parts/one}", "parts/one.tex"),
            ("\\InputIfFileExists{two}{}{}", "two.tex"),
        ):
            with self.subTest(include=include):
                built, text = self.included_change(include, name)
                self.assertIsInstance(built, comparison.ComparisonBuilt, built)
                self.assertIn("newword", text)
                self.assertNotIn("oldword", text)
                self.assertEqual(built.warnings[1:], [revision_execution.UNMARKED_FILES_NOTE % name])

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_every_way_to_write_an_input_marks_the_change_in_its_file(self):
        """An \\input without braces, with a quoted name, with a space before the brace, or before another one on its
        line reads the file like \\input{one}: the old words stand beside the new ones and nothing is left unmarked."""
        for number, (include, name) in enumerate(
            (
                ("\\input parts/bare\\par More.", "parts/bare.tex"),
                ('\\input{"parts/quoted name"}', "parts/quoted name.tex"),
                ('\\input "parts/quoted alone"', "parts/quoted alone.tex"),
                ("\\input {parts/spaced}", "parts/spaced.tex"),
                ("\\input{parts/first} \\input{parts/bare}", "parts/first.tex"),
            )
        ):
            with self.subTest(include=include, number=number):
                built, text = self.included_change(include, name)
                self.assertEqual(built, comparison.ComparisonBuilt([revision_execution.COMPARISON_NOTE]))
                self.assertIn("oldword", text)
                self.assertIn("newword", text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_change_in_an_imported_file_is_marked(self):
        """The import package's commands name a folder and a file in it, from the folder of the main file. The old words
        come from the old side's file, not from the new side's, which would show the new text as if nothing changed."""
        self.commit_files(
            {"parts/second.tex": b"Second.\n", "parts/outer.tex": b"Outer.\n\n\\subimport{deep/}{inner}\n"}
        )
        for number, (include, name) in enumerate(
            (
                ("\\import{parts/}{plain}", "parts/plain.tex"),
                ("\\import{parts/deep/} {spaced}", "parts/deep/spaced.tex"),
                ("\\inputfrom{parts/}{from}", "parts/from.tex"),
                ("\\import{./}{here}", "here.tex"),
                ("\\import{parts/}{plain} \\import{parts/}{second}", "parts/plain.tex"),
                ("\\import{parts/}{outer}", "parts/deep/inner.tex"),
                ("\\subimport{parts/}{sub}", "parts/sub.tex"),
            )
        ):
            with self.subTest(include=include, number=number):
                built, text = self.included_change(include, name)
                self.assertEqual(built, comparison.ComparisonBuilt([revision_execution.COMPARISON_NOTE]))
                self.assertIn("oldword", text)
                self.assertIn("newword", text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_an_import_that_only_tex_reads_still_finds_its_folder(self):
        """A file latexdiff does not expand is read by TeX as it stands in the snapshot. An \\import in it names the
        folder the author wrote, so the comparison builds and the unchanged file is no unmarked change."""
        doc = (
            "\\documentclass{article}\n\\usepackage{import}\n\\newcommand\\parts{parts}\n\\begin{document}\n"
            "The %s here.\n\n\\input{\\parts/one}\n\\end{document}\n"
        )
        self.commit_files(
            {
                "main.tex": (doc % "oldword").encode(),
                "parts/one.tex": b"\\import{deep/}{two}\n",
                "deep/two.tex": b"Deepest.\n",
            }
        )
        built, job = self.build_comparison(self.commit_files({"main.tex": (doc % "newword").encode()}))
        self.assertEqual(built, comparison.ComparisonBuilt([revision_execution.COMPARISON_NOTE]))
        text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
        for word in ("oldword", "newword", "Deepest"):
            self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_the_warnings_name_the_changes_that_have_no_mark(self):
        """latexdiff takes a table as one piece and does not compare the macros of the preamble: the PDF has the new cell
        and the macro's new text, the old ones are nowhere and no mark is drawn. The warnings say so of both."""
        doc = (
            "\\documentclass{article}\n\\newcommand\\size{%s}\n\\begin{document}\n"
            "\\begin{tabular}{ll}Size & %s\\\\\\end{tabular}\n\nThe %s sentence, \\size.\n\\end{document}\n"
        )
        self.commit_main(doc % ("oldmacro", "oldcell", "oldword"), "first")
        built, job = self.build_comparison(self.commit_main(doc % ("newmacro", "newcell", "newword"), "reword"))
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
        self.assertEqual([word in text for word in ("oldword", "oldmacro", "oldcell")], [True, False, False])
        for kind in ("표", "매크로"):
            with self.subTest(kind=kind):
                self.assertIn(kind, built.warnings[0])

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_percent_sign_in_a_link_hides_no_change(self):
        """TeX prints the percent sign of a link's address; latexdiff takes it for the start of a comment. The words after
        such a link are compared, a new link builds, and every address is printed as the author wrote it, also with the
        url package alone and in a file that only TeX reads."""
        link = "\\url{http://a.example/a%20b}"
        for name, package, old, new in (
            ("words after a link", "hyperref", link + " The oldword.", link + " The newword."),
            ("url package alone", "url", link + " The oldword.", link + " The newword."),
            ("new url", "hyperref", "The oldword.", "The newword. See " + link + " for more."),
            ("new href", "hyperref", link + " oldword.", link + " newword \\href{http://b.example/%7Ec}{here}."),
            (
                "link gone",
                "hyperref",
                link + " oldword \\href[page=2]{http://b.example/%7Ec}{here}.",
                link + " newword.",
            ),
        ):
            with self.subTest(name=name):
                doc = (
                    "\\documentclass{article}\n\\usepackage{%s}\n\\newcommand\\parts{parts}\n\\begin{document}\n"
                    "%s\n\n\\input{\\parts/one}\n\\end{document}\n"
                )
                self.commit_files(
                    {"main.tex": (doc % (package, old)).encode(), "parts/one.tex": b"\\url{http://c.example/%28d}\n"}
                )
                built, job = self.build_comparison(self.commit_files({"main.tex": (doc % (package, new)).encode()}))
                self.assertEqual(built, comparison.ComparisonBuilt([revision_execution.COMPARISON_NOTE]))
                text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
                for word in ("oldword", "newword", "http://a.example/a%20b", "http://c.example/%28d"):
                    self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_marked_change_in_a_listing_is_not_called_no_difference(self):
        """latexdiff marks the changed lines of a verbatim or lstlisting block, the old line above the new one. When
        nothing else changed, the warnings do not say that the comparison has no difference to show."""
        for kind in ("verbatim", "lstlisting"):
            with self.subTest(kind=kind):
                doc = (
                    "\\documentclass{article}\n\\usepackage{listings}\n\\begin{document}\nThe code:\n"
                    "\\begin{%s}\nlimit = %%s\nkept = 1\n\\end{%s}\n\\end{document}\n"
                ) % (kind, kind)
                self.commit_main(doc % "oldvalue", kind)
                built, job = self.build_comparison(self.commit_main(doc % "newvalue", "reword"))
                self.assertIsInstance(built, comparison.ComparisonBuilt, built)
                text = subprocess.check_output(["pdftotext", str(job / "revision.pdf"), "-"], text=True)
                letters = "".join(text.split())  # listings sets each letter in a column of its own
                self.assertEqual([word in letters for word in ("oldvalue", "newvalue")], [True, True])
                self.assertNotIn(revision_execution.NO_MARKS_NOTE, built.warnings)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_manuscript_in_an_eight_bit_encoding_is_compared(self):
        """latexdiff reads UTF-8 unless told otherwise, and stops at the first accented letter of a Latin-1 file. The
        comparison of such a manuscript, its chapter in a file of its own, builds with its accents."""
        main = (
            "\\documentclass{article}\n\\usepackage[latin1]{inputenc}\n\\usepackage[T1]{fontenc}\n"
            "\\begin{document}\n\\input{one}\n\\end{document}\n"
        )
        self.commit_files({"main.tex": main.encode(), "one.tex": "Le résumé oldword déjà vu.\n".encode("latin-1")})
        text = self.comparison_text(
            self.commit_files({"one.tex": "Le résumé newword déjà très vu.\n".encode("latin-1")})
        )
        for word in ("résumé", "oldword", "newword", "déjà", "très"):
            with self.subTest(word=word):
                self.assertIn(word, text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_file_tex_wrote_or_nobody_changed_is_no_unmarked_change(self):
        """TeX also reads files the commit does not hold, which it wrote itself in this build, and files both sides hold
        alike. Neither is a change of the manuscript, so the comparison has no warning but its standing note."""
        doc = (
            "\\documentclass{article}\n\\newwrite\\w\n\\begin{document}\n\\immediate\\openout\\w=made.tex\n"
            "\\immediate\\write\\w{Made.}\\immediate\\closeout\\w\n\\InputIfFileExists{made}{}{}\n"
            "\\InputIfFileExists{same}{}{}\nThe %s here.\n\\end{document}\n"
        )
        self.commit_files({"main.tex": (doc % "oldword").encode(), "same.tex": b"Same.\n"})
        built, _ = self.build_comparison(self.commit_files({"main.tex": (doc % "newword").encode()}))
        self.assertEqual(built, comparison.ComparisonBuilt([revision_execution.COMPARISON_NOTE]))

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_text_command_that_breaks_the_build_falls_back_to_plain_latexdiff(self):
        """A comparison that built before issue #162's fix never stops building because of the text-command list. The
        classifier is strict enough that no accepted macro was found whose marked argument breaks the build, so this
        forces one through the seam: \\see hands its argument to \\ref, and latexdiff's markup inside it does not
        compile. The comparison is built again with plain latexdiff, shows the plain paragraph's change, and says so
        in its warnings and its build log."""
        self.commit_main(SEE_ALSO, "cross-reference")
        head = self.commit_main(
            SEE_ALSO.replace("oldopening", "newopening").replace("\\see{sec:alpha}", "\\see{sec:beta}"),
            "point at the other section",
        )
        built, dest = self.build_comparison(head, forced=("see",))
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        self.assertEqual(
            built.warnings[:2], [revision_execution.COMPARISON_NOTE, revision_execution.TEXT_COMMANDS_FALLBACK_NOTE]
        )
        self.assertTrue((dest / "build.log").read_text().startswith(revision_execution.TEXT_COMMANDS_FALLBACK_LOG))
        text = subprocess.check_output(["pdftotext", str(dest / "revision.pdf"), "-"], text=True)
        self.assertIn("oldopening", text)
        self.assertIn("newopening", text)

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_a_text_command_run_that_builds_is_kept_without_fallback(self):
        """When the run with the document's text commands builds, it is the comparison: no fallback note in the
        warnings or the log, and the deleted words inside the macros are there (a plain latexdiff run would hide
        them)."""
        self.commit_main(REPLY_LETTER, "reply letter")
        head = self.commit_main(
            REPLY_LETTER.replace("oldsecond", "newsecond").replace("oldthird", "newthird"), "reword the replies"
        )
        built, dest = self.build_comparison(head)
        self.assertIsInstance(built, comparison.ComparisonBuilt, built)
        self.assertNotIn(revision_execution.TEXT_COMMANDS_FALLBACK_NOTE, built.warnings)
        self.assertFalse((dest / "build.log").read_text().startswith(revision_execution.TEXT_COMMANDS_FALLBACK_LOG))
        text = subprocess.check_output(["pdftotext", str(dest / "revision.pdf"), "-"], text=True)
        self.assertIn("oldsecond", text)
        self.assertIn("oldthird", text)

    @needs_tex("bwrap", "latexdiff", "latexmk")
    def test_a_comparison_that_does_not_build_is_retried_only_after_a_text_command_run(self):
        """A new side that TeX makes no PDF of (it asks the terminal, an error it cannot pass) fails either way. Without text commands the one run is already plain
        latexdiff's, so it is not repeated (no fallback line in the log); with a list the plain run follows, and its
        failure, compile_failed, is the answer."""
        self.commit_main(SEE_ALSO, "cross-reference")
        head = self.commit_main(SEE_ALSO.replace("oldopening", "\\read -1 to \\x newopening"), "break the build")
        for forced, retried in (((), False), (("see",), True)):
            with self.subTest(forced=forced):
                built, dest = self.build_comparison(head, forced=forced)
                self.assertEqual(built, refusal_values.StepFailed("compile_failed"))
                log = (dest / "build.log").read_text()
                self.assertEqual(log.startswith(revision_execution.TEXT_COMMANDS_FALLBACK_LOG), retried)


# ---------------------------------------------------------------- pin-scoped changes (v0.3, issue #9): the scoped source diff and comparison PDF


class ScopedSourceDiff(ScopedRepo):
    """GET /api/revision-diff?pin= over a real git repository."""

    def test_each_pin_sees_only_its_hunks_and_the_rest_folded(self):
        """The issue #9 case over HTTP: each of three pins in one commit gets only its hunk; the rest is in other_diff."""
        want = {
            self.p1: ("changes", "apples and pears", ("blueberries", "Gamma")),
            self.p2: ("inferred", "blueberries", ("pears", "Gamma")),
            self.p3: ("inferred", "Gamma", ("pears", "blueberries")),
        }
        for pid, (source, mine, others) in want.items():
            with self.subTest(pin=pid):
                code, d = self.diff(self.fix, pid)
                self.assertEqual(code, 200, d)
                s = d["scope"]
                self.assertEqual((s["pin"], s["mode"], s["source"], s["hunks"], s["other"]), (pid, "pin", source, 1, 2))
                self.assertIn(mine, s["diff"])
                for o in others:
                    self.assertNotIn(o, s["diff"])
                    self.assertIn(o, s["other_diff"])
                self.assertIn("pears", d["diff"])  # the whole-commit diff is still there, unchanged
                self.assertIn("blueberries", d["diff"])

    def test_scoped_hunk_header_keeps_the_commits_line_numbers(self):
        """The scoped hunk of a pin after an insertion carries the commit's real new-side numbers."""
        d = self.diff_ok(self.fix, self.p2)
        self.assertIn("@@ -8,7 +9,7 @@", d["scope"]["diff"])

    def test_a_commit_that_belongs_entirely_to_the_pin_is_shown_whole(self):
        """A commit that is all the pin's is mode commit: the viewer shows it as in 0.2.2 without extra controls."""
        d = self.diff_ok(self.solo, self.p4)
        s = d["scope"]
        self.assertEqual((s["mode"], s["hunks"], s["other"]), ("commit", 1, 0))
        self.assertNotIn("other_diff", s)

    def test_a_pin_the_commit_does_not_touch_gets_the_whole_commit(self):
        """A commit that touches none of the pin is mode commit with source none (0.2.2 view)."""
        d = self.diff_ok(self.solo, self.p2)
        self.assertEqual((d["scope"]["mode"], d["scope"]["source"], d["scope"]["hunks"]), ("commit", "none", 0))

    def test_revision_diff_without_pin_has_the_0_2_2_fields_only(self):
        """Backward compatibility: without ?pin= the response keys are exactly 0.2.2's."""
        code, d = self.diff(self.fix)
        self.assertEqual((code, sorted(d)), (200, ["diff", "id", "truncated"]))

    def test_diff_inter_hunk_context_config_cannot_merge_two_pins_blocks(self):
        """Review finding: a user's diff.interHunkContext must not glue two pins' blocks together."""
        # diff.interHunkContext would glue nearby -U0 hunks together and give both pins both edits
        self.git("config", "diff.interHunkContext", "10")
        ps.APP.RT.scope_cache.clear()
        d = self.diff_ok(self.fix, self.p2)
        self.assertEqual((d["scope"]["hunks"], d["scope"]["other"]), (1, 2))
        self.assertNotIn("pears", d["scope"]["diff"])

    def test_malformed_pin_is_400_and_unknown_pin_is_404(self):
        """The pin parameter is validated (400) and must be a pin of this document (404)."""
        self.assertEqual(self.diff(self.fix, "x")[0], 400)
        self.assertEqual(self.diff(self.fix, "-1")[0], 400)
        self.assertEqual(self.diff(self.fix, "999")[0], 404)

    def test_pin_on_a_file_renamed_in_the_commit_gets_its_edit_only(self):
        """A rename with an edit is attributed to a pin naming either file name; the other file's change stays other."""
        part = self.src / "part.tex"
        part.write_text("".join("Part line %d.\n" % i for i in range(1, 21)), encoding="utf-8")
        self.write(
            NEW.replace("Filler two.", "Filler two, reworded.").replace(
                "\\end{document}", "\\input{part}\n\\end{document}"
            )
        )
        self.commit("add a part")
        old_pin = self.add(lo=12, hi=12, note="part twelve")
        rows = records(ps.APP.snapshot_pins())
        find_pin(rows, old_pin)["file"] = str(part)
        find_pin(rows, old_pin)["anchor"] = anchor_of(part.read_text().split("\n"), 12, 12)
        write_records(rows)
        self.git("mv", "ms/part.tex", "ms/chapter.tex")
        chapter = self.src / "chapter.tex"
        chapter.write_text(chapter.read_text().replace("Part line 12.", "Part line twelve."), encoding="utf-8")
        self.write(self.main.read_text().replace("\\input{part}", "\\input{chapter}"))
        mv = self.commit("rename the part")
        ps.APP.pin_lifecycle.close_pin(
            old_pin,
            post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", old_pin),
            CloseRequest(ref=mv[:8]),
        )
        new_pin = self.add(lo=12, hi=12, note="chapter twelve")
        rows = records(ps.APP.snapshot_pins())
        find_pin(rows, new_pin)["file"] = str(chapter)
        write_records(rows)
        ps.APP.pin_lifecycle.close_pin(
            new_pin,
            post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", new_pin),
            CloseRequest(ref=mv[:8]),
        )
        for pid in (old_pin, new_pin):  # the pin may name the file before or after the rename
            with self.subTest(pin=pid):
                d = self.diff_ok(mv, pid)
                s = d["scope"]
                self.assertEqual((s["mode"], s["hunks"], s["other"]), ("pin", 1, 1))
                self.assertIn(
                    "diff --git a/ms/part.tex b/ms/chapter.tex\nrename from ms/part.tex\nrename to ms/chapter.tex\n",
                    s["diff"],
                )
                self.assertIn("+Part line twelve.", s["diff"])
                self.assertNotIn("input", s["diff"])
                self.assertIn("+\\input{chapter}", s["other_diff"])


class SquashMergedPins(AccessBase):
    """The owner's workflow (ADR-0005, accepted): a PR fixes three pins, is squash-merged into one commit on main, and
    only then does the agent close each pin with ref = "PR #7 (<squash hash>)" and `changes` in the squash commit's
    new-side numbers. Beta's fix is a sentence added two lines below the pin, which the pin's own range cannot find -
    only the recorded `changes` can. A fourth change in the same commit belongs to no pin."""

    def setUp(self):
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.main.write_text(OLD, encoding="utf-8")
        for args in (
            ("init", "--quiet"),
            ("config", "user.email", "t@example.com"),
            ("config", "user.name", "T"),
            ("add", "ms"),
            ("commit", "--quiet", "-m", "first"),
        ):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        self.pins = [
            self.add(lo=4, hi=4, note="alpha"),
            self.add(lo=11, hi=11, note="beta"),
            self.add(lo=18, hi=18, note="gamma"),
        ]
        new = (
            OLD.replace("Alpha paragraph talks about apples.", "Alpha paragraph talks about pears.")
            .replace("Filler five.\n", "Filler five.\nBeta follow-up sentence.\n")
            .replace("Filler seven.", "Filler 7.")
            .replace("Gamma paragraph talks about cherries.", "Gamma paragraph talks about plums.")
        )
        self.main.write_text(new, encoding="utf-8")
        t = time.time() + 5
        os.utime(self.main, (t, t))
        for args in (("add", "ms"), ("commit", "--quiet", "-m", "Resolve pins 1-3 (#7)")):
            subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)
        self.squash = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.repo, text=True).strip()
        self.ref = "PR #7 (%s)" % self.squash[:7]
        lines = new.split("\n")
        self.new_lines = {
            "alpha": lines.index("Alpha paragraph talks about pears.") + 1,
            "beta": lines.index("Beta follow-up sentence.") + 1,
            "gamma": lines.index("Gamma paragraph talks about plums.") + 1,
        }
        self.assertEqual(self.new_lines, {"alpha": 4, "beta": 14, "gamma": 19})
        for pid, key in zip(self.pins, ("alpha", "beta", "gamma"), strict=True):
            n = self.new_lines[key]
            code, d = self.call(
                "POST",
                "/api/pins/%d/close" % pid,
                {"reply": key, "ref": self.ref, "changes": [{"file": "main.tex", "lo": n, "hi": n}]},
            )
            self.assertEqual(code, 200, d)

    def test_each_pin_sees_its_own_change_in_the_squash_commit(self):
        """Owner workflow: squash commit of 3 pins, closed after the merge with changes in its numbers - each sees its own change."""
        want = {
            "alpha": ("+Alpha paragraph talks about pears.", ("follow-up", "plums", "Filler 7")),
            "beta": ("+Beta follow-up sentence.", ("pears", "plums", "Filler 7")),
            "gamma": ("+Gamma paragraph talks about plums.", ("pears", "follow-up", "Filler 7")),
        }
        for pid, key in zip(self.pins, ("alpha", "beta", "gamma"), strict=True):
            with self.subTest(pin=key):
                code, d = self.call("GET", "/api/revision-diff?commit=%s&pin=%d" % (self.squash, pid))
                self.assertEqual(code, 200, d)
                s = d["scope"]
                self.assertEqual((s["mode"], s["source"], s["hunks"], s["other"]), ("pin", "changes", 1, 3))
                mine, others = want[key]
                self.assertIn(mine, s["diff"])
                for o in others:
                    self.assertNotIn(o, s["diff"])
                    self.assertIn(o, s["other_diff"])
                spec = revision_spec(self.squash, pid)
                self.assertEqual(len(spec.scope), 1)

    def test_fix_next_to_the_pin_needs_changes_else_whole_commit(self):
        """Why agents always send changes: inference (overlap only) cannot find a fix placed next to the pin."""
        # the reason `changes` is what agents should send: beta's own range does not touch its fix
        rows = records(ps.APP.snapshot_pins())
        r = find_pin(rows, self.pins[1])
        r.pop("changes")
        write_records(rows)
        _, d = self.call("GET", "/api/revision-diff?commit=%s&pin=%d" % (self.squash, self.pins[1]))
        self.assertEqual((d["scope"]["mode"], d["scope"]["source"]), ("commit", "none"))

    def test_a_scope_decided_before_the_pin_changed_is_decided_again(self):
        """A decided scope is remembered per pin facts, not per pin number: once the recorded changes are gone, and
        once the pin's own lines differ, the same pin and commit get a new answer instead of the remembered one."""
        beta = self.pins[1]
        url = "/api/revision-diff?commit=%s&pin=%d" % (self.squash, beta)
        _, d = self.call("GET", url)
        self.assertEqual((d["scope"]["mode"], d["scope"]["source"]), ("pin", "changes"))
        rows = records(ps.APP.snapshot_pins())
        find_pin(rows, beta).pop("changes")
        write_records(rows)
        _, d = self.call("GET", url)
        self.assertEqual((d["scope"]["mode"], d["scope"]["source"]), ("commit", "none"))
        rows = records(ps.APP.snapshot_pins())
        find_pin(rows, beta).update(lo=self.new_lines["gamma"], hi=self.new_lines["gamma"])
        write_records(rows)
        _, d = self.call("GET", url)
        self.assertEqual((d["scope"]["mode"], d["scope"]["source"]), ("pin", "inferred"))
        self.assertIn("+Gamma paragraph talks about plums.", d["scope"]["diff"])

    def test_viewer_finds_the_squash_commit_from_a_pr_and_hash_ref(self):
        """The viewer's matchRevision picks the merged commit from ref = PR #N (hash)."""
        if not shutil.which("node"):
            self.skipTest("node not available")
        revs = revision_history(ps.APP.docs[0])["revisions"]
        out = run_node(
            extract_js_fn("matchRevision")
            + "\nconsole.log(JSON.stringify(matchRevision(%s,%s)));" % (json.dumps(self.ref), json.dumps(revs))
        )
        self.assertEqual(json.loads(out)["id"], self.squash)


class MergeCommitPins(AccessBase):
    """Pull requests merged with a merge commit while main left the document alone. `git log -- <paths>` leaves such a
    merge out, so the list never shows it; a pin closed with its hash or number must still show what it brought to main:
    the difference from its first parent."""

    def setUp(self):
        """A repository on main with the manuscript and one file outside it."""
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.main.write_text(OLD, encoding="utf-8")
        self.git("init", "--quiet", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        self.commit("first", "notes.txt")

    def git(self, *args):
        """Run git in the repository; returns its stdout (a failure raises)."""
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, subject, other=None):
        """Commit the manuscript, and a new line of the file `other` outside it when named; returns the commit."""
        if other:
            with (self.repo / other).open("a", encoding="utf-8") as f:
                f.write(subject + "\n")
        self.git("add", "-A", "ms", *([other] if other else []))
        self.git("commit", "--quiet", "-m", subject)
        return self.git("rev-parse", "HEAD")

    def edit(self, old, new):
        """Replace old by new in main.tex, with an mtime ahead so the server sees the change."""
        self.main.write_text(self.main.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        t = time.time() + 5
        os.utime(self.main, (t, t))

    def branch(self, name, *edits, other=None):
        """A branch off main with one commit making edits ((old, new) pairs); leaves main checked out."""
        self.git("checkout", "--quiet", "-b", name)
        for old, new in edits:
            self.edit(old, new)
        self.commit("Work on " + name, other)
        self.git("checkout", "--quiet", "main")

    def merge(self, number, *names):
        """Merge the branches into the branch checked out as GitHub does; returns the merge commit."""
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge pull request #%d from lab/topic" % number, *names)
        return self.git("rev-parse", "HEAD")

    def closed(self, note, ref):
        """A pin on the alpha line, closed with ref and that line as its change; returns its id."""
        pid = self.add(lo=4, hi=4, note=note)
        body = {"reply": "ok", "ref": ref, "changes": [{"file": "main.tex", "lo": 4, "hi": 4}]}
        code, d = self.call("POST", "/api/pins/%d/close" % pid, body)
        self.assertEqual(code, 200, d)
        return pid

    def listed(self):
        """The ids of GET /api/revisions."""
        return [row["id"] for row in self.call("GET", "/api/revisions")[1]["revisions"]]

    def shown(self, query):
        """The body of GET /api/revision-diff with query, which must succeed."""
        code, d = self.call("GET", "/api/revision-diff?" + query)
        self.assertEqual(code, 200, d)
        return d

    def refused(self, query, reason="commit_not_recent"):
        """Assert that GET /api/revision-diff with query answers 404 with reason."""
        code, d = self.call("GET", "/api/revision-diff?" + query)
        self.assertEqual((code, d.get("reason")), (404, reason), d)

    def two_pins_merged(self):
        """PR #42 changes Alpha and Beta and is merged; main then edits a line beside Alpha. Returns the merge."""
        self.branch("topic", ("talks about apples", "talks about pears"), ("talks about bananas", "talks about plums"))
        merge = self.merge(42, "topic")
        self.edit("Filler one.", "Filler 1.")
        self.later = self.commit("Edit another line")
        return merge

    def test_a_merge_the_list_leaves_out_shows_what_it_brought_to_main(self):
        """Named by its full hash, it answers its first-parent diff; the list still holds only the merged commits."""
        merge = self.two_pins_merged()
        self.assertNotIn(merge, self.listed())
        d = self.shown("commit=" + merge)
        self.assertEqual(d["diff"].strip(), self.git("diff", merge + "^1", merge, "--", "ms"))
        self.assertIn("+Beta paragraph talks about plums.", d["diff"])

    def test_a_pin_closed_with_the_merge_sees_its_own_change(self):
        """Every way a reference names the merge gives the pin's own block of it, from the lines the closer recorded -
        never the later commit beside the pin."""
        merge = self.two_pins_merged()
        for ref in (merge, merge[:7], "PR #42 (%s)" % merge[:8], "PR #42"):
            with self.subTest(ref=ref):
                pid = self.closed("alpha", ref)
                d = self.shown("pin=%d" % pid)
                scope = d["scope"]
                self.assertEqual(d["id"], merge)
                self.assertEqual((scope["mode"], scope["source"], scope["hunks"]), ("pin", "changes", 1))
                self.assertIn("+Alpha paragraph talks about pears.", scope["diff"])
                self.assertNotIn("plums", scope["diff"])
                self.assertEqual(self.shown("commit=%s&pin=%d" % (merge, pid)), d)
                self.assertEqual(len(revision_spec(merge, pid).scope), 1)  # the comparison PDF's new side

    def test_the_answer_is_the_same_when_main_edited_the_document_meanwhile(self):
        """Then git lists the merge itself; the pin's change is the same first-parent diff."""
        self.branch("topic", ("talks about apples", "talks about pears"))
        self.edit("Gamma paragraph", "The gamma paragraph")
        self.commit("Main edits the document")
        merge = self.merge(43, "topic")
        self.assertIn(merge, self.listed())
        d = self.shown("pin=%d" % self.closed("alpha", "PR #43 (%s)" % merge[:7]))
        self.assertEqual((d["id"], d["scope"]["source"]), (merge, "changes"))
        self.assertNotIn("+The gamma", d["diff"])

    def test_a_merge_of_several_branches_is_read_like_one(self):
        """Three parents, of which one branch changed the document."""
        self.branch("one", ("talks about apples", "talks about pears"))
        self.branch("two", other="notes.txt")
        merge = self.merge(44, "one", "two")
        self.assertEqual(len(self.git("rev-list", "--parents", "-n", "1", merge).split()), 4)
        self.assertNotIn(merge, self.listed())
        d = self.shown("pin=%d" % self.closed("alpha", merge[:7]))
        self.assertIn("+Alpha paragraph talks about pears.", d["diff"])

    def test_a_merge_that_brought_the_document_nothing_is_not_its_commit(self):
        """A merge that changed other files only, one that took main into a topic branch and one that main does not hold
        name no commit of this document, by hash or number."""
        self.branch("outside", other="notes.txt")
        outside = self.merge(45, "outside")
        self.branch("topic", other="notes.txt")
        self.edit("Filler one.", "Filler 1.")
        self.commit("Main moves on")
        self.git("checkout", "--quiet", "topic")
        from_main = self.merge(46, "main")
        self.git("checkout", "--quiet", "main")
        self.merge(47, "topic")
        self.branch("side", ("talks about apples", "talks about pears"))
        self.git("checkout", "--quiet", "-b", "elsewhere")
        unmerged = self.merge(48, "side")
        self.git("checkout", "--quiet", "main")
        self.merge(49, "side")  # main holds what the trial merge brought, by another merge
        for name, merge, number in (("outside", outside, 45), ("from main", from_main, 46), ("unmerged", unmerged, 48)):
            with self.subTest(name):
                self.refused("commit=" + merge)
                self.refused("pin=%d" % self.closed(name, "%s #%d" % (merge[:7], number)))

    def test_a_merge_older_than_the_history_window_is_refused_like_its_commits(self):
        """A merge is as old as the commit it brought: once that one leaves the window, so does the merge."""
        merge = self.two_pins_merged()
        with mock.patch.object(window_service, "REVISION_HISTORY_MAX", 1):
            self.assertEqual(self.listed(), [self.later])
            self.refused("commit=" + merge)

    def test_a_number_finds_a_merge_only_while_its_change_is_recent(self):
        """A number deeper than the first rows is another pull request's, as among the rows; a hash still names it."""
        merge = self.two_pins_merged()
        by_number, by_hash = self.closed("number", "PR #42"), self.closed("hash", merge[:7])
        with mock.patch.object(close_ref_service, "REVISION_RECENT", 1):
            self.refused("pin=%d" % by_number)
            self.assertEqual(self.shown("pin=%d" % by_hash)["id"], merge)

    def test_a_branch_named_like_the_hash_does_not_answer_for_it(self):
        """git reads abcdef1 as a branch of that name before a commit; the pin's commit is never that branch's tip."""
        self.branch("topic", ("talks about apples", "talks about pears"))
        self.merge(50, "topic")
        self.git("branch", "abcdef1")
        self.refused("pin=%d" % self.closed("alpha", "abcdef1"))

    def test_a_merge_that_dropped_an_unlisted_edit_does_not_show_it(self):
        """Main edits the document, then the merge takes the branch's file whole: git lists neither that edit nor the
        merge, so its text must not come back as the merge's old side - in the diff, by the pin or as a comparison PDF."""
        self.branch("topic", ("talks about apples", "talks about pears"))
        self.edit("Gamma paragraph", "SECRET-ON-MAIN")
        dropped = self.commit("Main edits the document")
        self.git("merge", "--quiet", "--no-ff", "--no-commit", "topic")
        self.git("checkout", "topic", "--", "ms")
        self.git("commit", "--quiet", "-m", "Merge pull request #51 from lab/topic")
        merge = self.git("rev-parse", "HEAD")
        self.assertTrue({dropped, merge}.isdisjoint(self.listed()))
        self.assertIn("-SECRET-ON-MAIN", self.git("diff", dropped, merge))
        pid = self.closed("alpha", "PR #51 (%s)" % merge[:7])
        for commit in (dropped, merge):
            self.refused("commit=" + commit)
        self.refused("commit=%s&pin=%d" % (merge, pid))
        self.refused("pin=%d" % pid)
        self.has_no_pdf(merge)

    def test_a_merge_that_brought_the_document_itself_has_no_old_side_to_hide(self):
        """The first parent holds none of the document's files, so nothing outside the history can be its text."""
        self.git("rm", "--quiet", "-r", "--cached", "ms")
        self.git("commit", "--quiet", "--amend", "-m", "Only notes")
        self.git("checkout", "--quiet", "-b", "topic")
        self.commit("Add the manuscript")
        self.git("checkout", "--quiet", "main")
        merge = self.merge(52, "topic")
        self.assertNotIn(merge, self.listed())
        self.assertIn("+Alpha paragraph talks about apples.", self.shown("commit=" + merge)["diff"])
        self.edit("Filler one.", "Filler 1.")
        later = self.commit("Later")
        with mock.patch.object(window_service, "REVISION_HISTORY_MAX", 1):  # the merged commit has left the window
            self.assertEqual(self.listed(), [later])
            self.refused("commit=" + merge)

    def test_a_number_names_its_own_merge_before_a_later_subject_that_holds_it(self):
        """A branch name, a revert and a later commit hold #42 too; PR #42 is the merge of that number."""
        merge = self.two_pins_merged()
        pid = self.closed("alpha", "PR #42")
        self.branch("after", ("Gamma paragraph", "Gamma passage"))
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge pull request #50 from lab/after-#42", "after")
        self.assertEqual(self.shown("pin=%d" % pid)["id"], merge)
        self.edit("Filler 1.", "Filler one again.")
        revert = self.commit('Revert "Merge pull request #42 from lab/topic"')
        self.assertIn(revert, self.listed())
        self.assertEqual(self.shown("pin=%d" % pid)["id"], merge)

    def test_a_status_poll_does_not_walk_the_history_again(self):
        """A comparison is asked about every second: at one HEAD the second poll of a merge, and of any commit for a pin
        whose reference names none, runs no more git than one of a listed commit does. A new HEAD is read afresh."""
        merge = self.two_pins_merged()
        lost, named = self.closed("lost", "PR #999"), self.closed("alpha", "PR #42")

        def polled(query):
            """The git commands one GET /api/revision-build runs in the revision modules."""
            ran = mock.Mock(wraps=git_service.git)
            read = mock.Mock(wraps=git_service.git_exec)
            with contextlib.ExitStack() as patched:
                for module in GIT_READERS:
                    for name, double in (("git", ran), ("git_exec", read)):
                        if hasattr(module, name):
                            patched.enter_context(mock.patch.object(module, name, double))
                self.assertEqual(self.call("GET", "/api/revision-build?" + query)[0], 200)
            return [call.args[0][0] for call in ran.call_args_list + read.call_args_list]

        polled("commit=" + self.later)
        plain = polled("commit=" + self.later)
        for query in ("commit=" + merge, "commit=%s&pin=%d" % (merge, named), "commit=%s&pin=%d" % (self.later, lost)):
            with self.subTest(query):
                self.assertGreater(len(polled(query)), len(plain))
                self.assertEqual(polled(query), plain)
        self.edit("Filler 1.", "Filler 2.")
        self.commit("Another line (#999)")
        self.assertEqual(self.shown("pin=%d" % lost)["id"], self.git("rev-parse", "HEAD"))

    def test_an_answer_git_could_not_give_is_asked_again(self):
        """A read that timed out refuses the merge once, as unreadable and not as a commit of no history; it is not
        remembered as no merge."""
        merge = self.two_pins_merged()
        real = history_access_service.git

        def slow(args, *rest):
            """git, whose diff times out."""
            return (None, "", "") if args[0] == "diff" else real(args, *rest)

        with mock.patch.object(history_access_service, "git", slow):
            self.refused("commit=" + merge, "diff_unreadable")
            self.refused("pin=%d" % self.closed("alpha", merge), "diff_unreadable")
        self.shown("commit=" + merge)

    def test_a_git_that_was_killed_has_not_said_that_there_is_no_merge(self):
        """git ended by a signal, at the merge's parents or at the hash a pin was closed with, is no answer: the request
        is refused as unreadable, and the next one is asked again."""
        merge = self.two_pins_merged()
        pin = self.closed("alpha", merge)
        real = git_service.git
        for word, asker, query in (
            ("--parents", history_access_service, "commit=" + merge),
            ("--quiet", close_ref_service, "pin=%d" % pin),
        ):

            def killed(args, *rest, word=word):
                """git, killed when word is among its arguments."""
                return (-9, "", "") if word in args else real(args, *rest)

            with self.subTest(word):
                with mock.patch.object(asker, "git", killed):
                    self.refused(query, "diff_unreadable")
                self.shown(query)

    def test_a_reference_git_could_not_read_shows_the_whole_commit(self):
        """The pin stands on the alpha line and was closed with another line of PR #42 as its change. While git cannot
        list the merges, which commit that line is of is not known: the whole commit is shown, and not the change at
        the pin's own line as if it were the pin's. The next request finds the recorded one."""
        self.branch("topic", ("talks about apples", "talks about pears"), ("talks about bananas", "talks about plums"))
        merge = self.merge(42, "topic")
        beta = 1 + self.main.read_text(encoding="utf-8").split("\n").index("Beta paragraph talks about plums.")
        pin = self.add(lo=4, hi=4, note="alpha")
        body = {"reply": "ok", "ref": "PR #42", "changes": [{"file": "main.tex", "lo": beta, "hi": beta}]}
        self.assertEqual(self.call("POST", "/api/pins/%d/close" % pin, body)[0], 200)
        query = "commit=%s&pin=%d" % (merge, pin)
        real = git_service.read_git

        def no_merges(args, *rest):
            """git, which does not list the merges."""
            return None if "--merges" in args else real(args, *rest)

        with mock.patch.object(close_ref_service, "read_git", no_merges):
            scope = self.shown(query)["scope"]
        self.assertEqual((scope["mode"], scope["source"]), ("commit", "none"), scope)
        scope = self.shown(query)["scope"]
        self.assertEqual((scope["mode"], scope["source"]), ("pin", "changes"), scope)
        self.assertIn("+Beta paragraph talks about plums.", scope["diff"])

    def test_a_hash_git_refuses_is_looked_for_in_the_history(self):
        """git may end the question for a hash with an error. The history has the merge, by its first digits and by its
        whole id, so the pin still shows it. While the history, or what else the repository has under those digits,
        cannot be read either, they name no commit: the pin is refused as unreadable and asked about again."""
        merge = self.two_pins_merged()
        real = git_service.git

        def fails_at(*words):
            """git, which ends with an error when one of words starts one of its arguments."""

            def git(args, *rest):
                """git, or its error."""
                failed = any(arg.startswith(words) for arg in args)
                return (128, "", "fatal: no answer") if failed else real(args, *rest)

            return git

        for ref in (merge[:7], merge):
            query = "pin=%d" % self.closed("alpha", ref)
            with self.subTest(ref), mock.patch.object(close_ref_service, "git", fails_at("--verify")):
                with mock.patch.object(history_access_service, "git", fails_at("rev-list")):
                    self.refused(query, "diff_unreadable")
                with mock.patch.object(close_ref_service, "git", fails_at("--verify", "--disambiguate")):
                    self.refused(query, "diff_unreadable")
                self.assertEqual(self.shown(query)["id"], merge)

    def two_merges_of_one_hash(self):
        """The ids of two merges of pull requests that start with the same 7 digits, both in main's history and neither
        in the list. What git keeps of each merge gets a number below its message until two ids meet."""
        self.branch("one", ("talks about apples", "talks about pears"))
        self.branch("two", ("talks about bananas", "talks about plums"))
        start, kept = self.git("rev-parse", "HEAD"), []
        for number, name in ((60, "one"), (61, "two")):
            kept.append(self.git("cat-file", "commit", self.merge(number, name)).encode())
            self.git("reset", "--quiet", "--hard", start)
        one, two = {}, {}
        for number in itertools.count():
            for raw, mine, others in ((kept[0], one, two), (kept[1], two, one)):
                text = raw + b"\nTrial %d\n" % number
                digits = hashlib.sha1(b"commit %d\0%s" % (len(text), text)).hexdigest()[:7]
                mine[digits] = text
                if digits in others:
                    return self.both_merged(text, others[digits])

    def both_merged(self, *texts):
        """Write the two merges git would keep as texts, move main to the first and merge the second; their ids."""
        write = ["git", "hash-object", "-t", "commit", "-w", "--stdin"]
        made = [subprocess.run(write, cwd=self.repo, check=True, capture_output=True, input=text) for text in texts]
        ids = [done.stdout.decode("ascii").strip() for done in made]
        self.git("reset", "--quiet", "--hard", ids[0])
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge the other", ids[1])
        return ids

    def test_a_short_hash_of_two_commits_names_neither(self):
        """Seven digits that two merges start with do not say which one closed the pin, so none is shown, also when only
        one of them is in the history. Each of the two answers to its whole id while the history has it."""
        merges = self.two_merges_of_one_hash()
        (digits,) = {merge[:7] for merge in merges}
        self.assertEqual(len(set(merges)), 2)
        self.assertTrue(set(merges).isdisjoint(self.listed()))
        for merge in merges:
            self.assertEqual(self.shown("pin=%d" % self.closed("whole", merge))["id"], merge)
        self.refused("pin=%d" % self.closed("short", digits))
        self.git("reset", "--quiet", "--hard", merges[0])
        self.assertEqual(self.shown("pin=%d" % self.closed("whole", merges[0]))["id"], merges[0])
        self.refused("pin=%d" % self.closed("short", digits))

    def test_a_branch_without_a_commit_has_no_merge_in_its_history(self):
        """A merge of another branch is not of the empty history of a new one: git, which knows no HEAD there, is not
        asked, and has not failed."""
        merge = self.two_pins_merged()
        self.git("checkout", "--quiet", "--orphan", "fresh")
        self.refused("commit=" + merge, "commit_not_recent")
        self.has_no_pdf(merge)

    def test_a_history_git_could_not_list_says_nothing_about_a_commit(self):
        """When the repository, HEAD or the list of commits cannot be read, a commit of the list and a merge outside it are refused as
        unreadable, alone, as a range and for a pin, and so is the PDF. The next request asks git again."""
        merge = self.two_pins_merged()
        pin = self.closed("alpha", merge)
        ask, run = git_service.git, git_service.git_exec

        def no_name(args, *rest):
            """git, which cannot tell the repository or HEAD in time."""
            return (None, "", "") if "rev-parse" in args else ask(args, *rest)

        def no_log(args, *rest):
            """git, whose log times out."""
            return refusal_values.StepFailed("timeout") if args[0] == "log" else run(args, *rest)

        for asker, name, slow in (
            (pathspec_service, "git", no_name),
            (window_service, "git", no_name),
            (window_service, "git_exec", no_log),
        ):
            with self.subTest(asker=asker.__name__, name=name), mock.patch.object(asker, name, slow):
                for commit in (merge, self.later):
                    self.refused("commit=" + commit, "diff_unreadable")
                    self.has_no_pdf(commit, "diff_unreadable")
                self.refused("pin=%d" % pin, "diff_unreadable")
                self.refused("commit=%s&base=%s" % (self.later, self.later), "diff_unreadable")
        self.has_pdf(merge)
        self.shown("pin=%d" % pin)

    def test_a_repository_without_a_commit_has_an_empty_window(self):
        """No commit yet is an answer, a folder git cannot read is none: the first has no rows, the second none to tell."""
        cache = window_service.WindowCache()
        with tempfile.TemporaryDirectory() as made:
            folder = Path(made)
            self.assertIsInstance(cache.rows(folder, ["a.tex"]), refusal_values.HistoryUnread)
            subprocess.run(["git", "init", "--quiet", str(folder)], check=True)
            self.assertEqual(cache.rows(folder, ["a.tex"]), [])
            for ref in ("PR #12", "a" * 40):  # a pin closed there names no commit, which is no failure of git
                self.assertEqual(close_ref_service.referenced_commit(folder, ["a.tex"], [], ref, cache), "")

    def test_a_pin_alone_needs_a_reference_and_a_document(self):
        """No reference is 404 commit_not_recent, an unknown pin 404 pin_not_in_doc, neither pin nor commit 400 - nor an
        empty commit or base beside the pin."""
        self.two_pins_merged()
        self.refused("pin=%d" % self.closed("alpha", ""))
        bad = (400, "bad_commit")
        for query, answer in (
            ("?pin=999", (404, "pin_not_in_doc")),
            ("", bad),
            ("?commit=&pin=1", bad),
            ("?pin=1&base=", bad),
        ):
            code, d = self.call("GET", "/api/revision-diff" + query)
            self.assertEqual((code, d["reason"]), answer)

    def merge_saying(self, subject, name):
        """Merge the branch with subject, bytes git keeps as they are; returns the merge commit."""
        said = self.repo.parent / "subject"
        said.write_bytes(subject + b"\n")
        self.git("merge", "--quiet", "--no-ff", "-F", str(said), name)
        said.unlink()
        return self.git("rev-parse", "HEAD")

    def test_nothing_in_a_merge_subject_is_read_as_a_commit(self):
        """A subject may hold a carriage return. What follows it is still the subject - never a row of its own, whose
        first word git would be given as a commit, or as an option. The pin's commit stays the merge of its number."""
        merge = self.two_pins_merged()
        for number, word in enumerate((b"side0", b"HEAD", b"--output=ms/main.tex")):
            self.branch("side%d" % number, other="notes.txt")
            self.merge_saying(b"Tidy\r%s Merge pull request #42 from lab/x" % word, "side%d" % number)
        held = self.main.read_bytes()
        pid = self.closed("alpha", "PR #42")
        for query in ("commit=%s&pin=%d" % (self.later, pid), "pin=%d" % pid):
            with self.subTest(query[:6]):
                self.assertRegex(self.shown(query)["id"], r"\A[0-9a-f]{40}\Z")
                self.assertEqual(self.main.read_bytes(), held)
        self.assertEqual(self.shown("pin=%d" % pid)["id"], merge)

    def test_only_a_full_commit_id_is_given_to_git_as_a_merge(self):
        """Any other word is no merge, and git - which could take it for an option or a branch - is not asked."""
        line, rows = history_access_service.MainLine(self.repo, "HEAD"), [{"id": "a" * 40}]
        with mock.patch.object(history_access_service, "git", side_effect=AssertionError("git was asked")):
            for word in ("", "HEAD", "main", "--all", "-n1", "a" * 39, "A" * 40, "a" * 40 + "\n"):
                with self.subTest(word):
                    self.assertEqual(history_access_service.read_merged_source(line, ["ms"], rows, word), "")

    def test_a_merge_subject_that_is_not_utf8_is_read(self):
        """One old merge titled in another encoding, with no header that says so, breaks no pin of the document."""
        merge = self.two_pins_merged()
        self.branch("side", other="notes.txt")
        self.merge_saying(b"placeholder", "side")
        said = subprocess.run(["git", "cat-file", "commit", "HEAD"], cwd=self.repo, check=True, capture_output=True)
        titled = said.stdout.replace(b"placeholder", "병합".encode("euc-kr"))
        write = ["git", "hash-object", "-t", "commit", "-w", "--stdin"]
        made = subprocess.run(write, cwd=self.repo, check=True, capture_output=True, input=titled)
        self.git("reset", "--quiet", "--hard", made.stdout.decode("ascii").strip())
        found, lost = self.closed("alpha", "PR #42"), self.closed("lost", "PR #999")
        self.assertEqual(self.shown("pin=%d" % found)["id"], merge)
        self.refused("pin=%d" % lost)
        self.assertEqual(self.shown("commit=%s&pin=%d" % (self.later, lost))["id"], self.later)

    def test_a_tag_of_a_merge_is_not_its_commit(self):
        """git reads an annotated tag's own hash as the commit it names; the tag's text is no history of the document."""
        merge = self.two_pins_merged()
        self.git("tag", "-a", "--no-sign", "-m", "TAG-NOTE", "v1", merge)
        tag = self.git("rev-parse", "refs/tags/v1")
        self.assertNotEqual(tag, merge)
        self.refused("commit=" + tag)
        self.refused("pin=%d" % self.closed("alpha", tag[:12]))

    def table(self, text, subject):
        """Commit ms/table.txt holding text; returns the commit."""
        (self.src / "table.txt").write_text(text + "\n", encoding="utf-8")
        return self.commit(subject)

    def table_read(self):
        """The manuscript reads ms/table.txt, a file of no suffix the history lists; both are committed."""
        self.edit("Gamma paragraph", r"\input{table.txt} Gamma paragraph")
        self.table("cell A", "Add a table")

    def has_pdf(self, commit):
        """Assert that commit may be asked for its comparison PDF."""
        code, d = self.call("GET", "/api/revision-build?commit=" + commit)
        self.assertEqual(code, 200, d)

    def has_no_pdf(self, commit, reason="commit_not_recent"):
        """Assert that no request for the comparison PDF of commit gets one: 404 with reason, nothing built."""
        for method, path, body in (
            ("POST", "/api/revision-build", {"commit": commit}),
            ("GET", "/api/revision-build?commit=" + commit, None),
            ("GET", "/api/revision-pdf?commit=" + commit, None),
        ):
            with self.subTest(method + " " + path[:20]):
                code, d = self.call(method, path, body)
                join_revision_workers(self)
                self.assertEqual((code, d.get("reason")), (404, reason), d)

    def test_a_range_never_ends_at_a_merge_the_list_leaves_out(self):
        """A merge outside the list is read alone, against its first parent. As the end of a range it is refused on
        every route, the comparison PDF's among them, though a listed commit starts the range."""
        merge = self.two_pins_merged()
        base = self.listed()[-1]
        self.has_pdf(merge)
        for method, path in (("GET", "revision-diff"), ("GET", "revision-build"), ("GET", "revision-pdf")):
            with self.subTest(path):
                code, d = self.call(method, "/api/%s?commit=%s&base=%s" % (path, merge, base))
                self.assertEqual((code, d.get("reason")), (404, "commit_not_recent"), d)
        code, d = self.call("POST", "/api/revision-build", {"commit": merge, "base": base})
        join_revision_workers(self)
        self.assertEqual((code, d.get("reason")), (404, "commit_not_recent"), d)

    def test_a_comparison_pdf_prints_no_text_the_merge_dropped(self):
        """The PDF is built from the whole folder, the source diff from the manuscript's own suffixes. Main edits the
        table and the merge drops that edit: the diff is what the branch did, but the old side of the PDF would print
        the dropped cell, which no listed commit holds."""
        self.table_read()
        self.branch("topic", ("talks about apples", "talks about pears"))
        dropped = self.table("SECRET-ON-MAIN", "Edit the table")
        self.git("merge", "--quiet", "--no-ff", "--no-commit", "topic")
        (self.src / "table.txt").write_text("cell A\n", encoding="utf-8")
        self.git("add", "ms")
        self.git("commit", "--quiet", "-m", "Merge pull request #51 from lab/topic")
        merge = self.git("rev-parse", "HEAD")
        self.assertTrue({dropped, merge}.isdisjoint(self.listed()))
        self.assertIn("+Alpha paragraph talks about pears.", self.shown("commit=" + merge)["diff"])
        self.has_no_pdf(merge)
        self.has_pdf(self.listed()[0])  # the commit it brought has its own, as before

    def test_a_comparison_pdf_prints_no_unlisted_text_both_its_sides_hold(self):
        """The cell came before the merge and went after it, in commits the list leaves out. The merge does not change
        it, yet both sides would print it. While it is checked out it is the manuscript on screen, and no secret."""
        self.table_read()
        self.branch("topic", ("talks about apples", "talks about pears"))
        self.table("SECRET-ON-MAIN", "Edit the table")
        merge = self.merge(51, "topic")
        self.assertEqual(self.git("show", merge + ":ms/table.txt"), "SECRET-ON-MAIN")
        self.has_pdf(merge)
        self.table("cell A", "Take the edit back")
        self.shown("commit=" + merge)
        self.has_no_pdf(merge)

    def test_a_comparison_pdf_prints_no_unlisted_text_the_merge_brought(self):
        """The branch ends with a commit of the table alone, which the list leaves out, and main takes that cell back
        later. Only the merge's own side holds it, and its PDF is refused as soon as the checkout does not."""
        self.table_read()
        self.git("checkout", "--quiet", "-b", "topic")
        self.edit("talks about apples", "talks about pears")
        self.commit("Edit the text")
        self.table("SECRET-ON-TOPIC", "Edit the table")
        self.git("checkout", "--quiet", "main")
        merge = self.merge(55, "topic")
        self.assertEqual(self.git("show", merge + "^1:ms/table.txt"), "cell A")
        self.has_pdf(merge)
        self.table("cell A", "Take the edit back")
        self.shown("commit=" + merge)
        self.has_no_pdf(merge)

    def test_a_comparison_pdf_may_print_what_a_listed_commits_own_prints(self):
        """A listed commit replaces a cell no listed commit holds. Its own comparison PDF prints that cell on the old
        side, so the merge right before it, which holds the cell too, keeps its PDF."""
        self.table_read()
        self.branch("topic", ("talks about apples", "talks about pears"))
        self.table("cell B", "Edit the table")
        merge = self.merge(56, "topic")
        self.edit("Filler one.", "Filler 1.")
        listed = self.table("cell C", "Edit the text and the table")
        self.assertEqual(self.git("rev-parse", listed + "^1"), merge)
        self.assertIn(listed, self.listed())
        self.assertNotIn(merge, self.listed())
        self.has_pdf(listed)
        self.has_pdf(merge)

    def test_a_merge_that_brought_other_files_too_keeps_its_comparison_pdf(self):
        """The branch changes the table and a figure after its last listed commit. The table is found in the checkout,
        then in a later listed commit; a picture is not looked for, as in the comparison of a listed commit."""
        self.table_read()
        self.git("checkout", "--quiet", "-b", "topic")
        self.edit("talks about apples", "talks about pears")
        self.commit("Edit the text")
        (self.src / "fig.png").write_bytes(b"\x89PNG first")
        (self.src / ".notes.txt").write_text("No comparison copies a dot-named file.\n", encoding="utf-8")
        self.table("cell B", "Edit the table and the figure")
        self.git("checkout", "--quiet", "main")
        merge = self.merge(53, "topic")
        self.assertNotIn(merge, self.listed())
        self.has_pdf(merge)
        (self.src / "fig.png").write_bytes(b"\x89PNG second")
        (self.src / ".notes.txt").unlink()
        self.commit("Another figure")
        self.edit("Filler one.", "Filler 1.")
        self.commit("A listed commit with that table")
        self.table("cell C", "Edit the table again")
        self.has_pdf(merge)

    def test_a_folder_git_could_not_list_has_no_pdf_until_it_can(self):
        """A listing cut at its bound tells nothing about the folder: the PDF is refused as unreadable, not as a commit
        of no history, and the refusal is not kept for the next request."""
        merge = self.two_pins_merged()
        for bound in ("READABLE_FILES_MAX", "FOLDER_FILES_MAX"):
            with self.subTest(bound), mock.patch.object(history_access_service, bound, 1):
                self.has_no_pdf(merge, "diff_unreadable")
        self.has_pdf(merge)

    def test_a_merge_git_could_not_judge_has_no_pdf_until_it_can(self):
        """Whichever git read of the merge times out, its PDF is refused as unreadable: neither a commit of no history
        nor a first commit. The next request asks git again."""
        merge = self.two_pins_merged()
        real = history_access_service.git
        for command, asked in (
            ("is it a merge", ["rev-list", "--parents"]),
            ("is it in HEAD", ["merge-base", "--is-ancestor"]),
            ("main's line", ["rev-list", "--first-parent"]),
            ("did it change the text", ["diff", "--quiet"]),
            ("who wrote the text", ["rev-list", "-1"]),
        ):

            def slow(args, *rest, asked=asked):
                """git, whose command asked times out."""
                return (None, "", "") if list(args[:2]) == asked else real(args, *rest)

            with self.subTest(command), mock.patch.object(history_access_service, "git", slow):
                self.has_no_pdf(merge, "diff_unreadable")
        self.has_pdf(merge)

    def test_a_first_parent_git_could_not_read_is_no_first_commit(self):
        """The merge is known already when the read of its parents times out: that is no commit without a parent."""
        merge = self.two_pins_merged()
        self.has_pdf(merge)
        real = comparison_spec.git

        def slow(args, *rest):
            """git, which cannot list a commit's parents."""
            return (None, "", "") if "--parents" in args else real(args, *rest)

        with mock.patch.object(comparison_spec, "git", slow):
            for commit in (merge, self.later):
                self.has_no_pdf(commit, "diff_unreadable")
        self.has_pdf(merge)

    def test_a_folder_is_judged_apart_for_each_build_root(self):
        """Two documents of one folder share the history window, but one may be built from the repository's root, where
        the merge dropped a line of main's notes."""
        self.table_read()
        self.branch("topic", ("talks about apples", "talks about pears"))
        self.commit("Main's notes", "notes.txt")
        self.git("merge", "--quiet", "--no-ff", "--no-commit", "topic")
        self.git("checkout", "topic", "--", "notes.txt")
        self.git("commit", "--quiet", "-m", "Merge pull request #54 from lab/topic")
        merge, cache = self.git("rev-parse", "HEAD"), window_service.WindowCache()
        repo, _, rows = window_service.revision_window(ps.APP.docs[0], windows=cache)
        self.assertNotIn(merge, [row["id"] for row in rows])
        self.assertTrue(history_access_service.folder_in_history(repo, "ms", rows, merge, cache))
        self.assertFalse(history_access_service.folder_in_history(repo, ".", rows, merge, cache))
        self.assertTrue(
            history_access_service.folder_in_history(repo, ".", rows, merge, cache, alone=True)
        )  # it is the HEAD

    def test_a_merge_is_judged_at_the_head_its_window_was_read_at(self):
        """HEAD is on another commit for a moment while the answer is worked out, and back: the merge is refused neither
        then nor for as long as HEAD stays."""
        merge = self.two_pins_merged()
        head, first = self.git("rev-parse", "HEAD"), self.git("rev-list", "--max-parents=0", "HEAD")
        real = history_access_service.git

        def moving(args, *rest):
            """git, with HEAD on the first commit whenever it does more than read HEAD or list the window."""
            if args[0] == "rev-parse" or "log" in args:
                return real(args, *rest)
            self.git("update-ref", "HEAD", first)
            try:
                return real(args, *rest)
            finally:
                self.git("update-ref", "HEAD", head)

        with mock.patch.object(history_access_service, "git", moving):
            self.call("GET", "/api/revision-diff?commit=" + merge)
        self.shown("commit=" + merge)

    def test_a_number_in_many_merges_costs_a_bounded_number_of_git_calls(self):
        """A tracker's number is in every branch name. Only the newest merges that hold it are asked about, HEAD's own
        line is read once for them all, and a merge past the limit is not found."""
        self.branch("text", ("talks about apples", "talks about pears"))
        self.git("merge", "--quiet", "--no-ff", "-m", "Merge branch 'text-#12'", "text")
        merge = self.git("rev-parse", "HEAD")
        for number in range(4):
            name = "fix-%d-#12" % number
            self.branch(name, other="notes.txt")
            self.git("merge", "--quiet", "--no-ff", "-m", "Merge branch '%s'" % name, name)
        past, within = self.closed("past", "issue #12"), self.closed("within", "#12")
        with mock.patch.object(close_ref_service, "REVISION_MERGES_TRIED", 4):
            with mock.patch.object(history_access_service, "git", wraps=history_access_service.git) as ran:
                self.refused("pin=%d" % past)
            asked = [call.args[0] for call in ran.call_args_list]
            self.assertEqual(sum("--parents" in args for args in asked), 4)
            self.assertEqual(sum("--first-parent" in args for args in asked), 1)
        with mock.patch.object(close_ref_service, "REVISION_MERGES_TRIED", 5):
            self.assertEqual(self.shown("pin=%d" % within)["id"], merge)


class ScopedErrorBodies(ScopedRepo):
    """Every refusal this PR adds, with its exact status and JSON body. Error strings are part of the agent contract
    (api.md), so moving the checks between layers (coding rule R3) must not change a byte of them."""

    # Since 0.3.4 every refusal also names a reason code (additive; src/limn/web/tests/test_errors.py). The text stays byte-identical.
    PIN_MSG = {"error": "pin 은 핀 번호(양의 정수)여야 합니다.", "reason": "bad_pin"}
    NOT_HERE = {"error": "이 문서의 핀이 아닙니다.", "reason": "pin_not_in_doc"}

    def raw(self, method, path, body=None):
        """(status, parsed JSON body) for one request, without AccessBase's lenient decoding."""
        h, data = {}, b""
        if body is not None:
            data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
        code, _, out = split_resp(talk_to(ps, req(method, path, data, h)))
        return code, json.loads(out)

    def test_revision_routes_refuse_a_bad_or_foreign_pin_with_the_same_bodies(self):
        """A malformed pin is 400 and a pin of no/another document is 404, on all three GET routes and the POST."""
        for route in ("revision-diff", "revision-build", "revision-pdf"):
            with self.subTest(route=route):
                self.assertEqual(self.raw("GET", "/api/%s?commit=%s&pin=abc" % (route, self.fix)), (400, self.PIN_MSG))
                self.assertEqual(self.raw("GET", "/api/%s?commit=%s&pin=0" % (route, self.fix)), (400, self.PIN_MSG))
                self.assertEqual(self.raw("GET", "/api/%s?commit=%s&pin=999" % (route, self.fix)), (404, self.NOT_HERE))
        for body, want in (
            ({"commit": self.fix, "pin": "2"}, (400, self.PIN_MSG)),
            ({"commit": self.fix, "pin": True}, (400, self.PIN_MSG)),
            ({"commit": self.fix, "pin": 0}, (400, self.PIN_MSG)),
            ({"commit": self.fix, "pin": 999}, (404, self.NOT_HERE)),
            (
                {"commit": self.fix, "pins": 1},
                (400, {"error": "허용되지 않는 비교 PDF 요청 필드입니다.", "reason": "unknown_fields"}),
            ),
        ):
            with self.subTest(body=body):
                self.assertEqual(self.raw("POST", "/api/revision-build", body), want)

    def test_close_refuses_malformed_changes_with_the_same_bodies(self):
        """Each rejection of the close body's `changes` keeps its status and message, and names the offending item."""
        pid = self.add(lo=2, hi=2, note="for the bodies")
        ok = {"file": "main.tex", "lo": 1, "hi": 1}
        cases = (
            ("x", 'changes 는 [{"file", "lo", "hi"}] 목록이어야 합니다.', "bad_changes"),
            ([ok] * 51, "changes 는 50개 이하여야 합니다.", "too_many_changes"),
            (
                [ok, {"file": "main.tex", "lo": 1}],
                "changes[1] 는 file·lo·hi 세 필드만 가진 객체여야 합니다.",
                "bad_changes",
            ),
            (
                [{"file": " ", "lo": 1, "hi": 1}],
                "changes[0].file 은 비어 있지 않은 경로 문자열이어야 합니다.",
                "bad_changes",
            ),
            (
                [{"file": "main.tex", "lo": 3, "hi": 2}],
                "changes[0] 의 lo·hi 는 1 ≤ lo ≤ hi ≤ 1000000 인 정수여야 합니다.",
                "bad_changes",
            ),
            (
                [{"file": "../x.tex", "lo": 1, "hi": 1}],
                "changes[0].file 은 원고 폴더(--manuscript) 안의 파일이어야 합니다.",
                "change_outside_manuscript",
            ),
        )
        for changes, msg, reason in cases:
            with self.subTest(msg=msg):
                self.assertEqual(
                    self.raw("POST", "/api/pins/%d/close" % pid, {"changes": changes}),
                    (400, {"error": msg, "reason": reason}),
                )
        self.assertFalse(self.pin(pid).get("done"))

    def build_status(self, pid):
        """Start the scoped build for pid on self.fix and wait for its final status."""
        ps.APP.revision_requests.start(
            ps.APP.docs[0],
            self.fix,
            pid,
            authority=post_authority(ps.APP.revision_requests, dict(LOCAL_ACTOR), "revision-build", ps.APP.docs[0]),
        )
        end = time.time() + 30
        while time.time() < end:
            st = ps.APP.revision_requests.status(ps.APP.docs[0], self.fix, pid)
            if st["state"] != "running":
                return st
            time.sleep(0.05)
        self.fail("scoped build did not finish")

    def test_scoped_build_failures_keep_their_status_bodies(self):
        """When the pin's blocks cannot be re-read, do not all come back, or name an unsafe path, the build status says
        so with the same error text and reason as before."""
        revision_spec(self.fix, self.p2)  # warm the scope cache: the spec is not re-read below
        real = commit_scope.revision_changes
        cases = (
            ("unreadable", lambda *a: None, "이 핀의 변경만 골라 적용하지 못했습니다.", "scope_failed"),
            ("mismatch", lambda *a: [], "이 핀의 변경을 커밋에서 다시 찾지 못했습니다.", "scope_failed"),
        )
        for name, fake, msg, reason in cases:
            with self.subTest(case=name), mock.patch.object(commit_scope, "revision_changes", side_effect=fake):
                st = self.build_status(self.p2)
                self.assertEqual((st["state"], st["error"], st["reason"]), ("error", msg, reason))
                shutil.rmtree(revision_jobs.revision_cache_root(ps.APP.docs[0], create=True))
        spec = revision_spec(self.fix, self.p2)
        bad = ("ms/../evil.tex", "ms/../evil.tex", 0, 1, 0, 1)
        evil = scoping.FileChange(bad[0], bad[1], (b"x\n",), (b"y\n",), (scoping.Block(0, 1, 0, 1),), False)
        with (
            mock.patch.object(comparison_spec, "revision_spec", return_value=spec._replace(scope=(bad,))),
            mock.patch.object(commit_scope, "revision_changes", return_value=[evil]),
        ):
            st = self.build_status(self.p2)
        self.assertEqual(
            (st["state"], st["error"], st["reason"]),
            ("error", "사본에 허용되지 않는 경로가 있습니다.", "unsafe_snapshot"),
        )
        self.assertFalse((self.repo / "evil.tex").exists())
        self.assertIs(commit_scope.revision_changes, real)


class ScopedPdf(ScopedRepo):
    """The scoped comparison PDF: spec and cache identity, build status fields, real sandboxed builds."""

    def test_spec_key_depends_on_pin_commit_and_hunk_set(self):
        """One cached comparison per (pin, commit, hunk set); a pin owning the whole commit shares the whole-commit key."""
        whole = revision_spec(self.fix)
        s1, s2 = revision_spec(self.fix, self.p1), revision_spec(self.fix, self.p2)
        self.assertEqual(whole.scope, ())
        self.assertEqual(len({whole.key, s1.key, s2.key}), 3)
        self.assertEqual(s1.key, revision_spec(self.fix, self.p1).key)  # stable
        # a pin whose commit is entirely its own shares the whole-commit comparison (and its cache)
        self.assertEqual(revision_spec(self.solo, self.p4).key, revision_spec(self.solo).key)
        # the recorded change set is part of the identity: a different set is a different comparison
        rows = records(ps.APP.snapshot_pins())
        find_pin(rows, self.p1)["changes"] = [{"file": str(self.main.resolve()), "lo": 12, "hi": 12}]
        write_records(rows)
        self.assertNotEqual(revision_spec(self.fix, self.p1).key, s1.key)

    def test_changes_recorded_by_an_earlier_close_are_ignored(self):
        """Review finding (rollback): changes whose changes_at is not this close's done_at are ignored."""
        # 0.2.2 (after a rollback) neither clears changes on reopen nor writes them on close: a set whose changes_at is
        # not this close's done_at belongs to an older close, so inference decides (alpha's own hunk), not those lines.
        rows = records(ps.APP.snapshot_pins())
        r = find_pin(rows, self.p1)
        self.assertEqual(r["changes_at"], r["done_at"])
        r["changes"] = [{"file": str(self.main.resolve()), "lo": 12, "hi": 12}]  # beta's line
        r["done_at"] = "2026-09-26 09:00:00"
        write_records(rows)
        d = self.diff_ok(self.fix, self.p1)
        self.assertEqual((d["scope"]["source"], "pears" in d["scope"]["diff"]), ("inferred", True))

    def test_status_without_pin_never_carries_another_requests_pin_fields(self):
        """Review finding: pin fields are per request; a shared whole-commit status must not leak them to pin-less requests."""

        def compile(spec, jobdir, timeout):
            (jobdir / "revision.pdf").write_bytes(minimal_pdf("x"))
            return comparison.ComparisonBuilt([])

        with mock.patch.object(revision_execution, "revision_compile", side_effect=compile):
            # shares the whole key
            code, d = self.call("POST", "/api/revision-build", {"commit": self.solo, "pin": self.p4})
            self.assertEqual((d["scope"], d["pin"]), ("commit", self.p4))
            end = time.time() + 10
            while (
                time.time() < end
                and self.call("GET", "/api/revision-build?commit=%s" % self.solo)[1]["state"] == "running"
            ):
                time.sleep(0.05)
        for path in ("/api/revision-build?commit=%s" % self.solo,):
            code, d = self.call("GET", path)
            self.assertEqual(d["state"], "ready")
            self.assertFalse(d.keys() & ScopeMeta.__annotations__.keys(), d)
        code, d = self.call("POST", "/api/revision-build", {"commit": self.solo})
        self.assertFalse(d.keys() & ScopeMeta.__annotations__.keys(), d)
        code, d = self.call("GET", "/api/revision-build?commit=%s&pin=%d" % (self.solo, self.p4))
        self.assertEqual((d["scope"], d["pin"]), ("commit", self.p4))

    def test_failed_pin_subset_is_answered_from_the_cache_without_rebuilding(self):
        """Review finding: a deterministic scoped failure is not rebuilt on every visit."""
        calls = []

        def fail(spec, jobdir, timeout):
            calls.append(spec.scope)
            return refusal_values.StepFailed("compile_failed")

        with mock.patch.object(revision_execution, "revision_compile", side_effect=fail):
            for _ in range(2):
                self.call("POST", "/api/revision-build", {"commit": self.fix, "pin": self.p2})
                end = time.time() + 10
                while (
                    time.time() < end
                    and self.call("GET", "/api/revision-build?commit=%s&pin=%d" % (self.fix, self.p2))[1]["state"]
                    == "running"
                ):
                    time.sleep(0.05)
            code, d = self.call("POST", "/api/revision-build", {"commit": self.fix, "pin": self.p2})
            self.assertEqual((d["state"], d["reason"], d["scope"]), ("error", "compile_failed", "pin"))
        self.assertEqual(len(calls), 1)  # built once; the whole commit still retries (0.2.2 behaviour)

    def test_build_routes_accept_pin_and_report_scope_fields(self):
        """POST/GET revision-build and revision-pdf take pin and report scope, pin, hunks and other."""
        seen = []

        def compile(spec, jobdir, timeout):
            seen.append(spec.scope)
            (jobdir / "revision.pdf").write_bytes(minimal_pdf("x"))
            return comparison.ComparisonBuilt([])

        with mock.patch.object(revision_execution, "revision_compile", side_effect=compile):
            code, d = self.call("POST", "/api/revision-build", {"commit": self.fix, "pin": self.p2})
            self.assertIn(code, (200, 202), d)
            self.assertEqual((d["scope"], d["pin"], d["hunks"], d["other"]), ("pin", self.p2, 1, 2))
            end = time.time() + 10
            while (
                time.time() < end
                and self.call("GET", "/api/revision-build?commit=%s&pin=%d" % (self.fix, self.p2))[1]["state"]
                == "running"
            ):
                time.sleep(0.05)
            code, d = self.call("GET", "/api/revision-build?commit=%s&pin=%d" % (self.fix, self.p2))
            self.assertEqual((d["state"], d["scope"]), ("ready", "pin"))
            code, _ = self.call("GET", "/api/revision-pdf?commit=%s&pin=%d" % (self.fix, self.p2))
            self.assertEqual(code, 200)
            # the whole commit was not built
            self.assertEqual(self.call("GET", "/api/revision-pdf?commit=%s" % self.fix)[0], 404)
            code, d = self.call("POST", "/api/revision-build", {"commit": self.solo, "pin": self.p4})
            self.assertEqual(d["scope"], "commit")
        self.assertEqual(len(seen[0]), 1)
        for bad in (
            {"commit": self.fix, "pin": "2"},
            {"commit": self.fix, "pin": True},
            {"commit": self.fix, "pin": 999},
            {"commit": self.fix, "pins": 1},
        ):
            with self.subTest(bad=bad):
                self.assertIn(self.call("POST", "/api/revision-build", bad)[0], (400, 404))

    @needs_tex("bwrap", "latexdiff", "latexmk", "pdftotext")
    def test_real_scoped_build_marks_only_the_pins_change(self):
        """With TeX: the sandboxed scoped PDF shows the pin's change and none of the others; the checkout is untouched."""
        dest = self.repo / "job-beta"
        dest.mkdir()
        status = revision_execution.revision_compile(revision_spec(self.fix, self.p2), dest, 60)
        self.assertIsInstance(status, comparison.ComparisonBuilt, status)
        text = subprocess.check_output(["pdftotext", str(dest / "revision.pdf"), "-"], text=True)
        self.assertIn("blueberries", text)
        self.assertIn("bananas", text)
        self.assertNotIn("pears", text)  # alpha's change is not applied
        self.assertIn("cherries", text)  # gamma is still there, unmarked
        self.assertNotIn("second alpha", text)
        whole = self.repo / "job-whole"
        whole.mkdir()
        revision_execution.revision_compile(revision_spec(self.fix), whole, 60)
        self.assertIn("pears", subprocess.check_output(["pdftotext", str(whole / "revision.pdf"), "-"], text=True))
        self.assertEqual(self.main.read_text(encoding="utf-8"), NEW.replace("Filler two.", "Filler two, reworded."))

    @needs_tex("bwrap", "latexdiff", "latexmk")
    def test_scoped_build_is_an_error_when_the_subset_does_not_compile(self):
        """With TeX: half of an environment fix alone does not compile; the error lets the viewer fall back."""
        # one commit opens an environment for one pin and closes it for another: each half alone does not compile
        base = NEW.replace("Filler two.", "Filler two, reworded.")
        self.write(
            base.replace("Filler one.", "\\begin{itemize}\\item Filler one.").replace(
                "Filler eight.", "Filler eight.\\end{itemize}"
            )
        )
        both = self.commit("wrap the fillers in a list")
        opener = self.add(lo=7, hi=7, note="open")
        ps.APP.pin_lifecycle.close_pin(
            opener,
            post_authority(ps.APP.pin_lifecycle.context().store, dict(LOCAL_ACTOR), "close", opener),
            CloseRequest(ref=both[:8], changes=(lifecycle_input.CloseChange(str(self.main.resolve()), 7, 7).record(),)),
        )
        spec = revision_spec(both, opener)
        self.assertEqual(len(spec.scope), 1)
        dest = self.repo / "job-half"
        dest.mkdir()
        self.assertIn(
            revision_execution.revision_compile(spec, dest, 60),
            (refusal_values.StepFailed("compile_failed"), refusal_values.StepFailed("diff_failed")),
        )
        whole = self.repo / "job-both"
        whole.mkdir()
        self.assertIsInstance(
            revision_execution.revision_compile(revision_spec(both), whole, 60), comparison.ComparisonBuilt
        )


class ScopeReviewRegressions(AccessBase):
    """Findings of the independent review of PR #13 (probes in /tmp/limn-rev13/probes, kept here as regressions)."""

    BASE = "".join("Line %d of the manuscript.\n" % i for i in range(1, 41))
    DOC = "\\documentclass{article}\n\\begin{document}\n" + BASE + "\\end{document}\n"

    def setUp(self):
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git not available")
        self.repo = self.src.parent
        self.main.write_text(self.DOC, encoding="utf-8")
        for args in (("init", "--quiet"), ("config", "user.email", "t@example.com"), ("config", "user.name", "T")):
            self.git(*args)
        self.commit("first")

    def git(self, *args):
        """Run git in the fixture repository and return its stdout."""
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def write(self, text, path=None):
        """Write a manuscript file with an mtime in the future, so the next pin sync sees the change."""
        p = path or self.main
        p.write_text(text, encoding="utf-8")
        t = time.time() + 5
        os.utime(p, (t, t))

    def commit(self, msg):
        """Commit everything under ms/ and return the full hash."""
        self.git("add", "-A", "ms")
        self.git("commit", "--quiet", "-m", msg)
        return self.git("rev-parse", "HEAD").strip()

    def scope(self, commit, pid):
        """The scope object of GET /api/revision-diff?commit=&pin=."""
        code, d = self.call("GET", "/api/revision-diff?commit=%s&pin=%d" % (commit, pid))
        self.assertEqual(code, 200, d)
        return d["scope"]

    def test_changes_recorded_for_one_commit_do_not_select_hunks_of_another(self):
        """M1: pin A closed with changes (line 12) for commit X; a later commit Y edits line 12 for another pin. On Y
        the recorded lines are not A's, so only inference may attribute (labelled inferred); on X they still decide."""
        pa = self.add(lo=12, hi=12, note="A")
        x = self.DOC.replace("Line 10 of", "Line TEN of")
        self.write(x)
        X = self.commit("fix A")
        code, d = self.call(
            "POST",
            "/api/pins/%d/close" % pa,
            {"ref": "PR #1 (%s)" % X[:7], "changes": [{"file": "main.tex", "lo": 12, "hi": 12}]},
        )
        self.assertEqual(code, 200, d)
        Y = self.commit_y(x)
        self.assertEqual(self.scope(X, pa)["source"], "changes")
        self.assertNotEqual(self.scope(Y, pa)["source"], "changes")
        self.assertEqual(self.scope(Y, pa)["source"], "inferred")

    def commit_y(self, x):
        """Commit Y: pin B's fix on line 12 and another change on line 32."""
        self.write(x.replace("Line TEN of", "Line TEN (B) of").replace("Line 30 of", "Line 30 (C) of"))
        return self.commit("fix B and C")

    def test_a_transient_git_failure_is_not_cached_as_whole_commit(self):
        """m1: one git timeout shows the whole commit once; the next request scopes again."""
        pa, _ = self.add(lo=5, hi=5, note="A"), self.add(lo=30, hi=30, note="B")
        self.write(self.DOC.replace("Line 3 of", "Line THREE of").replace("Line 28 of", "Line 28x of"))
        X = self.commit("fix A and B")
        self.call("POST", "/api/pins/%d/close" % pa, {"ref": X[:8]})
        real, calls = git_service.revision_exec, {"n": 0}

        def flaky(cmd, *a, **k):
            if "--raw" in cmd and calls["n"] == 0:
                calls["n"] += 1
                return refusal_values.StepFailed("timeout")
            return real(cmd, *a, **k)

        with mock.patch.object(git_service, "revision_exec", flaky):
            first = self.scope(X, pa)["mode"]
        self.assertEqual((first, self.scope(X, pa)["mode"]), ("commit", "pin"))

    def test_scope_cache_entries_are_bounded_by_the_response_cap(self):
        """m2: a huge commit's patches are stored cut at REVISION_DIFF_MAX + 1 bytes (enough to flag truncation)."""
        n = 6000
        big = self.src / "big.tex"
        self.write(("a" * 199 + "\n") * n, big)
        self.commit("big old")
        pa = self.add(lo=5, hi=5, note="A")
        self.write("".join((("b" * 199 + "\n") if i % 2 else ("a" * 199 + "\n")) for i in range(n)), big)
        self.write(self.DOC.replace("Line 3 of", "Line THREE of"))
        X = self.commit("big change + A")
        self.call(
            "POST", "/api/pins/%d/close" % pa, {"ref": X[:8], "changes": [{"file": "main.tex", "lo": 5, "hi": 5}]}
        )
        s = self.scope(X, pa)
        self.assertEqual((s["mode"], s["other_truncated"]), ("pin", True))
        sc = next(iter(ps.APP.RT.scope_cache.values()))
        self.assertLessEqual(max(len(sc.diff), len(sc.other_diff)), scoping.REVISION_DIFF_MAX + 1)

    def test_scope_computations_run_at_most_two_at_a_time(self):
        """m3: cache misses read the commit on the request thread; at most SCOPE_SLOTS (2) do so at once.

        The commit read is held open until the test lets it go, so the two slots are provably taken together (no
        reliance on two threads happening to overlap); only with all five requests started and both slots held is
        the read released. The short wait for a third reader can only miss a defect, never fail a correct build."""
        pins = [self.add(lo=3 + i, hi=3 + i, note="p%d" % i) for i in range(5)]
        self.write(self.DOC.replace("Line 1 of", "Line ONE of"))
        X = self.commit("one change")
        base = self.git("rev-parse", X + "^").strip()
        real, cond = commit_scope.revision_changes, threading.Condition()
        state = {"inside": 0, "peak": 0, "started": 0, "released": False}

        def held(*a, **k):
            """The commit read, entered and counted, then held until the test releases every reader."""
            with cond:
                state["inside"] += 1
                state["peak"] = max(state["peak"], state["inside"])
                cond.notify_all()
                cond.wait_for(lambda: state["released"], timeout=20)
                state["inside"] -= 1
            return real(*a, **k)

        repo, paths = pathspec_service.revision_scope(ps.APP.docs[0])
        revs = revision_history(ps.APP.docs[0])["revisions"]

        def request(pid):
            """One scoping request for pid, counted as started before it asks for a slot."""
            with cond:
                state["started"] += 1
                cond.notify_all()
            commit_scope.revision_pin_scope(
                ps.APP.docs[0], repo, tuple(paths), base, X, pid, revs, ps.APP.revision_context()
            )

        with mock.patch.object(commit_scope, "revision_changes", side_effect=held):
            ts = [threading.Thread(target=request, args=(pid,)) for pid in pins]
            for t in ts:
                t.start()
            try:
                with cond:
                    both = cond.wait_for(lambda: state["inside"] == 2 and state["started"] == len(pins), timeout=20)
                    third = cond.wait_for(lambda: state["inside"] > 2, timeout=0.2)
            finally:
                with cond:
                    state["released"] = True
                    cond.notify_all()
                for t in ts:
                    t.join(20)
        self.assertTrue(both, state)
        self.assertFalse(third, state)
        self.assertEqual(state["peak"], 2)
        self.assertEqual(state["inside"], 0)

    def test_pins_with_the_same_blocks_share_one_comparison_pdf(self):
        """m4: the comparison is keyed by (commit, block set), not by pin - two pins on the same fix build once."""
        pa, pb = self.add(lo=5, hi=5, note="A"), self.add(lo=5, hi=5, note="B")
        self.write(self.DOC.replace("Line 3 of", "Line THREE of").replace("Line 28 of", "Line 28x of"))
        X = self.commit("fix A and something else")
        ka, kb = (revision_spec(X, p).key for p in (pa, pb))
        self.assertEqual(ka, kb)
        self.assertNotEqual(ka, revision_spec(X).key)

    def test_scoped_comparisons_never_evict_whole_commit_ones(self):
        """m4: pin-scoped cache entries have their own limit, so many pins do not push out the whole-commit PDFs."""
        root = revision_jobs.revision_cache_root(ps.APP.docs[0], create=True)
        whole = [root / ("%064x" % i) for i in range(3)]
        scoped = [root / ("%064x" % (100 + i)) for i in range(comparison.REVISION_SCOPED_KEEP + 4)]
        for i, d in enumerate(whole + scoped):
            d.mkdir()
            if d in scoped:
                (d / comparison.SCOPED_MARK).write_text("")
            t = time.time() - 1000 + (i if d in whole else 500 + i)  # every scoped entry is newer
            os.utime(d, (t, t))
        revision_jobs.revision_prune(root, "f" * 64, ps.APP.RT.revision_jobs.active)
        self.assertTrue(all(d.exists() for d in whole))
        self.assertEqual(sum(d.exists() for d in scoped), comparison.REVISION_SCOPED_KEEP)

    def test_a_new_pin_comparison_leaves_every_whole_commit_one(self):
        """The six whole-commit comparisons a reader made are all still there after one of a pin's part is built, and
        the pin's own are six with the new one."""
        pid = self.add(lo=5, hi=5, note="A")
        self.write(self.DOC.replace("Line 3 of", "Line THREE of").replace("Line 28 of", "Line 28x of"))
        commit = self.commit("fix A and something else")
        root = revision_jobs.revision_cache_root(ps.APP.docs[0], create=True)
        whole = [root / ("%064x" % i) for i in range(comparison.REVISION_CACHE_KEEP)]
        scoped = [root / ("%064x" % (100 + i)) for i in range(comparison.REVISION_SCOPED_KEEP)]
        for d in whole + scoped:
            d.mkdir()
            if d in scoped:
                (d / comparison.SCOPED_MARK).write_text("")
        with mock.patch.object(
            revision_execution, "revision_compile", return_value=refusal_values.StepFailed("timeout")
        ):
            code, started = self.call("POST", "/api/revision-build", {"commit": commit, "pin": pid})
            self.assertEqual((code, started["scope"]), (202, "pin"), started)
            join_revision_workers(self)
        self.assertEqual([d.exists() for d in whole], [True] * len(whole))
        self.assertEqual(sum((d / comparison.SCOPED_MARK).exists() for d in root.iterdir()), len(scoped))

    def test_a_synthetic_tree_that_cannot_be_written_is_a_scope_failure(self):
        """m5: an OSError while writing the synthetic tree is the ScopeUnwritable refusal, reported as scope_failed
        (deterministic, answered from the cache) - not a generic build_failed with a traceback."""
        dest = Path(self.tmp.name) / "dest"
        dest.mkdir()
        (dest / "main.tex").write_text("x")
        spec = comparison.RevisionSpec(self.repo, "ms", Path("main.tex"), "a" * 40, "b" * 40, "k" * 64)
        with (
            mock.patch.object(commit_scope, "revision_changes", return_value=[]),
            mock.patch.object(
                revision_execution, "plan_scope_writes", return_value=[scoping.ScopeWrite("main.tex/x.tex", b"x")]
            ),
        ):
            refused = revision_execution.revision_apply_scope(spec, dest)
        self.assertEqual(refused, scoping.ScopeUnwritable())
        err = scope_http_error(refused)
        self.assertEqual((err.code, err.body["reason"]), (422, "scope_failed"))

    def test_a_file_that_becomes_a_symlink_is_never_applied_as_text(self):
        """m6: a file -> symlink type change has no blocks (one of the other changes, shown with its modes), and the
        synthetic tree keeps the old regular file instead of the link's target text."""
        sec = self.src / "sec.tex"
        self.write("Section text.\n", sec)
        self.write(self.DOC.replace("\\end{document}", "\\input{sec}\n\\end{document}"))
        self.commit("add sec")
        pa = self.add(lo=5, hi=5, note="A")
        sec.unlink()
        os.symlink("/etc/hostname", sec)
        self.write(self.main.read_text().replace("Line 3 of", "Line THREE of"))
        X = self.commit("typechange sec + A")
        code, d = self.call(
            "POST", "/api/pins/%d/close" % pa, {"ref": X[:8], "changes": [{"file": "main.tex", "lo": 5, "hi": 5}]}
        )
        self.assertEqual(code, 200, d)  # (a changes item naming sec.tex resolves outside the folder: 400)
        s = self.scope(X, pa)
        self.assertEqual((s["mode"], s["source"], s["hunks"], s["other"]), ("pin", "changes", 1, 1))
        self.assertIn("new mode 120000", s["other_diff"])
        spec = revision_spec(X, pa)
        dest = Path(self.tmp.name) / "dest"
        revision_execution.revision_snapshot(spec, spec.base, dest)
        revision_execution.revision_apply_scope(spec, dest)
        self.assertFalse((dest / "sec.tex").is_symlink())
        self.assertEqual((dest / "sec.tex").read_text(), "Section text.\n")


# ---------------------------------------------------------------- pure rules of the comparison build and its status


class LsTreeRows(unittest.TestCase):
    """parse_ls_tree_row reads one `git ls-tree -r -l -z` row into a file of the build root, or refuses it."""

    OID = "a" * 40

    def row(self, name: bytes, mode: bytes = b"100644", kind: bytes = b"blob", size: bytes = b"12") -> bytes:
        """A row as git writes it: mode, type, object id and size, a tab, then the name."""
        return b"%s %s %s %s\t%s" % (mode, kind, self.OID.encode(), size.rjust(7), name)

    def test_regular_files_under_the_build_root_are_read_relative_to_it(self):
        """A regular or executable blob under the prefix gives its path below the prefix, its id and its size; at the
        repository root (empty prefix) the name is the path."""
        for row, prefix, path in (
            (self.row(b"ms/main.tex"), "ms/", "main.tex"),
            (self.row(b"ms/sub/run.tex", mode=b"100755", size=b"0"), "ms/", "sub/run.tex"),
            (self.row(b"main.tex"), "", "main.tex"),
            (self.row("ms/한글 이름.tex".encode()), "ms/", "한글 이름.tex"),
        ):
            with self.subTest(row=row):
                size = 0 if b"run.tex" in row else 12
                self.assertEqual(
                    revision_execution.parse_ls_tree_row(row, prefix),
                    revision_execution.TreeFile(Path(path), self.OID, size),
                )

    def test_rows_a_snapshot_must_not_write_are_unsafe(self):
        """Symlinks, submodules, names outside the prefix or that could escape or confuse the snapshot folder, and
        rows that do not parse are all UnsafeTreeRow."""
        unsafe = revision_execution.UnsafeTreeRow()
        for row, prefix in (
            (self.row(b"ms/link.tex", mode=b"120000"), "ms/"),
            (self.row(b"ms/module", mode=b"160000", kind=b"commit", size=b"-"), "ms/"),
            (self.row(b"other/main.tex"), "ms/"),
            (self.row(b"ms/"), "ms/"),
            (self.row(b"ms/../x.tex"), "ms/"),
            (self.row(b"ms/./x.tex"), "ms/"),
            (self.row(b"ms/.git/config"), "ms/"),
            (self.row(b"/abs.tex"), ""),
            (self.row(b"ms/back\\slash.tex"), "ms/"),
            (self.row(b"ms/ctrl\x01.tex"), "ms/"),
            (self.row(b"ms/tab\tin name.tex"), "ms/"),
            (self.row(b"ms/bad\xff.tex"), "ms/"),
            (self.row(b"ms/x.tex", size=b"many"), "ms/"),
            (b"100644 blob %s 12 ms/no-tab.tex" % self.OID.encode(), "ms/"),
            (b"100644 blob 12\tms/three-fields.tex", "ms/"),
            (b"100644 blob \xff\xfe 12\tms/x.tex", "ms/"),
        ):
            with self.subTest(row=row):
                self.assertEqual(revision_execution.parse_ls_tree_row(row, prefix), unsafe)


class ComparisonStatusRules(unittest.TestCase):
    """answered_from_cache (when POST answers without building) and status_body (the JSON a status is answered
    with), both pure."""

    SPEC = comparison.RevisionSpec(Path("/repo"), "ms", Path("main.tex"), "b" * 40, "c" * 40, "k" * 64)
    META = {"scope": "pin", "pin": 7, "source": "changes", "hunks": 1, "other": 2}

    def test_a_ready_pdf_is_answered_and_a_miss_builds(self):
        """A finished PDF is answered from the cache for any spec; no entry always builds."""
        for scoped in (False, True):
            with self.subTest(scoped=scoped):
                self.assertTrue(revision_jobs.answered_from_cache(ReadyComparison((), "pdflatex"), scoped))
                self.assertFalse(revision_jobs.answered_from_cache(IdleComparison(), scoped))

    def test_only_a_pin_subsets_deterministic_failure_is_answered_from_the_cache(self):
        """compile_failed, diff_failed and scope_failed of a pin subset would fail again, so they are answered; the
        same failures of a whole commit, and any other failure of either, build again."""
        for reason in ("compile_failed", "diff_failed", "scope_failed", "timeout", "build_failed", None):
            failed = FailedComparison("text", reason)
            with self.subTest(reason=reason):
                self.assertFalse(revision_jobs.answered_from_cache(failed, scoped=False))
                self.assertEqual(
                    revision_jobs.answered_from_cache(failed, scoped=True),
                    reason in revision_jobs.DETERMINISTIC_FAILURES,
                )

    def test_a_status_is_the_specs_identity_then_how_it_stands_then_what_the_request_asked(self):
        """The text of every status, in its order: the identity, the state with its warnings, error and reason, and the
        request's pin fields last - in an idle one before the state. engine is what set a finished PDF."""
        identity = '{"job_id": "%s", "base": "%s", "head": "%s", ' % ("k" * 64, "b" * 40, "c" * 40)
        pin = ', "scope": "pin", "pin": 7, "source": "changes", "hunks": 1, "other": 2'
        for status, rest in (
            (
                ReadyComparison(("w",), "xelatex"),
                '"engine": "xelatex", "state": "ready", "warnings": ["w"], "error": null, "reason": null%s}',
            ),
            (
                FailedComparison("m", "timeout"),
                '"engine": "pdflatex", "state": "error", "warnings": [], "error": "m", "reason": "timeout"%s}',
            ),
            (
                revision_jobs.RunningComparison(),
                '"engine": "pdflatex", "state": "running", "warnings": [], "error": null, "reason": null%s}',
            ),
            (
                IdleComparison(),
                '"engine": "pdflatex"%s, "state": "idle", "warnings": [], "error": null, "reason": null}',
            ),
        ):
            with self.subTest(status=status):
                body = revision_jobs.status_body(status, self.SPEC._replace(meta=self.META))
                self.assertEqual(json.dumps(body), identity + rest % pin)
                self.assertEqual(json.dumps(revision_jobs.status_body(status, self.SPEC)), identity + rest % "")

    def test_a_range_from_the_merge_base_says_so_and_does_not_store_it(self):
        """merge_base is of the request, not of the comparison, which other requests share."""
        done, spec = ReadyComparison((), "pdflatex"), self.SPEC._replace(merge_base="d" * 40)
        self.assertEqual(revision_jobs.status_body(done, spec)["merge_base"], "d" * 40)
        self.assertEqual(revision_jobs.stored_status(done, spec), revision_jobs.status_body(done, self.SPEC))


if __name__ == "__main__":
    unittest.main()
