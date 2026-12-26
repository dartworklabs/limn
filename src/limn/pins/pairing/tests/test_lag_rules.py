"""Which paragraphs of the source moved ahead of the translation (spec §6), decided from facts built by hand: no git.

The source is kr.tex, the translation en.tex. Commits c0, c1 and c2 are HEAD's history from the oldest; c2 is HEAD.
"""

import random
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path

from limn.pins.pairing import lag_rules
from limn.pins.pairing.lag_rules import ROWS_HEAD, bases_wanted, compose, in_own_lines, lag_rows, lost_lines
from limn.pins.pairing.model import (
    Alignment,
    Base,
    Block,
    BlockIndex,
    Bundle,
    Changed,
    CommitId,
    Count,
    Edge,
    FileRel,
    How,
    Hunk,
    LagFacts,
    Level,
    LineNo,
    Rank,
    Since,
    SourceLine,
    Span,
    Worktree,
)

KR, EN = FileRel("kr.tex"), FileRel("en.tex")
C0, C1, C2 = CommitId("c0"), CommitId("c1"), CommitId("c2")
RANK = {C2: Rank(0), C1: Rank(1), C0: Rank(2)}
SAME_SECOND = "2026-12-11T09:30:12+09:00"
COMMITS = {c: Since(c, c + "short", SAME_SECOND) for c in (C0, C1, C2)}
WT = Worktree()
NOTHING = Changed(frozenset(), frozenset(), frozenset())


def paras(file: FileRel, n: int, text: str = "text") -> tuple[Block, ...]:
    """n paragraph blocks of two lines each, a blank line between two: lines 1-2, 4-5, 7-8, ..."""
    return tuple(
        Block(
            file,
            LineNo(1 + 3 * k),
            LineNo(2 + 3 * k),
            "para",
            None,
            None,
            False,
            (SourceLine("%s %d first" % (text, k)), SourceLine("%s %d second" % (text, k))),
        )
        for k in range(n)
    )


def bundle(level: Level, source: Sequence[int], translation: Sequence[int], how: How | None = None) -> Bundle:
    return Bundle(
        level,
        how or ("tokens" if level == "block" else "between"),
        tuple(BlockIndex(i) for i in source),
        tuple(BlockIndex(j) for j in translation),
    )


def pairs(n: int) -> tuple[Bundle, ...]:
    return tuple(bundle("block", (k,), (k,)) for k in range(n))


def blamed(*blocks: Base) -> tuple[Base, ...]:
    """A translation file's blame, both lines of block k by blocks[k] and the blank lines between by C0."""
    out: list[Base] = []
    for k, base in enumerate(blocks):
        out += [base, base] + ([C0] if k < len(blocks) - 1 else [])
    return tuple(out)


def changed(*lines: int, removed: Sequence[int] = (), in_text: Sequence[int] = (), file: FileRel = KR) -> Changed:
    return Changed(
        frozenset((file, LineNo(n)) for n in lines),
        frozenset((file, LineNo(k)) for k in [*removed, *in_text]),
        frozenset((file, LineNo(k)) for k in in_text),
    )


def facts(
    blame: Sequence[Base], since: Mapping[CommitId, Changed] | None = None, uncommitted: Changed = NOTHING
) -> LagFacts:
    full = {c: NOTHING for c in (C0, C1, C2)}
    full.update(since or {})
    return LagFacts({EN: tuple(blame)}, RANK, full, uncommitted, COMMITS)


def align(source: tuple[Block, ...], translation: tuple[Block, ...], *bundles: Bundle, moved: int = 0) -> Alignment:
    """An alignment of bundles; the last moved of them left the reading order (floating environments)."""
    return Alignment(source, translation, bundles, partial=False, moved=Count(moved))


def test_a_pair_lists_when_the_source_block_changed_after_the_translation_blocks_newest_commit():
    al = align(paras(KR, 2), paras(EN, 2), *pairs(2))
    blame = (C0, C1, C0, C0, C0)  # translation block 0: lines by c0 and c1, so its base is c1
    rows = lag_rows(al, facts(blame, {C1: changed(1), C0: changed(1)}))
    assert [(r.why, r.level, r.since) for r in rows] == [("changed", "block", COMMITS[C1])]
    assert rows[0].source.ranges == (Span(KR, LineNo(1), LineNo(2)),)
    assert rows[0].translation.ranges == (Span(EN, LineNo(1), LineNo(2)),)
    # The source block changed only before c1 - after c0, the older of the translation block's two commits: not listed.
    assert lag_rows(al, facts(blame, {C1: NOTHING, C0: changed(1)})) == ()


def test_a_group_takes_the_translation_block_changed_longest_ago():
    al = align(paras(KR, 2), paras(EN, 2), bundle("group", (0, 1), (0, 1)))
    blame = blamed(C0, C2)  # the second translation paragraph was edited later, on another matter
    rows = lag_rows(al, facts(blame, {C0: changed(5)}))
    assert [(r.why, r.level, r.since) for r in rows] == [("changed", "group", COMMITS[C0])]
    assert rows[0].source.ranges == (Span(KR, LineNo(1), LineNo(5)),)


def test_an_empty_translation_side_takes_the_older_of_the_neighbouring_translation_blocks():
    al = align(
        paras(KR, 3), paras(EN, 2), bundle("block", (0,), (0,)), bundle("group", (1,), ()), bundle("block", (2,), (1,))
    )
    rows = lag_rows(al, facts(blamed(C0, C2), {C0: changed(4)}))
    assert [(r.why, r.level, r.since) for r in rows] == [("untranslated", "group", COMMITS[C0])]
    assert rows[0].translation.ranges == () and rows[0].translation.after == Edge(EN, LineNo(2))


def test_an_empty_translation_side_is_measured_from_the_blocks_beside_it_alone():
    """The first translation block was last touched long before the two the untranslated paragraph stands between."""
    al = align(
        paras(KR, 4),
        paras(EN, 3),
        *pairs(2),
        bundle("group", (2,), ()),
        bundle("block", (3,), (2,)),
    )
    blame = blamed(C0, C2, C1)
    assert lag_rows(al, facts(blame, {C0: changed(7)})) == ()
    rows = lag_rows(al, facts(blame, {C0: changed(7), C1: changed(7)}))
    assert [(r.why, r.since) for r in rows] == [("untranslated", COMMITS[C1])]


def test_a_removal_between_two_other_blocks_is_not_the_gaps():
    """The translation paragraph without a source stands between the first two source paragraphs, so a paragraph gone
    from between the next two, or from the end, is not its."""
    al = align(
        paras(KR, 4),
        paras(EN, 5),
        *pairs(1),
        bundle("group", (), (1,)),
        *(bundle("block", (k,), (k + 1,)) for k in (1, 2, 3)),
    )
    blame = blamed(C0, C1, C0, C0, C0)
    for after, whys in ((2, ["source_removed"]), (3, ["source_removed"]), (5, []), (6, []), (11, []), (0, [])):
        rows = lag_rows(al, facts(blame, {C1: changed(removed=[after])}))
        assert [r.why for r in rows] == whys, after


def test_a_comment_line_touched_last_does_not_date_a_translation_block():
    """A block's lines are as TeX reads them, so a line of comment alone is blank there."""
    text = paras(EN, 1)[0]
    noted = replace(text, hi=LineNo(3), lines=(text.lines[0], SourceLine(""), text.lines[1]))
    al = align(paras(KR, 1), (noted,), *pairs(1))
    rows = lag_rows(al, facts((C0, C2, C0), {C0: changed(1)}))
    assert [r.since for r in rows] == [COMMITS[C0]]


def test_a_source_only_block_older_than_its_neighbours_is_not_listed():
    al = align(
        paras(KR, 3), paras(EN, 2), bundle("block", (0,), (0,)), bundle("group", (1,), ()), bundle("block", (2,), (1,))
    )
    # The block was there before both neighbours were last touched: only a change since c1 would list it.
    assert lag_rows(al, facts(blamed(C1, C2), {C0: changed(4), C1: NOTHING})) == ()


def test_an_empty_translation_side_with_no_translation_block_at_all_is_not_listed():
    al = align(paras(KR, 1), (), bundle("group", (0,), ()))
    assert lag_rows(al, LagFacts({}, RANK, {}, changed(1), COMMITS)) == ()


def test_an_empty_source_side_lists_when_lines_were_removed_there():
    al = align(
        paras(KR, 2), paras(EN, 3), bundle("block", (0,), (0,)), bundle("group", (), (1,)), bundle("block", (1,), (2,))
    )
    blame = blamed(C0, C1, C0)
    rows = lag_rows(al, facts(blame, {C1: changed(removed=[2])}))
    assert [(r.why, r.level, r.since, r.head) for r in rows] == [("source_removed", "group", COMMITS[C1], None)]
    assert rows[0].source.ranges == () and rows[0].source.after == Edge(KR, LineNo(2))
    assert rows[0].translation.ranges == (Span(EN, LineNo(4), LineNo(5)),)
    # A removal elsewhere - inside the second source block - is not the gap's.
    assert [r.why for r in lag_rows(al, facts(blame, {C1: changed(removed=[4])}))] == []


def test_an_empty_source_side_reaches_past_a_floating_block_to_the_next_block_in_reading_order():
    # Source: a paragraph (lines 1-2), a floating figure (4-5), a paragraph (7-8). The figure's pair left the reading
    # order, so its bundle comes last; the translation paragraph between the two pairs lost its source.
    al = align(
        paras(KR, 3),
        paras(EN, 4),
        bundle("block", (0,), (0,)),
        bundle("group", (), (1,)),
        bundle("block", (2,), (2,)),
        bundle("block", (1,), (3,), "label"),
        moved=1,
    )
    blame = blamed(C0, C1, C0, C0)
    # The paragraph removed after the figure, or before it, is the gap's.
    for k in (5, 6, 2, 3):
        rows = lag_rows(al, facts(blame, {C1: changed(removed=[k])}))
        assert [(r.why, r.since) for r in rows] == [("source_removed", COMMITS[C1])], k
    # A line removed inside the figure is the figure's change, not the gap's.
    assert lag_rows(al, facts(blame, {C1: changed(removed=[4])})) == ()


def test_an_empty_source_side_reaches_into_the_file_of_a_floating_block_inside_it():
    fig = FileRel("fig.tex")
    p, q, r = paras(KR, 3)
    figure = paras(fig, 1)[0]  # lines 1-2 of fig.tex, read between p and q
    # The translation paragraph between p and q lost its source; the figure's pair left the reading order.
    al = align(
        (p, figure, q, r),
        paras(EN, 5),
        bundle("block", (0,), (0,)),
        bundle("group", (), (1,)),
        bundle("block", (2,), (2,)),
        bundle("block", (3,), (3,)),
        bundle("block", (1,), (4,), "label"),
        moved=1,
    )
    blame = blamed(C0, C1, C0, C0, C0)
    # A paragraph removed from fig.tex before the figure or after it was read in the gap.
    for k in (0, 2):
        rows = lag_rows(al, facts(blame, {C1: changed(removed=[k], file=fig)}))
        assert [(r.why, r.since) for r in rows] == [("source_removed", COMMITS[C1])], k
    # A line removed inside the figure is the figure's change.
    assert lag_rows(al, facts(blame, {C1: changed(removed=[1], file=fig)})) == ()
    # A gap elsewhere - between q and r - does not reach into fig.tex.
    later = align(
        (p, figure, q, r),
        paras(EN, 5),
        bundle("block", (0,), (0,)),
        bundle("block", (2,), (1,)),
        bundle("group", (), (2,)),
        bundle("block", (3,), (3,)),
        bundle("block", (1,), (4,), "label"),
        moved=1,
    )
    blame = blamed(C0, C0, C1, C0, C0)
    assert lag_rows(later, facts(blame, {C1: changed(removed=[0], file=fig)})) == ()
    assert [r.why for r in lag_rows(later, facts(blame, {C1: changed(removed=[5])}))] == ["source_removed"]


def test_an_empty_translation_side_with_only_moved_translation_blocks_takes_the_first():
    # The translation holds only a figure whose pair left the reading order; a source paragraph added later is
    # measured from the figure, the only translation block there is.
    al = align(paras(KR, 2), paras(EN, 1), bundle("group", (0,), ()), bundle("block", (1,), (0,), "label"), moved=1)
    rows = lag_rows(al, facts((C0, C0), {C0: changed(1)}))
    assert [(r.why, r.since) for r in rows] == [("untranslated", COMMITS[C0])]


def _random_manuscript(rng: random.Random) -> tuple[list[Block], dict[tuple[FileRel, int], int], dict[FileRel, int]]:
    """A source of up to three files - main.tex includes sub1.tex, which may include sub2.tex - made of paragraphs of
    one or two lines, blank lines and include lines. Gives its blocks in reading order, where a removal after line k of
    a file is read (the position after that line; line 0: where the file starts), and each file's number of lines."""
    names = [FileRel("main.tex"), FileRel("sub1.tex"), FileRel("sub2.tex")]
    files: dict[FileRel, list[str]] = {}
    for depth, name in enumerate(names):
        lines: list[str] = []
        include = depth + 1 < len(names) and rng.random() < 0.8
        for _ in range(rng.randint(0, 4)):
            lines += ["text"] * rng.randint(1, 2) + [""]
            if include and rng.random() < 0.4:
                lines += ["input"]
                include = False
        if include:
            lines += ["input"]
        files[name] = lines
    blocks: list[Block] = []
    after: dict[tuple[FileRel, int], int] = {}
    seen = 0

    def read(depth: int) -> None:
        nonlocal seen
        name = names[depth]
        after[(name, 0)] = seen
        lines = files[name]
        k = 0
        while k < len(lines):
            if lines[k] == "input":
                read(depth + 1)
                after[(name, k + 1)] = seen
                k += 1
                continue
            if lines[k] == "text" and (k == 0 or lines[k - 1] != "text"):
                end = k
                while end + 1 < len(lines) and lines[end + 1] == "text":
                    end += 1
                text_lines = tuple(SourceLine("text") for _ in range(k, end + 1))
                blocks.append(Block(name, LineNo(k + 1), LineNo(end + 1), "para", None, None, False, text_lines))
            seen += 1
            after[(name, k + 1)] = seen
            k += 1

    read(0)
    return blocks, after, {name: len(lines) for name, lines in files.items() if (name, 0) in after}


def test_an_empty_source_side_never_misses_a_removal_read_between_its_neighbours():
    rng = random.Random(20261219)
    for _ in range(200):
        blocks, after, sizes = _random_manuscript(rng)
        moved = {i for i in range(len(blocks)) if rng.random() < 0.3}
        in_order = [i for i in range(len(blocks)) if i not in moved]
        g = rng.randint(0, len(in_order))
        sequence = [*[(i,) for i in in_order[:g]], (), *[(i,) for i in in_order[g:]]]
        bundles = [bundle("block", s, (j,)) if s else bundle("group", (), (j,)) for j, s in enumerate(sequence)]
        bundles += [bundle("block", (i,), (len(sequence) + n,), "label") for n, i in enumerate(sorted(moved))]
        al = align(tuple(blocks), paras(EN, len(bundles)), *bundles, moved=len(moved))
        blame = blamed(*[C1 if not s else C0 for s in sequence], *[C0] * len(moved))
        before = blocks[in_order[g - 1]] if g else None
        nxt = blocks[in_order[g]] if g < len(in_order) else None

        start = after[(before.file, before.hi)] if before else -1
        end = after[(nxt.file, nxt.lo)] if nxt else max(after.values()) + 1
        for name, size in sizes.items():
            for k in range(size + 1):
                at = after[(name, k)]
                inside_a_block = any(b.file == name and b.lo <= k < b.hi for b in blocks)
                read_between = start <= at < end and not inside_a_block
                rows = lag_rows(al, facts(blame, {C1: changed(removed=[k], file=name)}))
                listed = [r.why for r in rows] == ["source_removed"]
                assert listed or not read_between, (name, k, blocks, sorted(moved), g)
                assert not (listed and inside_a_block), (name, k, blocks, sorted(moved), g)


def test_an_empty_translation_side_takes_the_next_translation_block_in_reading_order():
    # Translation: a paragraph, a floating figure that left the reading order, a paragraph. The source block kept in
    # the source alone sits between the two paragraphs, so its neighbours are those, not the figure.
    al = align(
        paras(KR, 4),
        paras(EN, 3),
        bundle("block", (0,), (0,)),
        bundle("group", (1,), ()),
        bundle("block", (2,), (2,)),
        bundle("block", (3,), (1,), "label"),
        moved=1,
    )
    blame = blamed(C1, C0, C1)  # the figure was last touched longest ago
    assert lag_rows(al, facts(blame, {C0: changed(4), C1: NOTHING})) == ()
    rows = lag_rows(al, facts(blame, {C0: changed(4), C1: changed(4)}))
    assert [(r.why, r.since) for r in rows] == [("untranslated", COMMITS[C1])]


def test_a_removed_line_inside_a_source_block_counts():
    al = align(paras(KR, 2), paras(EN, 2), *pairs(2))
    blame = blamed(C0, C0)
    assert [r.why for r in lag_rows(al, facts(blame, {C0: changed(removed=[1])}))] == ["changed"]
    # Text lines removed right after a block's last line, no blank line with them: its last sentence went.
    assert [r.source.ranges[0].lo for r in lag_rows(al, facts(blame, {C0: changed(in_text=[5])}))] == [4]
    # ... or right before its first line: its first sentence went.
    assert [r.source.ranges[0].lo for r in lag_rows(al, facts(blame, {C0: changed(in_text=[3])}))] == [4]
    # A removal with a blank line right after a block was a paragraph of its own: the block did not change.
    assert lag_rows(al, facts(blame, {C0: changed(removed=[5])})) == ()


def test_blank_and_comment_only_changes_do_not_count():
    al = align(paras(KR, 2), paras(EN, 2), *pairs(2))
    # The facts never name a blank or comment line (git_queries drops such hunks); a changed line between two blocks
    # belongs to neither.
    assert lag_rows(al, facts(blamed(C0, C0), {C0: changed(3)})) == ()


def test_a_new_source_file_counts_as_changed_whole():
    al = align(paras(KR, 1), paras(EN, 1), *pairs(1))
    whole = Changed(frozenset(), frozenset(), frozenset(), frozenset({KR}))
    assert [r.why for r in lag_rows(al, facts(blamed(C0), {C0: whole}))] == ["changed"]


def test_an_uncommitted_translation_line_makes_the_worktree_the_base():
    al = align(paras(KR, 1), paras(EN, 1), *pairs(1))
    blame = (C0, WT)
    assert bases_wanted(al, {EN: blame}, RANK) == frozenset()
    assert lag_rows(al, facts(blame, {C0: changed(1)})) == ()


def test_uncommitted_changes_on_both_sides_are_unsure():
    al = align(paras(KR, 1), paras(EN, 1), *pairs(1))
    rows = lag_rows(al, facts((C0, WT), uncommitted=changed(2)))
    assert [(r.why, r.since) for r in rows] == [("unsure", None)]


def test_a_translation_only_change_is_not_listed():
    al = align(paras(KR, 1), paras(EN, 1), *pairs(1))
    assert lag_rows(al, facts(blamed(C2), {C0: changed(1)})) == ()


def test_a_later_unrelated_translation_edit_drops_the_row():
    al = align(paras(KR, 1), paras(EN, 1), *pairs(1))
    assert [r.why for r in lag_rows(al, facts(blamed(C0), {C0: changed(1)}))] == ["changed"]
    # The source changed in c1; then an article of the translation paragraph was fixed in c2: the row falls out. This
    # is the rule (spec §6 이 목록이 말하지 않는 것 1), not a defect.
    assert lag_rows(al, facts(blamed(C2), {C0: changed(1), C2: NOTHING})) == ()


def test_two_commits_of_one_second_are_told_apart_by_order():
    al = align(paras(KR, 1), paras(EN, 1), *pairs(1))
    assert COMMITS[C1].at == COMMITS[C2].at
    assert [r.since for r in lag_rows(al, facts(blamed(C1), {C1: changed(1)}))] == [COMMITS[C1]]
    assert lag_rows(al, facts(blamed(C2), {C1: changed(1)})) == ()


def test_rows_are_in_the_sources_reading_order():
    source, translation = paras(KR, 3), paras(EN, 4)
    al = align(
        source,
        translation,
        bundle("block", (1,), (1,)),
        bundle("group", (), (2,)),
        bundle("block", (2,), (3,)),
        bundle("block", (0,), (0,), how="label"),  # a label pair that left the order comes last among the bundles
    )
    rows = lag_rows(al, facts(blamed(C0, C0, C0, C0), {C0: changed(1, 4, 7, removed=[5])}))
    assert [(r.why, r.source.ranges[0].lo if r.source.ranges else None) for r in rows] == [
        ("changed", 1),
        ("changed", 4),
        ("source_removed", None),
        ("changed", 7),
    ]


def test_a_row_of_a_group_stands_where_the_groups_first_block_does():
    """A figure read inside the group left the order, so its row comes after the group's, translated or not."""
    for translation in ((0,), ()):
        al = align(
            paras(KR, 3),
            paras(EN, 2),
            bundle("group", (0, 2), translation),
            bundle("block", (1,), (1,), how="label"),
            moved=1,
        )
        rows = lag_rows(al, facts(blamed(C0, C0), {C0: changed(1, 4)}))
        assert [r.source.ranges[0].lo for r in rows] == [1, 4], translation


def lines_run(call):
    """How many lines of the pairing package run while call() does: a count of work that a busy machine does not change,
    where a clock would (docs/handbook/verification.md §불안정한 테스트). Returns (count, call's result)."""
    package = Path(lag_rules.__file__).parent
    ours = {str(path) for path in package.glob("*.py")}
    count = 0

    def tracer(frame, event, _arg):
        """Count the lines of a frame of the package, and leave every other frame untraced."""
        nonlocal count
        if frame.f_code.co_filename not in ours:
            return None
        count += event == "line"
        return tracer

    sys.settrace(tracer)
    try:
        result = call()
    finally:
        sys.settrace(None)
    return count, result


def test_the_work_of_the_list_grows_as_the_source_does():
    """A source with every second paragraph rewritten since the translation, and one paragraph of the translation alone
    after every tenth. A paragraph is looked up by its own lines and its place by its own bundle, never by going over
    all the changed lines or all the bundles again: twice the paragraphs take about twice the work, not four times."""

    def work(n):
        """The lines run to list n paragraphs of the source, half of them changed."""
        bundles: list[Bundle] = []
        for k in range(n):
            bundles.append(bundle("block", (k,), (len(bundles),)))
            if k % 10 == 0:
                bundles.append(bundle("block", (), (len(bundles),)))
        lines = [line for k in range(0, n, 2) for line in (1 + 3 * k, 2 + 3 * k)]
        alignment = align(paras(KR, n), paras(EN, len(bundles)), *bundles)
        given = facts(blamed(*[C1] * len(bundles)), {C1: changed(*lines, removed=lines)})
        count, rows = lines_run(lambda: lag_rows(alignment, given))
        assert sum(row.why == "changed" for row in rows) == n // 2
        return count

    assert work(400) < 3 * work(200)


def test_head_is_the_first_80_characters_of_the_first_source_block_and_absent_for_an_empty_source_side():
    long = "가" * 100
    source = (
        Block(KR, LineNo(1), LineNo(2), "para", None, None, False, (SourceLine("  첫  줄"), SourceLine(long))),
        *paras(KR, 1)[0:0],
    )
    al = align(source, paras(EN, 1), *pairs(1))
    (row,) = lag_rows(al, facts(blamed(C0), {C0: changed(1)}))
    assert row.head == ("첫 줄 " + long)[:ROWS_HEAD] and len(row.head) == ROWS_HEAD
    al = align(paras(KR, 1), paras(EN, 2), bundle("block", (0,), (0,)), bundle("group", (), (1,)))
    (row,) = lag_rows(al, facts(blamed(C0, C0), {C0: changed(removed=[2])}))
    assert row.head is None


def test_bases_wanted_names_each_base_commit_once():
    al = align(paras(KR, 3), paras(EN, 3), *pairs(3))
    assert bases_wanted(al, {EN: blamed(C0, C1, C0)}, RANK) == frozenset({C0, C1})


def hunk(old: int, old_n: int, new: int, new_n: int, file: FileRel = KR) -> Hunk:
    return Hunk(file, LineNo(old), Count(old_n), LineNo(new), Count(new_n))


def worktree(*hunks: Hunk, lines: Sequence[int] = (), removed: Sequence[int] = ()) -> Changed:
    return Changed(
        frozenset((KR, LineNo(n)) for n in lines),
        frozenset((KR, LineNo(k)) for k in removed),
        frozenset(),
        hunks=hunks,
    )


def at(found: frozenset[tuple[FileRel, LineNo]], file: FileRel = KR) -> list[int]:
    return sorted(k for f, k in found if f == file)


def test_compose_moves_a_committed_line_by_the_lines_added_and_removed_above_it():
    committed = changed(5, 9)
    added = compose(committed, worktree(hunk(2, 0, 3, 2), lines=[3, 4]))  # two lines added after line 2
    assert at(added.lines) == [3, 4, 7, 11]
    gone = compose(committed, worktree(hunk(2, 2, 1, 0), removed=[1]))  # lines 2-3 removed
    assert at(gone.lines) == [3, 7] and at(gone.removed_after) == [1]
    below = compose(committed, worktree(hunk(12, 1, 12, 3)))  # an edit below both moves neither
    assert at(below.lines) == [5, 9]


def test_compose_gives_a_replaced_committed_line_the_lines_that_took_its_place_and_drops_a_removed_one():
    assert at(compose(changed(5), worktree(hunk(4, 2, 4, 3))).lines) == [4, 5, 6]
    assert at(compose(changed(5, 8), worktree(hunk(5, 1, 4, 0))).lines) == [7]


def test_compose_moves_removals_and_spreads_one_beside_new_lines_over_them():
    committed = changed(removed=[6], in_text=[1])
    moved = compose(committed, worktree(hunk(2, 2, 1, 0)))
    assert at(moved.removed_after) == [1, 4] and at(moved.removed_in_text) == [1]
    inside = compose(changed(removed=[3]), worktree(hunk(2, 3, 2, 1)))
    assert at(inside.removed_after) == [1, 2]
    before_all = compose(changed(removed=[0]), worktree(hunk(0, 0, 1, 2)))
    assert at(before_all.removed_after) == [0, 1, 2]


def test_compose_puts_a_removal_where_lines_were_added_on_both_sides_of_them():
    # the first sentence of a paragraph removed after HEAD's line 4; the working tree adds a comment line there
    put = compose(changed(removed=[4], in_text=[4]), worktree(hunk(4, 0, 5, 1)))
    assert at(put.removed_after) == [4, 5] and at(put.removed_in_text) == [4, 5]
    # right before and right after a replaced range
    assert at(compose(changed(removed=[3]), worktree(hunk(4, 2, 4, 1))).removed_after) == [3, 4]
    assert at(compose(changed(removed=[5]), worktree(hunk(4, 2, 4, 1))).removed_after) == [3, 4]
    assert at(compose(changed(removed=[6]), worktree(hunk(4, 2, 4, 1))).removed_after) == [5]


def test_compose_keeps_running_text_removed_only_where_its_place_is_sure():
    """A paragraph leaves the list for lines it lost (lost_lines), so a removal beside lines the working tree put in,
    which may be the next block's, is left out; one the edits only moved is carried like the others."""
    committed = Changed(frozenset(), frozenset(), frozenset(), removed_running=frozenset({(KR, LineNo(5))}))
    for edit, want in (
        (hunk(2, 2, 1, 0), [3]),
        (hunk(8, 1, 8, 3), [5]),
        (hunk(4, 2, 4, 1), []),
        (hunk(5, 0, 6, 2), []),
    ):
        assert at(compose(committed, worktree(edit)).removed_running) == want, edit


def test_a_block_has_lost_lines_when_running_text_between_two_of_its_lines_went():
    """The block of lines 4-5 has one place between two of its lines; a removal inside another block is not its own."""
    aligned = Alignment(paras(KR, 3), paras(EN, 3), pairs(3), partial=False)
    for after, want in ((1, False), (4, True), (7, False)):
        gone = Changed(frozenset(), frozenset(), frozenset(), removed_running=frozenset({(EN, LineNo(after))}))
        assert lost_lines(aligned, aligned.translation[1], gone) is want, after


def _old_carry(hunks: Sequence[Hunk], line: int) -> tuple[int, ...]:
    """The plain per-line definition the one walk of compose must agree with."""
    offset = 0
    for h in hunks:
        if h.old_n == 0:
            if line <= h.old:
                break
            offset += h.new_n
        elif line < h.old:
            break
        elif line < h.old + h.old_n:
            return tuple(range(h.new, h.new + h.new_n))
        else:
            offset += h.new_n - h.old_n
    return (line + offset,)


def _random_hunks(rng: random.Random, lines: int) -> list[Hunk]:
    """Hunks a -U0 diff of a file of that many lines could give: apart from one another, in order."""
    out: list[Hunk] = []
    old, shift = 1, 0
    while old <= lines:
        old += rng.randint(1, 6)
        if old > lines:
            break
        old_n, new_n = rng.choice(
            [(0, rng.randint(1, 4)), (rng.randint(1, 4), 0), (rng.randint(1, 4), rng.randint(1, 4))]
        )
        old_n = min(old_n, lines - old + 1)
        if old_n == 0:
            out.append(hunk(old, 0, old + shift + 1, new_n))
        else:
            out.append(hunk(old, old_n, old + shift if new_n else old + shift - 1, new_n))
        shift += new_n - old_n
        old += max(old_n, 1) + 1
    return out


def test_compose_carries_lines_as_the_plain_per_line_definition_does():
    rng = random.Random(20261219)
    for _round in range(300):
        hunks = _random_hunks(rng, 60)
        committed = sorted(rng.sample(range(1, 61), 12))
        want = sorted({n for k in committed for n in _old_carry(hunks, k)})
        assert at(compose(changed(*committed), worktree(*hunks)).lines) == want, (hunks, committed)


def test_compose_names_a_large_replaced_range_once():
    committed = changed(*range(1, 2001))
    put = compose(committed, worktree(hunk(1, 2000, 1, 4000)))
    assert at(put.lines) == list(range(1, 4001))


def test_compose_names_a_large_replaced_range_once_for_the_removals_beside_it():
    put = compose(changed(removed=range(1, 2001)), worktree(hunk(1, 2000, 1, 4000)))
    assert at(put.removed_after) == list(range(0, 4001))


def test_a_change_of_a_line_of_gits_is_one_of_every_line_it_holds():
    """git reads one line where the source has lines 1-2, and one where it has lines 4-5. Text gone after a line of
    git's was after the last of them, or among them when that line changed too: then no one line it ran on is sure."""
    counted = {KR: tuple(LineNo(n) for n in (1, 1, 2, 3, 3))}

    def lines(*numbers: int) -> frozenset[tuple[FileRel, LineNo]]:
        """These lines of the source."""
        return frozenset((KR, LineNo(n)) for n in numbers)

    gone = in_own_lines(Changed(lines(3, 9), lines(0, 1, 3), lines(2), removed_running=lines(1, 3)), counted)
    assert (gone.lines, gone.removed_after, gone.removed_in_text) == (lines(4, 5), lines(0, 2, 4, 5), lines(3))
    assert gone.removed_running == lines(2)
    other = changed(3, removed=[1], file=EN)
    assert in_own_lines(other, counted) == other


def test_compose_leaves_other_files_alone_and_keeps_the_working_trees_own_changes():
    committed = Changed(frozenset({(EN, LineNo(5)), (KR, LineNo(5))}), frozenset(), frozenset(), frozenset({EN}))
    put = compose(
        committed, Changed(frozenset({(KR, LineNo(1))}), frozenset(), frozenset(), frozenset({KR}), (hunk(1, 0, 2, 1),))
    )
    assert at(put.lines, EN) == [5] and at(put.lines) == [1, 6]
    assert put.whole == frozenset({EN, KR}) and put.hunks == ()
