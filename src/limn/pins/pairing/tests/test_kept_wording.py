"""Commits that change no word of a paragraph, on real repositories (spec §검증 목록): they neither put a paragraph on
the lag list nor take off one whose source is ahead.

Every case starts with the second source paragraph changed after both documents were committed: one row, measured from
the first commit.

Run: uv run pytest -q src/limn/pins/pairing/tests/test_kept_wording.py
"""

from __future__ import annotations

import shutil
from pathlib import Path
from unittest import mock

import pytest

from limn.pins.pairing import git_queries
from limn.pins.pairing.lag_service import KeptHistory
from limn.pins.pairing.model import SourceLine
from limn.pins.pairing.tests.test_lag_git import EN_BLOCKS, KR_BLOCKS, Repo, en, kr
from limn.pins.pairing.wording_rules import wording

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not available")

NEWER_B2 = "둘째 문단은 식 \\ref{eq:a} 와 값 43 을 쓴다."
WRAPPED_KR = "첫 문단은 \\cite{k1}\n을 따른다. 둘째 줄은\n값 7 을 말한다."
WRAPPED_EN = "The second uses\nEq. \\ref{eq:a} and\nthe value 42."


class Ahead(Repo):
    """The made-up pair with its second source paragraph ahead of the translation."""

    def __init__(self, top: Path) -> None:
        super().__init__(top)
        self.write(kr(), en())
        self.first = self.commit()
        self.write(kr(b2=NEWER_B2))
        self.commit()

    def record(self) -> None:
        """Commit everything as it stands, files that came and went too."""
        self.seconds += 1
        self.git("add", "-A")
        self.git("commit", "-qm", "edit")

    def listed(self) -> list[tuple[str | None, str | None]]:
        """The rows, each by the head of its source paragraph and the commit it is measured from."""
        return [(row.head, row.since.commit if row.since else None) for row in self.rows()]


@pytest.fixture
def pair(tmp_path) -> Ahead:
    """The pair in a repository of its own."""
    repo = Ahead(tmp_path / "paper")
    assert repo.listed() == [(NEWER_B2, repo.first)]
    return repo


def test_the_source_wrapped_anew_lists_nothing_more(pair):
    pair.write(kr(b1=WRAPPED_KR, b2=NEWER_B2))
    pair.record()
    assert pair.listed() == [(NEWER_B2, pair.first)]


def test_a_translation_wrapped_or_indented_anew_keeps_the_paragraph_that_is_behind(pair):
    """git names the commit that wrapped the paragraph for its lines; what it says is still from the first."""
    pair.write(translation=en(b2=WRAPPED_EN))
    pair.record()
    assert pair.listed() == [(NEWER_B2, pair.first)]
    pair.write(translation=en(b2="  " + WRAPPED_EN.replace("\n", "\n  ")))
    pair.record()
    assert pair.listed() == [(NEWER_B2, pair.first)]


def test_two_pairs_of_a_repository_wrapped_in_one_commit_each_keep_their_row(tmp_path):
    """The commit that wraps both translations anew is looked at once for each pair: what it took out of the first
    pair's files says nothing about the second's."""
    first = Ahead(tmp_path / "paper")
    second = Repo(first.top, source="b-kr.tex", translation="b-en.tex")
    second.seconds = first.seconds
    second.write(kr(), en(b2="Equation \\ref{eq:a} gives 42 here."))
    base = second.commit()
    second.write(kr(b2=NEWER_B2))
    second.commit()
    first.write(translation=en(b2=WRAPPED_EN))
    second.write(translation=en(b2="Equation \\ref{eq:a}\ngives 42 here."))
    first.seconds = second.seconds
    first.record()
    kept = KeptHistory()
    found = [[(row.head, row.since and row.since.commit) for row in repo.rows(kept)] for repo in (first, second)]
    assert found == [[(NEWER_B2, first.first)], [(NEWER_B2, base)]]


def test_a_translation_wrapped_and_brought_up_to_date_leaves_the_list(pair):
    pair.write(translation=en(b2=WRAPPED_EN.replace("42", "43")))
    pair.record()
    assert pair.listed() == []


def test_both_documents_split_into_two_files_list_what_they_listed(pair):
    for name, blocks in (("kr", [*KR_BLOCKS[:2], NEWER_B2, *KR_BLOCKS[3:]]), ("en", EN_BLOCKS)):
        (pair.root / f"{name}2.tex").write_text("\n\n".join(blocks[2:]) + "\n", encoding="utf-8")
        main = ["\\documentclass{article}", "\\begin{document}", *blocks[:2], f"\\input{{{name}2}}", "\\end{document}"]
        (pair.root / f"{name}.tex").write_text("\n\n".join(main) + "\n", encoding="utf-8")
    pair.record()
    assert pair.listed() == [(NEWER_B2, pair.first)]


def test_both_documents_under_new_names_list_what_they_listed(pair):
    (pair.root / "text").mkdir()
    for name in ("kr.tex", "en.tex"):
        (pair.root / name).rename(pair.root / "text" / name)
    pair.source, pair.translation = "text/kr.tex", "text/en.tex"
    pair.record()
    assert pair.listed() == [(NEWER_B2, pair.first)]


def test_a_paragraph_moved_in_both_documents_is_not_listed(pair):
    moved_kr = [*KR_BLOCKS[:1], NEWER_B2, KR_BLOCKS[3], KR_BLOCKS[1], *KR_BLOCKS[4:]]
    moved_en = [*EN_BLOCKS[:1], *EN_BLOCKS[2:4], EN_BLOCKS[1], *EN_BLOCKS[4:]]
    changes = [{f"b{k}": text for k, text in enumerate(blocks)} for blocks in (moved_kr, moved_en)]
    pair.write(kr(**changes[0]), en(**changes[1]))
    pair.record()
    assert pair.listed() == [(NEWER_B2, pair.first)]


def test_a_paragraph_made_the_same_as_another_is_a_change(pair):
    """What it says now was said at the base, but once: today it is said twice."""
    pair.write(kr(b1=KR_BLOCKS[3], b2=NEWER_B2))
    pair.record()
    assert (KR_BLOCKS[3], pair.first) in pair.listed()


def test_a_translation_taken_out_of_the_sources_own_file_starts_with_that_commit(tmp_path):
    """The first text was in the language that is the translation now: one commit put it in a file of its own and wrote
    the source in its place. Nothing of the source is newer than the translation it was written with."""
    repo = Repo(tmp_path / "paper")
    repo.write(source=en())
    repo.commit(repo.source)
    repo.write(kr(), en())
    repo.commit()
    assert repo.rows() == ()


def test_a_git_that_cannot_give_old_versions_leaves_what_the_lines_say(pair):
    """The look behind a commit is an extra: without it the list is git's own, not an error."""
    pair.write(translation=en(b2=WRAPPED_EN))
    (pair.root / "kr.tex").rename(pair.root / "source.tex")
    pair.source = "source.tex"
    pair.record()
    assert pair.listed() == [(NEWER_B2, pair.first)]
    real = git_queries.read_git

    def failing(args, cwd, timeout):
        return (
            (128, "", "boom")
            if {"cat-file", "log"} & set(args) and "--format=%H%x00%h%x00%cI" not in args
            else real(args, cwd, timeout)
        )

    with mock.patch.object(git_queries, "read_git", failing):
        assert len(pair.listed()) > 1


def test_a_wording_is_the_words_whatever_the_lines():
    """White space is one space however much there is, but none between two characters of a script without it; one put
    between Korean words is a change."""

    def of(*lines: str) -> str:
        return wording(SourceLine(line) for line in lines)

    assert of("a  b", "", "   c") == of("a b c")
    assert of("修正了", "拼写。") == of("修正了拼写。")
    assert of("할 수") != of("할수")
    assert of("not able") != of("notable")
