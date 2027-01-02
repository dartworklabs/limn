"""The lag list end to end on real repositories (spec §검증 목록): git_queries reads, lag_rules decides, through
lag_service.rows_in. Every repository is a temporary one made by plain git with fixed names and dates.

The made-up manuscript: a heading, three paragraphs each with its own evidence (a citation, a reference and a number, a
citation), two paragraphs with none (one group), and a closing heading. The Korean file is the source.

Run: uv run pytest -q src/limn/pins/pairing/tests/test_lag_git.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from functools import partial
from pathlib import Path
from unittest import mock

from limn.pins.pairing import git_queries, lag_service
from limn.pins.pairing.align_rules import align
from limn.pins.pairing.block_rules import FLOAT_ENVS
from limn.pins.pairing.git_queries import Budget
from limn.pins.pairing.lag_service import KeptHistory, rows_in
from limn.pins.pairing.model import LagError, LagRow
from limn.pins.pairing.reading_service import ReadDoc, file_blocks, read_document
from limn.pins.pairing.tests.cases import PARSER, doc

from helpers_old_git import old_git

KR_BLOCKS = [
    "\\section{서론}\\label{s:intro}",
    "첫 문단은 \\cite{k1} 을 따른다.\n둘째 줄은 값 7 을 말한다.",
    "둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓴다.",
    "셋째 문단은 \\cite{k3} 의 결과다.",
    "근거 없는 한국어 문단 하나.",
    "근거 없는 한국어 문단 둘.",
    "\\section{결론}\\label{s:end}",
]
EN_BLOCKS = [
    "\\section{Introduction}\\label{s:intro}",
    "The first paragraph follows \\cite{k1}.\nIts second line says the value 7.",
    "The second uses Eq. \\ref{eq:a} and the value 42.",
    "The third is the result of \\cite{k3}.",
    "One English paragraph without evidence.",
    "Another English paragraph without evidence.",
    "\\section{Conclusion}\\label{s:end}",
]


def kr(**changes: str) -> str:
    """The Korean source, block k replaced by changes["b<k>"] (an empty text drops the block)."""
    blocks = [changes.get("b%d" % k, text) for k, text in enumerate(KR_BLOCKS)]
    return doc(*(b for b in blocks if b))


def en(**changes: str) -> str:
    """The English translation, block k replaced by changes["b<k>"]."""
    blocks = [changes.get("b%d" % k, text) for k, text in enumerate(EN_BLOCKS)]
    return doc(*(b for b in blocks if b))


class Repo:
    """A temporary repository whose manuscript root is a folder of it (sub, "" for the top)."""

    def __init__(self, top: Path, sub: str = "", source: str = "kr.tex", translation: str = "en.tex") -> None:
        self.top = top
        self.root = top / sub if sub else top
        self.root.mkdir(parents=True, exist_ok=True)
        self.source, self.translation = source, translation
        self.seconds = 0
        self.git("init", "-q", "-b", "main")

    def git(self, *args: str, date: str | None = None) -> str:
        when = date or "2026-12-11T09:%02d:%02d+09:00" % divmod(self.seconds, 60)
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_AUTHOR_DATE": when,
            "GIT_COMMITTER_DATE": when,
        }
        done = subprocess.run(["git", *args], cwd=self.top, env=env, check=True, capture_output=True, text=True)
        return done.stdout

    def write(self, source: str | None = None, translation: str | None = None) -> None:
        if source is not None:
            (self.root / self.source).write_text(source, encoding="utf-8")
        if translation is not None:
            (self.root / self.translation).write_text(translation, encoding="utf-8")

    def commit(self, *names: str, date: str | None = None) -> str:
        """Commit the named manuscript files (both when none is named); the new commit's full name."""
        self.seconds += 1
        for name in names or (self.source, self.translation):
            self.git("add", "--", str((self.root / name).relative_to(self.top)))
        self.git("commit", "-qm", "edit", date=date)
        return self.git("rev-parse", "HEAD").strip()

    def lag(self, budget: Budget | None = None, history: KeptHistory | None = None) -> tuple[LagRow, ...] | LagError:
        """The rows of the pair as its files are now, or why there are none."""
        state = self.top.parent / "state"
        state.mkdir(exist_ok=True)
        read = [
            read_document(self.root / n, self.root, state, FLOAT_ENVS, PARSER) for n in (self.source, self.translation)
        ]
        source, translation = read
        assert isinstance(source, ReadDoc) and isinstance(translation, ReadDoc)
        alignment = align(source.blocks, translation.blocks, False)
        kept = history or KeptHistory()
        git_lines = {**source.git_lines, **translation.git_lines}
        split = partial(file_blocks, floats=FLOAT_ENVS, parser=PARSER)
        budget = budget or Budget()
        repo = git_queries.repository(self.root, budget)
        if isinstance(repo, str):
            return repo
        return rows_in(repo, alignment, source.lines, translation.lines, kept, budget, split, git_lines)

    def rows(self, history: KeptHistory | None = None) -> tuple[LagRow, ...]:
        outcome = self.lag(history=history)
        assert isinstance(outcome, tuple), outcome
        return outcome


def summary(rows: tuple[LagRow, ...]) -> list[tuple[str, str, int | None, int | None]]:
    """Each row as (why, level, first source line, first translation line)."""
    return [
        (
            r.why,
            r.level,
            r.source.ranges[0].lo if r.source.ranges else None,
            r.translation.ranges[0].lo if r.translation.ranges else None,
        )
        for r in rows
    ]


@unittest.skipUnless(shutil.which("git"), "git not available")
class LagOnRealRepositories(unittest.TestCase):
    """The lag list of a pair in a real repository, edited and committed in the ways spec §6 names."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Repo(Path(self.tmp.name) / "repo")
        self.repo.write(kr(), en())
        self.first = self.repo.commit()

    def test_source_only_edited(self):
        self.repo.write(kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓰고 하나를 더한다."))
        self.repo.commit()
        rows = self.repo.rows()
        self.assertEqual(summary(rows), [("changed", "block", 8, 8)])
        self.assertEqual(rows[0].since.commit if rows[0].since else None, self.first)
        self.assertTrue(rows[0].since and rows[0].since.at.startswith("2026-12-11T09:00:01"))
        self.assertTrue(rows[0].since and self.first.startswith(rows[0].since.short))
        self.assertEqual(rows[0].head, "둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓰고 하나를 더한다.")

    def test_only_a_line_removed_from_the_source(self):
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 따른다."))
        self.repo.commit()
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 5, 5)])

    def test_a_source_paragraph_removed_whole(self):
        self.repo.write(kr(b2=""))
        self.repo.commit()
        rows = self.repo.rows()
        self.assertEqual(summary(rows), [("source_removed", "group", None, 8)])
        self.assertEqual(rows[0].source.after and rows[0].source.after.line, 6)

    def test_a_paragraph_removed_and_the_next_edited_in_one_commit(self):
        self.repo.write(kr(b2="", b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.repo.commit()
        self.assertEqual(summary(self.repo.rows()), [("source_removed", "group", None, 8), ("changed", "block", 8, 10)])

    def test_a_paragraph_removed_beside_an_equation_rewritten_with_as_many_lines(self):
        equation = "\\begin{equation}\\label{eq:a}\nx = 1\n\\end{equation}"
        repo = Repo(Path(self.tmp.name) / "equation")
        repo.write(
            kr(b2=KR_BLOCKS[2] + "\n" + equation), en(b2=EN_BLOCKS[2] + "\n" + equation.replace("x = 1", "x = 1 "))
        )
        repo.commit()
        self.assertEqual(repo.rows(), ())
        repo.write(kr(b2="\\begin{equation}\n\\label{eq:a}\nx = 1\n\\end{equation}"))
        repo.commit(repo.source)
        self.assertIn("source_removed", [r.why for r in repo.rows()])

    def test_a_paragraph_removed_right_after_a_labelled_figure(self):
        figure = "\\begin{figure}\n\\centering\n%s\n\\caption{%s}\\label{fig:a}\n\\end{figure}"
        repo = Repo(Path(self.tmp.name) / "figure")
        with_figure = KR_BLOCKS[1] + "\n\n" + figure % ("그림 내용", "한국어 그림")
        repo.write(kr(b1=with_figure), en(b1=EN_BLOCKS[1] + "\n\n" + figure % ("figure body", "An English figure")))
        repo.commit()
        self.assertEqual(repo.rows(), ())
        repo.write(kr(b1=with_figure, b2=""))
        repo.commit(repo.source)
        self.assertEqual(summary(repo.rows()), [("source_removed", "group", None, 14)])

    def test_a_paragraph_removed_before_a_figure_in_an_included_file(self):
        figure = "\\begin{figure}\n\\centering\n%s\n\\caption{%s}\\label{fig:a}\n\\end{figure}\n"
        kr_figure = figure % ("그림 내용", "한국어 그림")
        repo = Repo(Path(self.tmp.name) / "included-figure")
        repo.write(kr(b1=KR_BLOCKS[1] + "\n\n\\input{figkr}"), en(b1=EN_BLOCKS[1] + "\n\n\\input{figen}"))
        (repo.root / "figkr.tex").write_text("넷째 문단은 \\cite{k9} 를 따른다.\n\n" + kr_figure, encoding="utf-8")
        en_figure = "The fourth follows \\cite{k9}.\n\n" + figure % ("figure body", "An English figure")
        (repo.root / "figen.tex").write_text(en_figure, encoding="utf-8")
        repo.commit(repo.source, repo.translation, "figkr.tex", "figen.tex")
        self.assertEqual(repo.rows(), ())
        (repo.root / "figkr.tex").write_text(kr_figure, encoding="utf-8")
        repo.commit("figkr.tex")
        self.assertEqual([r.why for r in repo.rows()], ["source_removed"])

    def test_a_committed_first_sentence_removal_beside_a_comment_added_in_the_working_tree(self):
        self.repo.write(kr(b1="둘째 줄은 값 7 을 말한다."))
        self.repo.commit(self.repo.source)
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 5, 5)])
        self.repo.write(kr(b1="% note\n둘째 줄은 값 7 을 말한다."))
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 6, 5)])

    def test_inter_hunk_context_configured_keeps_every_edit(self):
        self.repo.git("config", "diff.interHunkContext", "3")
        self.repo.write(
            kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 43 을 쓴다.", b3="셋째 문단은 \\cite{k3} 의 새 결과다.")
        )
        self.repo.commit(self.repo.source)
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 8, 8), ("changed", "block", 10, 10)])

    def test_a_file_marked_not_to_diff_is_read_as_text(self):
        (self.repo.root / ".gitattributes").write_text("*.tex -diff\n", encoding="utf-8")
        self.repo.commit(".gitattributes")
        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.repo.commit(self.repo.source)
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 10, 10)])

    def test_a_text_conversion_driver_does_not_reach_blame_or_diff(self):
        self.repo.git("config", "diff.first.textconv", "head -n 1")
        (self.repo.root / ".gitattributes").write_text("*.tex diff=first\n", encoding="utf-8")
        self.repo.commit(".gitattributes")
        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.repo.commit(self.repo.source)
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 10, 10)])

    def test_an_included_file_emptied_whole(self):
        repo = Repo(Path(self.tmp.name) / "included")
        repo.write(kr(b2="\\input{middle}"), en())
        (repo.root / "middle.tex").write_text(KR_BLOCKS[2] + "\n", encoding="utf-8")
        repo.commit(repo.source, repo.translation, "middle.tex")
        self.assertEqual(repo.rows(), ())
        (repo.root / "middle.tex").write_text("", encoding="utf-8")
        repo.commit("middle.tex")
        self.assertEqual(summary(repo.rows()), [("source_removed", "group", None, 8)])

    def test_translation_committed_first_then_the_source(self):
        self.repo.write(
            kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."), en(b3="The third is the new result of \\cite{k3}.")
        )
        translated = self.repo.commit(self.repo.translation)
        self.repo.commit(self.repo.source)
        rows = self.repo.rows()
        self.assertEqual(summary(rows), [("changed", "block", 10, 10)])
        self.assertEqual(rows[0].since and rows[0].since.commit, translated)

    def test_both_in_one_commit(self):
        self.repo.write(
            kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."), en(b3="The third is the new result of \\cite{k3}.")
        )
        self.repo.commit()
        self.assertEqual(self.repo.rows(), ())

    def test_both_uncommitted(self):
        self.repo.write(
            kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."), en(b3="The third is the new result of \\cite{k3}.")
        )
        rows = self.repo.rows()
        self.assertEqual(summary(rows), [("unsure", "block", 10, 10)])
        self.assertIsNone(rows[0].since)

    def test_the_source_uncommitted_after_a_committed_translation(self):
        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 10, 10)])

    def test_one_translation_paragraph_of_a_group_edited(self):
        self.repo.write(kr(b4="근거 없는 한국어 문단 하나를 고쳤다."))
        self.repo.commit()
        self.repo.write(translation=en(b5="Another English paragraph, reworded."))
        self.repo.commit()
        self.assertEqual(summary(self.repo.rows()), [("changed", "group", 12, 12)])

    def test_two_commits_in_one_second(self):
        second = "2026-12-11T10:00:00+09:00"
        self.repo.write(translation=en(b3="The third is the new result of \\cite{k3}."))
        self.repo.commit(self.repo.translation, date=second)
        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.repo.commit(self.repo.source, date=second)
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 10, 10)])
        self.repo.write(translation=en(b3="The third is the newest result of \\cite{k3}."))
        self.repo.commit(self.repo.translation, date=second)
        self.assertEqual(self.repo.rows(), ())

    def test_an_unrelated_translation_edit_afterwards_drops_the_row(self):
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 따른다.\n둘째 줄은 값 7 을 다시 말한다."))
        self.repo.commit()
        self.assertEqual(len(self.repo.rows()), 1)
        self.repo.write(
            translation=en(b1="The first paragraph follows \\cite{k1}.\nIts second line says the value 7 again.")
        )
        self.repo.commit()
        self.assertEqual(self.repo.rows(), ())

    def test_a_translation_paragraph_that_only_lost_the_sentence_the_source_lost_leaves_the_list(self):
        """The same sentence is taken out of both versions: in one commit, or in the source first. No line of the
        translation is newer for it, but the place was edited, and the row goes."""
        shorter = kr(b1="첫 문단은 \\cite{k1} 을 따른다."), en(b1="The first paragraph follows \\cite{k1}.")
        for name, together in (("one commit", True), ("the source first", False)):
            with self.subTest(name):
                repo = Repo(Path(self.tmp.name) / name.replace(" ", "-"))
                repo.write(kr(), en())
                repo.commit()
                repo.write(*shorter)
                if not together:
                    repo.commit(repo.source)
                    self.assertEqual(summary(repo.rows()), [("changed", "block", 5, 5)])
                repo.commit() if together else repo.commit(repo.translation)
                self.assertEqual(repo.rows(), ())

    def test_the_source_edited_after_a_translation_paragraph_lost_a_sentence_is_measured_from_that_commit(self):
        """A sentence goes from the translation between edits of other paragraphs; the source's paragraph is edited
        after it. The row stays and names the commit the sentence went in, not one before or after it."""
        lost = "The first paragraph follows \\cite{k1}."
        self.repo.write(translation=en(b3="The third is the new result of \\cite{k3}."))
        self.repo.commit()
        self.repo.write(translation=en(b1=lost, b3="The third is the new result of \\cite{k3}."))
        shortened = self.repo.commit()
        self.repo.write(translation=en(b1=lost, b3="The third is the newest result of \\cite{k3}."))
        self.repo.commit()
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 따른다."))
        self.repo.commit()
        rows = self.repo.rows()
        self.assertEqual(summary(rows), [("changed", "block", 5, 5)])
        self.assertEqual(rows[0].since and rows[0].since.commit, shortened)

    def test_a_paragraph_removed_from_the_translation_does_not_answer_for_the_one_beside_it(self):
        """The paragraph before goes from the translation, and an equation right under another paragraph does: neither
        edit was the listed paragraph's, so its row stays with its own base."""
        self.repo.write(kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓰고 하나를 더한다."))
        self.repo.commit()
        self.repo.write(translation=en(b1=""))
        self.repo.commit()
        rows = [row for row in self.repo.rows() if row.why == "changed"]
        self.assertEqual([row.since and row.since.commit for row in rows], [self.first])

    def test_a_block_stays_listed_when_the_one_that_touched_it_is_removed(self):
        """No blank line stands between the listed block and the one removed from the translation. The listed block's own
        text is as it was, so its row stays, with its own base - whatever the removed block was, on either side."""
        equation = "\\begin{equation}\nx = 1\n\\end{equation}"
        ko, edited, own = (
            "첫 문단은 \\cite{k1} 을 따른다.",
            "첫 문단은 \\cite{k1} 을 새로 따른다.",
            "First follows \\cite{k1}.",
        )
        item_ko, item_en = "\\begin{itemize}\n%s\n\\end{itemize}", "\\begin{itemize}\n%s\n\\end{itemize}"
        other_ko, other_en = "여기서 \\cite{k9} 를 쓴다.", "Here \\cite{k9} is used."
        cases = {
            "an equation below": (f"{ko}\n{equation}", f"{edited}\n{equation}", f"{own}\n{equation}", own),
            "an equation above": (f"{equation}\n{ko}", f"{equation}\n{edited}", f"{equation}\n{own}", own),
            "an equation inside": (
                f"{ko}\n{equation}\n뒤가 이어진다.",
                f"{edited}\n{equation}\n뒤가 이어진다.",
                f"{own}\n{equation}\nMore follows.",
                f"{own}\nMore follows.",
            ),
            "a heading above": (
                f"\\subsection{{하나}}\n{ko}",
                f"\\subsection{{하나}}\n{edited}",
                f"\\subsection{{One}}\n{own}",
                own,
            ),
            "the item after": (
                item_ko % f"\\item {ko}\n이어진다.\n\\item {other_ko}",
                item_ko % f"\\item {edited}\n이어진다.\n\\item {other_ko}",
                item_en % f"\\item {own}\nIt goes on.\n\\item {other_en}",
                item_en % f"\\item {own}\nIt goes on.",
            ),
            "the text below an equation": (
                f"\\begin{{equation}}\\label{{e}}\nx = 1\n\\end{{equation}}\n{other_ko}",
                f"\\begin{{equation}}\\label{{e}}\nx = 2\n\\end{{equation}}\n{other_ko}",
                f"\\begin{{equation}}\\label{{e}}\nx = 1\n\\end{{equation}}\n{other_en}",
                "\\begin{equation}\\label{e}\nx = 1\n\\end{equation}",
            ),
        }
        for name, (source, source_edited, translation, shortened) in cases.items():
            with self.subTest(name):
                repo = Repo(Path(self.tmp.name) / name.replace(" ", "-"))
                repo.write(kr(b1=source), en(b1=translation))
                first = repo.commit()
                repo.write(kr(b1=source_edited))
                repo.commit()
                before = [row.since and row.since.commit for row in repo.rows() if row.why == "changed"]
                self.assertEqual(before, [first])
                repo.write(translation=en(b1=shortened))
                repo.commit()
                after = [row.since and row.since.commit for row in repo.rows() if row.why == "changed"]
                self.assertEqual(after, [first])

    def test_a_line_added_and_removed_again_is_measured_from_its_removal(self):
        """The paragraph lost a line, and later another that both versions had for a while. Between the two it had lost
        nothing, so the commits before and after its last edit cannot be told apart by halving them."""
        short_en, short_kr = "The first paragraph follows \\cite{k1}.", "첫 문단은 \\cite{k1} 을 따른다."
        for k in range(2):
            self.repo.write(translation=en(b3="Version %d of the third, by \\cite{k3}." % k))
            self.repo.commit()
        third = "Version 1 of the third, by \\cite{k3}."
        self.repo.write(translation=en(b1=short_en, b3=third))
        self.repo.commit()
        self.repo.write(kr(b1=short_kr + "\n잠시 있던 줄."), en(b1=short_en + "\nA line for a while.", b3=third))
        self.repo.commit()
        self.repo.write(kr(b1=short_kr), en(b1=short_en, b3=third))
        last = self.repo.commit()
        self.assertEqual(self.repo.rows(), ())
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 새로 따른다."))
        self.repo.commit()
        self.assertEqual([row.since and row.since.commit for row in self.repo.rows()], [last])

    def test_a_removal_on_a_branch_older_than_the_last_edit_moves_no_base_back(self):
        """A branch shortened the paragraph before the other branch added to it: the later edit stays what the row is
        measured from after the merge."""
        middle = "A line between.\nAnother one between.\nA third between."
        long_en = "The first paragraph follows \\cite{k1}.\n%s\nIts second line says the value 7." % middle
        self.repo.write(translation=en(b1=long_en))
        self.repo.commit()
        self.repo.git("switch", "-qc", "side")
        self.repo.write(translation=en(b1=long_en.rsplit("\n", 1)[0]))
        self.repo.commit()
        self.repo.git("switch", "-q", "main")
        self.repo.write(translation=en(b1="A new line comes first.\n" + long_en))
        edited = self.repo.commit()
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 새로 따른다.\n둘째 줄은 값 7 을 말한다."))
        self.repo.commit()
        self.repo.seconds += 1
        self.repo.git("merge", "-q", "--no-ff", "-m", "merge", "side")
        self.assertEqual([row.since and row.since.commit for row in self.repo.rows()], [edited])

    def test_a_git_that_fails_once_while_removals_are_looked_for_takes_no_row_off(self):
        """One diff of the second look fails once and works afterwards: what it would have said is not known, and the
        paragraph, which only lost a line in the working tree, keeps its row and base."""
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 새로 따른다."))
        self.repo.commit()
        edits = []
        for k in range(4):
            self.repo.write(translation=en(b3="Version %d of the third, by \\cite{k3}." % k))
            edits.append(self.repo.commit())
        self.repo.write(
            translation=en(b1="The first paragraph follows \\cite{k1}.", b3="Version 3 of the third, by \\cite{k3}.")
        )
        real = git_queries.committed_since
        for failing in edits[:-1]:
            with self.subTest(edits.index(failing)):
                left = [failing]

                def once(repo, base, files, budget, left=left):
                    """git, except that it fails for the first diff from one commit."""
                    if base in left:
                        left.remove(base)
                        return "git_failed"
                    return real(repo, base, files, budget)

                with mock.patch.object(git_queries, "committed_since", once):
                    rows = self.repo.rows()
                self.assertEqual([row.since and row.since.commit for row in rows], [self.first])

    def test_a_translation_shortened_in_the_working_tree_stays_listed_until_it_is_committed(self):
        """Which came first cannot be told of a removal not committed, so the row stays; the commit takes it off."""
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 따른다."))
        self.repo.commit()
        self.repo.write(translation=en(b1="The first paragraph follows \\cite{k1}."))
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 5, 5)])
        self.repo.commit()
        self.assertEqual(self.repo.rows(), ())

    def test_a_second_look_git_has_no_time_for_leaves_the_row(self):
        """The look for removed lines fails: the rows found without it are the list, not an error."""
        self.repo.write(kr(b1="첫 문단은 \\cite{k1} 을 따른다."), en(b1="The first paragraph follows \\cite{k1}."))
        self.repo.commit()
        with mock.patch.object(git_queries, "edits_since", return_value="timeout"):
            self.assertEqual(summary(self.repo.rows()), [("changed", "block", 5, 5)])

    def test_blank_and_comment_only_changes_do_not_count(self):
        text = kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓴다. % a note\n% a comment line\n")
        self.repo.write(text.replace("\\section{결론}", "\n\n\\section{결론}"))
        self.repo.commit()
        self.assertEqual(self.repo.rows(), ())

    def test_a_folder_that_is_no_repository(self):
        plain = Repo.__new__(Repo)
        plain.top = plain.root = Path(self.tmp.name) / "plain"
        plain.root.mkdir()
        plain.source, plain.translation = "kr.tex", "en.tex"
        plain.write(kr(), en())
        self.assertEqual(plain.lag(), "no_git")

    def test_a_git_that_exits_non_zero(self):
        real = git_queries.read_git

        def failing(args, cwd, timeout):
            return (1, "", "boom") if "blame" in args else real(args, cwd, timeout)

        with mock.patch.object(git_queries, "read_git", failing):
            self.assertEqual(self.repo.lag(), "git_failed")

    def test_a_git_past_the_budget(self):
        now = [0.0]

        def slow(args, cwd, timeout):
            now[0] += timeout + 1
            return None, "", ""

        with mock.patch.object(git_queries, "read_git", slow):
            computed = self.repo.lag(Budget(20.0, clock=lambda: now[0]))
        self.assertEqual(computed, "timeout")

    def test_more_base_commits_than_the_limit(self):
        retold = {"b1": "The first, retold, follows \\cite{k1}.\nIts second line says the value 7."}
        self.repo.write(translation=en(**retold))
        self.repo.commit(self.repo.translation)
        retold["b3"] = "The third, retold, is the result of \\cite{k3}."
        self.repo.write(translation=en(**retold))
        self.repo.commit(self.repo.translation)  # three base commits now: the first, and one per retold paragraph
        with mock.patch.object(lag_service, "BASES_MAX", 2):
            self.assertEqual(self.repo.lag(), "too_much_history")
        with mock.patch.object(lag_service, "BASES_MAX", 3):
            self.assertIsInstance(self.repo.lag(), tuple)

    def test_blame_runs_once_per_translation_file(self):
        calls: list[list[str]] = []
        real = git_queries.read_git

        def counting(args, cwd, timeout):
            calls.append(list(args))
            return real(args, cwd, timeout)

        self.repo.write(kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓰고 하나를 더한다."))
        self.repo.commit()
        with mock.patch.object(git_queries, "read_git", counting):
            self.repo.rows()
        self.assertEqual(sum("blame" in c for c in calls), 1)
        self.assertTrue(all(c[:3] == ["--literal-pathspecs", "-c", "core.quotepath=off"] for c in calls))

    def test_a_source_edit_carried_below_comment_lines_added_above_it_in_the_working_tree(self):
        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.repo.commit(self.repo.source)
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 10, 10)])
        self.repo.write(
            kr(
                b2="둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓴다.\n% one note\n% two notes",
                b3="셋째 문단은 \\cite{k3} 의 새 결과다.",
            )
        )
        self.assertEqual(summary(self.repo.rows()), [("changed", "block", 12, 10)])

    def test_editing_only_the_working_tree_diffs_only_the_working_tree_and_reads_no_history(self):
        calls: list[list[str]] = []
        real = git_queries.read_git

        def counting(args, cwd, timeout):
            calls.append(list(args))
            return real(args, cwd, timeout)

        retold = en(b1="The first, retold, follows \\cite{k1}.\nIts second line says the value 7.")
        self.repo.write(translation=retold)
        self.repo.commit(self.repo.translation)
        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.repo.commit(self.repo.source)
        history = KeptHistory()
        with mock.patch.object(git_queries, "read_git", counting):
            first = self.repo.rows(history)
        self.assertEqual(sum("diff" in c for c in calls), 5)  # the source: two bases to HEAD, HEAD to the working
        # tree; the translation, whose old lines went since the listed row's base: that base to HEAD, HEAD to the tree
        self.repo.write(
            kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 43 을 쓴다.", b3="셋째 문단은 \\cite{k3} 의 새 결과다.")
        )
        calls.clear()
        with mock.patch.object(git_queries, "read_git", counting):
            again = self.repo.rows(history)
        self.assertEqual([c[-3:-1] for c in calls if "diff" in c], [["HEAD", "--"], ["HEAD", "--"]])
        self.assertFalse(any("rev-list" in c for c in calls))
        self.assertEqual(summary(first), [("changed", "block", 10, 10)])
        self.assertEqual(again, self.repo.rows())
        self.assertEqual(summary(again), [("changed", "block", 8, 8), ("changed", "block", 10, 10)])

    def test_a_new_head_reads_its_history_again(self):
        history = KeptHistory()
        self.assertEqual(self.repo.rows(history), ())
        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.repo.commit(self.repo.source)
        self.assertEqual(summary(self.repo.rows(history)), [("changed", "block", 10, 10)])

    def test_a_base_diff_that_fails_gives_no_rows(self):
        real = git_queries.read_git
        head = self.repo.git("rev-parse", "HEAD").strip()

        def failing(args, cwd, timeout):
            return (128, "", "boom") if "diff" in args and head in args else real(args, cwd, timeout)

        self.repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        with mock.patch.object(git_queries, "read_git", failing):
            self.assertEqual(self.repo.lag(), "git_failed")

    def test_an_untracked_translation_file_is_all_uncommitted(self):
        repo = Repo(Path(self.tmp.name) / "fresh")
        repo.write(kr(), en())
        repo.commit(repo.source)
        self.assertEqual(repo.rows(), ())
        repo.write(kr(b3="셋째 문단은 \\cite{k3} 의 새 결과다."))
        self.assertEqual(summary(repo.rows()), [("unsure", "block", 10, 10)])


@unittest.skipUnless(shutil.which("git"), "git not available")
class LagPaths(unittest.TestCase):
    """The lag list where the manuscript is a folder of the repository, its names have spaces or Hangul, or the
    checkout is a linked worktree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_paths_are_relative_to_the_repository_root(self):
        repo = Repo(Path(self.tmp.name) / "repo", sub="paper")
        repo.write(kr(), en())
        repo.commit()
        repo.write(kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓰고 하나를 더한다."))
        repo.commit()
        rows = repo.rows()
        self.assertEqual(summary(rows), [("changed", "block", 8, 8)])
        self.assertEqual(rows[0].source.ranges[0].file, "kr.tex")
        self.assertEqual(git_queries.repository(repo.root, Budget()).prefix, "paper/")

    def test_a_name_git_writes_in_quotes_is_the_file_it_names(self):
        """git writes a name with a quote, a backslash or a control character in C quotes and with escapes, and the
        lines changed in it are still that file's."""
        repo = Repo(Path(self.tmp.name) / "quoted", source='원문 "1"\\초안.tex', translation="en\t2.tex")
        repo.write(kr(), en())
        repo.commit()
        repo.write(kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 43 을 쓴다."))
        repo.commit(repo.source)
        rows = repo.rows()
        self.assertEqual(summary(rows), [("changed", "block", 8, 8)])
        self.assertEqual(rows[0].source.ranges[0].file, repo.source)

    def test_a_repository_with_no_commit_yet_cannot_tell_which_side_came_first(self):
        """No commit is no failure of git: every paragraph of the two new files is there, unsure and since no commit."""
        repo = Repo(Path(self.tmp.name) / "empty")
        repo.write(kr(), en())
        self.assertEqual({(row.why, row.since) for row in repo.rows()}, {("unsure", None)})

    def test_an_older_git_names_the_same_folders(self):
        """git before 2.31 has no way to be asked for absolute paths: what it names relative to the manuscript folder is
        the same folder - for one below the top and for a linked worktree - and the pair keeps its list."""
        repo = Repo(Path(self.tmp.name) / "repo", sub="paper")
        repo.write(kr(), en())
        repo.commit()
        linked = Path(self.tmp.name) / "linked"
        repo.git("worktree", "add", "-q", "-b", "side", str(linked))
        roots = (repo.root, repo.top, linked / "paper")
        newer = [git_queries.repository(root, Budget()) for root in roots]
        with old_git():
            self.assertEqual([git_queries.repository(root, Budget()) for root in roots], newer)
        for found in newer:
            assert isinstance(found, git_queries.Repository), found
            self.assertTrue(found.git_dir.is_absolute() and (found.git_dir / "HEAD").is_file(), found)
            self.assertTrue((found.common_dir / "refs").is_dir(), found)

    def test_a_folder_name_with_a_line_separator_is_a_repository(self):
        """git names the folders one to a line, and only LF ends a line: U+2028 in a folder's name does not cut the top
        in two, which would answer no_git and take the pair's list of late paragraphs away."""
        repo = Repo(Path(self.tmp.name) / "a\u2028repo")
        repo.write(kr(), en())
        repo.commit()
        found = git_queries.repository(repo.root, Budget())
        assert isinstance(found, git_queries.Repository), found
        self.assertEqual(found.git_dir.resolve(), (repo.top / ".git").resolve())

    def test_a_file_name_with_spaces_and_hangul_is_listed(self):
        repo = Repo(Path(self.tmp.name) / "repo", source="논문 본문.tex", translation="paper body.tex")
        repo.write(kr(), en())
        repo.commit()
        repo.write(kr(b2="둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓰고 하나를 더한다."))
        repo.commit()
        rows = repo.rows()
        self.assertEqual(summary(rows), [("changed", "block", 8, 8)])
        self.assertEqual(
            (rows[0].source.ranges[0].file, rows[0].translation.ranges[0].file), ("논문 본문.tex", "paper body.tex")
        )

    def test_a_linked_worktree_names_its_own_head_and_the_common_refs(self):
        repo = Repo(Path(self.tmp.name) / "repo")
        repo.write(kr(), en())
        repo.commit()
        linked = Path(self.tmp.name) / "linked"
        repo.git("worktree", "add", "-q", "-b", "side", str(linked))
        found = git_queries.repository(linked, Budget())
        assert isinstance(found, git_queries.Repository)
        files = found.ref_files()
        self.assertIn(found.git_dir / "HEAD", files)
        self.assertNotEqual(found.git_dir, found.common_dir)
        self.assertIn(found.common_dir / "refs" / "heads" / "side", files)
