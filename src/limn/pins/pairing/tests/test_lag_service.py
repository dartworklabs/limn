"""The pair service's lag memory (spec §6 어디서 언제 계산하나): the list is computed by refresh alone - the maintenance
run's work before the pin lock - once after its inputs change and, while they keep changing, at most every LAG_EVERY
seconds; it is read from memory, pending unless it is about today's files and HEAD. Real temporary repositories, a
fake clock and a git that records its calls.

Run: uv run pytest -q src/limn/pins/pairing/tests/test_lag_service.py
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from limn.pins.pairing import git_queries, lag_service, reading_service, service as service_module
from limn.pins.pairing.block_rules import FLOAT_ENVS
from limn.pins.pairing.service import FAILED_FOR, LAG_EVERY, PairDocs, PairService
from limn.pins.pairing.tests.cases import PARSER
from limn.pins.pairing.tests.test_lag_git import KR_BLOCKS, Repo, en, kr, summary
from limn.platform.text import split_lines
from limn.runtime.documents import Doc, PairDecl, RunPaths

NEWER_B2 = "둘째 문단은 식 \\ref{eq:a} 와 값 42 를 쓰고 하나를 더한다."
NEWER_B3 = "셋째 문단은 \\cite{k3} 의 새 결과다."
# The line end Limn counts and git does not.
OTHER_ENDS = ("\r",)
# Characters some programs end a line at, and neither Limn nor git: each with a lone CR and the three lines more that
# with_comment gives with that one.
MORE_LINES = {"\r": 3, "\v": 0, "\f": 0, "\x85": 0, "\u2028": 0}


def with_comment(text: str, end: str) -> str:
    """text with one more line for git above its first heading - four for Limn when end is a lone CR: comments, end
    between two of them."""
    return text.replace("\\section", "%" + end.join(["note"] + ["%note"] * 3) + "\n\\section", 1)


def one_line(text: str, end: str) -> str:
    """text with the prose paragraphs below its first heading on one line for git: two of end between them instead of a
    blank line."""
    head, _, rest = text.partition("\n\n첫")
    return head + "\n\n첫" + rest.replace("\n\n", end * 2)


@unittest.skipUnless(shutil.which("git"), "git not available")
class LagMemory(unittest.TestCase):
    """One pair ms -> en in a real repository, its service on a clock the test moves."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = Repo(base / "paper")
        self.repo.write(kr(), en())
        self.repo.commit()
        self.state = base / "state"
        self.state.mkdir()
        paths = RunPaths(self.repo.root, self.repo.root / "kr.tex", self.state)
        docs = [
            Doc(k, k, "tex", self.repo.root, self.repo.root / n, paths=paths)
            for k, n in (("ms", "kr.tex"), ("en", "en.tex"))
        ]
        self.pair = PairDocs(PairDecl("ms", "en"), docs[0], docs[1])
        self.now = 1000.0
        self.service = PairService(
            lambda: [self.pair],
            lambda: self.state / "pairs.json",
            lambda: self.repo.root,
            lambda: self.state,
            lambda: FLOAT_ENVS,
            PARSER,
            lambda: self.now,
        )
        self.calls: list[list[str]] = []
        real = git_queries.read_git

        def recording(args, cwd, timeout):
            self.calls.append(list(args))
            return real(args, cwd, timeout)

        patcher = mock.patch.object(git_queries, "read_git", recording)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ran(self, word: str) -> int:
        """How many recorded git calls name word (a subcommand)."""
        return sum(word in call for call in self.calls)

    def later(self, seconds: float = LAG_EVERY) -> None:
        self.now += seconds

    def test_the_list_is_computed_once_after_the_inputs_change(self):
        self.repo.write(kr(b2=NEWER_B2))
        self.repo.commit(self.repo.source)
        self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, [r.why for r in lag.rows]), ("ready", ["changed"]))
        self.assertEqual(self.ran("blame"), 1)
        self.service.refresh()
        self.later()
        self.service.refresh()
        self.assertEqual(self.ran("blame"), 1)
        self.repo.write(translation=en(b2="The second uses Eq. \\ref{eq:a}, the value 42, and one more."))
        self.repo.commit(self.repo.translation)
        self.service.refresh()
        self.assertEqual(self.ran("blame"), 2)
        self.assertEqual(self.service.lag(self.pair).rows, ())

    def test_while_inputs_keep_changing_it_is_computed_at_most_every_15_seconds(self):
        self.service.refresh()
        self.assertEqual(self.service.lag(self.pair).state, "ready")
        self.later(5)
        self.repo.write(kr(b3=NEWER_B3))
        self.service.refresh()
        self.assertEqual(self.service.lag(self.pair).state, "pending")
        self.assertEqual(self.ran("blame"), 1)
        self.later(LAG_EVERY - 5 - 0.1)
        self.assertFalse(self.service.lag_due())
        self.later(0.1)
        self.assertTrue(self.service.lag_due())
        self.service.refresh()
        self.assertFalse(self.service.lag_due())
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, [r.why for r in lag.rows]), ("ready", ["changed"]))
        self.assertEqual(self.ran("blame"), 2)

    def listed(self, *versions: tuple[str | None, str | None]) -> list[tuple[str, str, int | None, int | None]]:
        """The lag list's rows (summary) once versions - each a source and a translation text, None for no change - are
        written and committed in turn in a repository of their own."""
        self.repo.git("checkout", "-q", "--orphan", "v%d" % self.repo.seconds)
        for source, translation in versions:
            self.repo.write(source, translation)
            self.repo.commit()
        self.later()
        self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual(lag.state, "ready", lag.error)
        return summary(lag.rows)

    def test_line_ends_git_does_not_count_do_not_move_the_list_in_the_source(self):
        """A source whose comment holds line ends only Limn counts, or characters no one of the two counts: the
        paragraph edited is the one listed, on Limn's lines, and a paragraph removed stands where it stood."""
        for end, more in MORE_LINES.items():
            old = with_comment(kr(), end)
            with self.subTest(end=end, change="edited"):
                got = self.listed((old, en()), (with_comment(kr(b2=NEWER_B2), end), None))
                self.assertEqual(got, [("changed", "block", 9 + more, 8)])
            with self.subTest(end=end, change="removed"):
                got = self.listed((old, en()), (with_comment(kr(b2=""), end), None))
                self.assertEqual(got, [("source_removed", "group", None, 8)])
                after = self.service.lag(self.pair).rows[0].source.after
                self.assertEqual(after and after.line, 7 + more)

    def test_a_paragraph_removed_from_the_middle_of_a_line_of_gits_is_listed(self):
        """Paragraphs that only line ends git does not count set apart are one line to git, rewritten when one of them
        goes. Which one went is not in git's answer, so the one the translation alone still has must not be missed."""
        for end in OTHER_ENDS:
            with self.subTest(end=end):
                whole, without = (one_line(kr(b2=b2), end) for b2 in (KR_BLOCKS[2], ""))
                got = self.listed((whole, en()), (without, None))
                self.assertIn(("source_removed", "group", None, 8), got)

    def test_a_sentence_removed_beside_another_paragraph_on_a_line_of_gits_is_listed(self):
        """The last sentence of one paragraph shares a line of git's with the next paragraph, or the first with the one
        before. Without it that line is still one line to git, yet the paragraph lost a sentence and is listed, as it
        is when every line ends in LF."""
        kept, gone, other = (
            "첫 문장은 \\cite{p1} 을 따른다.",
            "다음 문장은 값을 더한다.",
            "다른 문단은 \\cite{q1} 의 결과다.",
        )
        ours, theirs = "One follows \\cite{p1}. It adds a value.", "Another is the result of \\cite{q1}."
        for end in ("\n", *OTHER_ENDS):
            for name, whole, without, pair in (
                ("last", f"{kept}\n{gone}{end}{end}{other}", f"{kept}\n{end}{end}{other}", (ours, theirs)),
                ("first", f"{other}{end}{end}{gone}\n{kept}", f"{other}{end}{end}\n{kept}", (theirs, ours)),
            ):
                with self.subTest(end=end, sentence=name):
                    before, after = (kr(b2=text) for text in (whole, without))
                    got = self.listed((before, en(b2="\n\n".join(pair))), (after, None))
                    self.assertIn(("changed", "block", split_lines(after).index(kept) + 1), [row[:3] for row in got])

    def test_line_ends_git_does_not_count_do_not_move_the_list_in_the_translation(self):
        """A translation whose comment holds line ends only Limn counts, or characters no one of the two counts: once
        one of two late paragraphs is translated again, the other alone is listed."""
        for end, more in MORE_LINES.items():
            with self.subTest(end=end):
                newer = en(b3="The third is the new result of \\cite{k3}.")
                got = self.listed(
                    (kr(), with_comment(en(), end)),
                    (kr(b2=NEWER_B2, b3=NEWER_B3), None),
                    (None, with_comment(newer, end)),
                )
                self.assertEqual(got, [("changed", "block", 8, 9 + more)])

    def test_text_after_a_comment_that_a_lone_cr_ends_is_text(self):
        """A lone CR ends a comment, for TeX and for Limn's blocks: an edit of the text behind it is listed although git
        gives both as one line that opens with a %."""
        old, new = (kr(b3="%% note\r%s" % text) for text in ("셋째 문단은 \\cite{k3} 의 결과다.", NEWER_B3))
        got = self.listed((old, en()), (new, None))
        self.assertEqual(got, [("changed", "block", 11, 10)])

    def test_an_unlinked_pair_is_off_and_runs_no_git(self):
        (self.state / "pairs.json").write_text(
            '{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false}}}', encoding="utf-8"
        )
        self.service.refresh()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.service.lag(self.pair).state, "off")
        brief = self.service.brief("ms")
        self.assertEqual((brief or {}).get("lag_state"), "off")
        self.assertIsNone((brief or {}).get("lag_n", 0))
        self.assertFalse(self.service.lag_due())

    def test_a_failed_or_over_limit_computation_is_unavailable_with_its_error_and_no_rows(self):
        real = git_queries.read_git

        def failing(args, cwd, timeout):
            return (1, "", "boom") if "blame" in args else real(args, cwd, timeout)

        with mock.patch.object(git_queries, "read_git", failing):
            self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, lag.error, lag.rows), ("unavailable", "git_failed", ()))
        self.assertIsNone((self.service.brief("ms") or {})["lag_n"])
        self.later()
        self.service.refresh()  # a failed git is tried again although nothing changed
        self.assertEqual(self.service.lag(self.pair).state, "ready")
        self.repo.write(kr(b3=NEWER_B3))
        self.later()
        with mock.patch.object(lag_service, "BASES_MAX", 0):
            self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, lag.error, lag.rows), ("unavailable", "too_much_history", ()))

    def test_a_manuscript_outside_any_repository_is_unavailable_no_git(self):
        shutil.rmtree(self.repo.top / ".git")
        self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, lag.error), ("unavailable", "no_git"))

    def test_pair_too_large_makes_the_list_unavailable(self):
        with mock.patch.object(reading_service, "TEXT_MAX", 10):
            self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, lag.error, lag.rows), ("unavailable", "pair_too_large", ()))
        self.assertEqual(self.calls, [])

    def test_a_pair_too_large_stays_unavailable_between_passes_and_through_asks(self):
        """Nothing of a pair too large to align is being computed again: once FAILED_FOR is past, and after an ask that
        tried it again, pins.md still says its list is unavailable - never that its places are pending - and pair_rev is
        the same, so the viewer has nothing to fetch."""
        with mock.patch.object(reading_service, "TEXT_MAX", 10):
            self.service.refresh()
            told = []
            for ask in (lambda: None, lambda: self.later(FAILED_FOR + 1), lambda: self.service.pair_view("ms")):
                ask()
                facts = self.service.md_facts([], lambda _pin, _lines: True)
                brief = self.service.brief("ms")
                assert facts is not None and brief is not None
                line = facts.lines[0]
                told.append((line.places_pending, line.lag, brief["lag_state"], brief["pair_rev"]))
        self.assertEqual(told[0][:3], (False, "unavailable", "unavailable"))
        self.assertEqual(told, [told[0]] * 3)
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, lag.error, lag.rows), ("unavailable", "pair_too_large", ()))

    def test_the_commit_order_is_read_again_only_when_head_moved(self):
        self.service.refresh()
        self.repo.write(kr(b3=NEWER_B3))
        self.later()
        self.service.refresh()
        self.assertEqual(self.ran("blame"), 2)
        self.assertEqual(self.ran("rev-list"), 1)
        self.repo.commit(self.repo.source)
        self.later()
        self.service.refresh()
        self.assertEqual(self.ran("rev-list"), 2)

    def test_lag_is_pending_after_an_edit_until_the_next_refresh(self):
        self.service.refresh()
        self.assertEqual(self.service.lag(self.pair).state, "ready")
        self.repo.write(kr(b3=NEWER_B3))
        self.assertEqual(self.service.lag(self.pair).state, "pending")
        self.later()
        self.service.refresh()
        self.assertEqual(self.service.lag(self.pair).state, "ready")

    def test_a_commit_makes_the_list_pending_by_a_stat_and_its_ref_files_are_watched(self):
        self.service.refresh()
        head = self.repo.top / ".git" / "HEAD"
        branch = self.repo.top / ".git" / "refs" / "heads" / "main"
        self.assertLessEqual({head.resolve(), branch.resolve()}, {p.resolve() for p in self.service.watched()})
        before = len(self.calls)
        self.repo.git("commit", "-q", "--allow-empty", "-m", "nothing")
        self.assertEqual(self.service.lag(self.pair).state, "pending")
        self.assertEqual(len(self.calls), before)

    def test_a_commit_between_reading_head_and_stamping_the_refs_does_not_keep_the_old_list(self):
        self.repo.write(kr(b3=NEWER_B3), en(b3="The third is the new result of \\cite{k3}."))
        self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual((lag.state, [r.why for r in lag.rows]), ("ready", ["unsure"]))
        real = service_module._stamp
        committed: list[str] = []

        def committing(path: Path):
            if not committed:
                committed.append(self.repo.commit())  # HEAD was read; the refs are about to be stamped
            return real(path)

        self.later()
        with mock.patch.object(service_module, "_stamp", committing):
            self.service.refresh()
        lag = self.service.lag(self.pair)
        self.assertEqual(len(committed), 1)
        self.assertEqual((lag.state, lag.rows), ("ready", ()))

    def test_pair_view_reads_the_link_once(self):
        self.service.refresh()
        real = self.service._read_links
        reads: list[object] = []

        def reading():
            got = real()
            reads.append(got)
            (self.state / "pairs.json").write_text(
                '{"format": "limn-pairs/1", "links": {"ms=en": {"linked": false}}}', encoding="utf-8"
            )
            return got

        with mock.patch.object(self.service, "_read_links", reading):
            view = self.service.pair_view("ms")
        assert view is not None
        self.assertEqual(len(reads), 1)
        self.assertEqual((view.brief["linked"], view.brief["lag_state"], view.lag.state), (True, "ready", "ready"))

    def test_rev_changes_when_a_row_changes_and_the_count_does_not(self):
        self.repo.write(kr(b2=NEWER_B2))
        self.repo.commit(self.repo.source)
        self.service.refresh()
        first = self.service.lag(self.pair)
        rev = self.service.rev(self.pair)
        self.repo.write(
            kr(b2=NEWER_B2, b3=NEWER_B3),
            en(b2="The second uses Eq. \\ref{eq:a}, the value 42, and one more."),
        )
        self.repo.commit(self.repo.translation)
        self.repo.commit(self.repo.source)
        self.later()
        self.service.refresh()
        second = self.service.lag(self.pair)
        self.assertEqual((len(first.rows), len(second.rows)), (1, 1))
        self.assertNotEqual(first.rows, second.rows)
        self.assertNotEqual(self.service.rev(self.pair), rev)
