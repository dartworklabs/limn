"""The range a drag traces to: SyncTeX's lines against the lines that hold the drag's words, with the score and the
warnings of the answer (trace_range)."""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal, TypeAlias, get_args

from limn.pins.location.drag_edges import dragged_body, drop_closing_lines
from limn.pins.location.pick_values import WEAK_SCORE, Level
from limn.pins.location.tex_blocks import compute_levels, env_spans, find_level, holding_default, rung_ladder
from limn.pins.location.tex_lines import (
    BODY_END_RE,
    COMMAND_RE,
    PICTURE_LINE_RE,
    RUN_IN_HEADING_RE,
    keyless,
    strip_comment,
)
from limn.pins.location.tex_macros import MATH_NAME_RE, NO_CALLS, MacroCalls, formula_spans, text_around, with_words
from limn.pins.location.tex_words import (
    HELD_RE,
    PART_SCORE_MAX,
    SPLIT_MARGIN,
    TokenWeights,
    by_text,
    holds_word,
    score_range,
    text_candidate_lines,
    text_rival,
)
from limn.platform.values import is_int

# How a selection's range was found: SyncTeX's answer for the box, the rendered text's tokens (by_text), or - on a
# figure document - its build's element map (limn.builds.figure_map, pins/location/figure.py). bib: the printed text of
# a bibliography named the entry (entry_service.entry_at).
Via: TypeAlias = Literal["synctex", "text", "map", "typst", "hwp", "word", "bib"]
VIAS: tuple[Via, ...] = get_args(Via)


@dataclass(frozen=True)
class Traced:
    """The range a selection traces to (trace_range): the path that won, its raw lines and score (0-1), and the range
    ladder around them (compute_levels: the default rung's lo/hi and kind, every rung, the default's name).

    score is None when there was nothing to weigh, a picture's region or words so common they name no place: no measure,
    not a 0% match. weak is set when the region's text was weighed but the best score is below WEAK_SCORE. split, only when not weak,
    names the winner's and the loser's first lines when both paths scored within SPLIT_MARGIN and the loser's line lies
    outside the chosen range - the two paths point at different places. When the text path won and no such loser is
    named, split names the text answer's first line and another place outside the chosen range that holds the drag's
    words about as well (text_rival): the words point at two places. The caller, which knows the page, names
    a far place the box prints as well (resolve._beside_far). by_macro says that part of score is the text of
    macros the range calls (MacroCalls), which prints alike wherever they are called (stands_beside)."""

    via: Via
    raw_lo: int
    raw_hi: int
    score: float | None
    lo: int
    hi: int
    kind: str
    levels: list[Level]
    default_level: str
    weak: bool
    split: tuple[int, int] | None
    by_macro: bool = False


def draws_picture(lines: Sequence[str], synctex: tuple[int, int]) -> bool:
    """Whether SyncTeX's range is one line that holds a picture and nothing else. It names a picture's words by that line
    alone, and the words live in the picture's own file, so the source's words tell nothing about the place. A longer range
    or a line with anything more holds text as well, which the text path may rightly correct."""
    lo, hi = synctex
    return (
        lo == hi
        and 0 < lo <= len(lines)
        and PICTURE_LINE_RE.fullmatch(strip_comment(lines[lo - 1]).strip()) is not None
    )


def stands_beside(lines: Sequence[str], lo: int, hi: int, beside: str) -> bool:
    """Whether the text lines lo..hi (1-based, inclusive) stand in (text_around) writes a word that the page prints in
    the drag or beside it (beside), outside math, whose symbols are no words to look for; True when it writes none, or
    when beside is empty: the page's words could not be read.

    A name set by a macro prints alike wherever the macro is called, and SyncTeX names a page's header for the line TeX
    was reading when it put the page out: only the words around the name tell the paragraph from the header. Lines
    within one formula write none, though a sentence goes on around it."""
    top, bottom = text_around(lines, lo)[0], text_around(lines, hi)[1]
    math = [(a, b) for a, b, name in env_spans(lines) if a <= bottom and top <= b and MATH_NAME_RE.fullmatch(name)]
    math += formula_spans(lines, top, bottom)
    if any(a <= lo and hi <= b for a, b in math):
        return True
    code = " ".join(keyless(lines[n - 1]) for n in range(top, bottom + 1) if not any(a <= n <= b for a, b in math))
    own = {m.group().lower() for m in HELD_RE.finditer(COMMAND_RE.sub(" ", code))}
    return not own or not beside or not own.isdisjoint(m.group().lower() for m in HELD_RE.finditer(beside))


def goes_beyond(tw: TokenWeights, lines: Sequence[str], named: Collection[int], default: tuple[int, int]) -> bool:
    """Whether a box goes on out of default, the lines (1-based, inclusive) of its answer's default rung: SyncTeX names
    lines outside it for what the box prints (named), and those hold more of the drag's words tw than it does, or as much
    beside it as would place a drag on its own (WEAK_SCORE) - the second of two minipages set side by side."""
    outside = [line for line in named if not default[0] <= line <= default[1]]
    if not outside:
        return False
    first, last = min(outside), max(outside)
    inside = score_range(tw, lines, *default)
    if inside < score_range(tw, lines, first, last):
        return True
    return score_range(tw, lines, min(first, default[0]), max(last, default[1])) - inside >= WEAK_SCORE


def known_range(
    lines: Sequence[str],
    lo: int,
    hi: int,
    envs: Sequence[str],
    held: Callable[[int, int], float],
    also: int | None = None,
    is_part: bool = False,
) -> Traced:
    """The range ladder around lines lo..hi that every word of a selection is known to come from: nothing is weighed, so
    no match is weak. held answers the share of the selection's letters that come from a range of lines, the score of
    each rung. also: the first line of another place the selection is on; split names it where the default range does
    not hold it. is_part: whether the selection may hold words of another file: then the match is weak, and no score says
    that these lines hold all of it, unless a line of this file is named already."""
    levels, _, _ = rung_ladder(lines, lo, hi, envs)
    for level in levels:
        level["score"] = round(held(*_ends(level)), 2)
    default, kind = holding_default(lines, lo, hi, envs)
    first, last = _ends(default)
    split = None if also is None or first <= also <= last else (lo, also)
    weak = is_part and split is None
    score = min(held(first, last), PART_SCORE_MAX) if weak else held(first, last)
    return Traced("synctex", lo, hi, score, first, last, kind, levels, _name(default), weak, split)


def _ends(level: Mapping[str, object]) -> tuple[int, int]:
    """The first and the last line of a rung, which rung_ladder always puts in."""
    first, last = level["lo"], level["hi"]
    assert is_int(first) and is_int(last)
    return first, last


def _name(level: Mapping[str, object]) -> str:
    """What a rung is called, which rung_ladder always puts in."""
    return str(level["level"])


def trace_range(
    tw: TokenWeights,
    lines: Sequence[str],
    synctex: tuple[int, int] | None,
    envs: Sequence[str],
    printed: Mapping[str, int] | None = None,
    *,
    by_words: bool = True,
    named: Collection[int] = (),
    called: MacroCalls = NO_CALLS,
) -> Traced | None:
    """Pit SyncTeX's range (lo, hi in lines, or None when it gave none) and the text's range (by_text, searched near
    SyncTeX's line) against each other on equal footing and expand the better one into the range ladder. Treating
    either as a conditional fallback would leave no way to catch SyncTeX being silently wrong (inside minipage/tabular).
    On a tie SyncTeX normally wins. When the text range starts with a run-in heading and ends just above SyncTeX's
    range, the text range wins if its own lines hold more of the weighted words. TeX sets the heading in the line
    SyncTeX names by the body below it. None when neither path gives a range.

    SyncTeX's answer is its range without the lines at its ends that the drag is not on (drop_closing_lines), judged by
    tw and printed, every word of the drag's text (printed_words); without printed, the weighed words stand for it. The
    paths still compete on SyncTeX's range as it came: a line dropped there may hold the drag's words in a comment or a
    label key (observed: the picture's own words), and scoring the narrower range would hand a figure's pin to a
    paragraph that repeats them. Only the picture test reads the narrower range: a picture line and the closing lines
    around it is a picture. The line above SyncTeX's range that drop_closing_lines may take in only adds a line: where
    the default it gives would leave out the rest of the range, the default is the paragraph rung, which holds it all.
    named, for that, is the lines SyncTeX names for what the drag prints (named_lines); without it a box around a
    display of symbols may be answered with the text beside it, and one around a line of text with the figure in the
    column beside it.

    A line of SyncTeX's range that calls a macro is weighed with the text called gives it as well as its own
    (macro_calls). drop_closing_lines judges a line of running text with it too, and one of a display or a table that the
    middle of the drag is on: the line that calls the dragged name, or a formula written in macros alone, is the drag's,
    and the paragraph beside it is not. Such a word tells the drag's line only where one text of the range prints it: one
    that several call tells no more than a word common in the file.

    by_words=False leaves SyncTeX alone in the contest, for a range the caller knows the drag's words cannot be in
    (a generated bibliography's print command, bibliography_command): a sentence elsewhere that repeats them would
    take the pin with a full score. The default is then that range itself, measured on its own lines: the paragraph
    rung or a neighbouring line could hold a sentence that repeats the words and lend the answer its score."""
    cands: list[tuple[Via, int, int, float]] = []
    trimmed = None
    if synctex:
        # SyncTeX's ends that the drag is not on (the line that closed its paragraph) would widen the ladder past it.
        words = printed if printed is not None else {t: 1 for t, _ in tw}
        everywhere = {**called.prose, **called.alone, **called.displays}
        first, last = dragged_body(words, lines, *synctex, named, everywhere) or synctex
        body = {n: text for n, text in called.displays.items() if n in called.middle}
        prints = {**called.prose, **called.alone, **body}
        printing = [*called.prose.values(), *called.alone.values(), *set(body.values())]
        telling = [(t, w) for t, w in tw if sum(t in text for text in printing) <= 1]
        whole = with_words(lines, prints) if prints else lines
        # SyncTeX names the text beside a display or a table by its \end line too: there named tells of the body alone.
        by_body = any(BODY_END_RE.match(strip_comment(line)) for line in lines[max(0, synctex[0] - 1) : synctex[1]])
        trimmed = drop_closing_lines(telling, words, whole, first, last, () if by_body else named)
    # On a picture SyncTeX is sure, and the picture's words matching some sentence elsewhere would only take the pin away.
    picture = trimmed is not None and draws_picture(lines, trimmed)
    codes: list[str] = []
    texts: list[str] = []
    if tw and not picture:
        codes = [""] * len(lines)
        texts = [""] * len(lines)
        for index, code, original in text_candidate_lines(lines):
            codes[index] = code
            texts[index] = original
    lent: dict[int, str] = {}
    if codes and trimmed:
        lending = {**called.prose, **called.displays}
        lent = {n: text for n, text in lending.items() if trimmed[0] <= n <= trimmed[1]}
    written = texts
    if lent:
        codes, texts = ([line + " " + lent.get(n, "") for n, line in enumerate(own, 1)] for own in (codes, texts))
    if synctex and trimmed:
        sync_score = score_range(tw, texts, *synctex)
        cands.append(("synctex", trimmed[0], trimmed[1], sync_score))
    alt = None if picture or not by_words else by_text(tw, codes, synctex[0] if synctex else None)
    if alt:
        cands.append(("text", alt[0], alt[1], alt[2]))
    if not cands:
        return None
    # The stable sort keeps SyncTeX first on a tie. For a run-in heading and its body, compare the source words
    # without the neighboring lines: the body scored for the heading words immediately above it.
    cands.sort(key=lambda c: -c[3])
    if (
        alt is not None
        and synctex is not None
        and len(cands) == 2
        and cands[0][3] == cands[1][3]
        and alt[1] + 1 == synctex[0]
        and RUN_IN_HEADING_RE.match(codes[alt[0] - 1])
        and score_range(tw, codes, alt[0], alt[1], include_neighbors=False)
        > score_range(tw, texts, *synctex, include_neighbors=False)
    ):
        cands.reverse()
    via, raw_lo, raw_hi, best = cands[0]
    lad = compute_levels(lines, raw_lo, raw_hi, envs)
    # SyncTeX's range starts above SyncTeX's answer only where it took in the line above a kept blank first line, the
    # paragraph that line ended (drop_closing_lines); that may only add the line. Where that line closes an environment,
    # the environment's rung would be the default without the lines below it, so the paragraph rung, which holds every
    # line of the range, is the default, as on main. So it is where the box goes on out of the environment its range begins
    # in (goes_beyond).
    rung: tuple[int, int] = (lad["lo"], lad["hi"])
    beyond = goes_beyond(tw, texts, [line for line in named if raw_lo <= line <= raw_hi], rung)
    if via == "synctex" and synctex and (raw_lo < synctex[0] or beyond):
        default, kind = holding_default(lines, raw_lo, raw_hi, envs)
        lad["default_level"], lad["lo"], lad["hi"], lad["kind"] = default["level"], default["lo"], default["hi"], kind
    lo, hi = lad["lo"], lad["hi"]
    # The paths compete on their raw lines; each rung then says how much of the drag is in its own lines, as the person can
    # choose any, and the answer gives the default's: SyncTeX names a table's cells by its \\end line, whose words are the rows
    # above it, so the raw line alone would say 0% of a table holding every word.
    measured = bool(tw) and not picture
    if not by_words:
        # The command's own lines are the default, and every rung is measured on them alone: no line of the manuscript
        # holds a generated entry's words, and a sentence in the paragraph or next to it would lend them its score.
        lo, hi = max(1, min(raw_lo, len(lines))), max(1, min(raw_hi, len(lines)))
        texts = [text if lo <= number <= hi else "" for number, text in enumerate(texts, 1)]
        own = find_level(rung_ladder(lines, raw_lo, raw_hi, envs)[0], "raw")
        assert own is not None
        lad["default_level"], lad["kind"] = own["level"], "paragraph"
    for level in lad["levels"]:
        level["score"] = round(score_range(tw, texts, level["lo"], level["hi"]), 2) if measured else None
    score = score_range(tw, texts, lo, hi) if measured else None
    weak = score is not None and score < WEAK_SCORE
    # If both expand into the same block, the two paths haven't actually diverged - no disagreement.
    split = (
        (cands[0][1], cands[1][1])
        if not weak
        and len(cands) == 2
        and abs(cands[0][3] - cands[1][3]) < SPLIT_MARGIN
        and not (lo <= cands[1][1] <= hi)
        else None
    )
    # The text path's answer is no surer than the other place in the file that holds the drag's words as well; nor is
    # SyncTeX's answer on lines whose code holds none of them as words, scored by the line beside it (a sentence after
    # \\maketitle) - a comment there, or a longer word holding their letters, says nothing about the place - nor one
    # whose code lacks a word printed in capitals: a word the source writes in two cases stays as printed and matches
    # no line, so the rest of the words decide, and another heading may hold them as well. A print command's entry
    # (by_words=False) is no file's words, so no sentence elsewhere is another place for it.
    held = [any(holds_word(t, code) for code in codes[raw_lo - 1 : raw_hi]) for t, _ in tw] if via == "synctex" else []
    if (
        by_words
        and split is None
        and not weak
        and score is not None
        and (
            (via == "text" and alt is not None)
            or (
                via == "synctex"
                and (not any(held) or any(t.isupper() and not h for (t, _), h in zip(tw, held, strict=True)))
            )
        )
    ):
        rival = text_rival(tw, codes, (min(raw_lo, lo), max(raw_hi, hi)), score)
        if rival is not None:
            split = (raw_lo, rival)
    here = Traced(via, raw_lo, raw_hi, score, lo, hi, lad["kind"], lad["levels"], lad["default_level"], weak, split)
    # Without a macro's text the default holds less of the drag: the caller checks that the drag is there (stands_beside).
    by_macro = bool(lent) and score is not None and score_range(tw, written, lo, hi) < score
    return replace(here, by_macro=by_macro)
