# Resync anchor accuracy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Open line pins stop moving silently to other text: they follow edits by a line diff against the previous in-memory copy, and without a copy they are found only when the candidates can be told apart, else `lost`.

**Architecture:** Pure rules (`follow_by_diff`, `find_anchor`) go into `limn/pins/location/position.py` beside `resync`, which picks the diff path or the search path. A run-scoped memory cache `SyncedCopies` (new `pins/location/copies_store.py`, owned by `RuntimeResources.pin_copies`) holds the lines each file had when its pins were last matched; `lookup.sync_all` reads it and fills it. No new record field, state, file or `sync` value.

**Tech Stack:** Python 3 standard library only (`difflib` via `paired_lines`, `re`, `math`, `threading`), pytest/unittest, basedpyright, ruff.

**Spec:** `docs/superpowers/specs/2026-12-17-resync-anchor-accuracy-design.md` (approved 2026-12-18). Decision record: `docs/adr/0064-resync-follows-edits-by-line-diff.md` (제안). Prototype with every rule and the numbers: `~/scratch/limn-resync-2026-12-17/proto/algos.py` (`proposal`, `carry`, `relocate`, `search`, `_ranges`, `_strong`, `similar`, `env_end`), `gen.py`, `scen.py`, `bench.py`.

## Global Constraints

- Server runtime is standard library only (`dependencies = []`).
- `pins.md` and HTTP API fields, paths and state names do not change. No new record field, no new `sync` value, no `est` change, no new file in the state folder.
- Pin files are written only through `transact()`/`maintain()`; `sync_all` stays the only re-sync entry.
- Closed pins are never followed (ADR-0057 D4).
- Values: word Jaccard `>= 0.5` over TOKEN_RE words with `\command` names and `[...]` removed, old line `>= 3` words; quote score `>= 0.5` and lead `>= 0.2`; tail window `k = max(10, d)`; anchored-run reach 2 lines; copies: 2 versions per path, 4 Mi chars per version, 32 Mi chars total, LRU by path; partial head match = `partial_key` (first 40 chars of a 12+ char line) only at the old place.
- New code names no `Any` (`Mapping[str, object]`); the basedpyright baseline only shrinks and the lowered one is committed (`tools/check_types.py`).
- New production modules need a fitness role by name; `copies_store.py` is `persistence`. Do not add `isinstance` calls to `position.py` or `lookup.py` (their baselines are 7); use `match`.
- Code, comments, docstrings, commit messages in English; Handbook in Korean, present tense, no dates or before/after numbers.
- Every commit: `git commit -s` with the line `I agree to the Limn CLA (CLA.md).` at the end of the message.
- Do not touch `builds/engine.py`, `sync/**`, `platform/git.py`, `builds/artifacts.py`, `revisions/scope.py` (only api.md's sentence about it changes).
- No real names, emails, home paths or host names in tests or docs (`tests/architecture/` checks).

## Review Focus

- A file of more than 4 Mi characters: it is never kept, its pins always take the search path; nothing raises. → Task 4 test `test_a_version_over_the_cap_is_not_kept`.
- Two writes inside one mtime tick: the copy under that key is the first one read and is never overwritten; `anchor_stands(prev)` keeps a mismatched copy from being used. → Task 4 test `test_an_existing_key_is_never_overwritten` and Task 3 test `test_a_copy_where_the_anchor_does_not_stand_is_not_used`.
- A pin whose quote is from an older place (a `lo`/`hi` edit dropped `via` but kept `quote`): the quote is not used. → Task 3 test `test_quote_is_ignored_without_via`.
- A moved checkout (located path differs from stored `file`): no diff, search only, and `file` is rewritten as today. → Task 3 test `test_moved_record_takes_the_search_path`.
- A range of blank lines only after the diff (anchor_of gives `{}`): the old anchor is kept, not erased. → Task 3 test `test_retaken_anchor_keeps_the_old_one_when_the_range_is_blank`.

---

### Task 1: Follow a range by line diff (`follow_by_diff`)

**Files:**
- Modify: `src/limn/pins/location/position.py` (new section after `# ---- Anchors and re-syncing`)
- Test: `src/limn/pins/tests/test_position.py` (new class `DiffFollow`; add `"math"`, `"re"` to `PURE_IMPORTS`)

**Interfaces:**
- Consumes: `mapping.paired_lines(built, now) -> list[int | None]`, `mapping.norm`, `mapping.TOKEN_RE`.
- Produces: `follow_by_diff(prev: Sequence[str], now: Sequence[str], lo: int, hi: int) -> tuple[int, int] | None` — 1-based inclusive range in `now`, or `None` meaning lost. Port of prototype `carry` (trust rules 1–3) followed by `relocate`, with the pairing computed once.

- [ ] **Step 1: Write the failing tests** (each builds `prev`/`now` as small lists of lines)
  - `test_lines_inserted_above_move_the_range` — 25 lines above figure beta: returns beta's new lines exactly.
  - `test_a_deleted_figure_is_lost` — beta deleted, alpha left: `None`.
  - `test_an_edited_head_line_is_followed` — first line of a 3-line paragraph rewritten with 4 of 6 words kept: returns the same line numbers.
  - `test_an_in_place_replacement_is_lost` — figure whose `\includegraphics{figs/a-1}` and caption are replaced by `{figs/b-7}` and another caption, `\begin{figure}[t]`/`\centering`/`\end{figure}` kept, a twin figure elsewhere: `None`.
  - `test_a_one_word_line_pin_follows_through_its_neighbours` — pin on `\centering` alone of a figure with a unique caption 1 line below; lines inserted above: follows.
  - `test_a_moved_block_is_found_where_it_arrived` — a paragraph cut and pasted 30 lines lower: returns the new place.
  - `test_a_block_that_already_had_a_twin_is_not_relocated` — the range's text also stands unchanged elsewhere in `prev`, the range is deleted: `None`.
  - `test_rows_cut_from_an_align_shrink_the_range` — the diagnosis case (align 11..20, six rows cut, next align below): returns `(11, 14)`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/tests/test_position.py -k DiffFollow` — Expected: FAIL (`follow_by_diff` missing).
- [ ] **Step 3: Implement `follow_by_diff` in `position.py`.** Boundaries: a paired line maps to its pair; an unpaired one in a stretch deleted in `now` maps to the first (start) / last (end) surviving line of the range; in a replaced stretch it maps proportionally (floor for start, ceil−1 for end). Trusted when (1) a line unique in `prev` (by `norm`, non-blank) is paired, or (2) such a line's proportional new line is `_similar` (Jaccard rule above), or (3) every range line is paired and each one's contiguous paired run, reaching at most 2 lines outside the range, holds a `prev`-unique line. Not trusted → relocation: only when no range line is paired, the whole normalised old text found exactly once among `now` lines no pair points at. Private helpers `_similar(old: str, new: str) -> bool`, `_unique_lines`, `_relocated`.
- [ ] **Step 4: Run** the same command — Expected: PASS. Also `uv run pytest -q src/limn/pins/tests/test_position.py` (Purity included) PASS.
- [ ] **Step 5: Commit** `feat(pins): follow a pin's lines by a line diff against the previous copy`.

### Task 2: Find an anchor with checks (`find_anchor`)

**Files:**
- Modify: `src/limn/pins/location/position.py`
- Test: `src/limn/pins/tests/test_position.py` (new class `AnchorSearch`)

**Interfaces:**
- Consumes: `mapping.anchor_offset`, `mapping.partial_key`, `mapping.anchor_stands`, `mapping.score_range(tw, lines, lo, hi, include_neighbors=False)`, `mapping.TokenWeights`, `mapping.TOKEN_RE`.
- Produces: `@dataclass(frozen=True) class Found: lo: int; hi: int; exact: bool` (exact: head and tail both matched exactly — the caller re-takes the anchor only then) and `find_anchor(anchor: Mapping[str, object], lo: int, hi: int, nlines: Sequence[str], lines: Sequence[str], weights: TokenWeights, stale: bool) -> Found | None`. Port of prototype `search` + `_ranges` + `env_end` + `_strong` with `stale_strict=True`, `single_weak_ok=False`, `accept_stand_noquote=True`, `quote_fallthrough=False`.

- [ ] **Step 1: Write the failing tests**
  - `test_quote_tells_repeated_figure_heads_apart` — three figures with `\begin{figure}[t]` heads, 25 lines inserted above; weights from beta's caption words: beta's lines.
  - `test_without_quote_a_weak_head_stays_only_where_it_stands` — same file, no lines moved but a paragraph after the figures changed: `Found(lo, hi, …)` at the old lines; and when beta is deleted: `None`.
  - `test_a_single_weak_candidate_elsewhere_is_lost` — the only other figure remains after beta is deleted, no quote: `None`.
  - `test_a_strong_unique_head_is_taken_without_quote` — paragraph head line unique, 7 lines inserted above: moved range.
  - `test_the_tail_is_searched_only_in_its_window` — head `\begin{align}`-free text head, tail line repeated 40 lines below and once inside `[h+d−k, h+d+k]`: the in-window one.
  - `test_an_environment_pairs_its_own_end` — nested `\begin{itemize}` inside `\begin{itemize}`: the outer `\end{itemize}`.
  - `test_a_partial_head_match_counts_only_at_the_old_place` — the diagnosis case 3 (head rewritten, its first 40 chars in another paragraph 31 lines up): `None`.
  - `test_a_stale_pin_returns_only_on_an_exact_strong_head_or_quote` — stale pin, head gone, tail strong and unique: `None`; head strong and unique: found.
  - `test_tail_only_needs_quote_or_a_strong_unique_tail` — non-stale, head gone; weak tail `\end{figure}`: `None`; strong unique tail: found with `exact=False`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/tests/test_position.py -k AnchorSearch` — Expected: FAIL.
- [ ] **Step 3: Implement `Found` and `find_anchor`.** Read `head`/`tail` with `match` (`case str() as s if s`), never `isinstance`. `_strong(line)`: TOKEN_RE word left after removing `\begin{…}`/`\end{…}`, `[...]` and `\command` names.
- [ ] **Step 4: Run** the Task 2 command and the whole file — Expected: PASS.
- [ ] **Step 5: Commit** `feat(pins): find an anchor only among candidates that can be told apart`.

### Task 3: `resync` takes the diff path, then the search path

**Files:**
- Modify: `src/limn/pins/location/position.py` (`resync`; remove `follow_anchor`, `Followed`, `AnchorLost`; module docstring)
- Test: `src/limn/pins/tests/test_position.py` (`AnchorResync`: replace the two `follow_anchor` tests; new tests below)

**Interfaces:**
- Consumes: Task 1 `follow_by_diff`, Task 2 `find_anchor`/`Found`, `mapping.anchor_of`, `comment_marker`, `anchor_stands`.
- Produces: `resync(pin: OpenPin, span: LineSpan, lines: Sequence[str], nlines: Sequence[str], mtime: float, path: str, prev: Sequence[str] | None = None, weigh: Callable[[str], TokenWeights] = no_weights) -> OpenPin | None` and `no_weights(quote: str) -> TokenWeights` (returns `()`).

- [ ] **Step 1: Write the failing tests** (through `resync_record`, extended with `prev`/`weigh`)
  - `test_diff_follows_and_retakes_the_anchor` — head line edited (Jaccard ≥ 0.5) with `prev`: `lo`/`hi` follow, `anchor["head"]` is the edited line, `sync` `ok`, `rev` unchanged.
  - `test_diff_gone_is_lost_without_searching` — figure beta deleted with `prev`, alpha still there: `stale`, `sync` `lost`, old `lo`/`hi`, `rev` bumped.
  - `test_without_a_copy_the_search_decides` — same edit, `prev=None`: `lost`; +25 lines above with quote and `via`: followed; without quote: `lost`.
  - `test_quote_is_ignored_without_via` — record with `quote` but no `via`, figure heads repeated: `weigh` is not called (assert with a recording callable) and the pin is `lost` unless it stands.
  - `test_a_copy_where_the_anchor_does_not_stand_is_not_used` — `prev` whose lines at `lo`..`hi` are other text: search path result.
  - `test_moved_record_takes_the_search_path` — `path != span.file` with a `prev` given: search used, `file` rewritten.
  - `test_retaken_anchor_keeps_the_old_one_when_the_range_is_blank` — diff maps to blank lines only: old anchor kept.
  - `test_a_stale_pin_is_not_followed_by_diff` — stale record with `prev`: search path rules (exact strong head only).
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/tests/test_position.py -k AnchorResync` — Expected: FAIL.
- [ ] **Step 3: Implement.** Keep backfill, blank-anchor and `synced_at >= mtime` rules as they are. Diff path when `prev is not None and not moved and not pin.core.stale and anchor_stands(anchor, span.lo, span.hi, prev)`: `follow_by_diff` → follow and `anchor_of(lines, lo, hi, comment_marker(path)) or anchor`; `None` → lost. Otherwise weights = `weigh(quote)` only when the record's `quote` is a non-empty string and `pin.core.via` is set, else `()`; `find_anchor(..., stale=bool(pin.core.stale))` → follow (re-take the anchor only when `Found.exact`), `None` → lost. `sync` text and `rev` rule unchanged.
- [ ] **Step 4: Run** `uv run pytest -q src/limn/pins/tests/` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(pins): resync follows by diff when a copy exists and searches with checks otherwise`.

### Task 4: Run-scoped copies and `sync_all`

**Files:**
- Create: `src/limn/pins/location/copies_store.py` (`SyncedCopies`)
- Modify: `src/limn/pins/location/lookup.py` (`sync_all`), `src/limn/pins/runtime.py` (`sync_all` passes `self.RT.pin_copies`; RT type), `src/limn/pins/application.py` (RT type), `src/limn/security/application.py` (RT type), `src/limn/runtime/resources.py` (type var `Copies`, field `pin_copies` after `page_folders`, docstring), `src/limn/server.py` (`RunResources`, `new_runtime`), `src/limn/pins/__init__.py` and `src/limn/pins/location/__init__.py` (export `SyncedCopies`), `tools/check_boundaries.py` (approve `SyncedCopies` for `limn.server`), `src/limn/builds/tests/test_source_watch.py` (`RuntimeResources(*([None] * 10))`)
- Test: `src/limn/pins/location/tests/test_copies_store.py`; `src/limn/pins/tests/test_locate.py` (new cases)

**Interfaces:**
- Produces: `class SyncedCopies` with `get(self, path: str, mtime: float) -> Sequence[str] | None` and `put(self, path: str, mtime: float, lines: Sequence[str]) -> None`; constructor keywords `versions: int = 2, version_chars: int = 4 * 2**20, total_chars: int = 32 * 2**20`; one `threading.Lock`; stores tuples.
- Produces: `sync_all(pins: list[Pin], locate: Locator, has_pages: Callable[[Record], bool] = lambda record: True, copies: SyncedCopies | None = None) -> bool`.

- [ ] **Step 1: Write the failing tests**
  - `test_copies_store.py`: `test_keeps_two_versions_per_path`, `test_an_existing_key_is_never_overwritten`, `test_a_version_over_the_cap_is_not_kept`, `test_the_least_recently_used_path_goes_first_over_the_total`, `test_get_of_an_unknown_key_is_none`.
  - `test_locate.py`: `test_sync_all_follows_by_diff_with_the_run_copies` — two figures with the same head, file written, `sync_all(..., copies=c)` once (fills the copy), 25 lines inserted above, mtime bumped, `sync_all` again: pin on beta's new lines. `test_sync_all_without_copies_searches` — same with a fresh `SyncedCopies()` before the second call and no quote: `lost`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/location/tests/test_copies_store.py src/limn/pins/tests/test_locate.py` — Expected: FAIL.
- [ ] **Step 3: Implement.** In `sync_all`, after a file is read: `prev = copies.get(str(f), synced_at)` per pin, `copies.put(str(f), mtime, ls)` once per file after its pins are re-synced; `weigh` uses one `TokenCache` per file per call with key `(str(f), 0, 0)` (the run's shared cache is not used: its key is a stat that could describe a newer file). `PinRuntime.sync_all` passes `copies=self.RT.pin_copies`.
- [ ] **Step 4: Run** `uv run pytest -q src/limn/pins src/limn/builds/tests/test_source_watch.py tests/architecture && uv run python tools/check_boundaries.py && uv run python tools/check_fitness.py` — Expected: PASS (update the fitness baseline only if a count fell).
- [ ] **Step 5: Commit** `feat(pins): keep the lines each file had at its last re-sync for the run`.

### Task 5: Re-anchoring bench (ordinary test)

**Files:**
- Create: `src/limn/pins/location/tests/resync_corpus.py` (generator: port of `gen.py`), `src/limn/pins/location/tests/test_resync_bench.py`

**Interfaces:**
- Consumes: `resync`, `SyncedCopies`, `parse_pin`, `anchor_of`, `norm`, `TokenCache`.
- Produces: `run_live(chains: int, edits: int, batch: int, mix: str, seed0: int) -> Counter[str]`, `run_restart(chains: int, k: int, mix: str, seed0: int) -> Counter[str]`; categories `exact`, `near`, `lost_ok`, `lost_false`, `wrong`, plus `wrong_ambiguous` for a pin first turned wrong by `replace_block` or by `rewrite_block` of a block with a copy.

- [ ] **Step 1: Write the bench** with seeds from 5000 (not used to tune), records `{"id", "file", "lo", "hi", "anchor", "synced_at", "rev", "quote", "via": "synctex"}` (no `quote`/`via` for the pins `make_pins` leaves without a quote), mtime = version number. Scenarios: live batch 1 and 5 (copy = previous version), restart = 10 live edits then K ∈ {1, 5} edits with a fresh `SyncedCopies`. Both mixes. Runtime target under 15 s for the whole file.
- [ ] **Step 2: Run** it on this branch and print the table; run the same driver against origin/main's `resync` with an uncommitted adapter (no `prev`, `follow_anchor`) for the "before" numbers. Save both tables to `~/scratch/limn-resync-2026-12-17/repo-bench.txt`.
- [ ] **Step 3: Write the assertions** from the measured numbers: live `wrong == 0` (ambiguous counted apart, bounded); live `exact` share ≥ measured − 2 pt; restart `wrong` and `lost_false` ≤ measured + 2 pt.
- [ ] **Step 4: Run** `uv run pytest -q src/limn/pins/location/tests/test_resync_bench.py` — Expected: PASS, time printed with `--durations=1`.
- [ ] **Step 5: Commit** `test(pins): bench re-anchoring on generated manuscripts`.

### Task 6: Pick accuracy bench (`tex`)

**Files:**
- Create: `src/limn/pins/location/tests/test_pick_bench.py`

**Interfaces:**
- Consumes: `helpers` (`Base`, `needs_tex`, `pick`, `ps`, `set_config`), `pick_documents`, `artifacts.cur_pages`, `BuildOk` — as `test_pick_corpus.py` uses them.

- [ ] **Step 1: Write the bench.** Generate in the test (seeded) a two-column `article` like the audit's `bench.tex`: sections, paragraphs of 3–5 source lines of `wNNNNN<syllables>x` words, footnotes, `itemize`, `equation`, `figure` with caption; truth = the line of each `wNNNNN`. Build through Limn, read word boxes with `pdftotext -bbox`, sample 150 same-line word pairs (seed 5), pick each at pads 0.5 and 4.0. Count default-range hits, silent default misses (no `warn`), raw hits.
- [ ] **Step 2: Run** `uv run pytest -q -m tex src/limn/pins/location/tests/test_pick_bench.py -s` — record the counts.
- [ ] **Step 3: Assert** default hits = all 300 and silent default misses = 0; raw hits ≥ measured floor (rounded down to whole percent).
- [ ] **Step 4: Run** again — Expected: PASS.
- [ ] **Step 5: Commit** `test(pins): bench pick accuracy on a generated two-column paper`.

### Task 7 (optional): whole-word scoring in `by_text`/`score_range`

- [ ] Change the substring test to `_holds_word`; run Task 6 bench, `test_pick_corpus.py` (`-m tex`) and `src/limn/pins/location/tests`. Keep it only with no regression in any of them; otherwise revert and note the measurement for the report. Commit `fix(pins): count only whole words when scoring a drag` if kept.

### Task 8: Handbook, CHANGELOG, spec note

**Files:**
- Modify: `docs/handbook/domain.md` (§줄 번호 재동기화 (`anchor`), §줄 맞춤의 한계), `docs/handbook/architecture.md` (`RuntimeResources` cache list), `docs/handbook/api.md` (`anchor` row; the §변경 보기 sentence "`sync_all()` 과 같은 규칙" states the nearest-line rule directly), `docs/handbook/verification.md` (the two benches), `CHANGELOG.md`, the spec's structure table (copies module, per-call weights).
- [ ] Write present-tense Korean text citing ADR-0064 D1–D7 where a paragraph comes from it; run `uv run pytest -q tests/architecture` and `uv run python tools/page_elements.py --check`. Commit `docs: describe re-sync by line diff and checked anchor search`.

### Task 9: Gates, review, PR

- [ ] Run each CLAUDE.md gate one at a time; commit the lowered `.basedpyright/baseline.json` and fitness baseline if they fell.
- [ ] Codex review `gpt-6.3-astra` (round 1 effort xhigh; re-reviews medium on changed lines only); verify any cited SHA exists before acting.
- [ ] Rebase on origin/main, open the PR with bench before/after and gate summary, link it, wait for CI.
- [ ] Last commit before merge: ADR-0064 `제안 → 승인됨` and its index row.
