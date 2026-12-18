# Translation Pair Documents — Server and Agent Contract (PR 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An instance can declare two LaTeX documents a translation pair (source → translation), keep a server-side link switch for the pair, answer the pair place of a point, a line range and a pin, list the paragraphs where the source moved ahead of the translation, and say all of it in `pins.md` and the agent skill — with nothing changed for an instance that declares no pair.

**Architecture:** The pair declaration is run configuration (`--pair`, `PAIRS`), validated at startup like `--doc-build`. The link is state (`<state_dir>/pairs.json`), read at the edge and written only by the pin store under the pin lock, `pairs.json` before `pins.md`. Paragraph alignment and the lag decision are pure modules of a new sub-package `src/limn/pins/pairing/`; the shell around them reads manuscript files through the existing LaTeX line parser, reads git only through `limn/platform/git.py`, and keeps one alignment and one lag result per pair in this run's memory. Every `pins.md` render reads the link inside the pin lock and uses a remembered result only when a stat says it is about today's files; the maintenance run computes before it takes the lock. GET routes read memory and may fill the alignment memory, never git and never the disk.

**Tech Stack:** Python standard library only (`dataclasses`, `typing.NewType`, `re`, `hashlib`, `threading`, `json`), bash for the instance manager, pytest and `test_instances.sh`, git as a subprocess.

**Spec:** `docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md` (approved 2026-12-18; the approved revision is the commit "docs: revise the translation pair design after review"). Section numbers below (§1–§11) are that document's. Its contract — paths, fields, state names, limits, and every Korean `pins.md` string — is literal: copy, do not paraphrase. The viewer (spec §9) is another plan, `docs/superpowers/plans/2026-12-18-translation-pair-viewer.md`; this plan changes no viewer JS, CSS or HTML, only the reason sentences in `src/limn/viewer/ui_en.json`.

## Where this plan starts

This plan starts on top of `main` **after stage 1 has landed**. Stage 1 is the owner-approved fix, on another branch, of three defects of two LaTeX documents whose main `.tex` files share a folder (a file-only pin attaches to the first document, editing one manuscript marks both documents stale, one tab's history shows the other manuscript's commits). Stage 1 adds one sentence to `api.md` and one ADR. It is out of scope here; do not fix or re-decide it.

Tasks that touch files stage 1 also touches (rebase first, expect conflicts only here):

| File | Tasks | What to check after rebasing |
| --- | --- | --- |
| `docs/handbook/api.md` | 19 | Stage 1's sentence stays; this plan only adds sections and rows |
| `CHANGELOG.md` | 19 | Add this plan's entry under the release heading stage 1 left on top |
| `docs/adr/index.md` and the ADR number | 19, 21 | Take the next free number at that moment (the latest today is 0064; stage 1 may take 0065) |
| `src/limn/runtime/documents.py` (`doc_for_file`, line 551 today) | 5 | Task 5 adds `PairDecl` and `pair_of` beside it and changes no existing function |
| The judgement of which document a file belongs to | 13, 16 | Task 13 Step 1 compares stage 1's judgement with this plan's file list; Task 16 adds watched files to `maintenance_files` and removes none |
| A manuscript with two main files in one folder | 1, 20 | The made-up pair puts both main files in one folder on purpose; the real-server check fails on a `main` without stage 1 |

**What "one of that document's input files" (spec §8, `400 file_not_in_doc`) rests on today.** Today's code has two notions and neither answers it: `runtime/documents.py:doc_for_file` decides by folder containment (the rule stage 1 changes), and `runtime/documents.py:InputSetCache` with `builds/artifacts.py:build_inputs` (line 1205) reads a build's recorder file only for the files a figure set keeps apart, and answers `NO_INPUTS` for an ordinary LaTeX document. This plan therefore rests `file_not_in_doc` on its own list: the files the block reader followed from the document's main file (Task 3, `ReadDoc.files`). That list does not depend on stage 1. If stage 1 lands a per-document input-file predicate, Task 13 Step 1 compares the two on the made-up corpus and reports any file they disagree on; it does not switch.

## Current authority and state (inherited from the spec)

| Role | Path | What it says |
| --- | --- | --- |
| Instances | `docs/handbook/instances.md` §여러 문서 (`DOCS=`) | A document is declared as `<key>=<name>:<path>`, up to 12. The key stays on pins and is never changed; the name can change. The configuration is edited by `limn doc add`, `remove` and `build`; `limn doc list` only reads |
| Instances | `docs/handbook/instances.md` §설정 키 | The config file is `KEY=VALUE` and is not read by a shell. The manager reads only keys it knows and, when it rewrites the config, writes only keys it knows. `DOC_BUILDS` is the precedent of a key that belongs to `DOCS` |
| Domain | `docs/handbook/domain.md` §여러 문서 | There is one pin store and a pin's `doc` tells the documents apart. Each document has its own build folder |
| Domain | `docs/handbook/domain.md` §범위 사다리 | The rule that widens dragged lines to a paragraph or an environment. A paragraph holds a display-math environment that follows without a blank line; the environment rung exists only for an environment around the drag. The `section` rung exists only for Markdown documents. It is not a rule that divides a whole document into lines |
| Domain | `docs/handbook/domain.md` §줄 핀의 상자 | Only when a pin's `anchor` stands on the stored lines is that line range read as today's text. Only open pins are re-synced, so the line numbers of closed and lost pins can point at other text |
| Viewer | `docs/handbook/viewer.md` §여러 문서 전환 | Switching must be instant. A cached document is drawn without waiting. An asynchronous answer changes the screen only while the document visit that started the request is still the current one. Each document remembers where it was |
| Contract | `docs/handbook/api.md` §문서 매개변수 (`doc=`) | Which paths take a document and the `doc` rule. A POST takes `doc` in the query and in the body, and `400` when they differ |
| Contract | `docs/handbook/api.md` §역할 | A `viewer` makes only POSTs that change no state. A new POST opens only when it is in the operation table of `security/access.py`, a new GET only when it is in the read-path table |
| Contract | `docs/handbook/api.md` §pins.md 형식 | The five-column table, the number-cell markers (the suggested-edit marker is last), the guidance paragraph, the sections after the tables (`## 제안 문안`, and `## 검토 대기` at the very bottom). The precedent that the file is byte-identical when the condition is absent (§제안 문안) |
| Contract | `docs/handbook/api.md` §닫을 때 사유 남기기 | `changes` is the line ranges changed because of that pin. Question pins and pins in review have their own handling rules |
| Contract | `docs/handbook/api.md` §GET의 영속 무효과 | A pin GET answers only from stored positions. The `pins.md` on disk is written by the maintenance run |
| Structure | `docs/handbook/architecture.md` §HTTP 읽기 능력과 유지 실행 | A GET computes inside four slots per process. The maintenance run stats the manuscript every two seconds and, when it changed, re-syncs under the pin lock and rewrites `pins.md` |
| Builds | `docs/handbook/build-sync.md` §빌드가 읽은 원고 줄 | A build records the manuscript lines it read. Only with that record can the build's lines be carried to today's lines. Some builds have no record |
| Structure | `src/limn/platform/git.py` | Only git called inside a read scope (a GET) gets the environment that blocks optional locks and lazy fetch |
| Skill | `skill/SKILL.ko.md` §핀 처리, §번호 칸의 표시 | The procedure by which an agent reads the table and handles pins. It does not take a pin someone else is working on, and claims only that pin right before editing |

### Invariants to keep

- Document keys and a pin's `doc` never change. A pair points at keys.
- The meaning of the fields of a pin record (`pins.jsonl`) does not change. A pair place is not stored; it is computed when read.
- A pin GET does not move stored line numbers. A pair place, too, is computed only when those numbers stand on today's text.
- "Switching must be instant." A cached document is drawn without waiting.
- The only code that writes `pins.md` is `pins/store.py`, and a write is prepared under the pin lock and then replaced.
- An old state folder is read without a write migration. A state folder without the new file is read with defaults.

### Conflicts and unverified

- **Preceding fix.** Two LaTeX documents whose main `.tex` share a folder are wrong in three ways today (see "Where this plan starts"). The owner-approved separate fix is in progress, and the spec assumes it is on `main`.
- The spec's open items this plan carries, each with the task that closes or measures it:

| Spec open item | Where it is handled |
| --- | --- |
| 1. git reads and invariant 10: `git blame`/`git diff` in the read-only environment write no index or object | Task 14, test `test_read_only_git_writes_nothing` |
| 2. The cost of the list on a long history; limits 256 commits, 20 s, 15 s | Task 15 Step 7 (measure), Task 16 (HEAD-keyed order memo) |
| 3. The cost of the light poll with `pair` on each document entry | Task 11 Step 5 (measure) |
| 4. Whether block splitting can use the existing `\input` follower as it is | Task 3 (decided there: `mapping.input_names` is used unchanged, one line at a time) |
| 5. Reference point, 250 ms, asking ahead | Viewer plan |
| 6. The lab writing rule in another repository | Task 18 (the skill says which rule wins for Limn pins); the other repository is not touched |
| 7. Only one real manuscript pair exists | Not closable here; Task 4 Step 8 records the numbers for that one pair |
| 8. How far the implementation's numbers are from the prototype's | Task 1 (baseline), Task 4 Step 8 (comparison) |

## Global Constraints

- The server runtime uses the standard library only (`pyproject.toml` `dependencies = []`). No translation model, no embeddings.
- `pins.md` and the HTTP API (paths, fields, state names) are add-only. Korean contract strings are copied from the spec byte for byte and never translated. An instance that declares no pair keeps `pins.md`, `/api/docs`, `/api/meta` and `/api/pins` byte-identical.
- Pin files are written only through `PinStore.transact()` / `PinStore.maintain()` and the lock and order they keep; code that writes `pins.md` lives only in `src/limn/pins/store.py`. `pairs.json` is written only there too, under the same lock, before `pins.md`.
- No GET changes persistent state and no GET calls git. Git is called only through `src/limn/platform/git.py`, only from the maintenance run, with the read-only environment named explicitly. The manuscript repository is never written.
- No alignment and no git inside the pin lock.
- New stored files and permissions are exactly what the spec approved: one file, `pairs.json`; one mutation, `POST /api/pair-link`, callable by owner, editor and agent. Anything else new of that kind is a stop signal (`docs/handbook/architecture.md` §멈춤 신호): stop and ask.
- Limits are constants with the spec's starting values: 64 files and 4 MiB per document, block product 250,000 per region and 4,000,000 units of work per pair (block products plus the shared tokens walked while scoring; spec, post-approval addition 7), 8 ranges per answer, 50 `pins.md` rows per pair, `limit` 1–200, one `git blame` per translation file, 256 base commits, 20 s of git per pair, one list recomputation per 15 s while inputs keep changing. Score floor 0.34, margin 0.10, absorb share 0.50, and 0.5 for the score of two environment blocks of different environment names.
- Code, comments, docstrings and commit messages are English; Handbook topics are Korean, present tense, no dates, no before/after numbers. `README` and `skill/SKILL` are edited in both languages together.
- Every commit: run `git add <paths>` as its own command, then `git commit -s` with an English message whose last line is `I agree to the Limn CLA (CLA.md).` Do not type a `Signed-off-by` line.
- No real e-mail address, home path, host name or organization name in any tracked file (`tests/architecture/` checks every tracked file, documents included). Use `alice@example.com`. **The real Korean/English manuscript used for the prototype's measurement is private: it is never copied into the repository, and no tracked file names its path, title or content.** Tests use only made-up cases and synthetic documents.
- Types: `tools/check_types.py`'s baseline only shrinks; new code uses no `Any` and no `cast`.
- Fitness (`tools/check_fitness.py`): every new production module takes a role from its file name (`*_rules.py`, `model.py`, `*_parse.py`, `input.py`, `http.py`, `routes.py`, `*_service.py`, `*_queries.py`) and starts with a zero baseline. Three consequences bind this plan:
  - A new role-named module **cannot import** `limn.pins.location.mapping`, `limn.pins.location.resolve`, `limn.pins.runtime` or any other module without a role (that is a `role-imports` violation). Their functions reach the new code as callables bound in `src/limn/pins/application.py` (assembly) or `src/limn/pins/runtime.py`.
  - Public signatures in `model.py` and `*_rules.py` may not name `str`, `int` or `dict`. Use the `NewType`s of Task 2.
  - `isinstance` only in `*_parse.py` / `input.py`; no wildcard `case _` except with `assert_never`.
- Boundaries (`tools/check_boundaries.py`): features do not import each other. `documents` receives pair facts as an injected callable; `server.py` may import a new administration name only after it is added to `ENTRYPOINT_IMPORTS["limn.server"]`.
- Run one full gate at a time. Never start a second gate run while one is running; overlapping runs produce false failures.

## Review Focus

Each line names an input the spec implies and no contract table covers; the named test pins it in the task that owns the code.

1. **A repository whose `.git` is a file (a linked worktree) or whose manuscript is a subfolder of the repository.** A commit must still be noticed within the two-second check, and blame and diff paths must be relative to the repository root, not the manuscript root. → Task 16, `test_a_commit_in_a_linked_worktree_is_noticed`; Task 15, `test_paths_are_relative_to_the_repository_root`.
2. **An `\input` cycle or a file read twice** (`main.tex` reads `a.tex`, `a.tex` reads `main.tex`). The reader stops, reads each file once, and the answer is an alignment, not a hang. → Task 3, `test_an_input_cycle_is_read_once`.
3. **A document file that cannot be read as UTF-8 text, or vanishes between the stat and the read.** No `pins.md` write and no maintenance run fails for it; the pair's head line stands with `짝 자리: 다시 계산 중`, and `pair-place` answers `level: "none"`, `reason: "source_unreadable"`. → Task 9, `test_an_unreadable_document_file_does_not_stop_the_pins_md_write`.
4. **A `pairs.json` entry with a key this version does not know, and a state file left by a pair that was since reversed (`en=ms`) or removed.** The extra key is carried through the next write unchanged; the old pair's entry is neither read nor deleted; the reversed pair starts linked. → Task 7, `test_unknown_entry_fields_and_undeclared_keys_survive_a_write`.
5. **File names with spaces or Korean letters in git output.** Blame and diff are asked with `-z` or `core.quotepath=off`, so a file named `논문 본문.tex` appears in the list under its own name. → Task 15, `test_a_file_name_with_spaces_and_hangul_is_listed`.

## File Structure

New sub-package `src/limn/pins/pairing/` (inside the pins slice, because every consumer but one — the document entry — is pin code: the pin store write, the maintenance run, `pins.md`, the pin record field, and the pick path `pair-place` reuses; a separate slice would need each of those injected through `server.py`).

| File | Fitness role | Responsibility |
| --- | --- | --- |
| `pairing/__init__.py` | surface | Empty `__all__` |
| `pairing/model.py` | model | Value types: blocks, bundles, alignment, places, link state, lag rows |
| `pairing/block_rules.py` | decision | Line facts → alignment blocks; a line range → the blocks it overlaps |
| `pairing/token_rules.py` | decision | What survives translation, weights, the score of two blocks |
| `pairing/align_rules.py` | decision | Label links, anchor chain, headings, in-order matching, groups, absorb rule, limits; a place for a set of blocks |
| `pairing/lag_rules.py` | decision | From blame and diff facts to list rows |
| `pairing/link_parse.py` | parse | `pairs.json` bytes → typed link file; the bytes of a new file |
| `pairing/input.py` | parse | Query and body of the three routes → typed requests or `InputRejected` |
| `pairing/link_queries.py` | persistence | Reads `pairs.json` (four file states); never writes |
| `pairing/git_queries.py` | persistence | `git blame`, `git diff`, commit order and ref files through `platform/git.py`'s read-only path |
| `pairing/reading_service.py` | service | Reads a document's files in reading order with the injected LaTeX parser, within the limits |
| `pairing/service.py` | service | This run's memory per pair: alignment (single flight), lag result, freshness by stat, `pair_rev`, facts for every reader |
| `pairing/http.py`, `pairing/routes.py` | http | Bodies and paths of `GET /api/pair`, `GET /api/pair-place`, `POST /api/pair-link` |
| `pairing/tests/` | — | Unit tests, colocated |

Changed files: `runtime/args.py`, `runtime/documents.py`, `runtime/config.py`, `runtime/paths.py`, `administration/serve_documents.py`, `administration/instances.sh`, `administration/instance_documents.sh`, `administration/instance_lifecycle.sh`, `server.py`, `platform/git.py`, `pins/store.py`, `pins/maintenance.py`, `pins/runtime.py`, `pins/application.py`, `pins/listing/render.py`, `pins/listing/markdown.py`, `pins/listing/projection.py`, `documents/reads.py`, `documents/service.py`, `documents/application.py`, `security/access.py`, `viewer/ui_en.json`, `tools/check_boundaries.py`, and the documents of Tasks 18–19.

---

### Task 1: Alignment test material and the prototype baseline

The prototype lives outside the repository at `~/scratch/limn-bilingual-2026-12-18/align/` (`align.py` block splitting and tokens, `align2.py` the rules of spec §3 with `FLOOR = 0.34`, `MARGIN = 0.10`, `CONTAIN = 0.50`, `counter.py` seven made-up cases with their truth maps and `HALVES`, `perturb.py` / `perturb2.py` the one-sided changes). It is not merged. This task ports its made-up material into repository tests and records its numbers.

**Files:**
- Create: `tests/data/pair-corpus/made-up/paper_kr.tex`, `tests/data/pair-corpus/made-up/paper_en.tex`, `tests/data/pair-corpus/made-up/expected.json`, `tests/data/pair-corpus/README.md`
- Create: `src/limn/pins/pairing/tests/__init__.py`, `src/limn/pins/pairing/tests/cases.py`, `src/limn/pins/pairing/tests/test_counter_cases.py`, `src/limn/pins/pairing/tests/test_corpus.py`

**Interfaces:**
- Produces: `cases.CASES: Mapping[str, Case]` with `Case(source: str, translation: str, truth: Mapping[int, int])` (block index → block index of the pairs a person holds true), `cases.HALVES` (the two split-paragraph cases and the outcome each must have), `cases.perturbations(text) -> Iterator[tuple[str, str]]` (`drop`, `split`, `merge`, `swap`, `insert` of every single-line paragraph longer than 200 characters). The tests call `limn.pins.pairing.align_rules.align` (Task 4) through one helper, `cases.align_texts(source: str, translation: str) -> Alignment`, which Task 4 fills.

- [ ] **Step 1: Write the made-up paper pair.** Two files of invented prose (a heat-pump topic is fine, not a real paper), about 120 lines each, one paragraph per line: six section headings with two subsections, eight `\label`s (two equations, two figures, a table, three sections), `\cite` and `\ref` keys, inline math, numbers with units, one `itemize` of three items, one paragraph that only the Korean file has, one paragraph the English file splits in two, one pair of neighbouring paragraphs with no formula, number or key. `expected.json` lists the pairs a person read and holds true as `{"pairs": [[source_block, translation_block], ...], "groups": [[[source blocks], [translation blocks]], ...]}`. `README.md` says the text is invented and what each oddity is for.
- [ ] **Step 2: Port the seven counter cases and the two halves** from `counter.py` into `cases.py`, texts and truth maps unchanged, plus the case the spec's verification adds: a block with two labels that the translation splits in two (spec §검증, 반례).
- [ ] **Step 3: Write `test_counter_cases.py`.** One test per case, named for the case: `test_two_unevidenced_paragraphs_swapped`, `test_one_paragraph_dropped_and_another_added`, `test_sections_of_one_level_in_another_order`, `test_two_paragraphs_with_the_same_keys_swapped`, `test_two_labelled_figures_in_another_order`, `test_one_label_printed_twice`, `test_a_block_with_two_labels_split_in_two`. Each asserts that every `block`-level bundle of the result is in the case's truth map (zero one-to-one pairs with another paragraph). The two halves are fixed apart: `test_a_split_whose_rest_holds_what_the_source_holds_is_a_group` and `test_a_split_whose_rest_holds_nothing_pairs_with_one_half` (spec §3 남는 한계 1).
- [ ] **Step 4: Write `test_corpus.py`:** `test_every_pair_is_one_a_person_holds_true` (each `block` bundle on the made-up pair is in `expected.json`), `test_a_one_sided_change_makes_no_wrong_pair` (over `perturbations` of the English file: zero `block` bundles outside the truth map, and at most two true pairs lost per run), `test_a_document_aligned_with_itself_pairs_every_evidenced_block`, `test_bundles_keep_reading_order_except_floats_and_crossed_labels`, `test_paired_blocks_are_of_one_kind`, `test_every_pair_has_a_label_or_clears_the_floor_and_margin`.
- [ ] **Step 5: Run** `uv run pytest -q src/limn/pins/pairing/tests` — Expected: FAIL at import (`limn.pins.pairing.align_rules` does not exist).
- [ ] **Step 6: Record the prototype's baseline.** Run the prototype on the made-up pair (`python3 ~/scratch/limn-bilingual-2026-12-18/align/align2.py <kr> <en>`) and on the private pair where it lives. Write the made-up pair's counts (blocks, `label`, `tokens`, groups) into `tests/data/pair-corpus/README.md`. Keep the private pair's counts in the working notes only — not in any tracked file.
- [ ] **Step 7: Commit** — `test(pairing): made-up paper pair and the counter cases for paragraph alignment`.

---

### Task 2: Value types and block splitting

**Files:**
- Create: `src/limn/pins/pairing/__init__.py`, `src/limn/pins/pairing/model.py`, `src/limn/pins/pairing/block_rules.py`
- Test: `src/limn/pins/pairing/tests/test_blocks.py`

**Interfaces:**
- Produces, in `model.py`:

```python
DocKey = NewType("DocKey", str)
FileRel = NewType("FileRel", str)  # POSIX path below the manuscript root, as a pin's file_rel
LineNo = NewType("LineNo", int)  # 1-based
SourceLine = NewType("SourceLine", str)  # one line of manuscript text, without its line end
BlockIndex = NewType("BlockIndex", int)  # position in a document's block sequence
HeadingLevel = NewType("HeadingLevel", int)
EnvName = NewType("EnvName", str)
Token = NewType("Token", str)  # "<kind>:<value>", kinds L R C G M X N W
CommitId = NewType("CommitId", str)  # full object name
LineKind = Literal["blank", "comment", "heading", "item", "text"]
BlockKind = Literal["heading", "env", "item", "para"]
Level = Literal["block", "group", "section"]
How = Literal["label", "tokens", "between", "limit"]
PlaceHow = Literal["label", "tokens", "between", "limit", "mixed"]
Side = Literal["source", "translation"]


@dataclass(frozen=True)
class LineFact:
    kind: LineKind
    level: HeadingLevel | None = None


@dataclass(frozen=True)
class EnvSpan:
    lo: LineNo
    hi: LineNo
    name: EnvName


@dataclass(frozen=True)
class BodyRange:
    lo: LineNo
    hi: LineNo


@dataclass(frozen=True)
class Block:
    file: FileRel
    lo: LineNo
    hi: LineNo
    kind: BlockKind
    level: HeadingLevel | None
    env: EnvName | None
    floating: bool
    lines: tuple[SourceLine, ...]


@dataclass(frozen=True)
class Span:
    file: FileRel
    lo: LineNo
    hi: LineNo


@dataclass(frozen=True)
class Edge:
    file: FileRel
    line: LineNo


@dataclass(frozen=True)
class Bundle:
    level: Level
    how: How
    source: tuple[BlockIndex, ...]
    translation: tuple[BlockIndex, ...]


@dataclass(frozen=True)
class Alignment:
    source: tuple[Block, ...]
    translation: tuple[Block, ...]
    bundles: tuple[Bundle, ...]
    partial: bool


@dataclass(frozen=True)
class TooLarge:
    pass


@dataclass(frozen=True)
class Place:
    level: Level
    how: PlaceHow
    ranges: tuple[Span, ...]
    more: bool = False
    after: Edge | None = None
    before: Edge | None = None
```

- Produces, in `block_rules.py`: `WRAPPER_ENVS: frozenset[EnvName]` (`document`, `abstract`, `center`, `flushleft`, `flushright`, `quote`, `quotation`, `frontmatter`), `LIST_ENVS: frozenset[EnvName]` (`itemize`, `enumerate`, `description`; a trailing `*` is ignored), `blocks_of(file: FileRel, lines: Sequence[SourceLine], facts: Sequence[LineFact], spans: Sequence[EnvSpan], body: BodyRange, floats: frozenset[EnvName]) -> tuple[Block, ...]`, `overlapping(blocks: Sequence[Block], span: Span) -> tuple[BlockIndex, ...]`.

- [ ] **Step 1: Write the failing tests** in `test_blocks.py`, building `LineFact`s by hand (no parser yet): `test_a_heading_line_is_a_block_with_its_level`; `test_an_environment_is_one_block_from_begin_to_end` (and the outermost environment owns the lines of an environment and a list inside it); `test_a_wrapper_makes_no_block_and_its_inside_is_split` (`abstract`, `center`, `quote`); `test_each_item_starts_a_block_and_the_list_lines_belong_to_none` (nested list too); `test_the_rest_is_cut_at_blank_lines_and_block_edges`; `test_blank_and_comment_lines_belong_to_no_block`; `test_no_line_is_in_two_blocks` (property: over generated fact sequences the blocks are disjoint, ordered, inside `body`); `test_display_math_after_text_without_a_blank_line_is_its_own_block` (the spec's `L124`, `L125-L128`, `L129` example: `overlapping` of `L124-L129` answers three blocks); `test_a_float_block_is_marked_floating` (`figure`, `table*` with `floats = {"figure", "table"}`).
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_blocks.py` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement `model.py` and `block_rules.py`** to the signatures above. `floating` is true when the environment's name without a trailing `*` is in `floats`.
- [ ] **Step 4: Run** the same command — Expected: PASS. Then `uv run python tools/check_fitness.py` — Expected: no line for `pins/pairing/`.
- [ ] **Step 5: Commit** — `feat(pairing): alignment blocks from line facts`.

---

### Task 3: Reading a document's files in reading order

Decides spec open item 4: the existing follower is usable unchanged. `mapping.input_names(lines, spans)` answers the names an `\input` or `\include` reads, by TeX's rules (not in a comment, not in `\iffalse`, not written with `\string`); asking it for one line at a time (`[(n, n)]`, only for lines that contain `\input` or `\include`) keeps the line each name stands on, which reading order needs. Names resolve as the pick path resolves them (`pins/location/resolve.py:_inputs_read`, line 439): the first name TeX tries that `platform.files.file_in_tree` finds, relative to the main file's folder.

**Files:**
- Create: `src/limn/pins/pairing/reading_service.py`
- Modify: `src/limn/pins/application.py` (bind the parser), `src/limn/pins/runtime.py` (carry it)
- Test: `src/limn/pins/pairing/tests/test_reading.py`

**Interfaces:**
- Consumes: `block_rules.blocks_of` (Task 2); from `limn.pins.location.mapping`, bound in the assembly: `env_spans`, `document_body`, `text_candidate_lines`, `input_names`, `strip_comment`, `is_comment`, `SECTION_RE`, `RUN_IN_HEADING_RE`, `ITEM_RE`; `limn.platform.files.file_in_tree`, `ManuscriptFile.snapshot_checked`, `ManuscriptFile.identity`, `FileIdentity`.
- Produces:

```python
FILES_MAX = 64
TEXT_MAX = 4 * 1024 * 1024

@dataclass(frozen=True)
class LatexParser:  # the existing parser's functions, bound in pins/application.py; raw types, as mapping.py has them
    env_spans: Callable[[Sequence[str]], list[tuple[int, int, str]]]
    document_body: Callable[[Sequence[str], Sequence[tuple[int, int, str]]], tuple[int, int] | None]
    candidate_lines: Callable[[Sequence[str]], Iterator[tuple[int, str, str]]]
    input_names: Callable[[Sequence[str], Sequence[tuple[int, int]]], list[tuple[str, ...]]]
    heading_level: Callable[[str], int | None]   # 0 part … 5 paragraph, 6 subparagraph; None for no heading line
    is_item: Callable[[str], bool]
    is_comment: Callable[[str], bool]

@dataclass(frozen=True)
class ReadDoc: blocks: tuple[Block, ...]; files: tuple[FileIdentity, ...]; lines: Mapping[FileRel, tuple[SourceLine, ...]]; partial: bool
@dataclass(frozen=True)
class Unreadable: pass

def read_document(main: Path, root: Path, state: Path, floats: frozenset[EnvName], parser: LatexParser) -> ReadDoc | TooLarge | Unreadable
```

- [ ] **Step 1: Write the failing tests** on files under `tmp_path`, with the real parser bound as the assembly binds it: `test_a_single_file_document_reads_its_body`; `test_input_and_include_are_spliced_where_they_stand` (blocks of `sections/part.tex` sit between the main file's blocks, each with its own `file` and line numbers); `test_an_input_named_by_a_macro_is_not_followed`; `test_an_input_in_a_comment_or_iffalse_is_not_followed`; `test_an_input_cycle_is_read_once` (Review Focus 2); `test_a_file_outside_the_tree_is_not_read`; `test_the_65th_file_is_not_followed_and_the_answer_is_partial`; `test_more_than_4_mib_of_text_is_too_large`; `test_a_file_that_is_not_utf8_is_unreadable`; `test_an_input_chapter_without_a_document_body_is_read_whole` (`document_body` answers `None` for it); `test_identities_name_every_file_read`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_reading.py` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement `read_document`.** Per file: read once (`snapshot_checked`), build `LineFact`s from the parser's functions, call `blocks_of`, and at each line that reads a file recurse before continuing. Count files and bytes as they are read; stop following at `FILES_MAX` (`partial=True`); answer `TooLarge` past `TEXT_MAX`.
- [ ] **Step 4: Bind the parser.** In `src/limn/pins/application.py`, build one `LatexParser` from `limn.pins.location.mapping` and hand it to `PinCommands` as a new field `latex_parser`. `heading_level` uses `SECTION_RE` (group 1) and `RUN_IN_HEADING_RE`.
- [ ] **Step 5: Run** the test file, then `uv run python tools/check_fitness.py && uv run python tools/check_boundaries.py` — Expected: PASS, no new line.
- [ ] **Step 6: Commit** — `feat(pairing): read a document's files in reading order with the existing LaTeX parser`.

---

### Task 4: Tokens, alignment, limits, places — and the comparison with the prototype

**Files:**
- Create: `src/limn/pins/pairing/token_rules.py`, `src/limn/pins/pairing/align_rules.py`
- Modify: `src/limn/pins/pairing/tests/cases.py` (fill `align_texts`)
- Test: `src/limn/pins/pairing/tests/test_tokens.py`, `test_align.py`, `test_places.py`, and Task 1's two files

**Interfaces:**
- Consumes: Task 2 types; Task 3 `ReadDoc`.
- Produces, in `token_rules.py`: `tokens_of(block: Block) -> frozenset[Token]`, `weights(source: Sequence[frozenset[Token]], translation: Sequence[frozenset[Token]]) -> Mapping[Token, float]`, `score(a: frozenset[Token], b: frozenset[Token], weight: Mapping[Token, float]) -> float`, `held(a: frozenset[Token], b: frozenset[Token], weight: Mapping[Token, float]) -> float`.
- Produces, in `model.py`: `Count = NewType("Count", int)`, `BlockCounts(block: Count, group: Count, section: Count)` (bundles of each level).
- Produces, in `align_rules.py`: `FLOOR = 0.34`, `MARGIN = 0.10`, `CONTAIN = 0.50`, `OTHER_ENV = 0.5`, `block_score(a: Block, b: Block, a_tokens: frozenset[Token], b_tokens: frozenset[Token], weight: Mapping[Token, float]) -> float` (0 for blocks of other kinds, `token_rules.score` times `OTHER_ENV` for two environment blocks of different environment names, else `token_rules.score`), `REGION_CELLS = 250_000`, `PAIR_CELLS = 4_000_000`, `RANGES_MAX = 8`, `align(source: Sequence[Block], translation: Sequence[Block], partial: bool) -> Alignment`, `place_of(alignment: Alignment, leaving: Side, blocks: Sequence[BlockIndex]) -> Place | None` (`None` when `blocks` is empty), `blocks_by_level(alignment: Alignment) -> BlockCounts`.

- [ ] **Step 1: Write the failing token tests** (`test_tokens.py`): `test_what_survives_translation_is_collected` — `\label` key as `L:`, `\ref`/`\eqref`/`\cref` keys as `R:`, every `\…cite…` key as `C:` (comma-separated keys apart), `\includegraphics`/`\input`/`\include` names as `G:`, inline math with whitespace removed as `M:`, macro names as `X:` except `textbf textit emph item begin end label ref cite citep citet par`, numbers as `N:`, Latin words of two or more characters lower-cased as `W:`; `test_a_token_only_one_document_has_weighs_nothing`; `test_weight_is_log_of_one_plus_blocks_over_holders` (`log(1 + (len(source) + len(translation)) / (holders_source + holders_translation))`); `test_score_is_the_shared_share_of_weight`; `test_held_leaves_words_out`.
- [ ] **Step 2: Write the failing alignment tests** (`test_align.py`), one per rule of spec §3: `test_a_label_printed_once_in_each_document_pairs_blocks_of_one_kind`; `test_a_label_printed_twice_in_one_document_is_no_evidence`; `test_a_block_linked_by_labels_to_two_blocks_goes_to_a_group`; `test_a_float_label_pair_is_a_pair_but_no_anchor`; `test_the_longest_in_order_label_chain_is_the_anchors_and_crossed_pairs_are_set_aside`; `test_a_token_pair_needs_the_floor` (0.33 no, 0.34 yes); `test_a_token_pair_needs_the_margin_over_every_rival_in_the_document` (a rival at score − 0.10 blocks it, at score − 0.11 does not, rival on either side); `test_blocks_of_other_kinds_never_pair` (heading and paragraph, text and environment, headings of two levels); `test_two_environments_of_other_names_score_half` (`equation` against `align` with the same tokens scores half of `equation` against `equation`; a pair at 0.60 before the factor is not made, one at 0.70 is); `test_a_heading_without_a_label_is_scored_by_what_lies_under_it`; `test_a_heading_pair_out_of_order_with_the_anchors_is_dropped`; `test_what_lies_between_pairs_is_one_group` (one block on each side is still a group, `how == "between"`; one side may be empty); `test_a_lone_block_beside_a_pair_is_absorbed_when_the_pair_holds_more_than_half_of_it`; `test_a_region_over_250000_cells_is_a_section`; `test_past_4000000_cells_the_rest_is_sections`.
- [ ] **Step 3: Write the failing place tests** (`test_places.py`): `test_adjacent_blocks_of_one_file_join_into_one_range`; `test_a_place_over_several_files_lists_them_in_reading_order`; `test_more_than_eight_ranges_answer_eight_and_more`; `test_the_level_is_the_least_precise_and_how_is_mixed_when_they_differ`; `test_an_empty_side_answers_after_the_block_before_it`; `test_an_empty_side_at_the_head_of_the_document_answers_before`; `test_the_rule_is_the_same_from_either_side`.
- [ ] **Step 4: Run** `uv run pytest -q src/limn/pins/pairing/tests` — Expected: FAIL (modules missing).
- [ ] **Step 5: Implement `token_rules.py` and `align_rules.py`** in the order of spec §3 "묶는 순서" 1–5. Port from the prototype (`align2.py`: `score`, `label_links`, `longest_chain`, `subtree`, `monotone`, `clear_of_rivals`, `pair_documents`, `pair_region`, `held`); the spec's text governs where they differ.
- [ ] **Step 6: Fill `cases.align_texts`** (split each text with the real parser through `read_document` on a `tmp_path` file) and **run** `uv run pytest -q src/limn/pins/pairing/tests` — Expected: PASS, Task 1's tests included.
- [ ] **Step 7: Keep the constants as they are.** The five numbers of this task (`FLOOR`, `MARGIN`, `CONTAIN`, `OTHER_ENV`, and the two cell limits) are the spec's (§3; `OTHER_ENV` is §승인 기록, 승인 뒤 보충 1, and the prototype's `align2.py:71`). Do not tune one to make a test or the comparison of Step 8 come out; a number that looks wrong is reported, not changed.
- [ ] **Step 8: Compare with the prototype (spec open item 8).** On the made-up pair and, where it lives, on the private pair, print for both programs: blocks, `label` pairs, `tokens` pairs, groups, groups of one block and one block, sections, and every pair one program makes and the other does not. Put the made-up pair's table in the PR body. Put only the private pair's **counts** in the PR body — never its path, title or text. A pair the implementation makes that the prototype does not is read by a person before the task is done.
- [ ] **Step 9: Commit** — `feat(pairing): align blocks by label and by what survives translation`.

---

### Task 5: Pair declaration at startup — `--pair`

**Files:**
- Modify: `src/limn/runtime/args.py` (beside `--doc-build`, line 68–78), `src/limn/runtime/documents.py`, `src/limn/runtime/config.py`, `src/limn/administration/serve_documents.py` (beside `parse_doc_builds`, line 502), `src/limn/administration/__init__.py`, `src/limn/server.py` (`configure_run`), `tools/check_boundaries.py` (`ENTRYPOINT_IMPORTS["limn.server"]`)
- Test: `src/limn/administration/tests/test_serve_documents.py`

**Interfaces:**
- Produces: `runtime.documents.PairDecl(NamedTuple)` with `source: str`, `translation: str` and property `key -> str` (`"<source>=<translation>"`); `runtime.documents.pair_of(pairs: Sequence[PairDecl], doc_key: str) -> PairDecl | None`; `runtime.args.pair_values(a: argparse.Namespace) -> list[str]`; `RunConfig.pairs: tuple[PairDecl, ...] = ()`; in `serve_documents.py`: refusals `PairBadShape(raw)`, `PairUnknownKey(raw, key)`, `PairSameDocument(raw)`, `PairNotLatex(raw, key)`, `PairDocumentTwice(raw, key)`, `parse_pairs(values: Sequence[str], docs: Sequence[Doc]) -> tuple[PairDecl, ...] | PairRefusal`, `pair_refusal_message(r: PairRefusal) -> str`, `run_pairs(values: Sequence[str], docs: Sequence[Doc]) -> tuple[PairDecl, ...] | StartupRefused`.

- [ ] **Step 1: Write the failing tests:** `test_pair_names_two_declared_latex_documents`; `test_pairs_keep_the_order_given`; `test_a_value_without_one_equals_sign_is_refused`; `test_an_unknown_key_is_refused`; `test_a_document_paired_with_itself_is_refused`; `test_a_markdown_text_figure_or_view_only_document_is_refused` (the rule is `doc.kind == "tex" and doc.builds_from_source`); `test_a_document_in_two_pairs_is_refused` (as source and translation, and twice on one side); `test_a_refused_pair_stops_the_start` (`configure_run` answers `StartupRefused` whose message names the value and the rule); `test_no_pair_argument_gives_no_pairs`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/administration/tests/test_serve_documents.py` — Expected: FAIL (`parse_pairs` missing).
- [ ] **Step 3: Implement** the argument (`--pair`, `action="append"`, metavar `SOURCE=TRANSLATION`), the parser and the refusals; call `run_pairs(pair_values(a), picked.docs)` in `configure_run` after `run_doc_builds` and put the result in `RunConfig`. Add `run_pairs` to `administration/__init__.py` and to `ENTRYPOINT_IMPORTS["limn.server"]`.
- [ ] **Step 4: Run** the test file, `uv run python tools/check_boundaries.py`, `uv run python tools/check_fitness.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat: declare a translation pair of two LaTeX documents with --pair`.

---

### Task 6: `PAIRS` in the instance manager — `limn doc pair`, `unpair`, `list`

Every place `DOC_BUILDS` is read, written, validated or documented is a place `PAIRS` belongs. Before Step 1 run `grep -rn "DOC_BUILDS\|C_DOC_BUILDS\|--doc-build" src/limn/administration` and keep the list beside you (today: `instances.sh` `load()` and `config_server_args`, `instance_documents.sh` `rewrite_conf` line 465 and the `cmd_doc_*` functions, `instance_lifecycle.sh` `cmd_run`, `document_claims_service.py`, `tests/test_instances.sh` section 10b).

**Files:**
- Modify: `src/limn/administration/instances.sh`, `src/limn/administration/instance_documents.sh`, `src/limn/administration/instance_lifecycle.sh`
- Test: `src/limn/administration/tests/test_instances.sh` (new section after 10b: "10c. translation pairs (PAIRS=, limn doc pair, run --pair)")

**Interfaces:**
- Produces: config key `PAIRS="<source key>=<translation key>;…"`, variable `C_PAIRS`; functions `validate_pairs <DOCS> <PAIRS>`, `pairs_without <PAIRS> <key>`, `cmd_doc_pair <name> <source key> <translation key> [--restart]`, `cmd_doc_unpair <name> <key> [--restart]`; `rewrite_conf` emits `PAIRS` right after `DOC_BUILDS`; `config_server_args` and `cmd_run` add one `--pair` per entry.

- [ ] **Step 1: Write the failing checks** in the `chk "<what>" "<test>"` style of section 10b: `limn doc pair` writes `PAIRS="ms=en"`; a second pair appends with `;`; `limn doc pair` refuses and leaves the config byte-identical for an unknown key, the same key twice, a key already in a pair, a document that is not a LaTeX document built from source (`.md`, `.pdf`, `.limnmap.json`); `limn doc unpair <name> en` removes the pair by either key; `limn doc list` prints one line per pair; `limn doc remove` of a paired document drops the pair and its output says so; `PAIRS` survives `limn doc add`, `limn doc remove` of another document, `limn doc build`, `limn doc pair`, `limn doc unpair` and the start-time rewrite (`instance_lifecycle.sh` line 278); `LIMN_PRINT_ARGV=1 … run` prints `--pair ms=en` once per entry; `PAIRS` without `DOCS` dies with a message naming both keys; a config written by hand with a `PAIRS` value the rules refuse stops `limn run` before the server starts.
- [ ] **Step 2: Run** `bash src/limn/administration/tests/test_instances.sh` — Expected: the new checks FAIL, every old check passes.
- [ ] **Step 3: Implement.** Validation in the shell mirrors Task 5's rules (the server checks again at startup); `safe_value` guards the value as it guards `DOC_BUILDS`. Document the key in the header comment of `instances.sh` beside `DOC_BUILDS`.
- [ ] **Step 4: Run** `bash src/limn/administration/tests/test_instances.sh` and `uv run shellcheck src/limn/administration/instances.sh src/limn/administration/instance_*.sh src/limn/administration/tests/test_instances.sh` — Expected: PASS, no finding.
- [ ] **Step 5: Commit** — `feat(instances): PAIRS and limn doc pair, unpair; every config rewrite keeps the pairs`.

---

### Task 7: The link state file — reading `pairs.json`, writing it from the pin store

**Files:**
- Create: `src/limn/pins/pairing/link_parse.py`, `src/limn/pins/pairing/link_queries.py`
- Modify: `src/limn/pins/pairing/model.py`, `src/limn/runtime/paths.py` (`PAIRS_FILE = "pairs.json"`, `PinFiles.pairs_json`), `src/limn/runtime/config.py` (`RunConfig.pairs_file`), `src/limn/pins/store.py`
- Test: `src/limn/pins/pairing/tests/test_link_file.py`, `src/limn/pins/tests/test_store.py`

**Interfaces:**
- Produces, in `model.py`: `PairKey = NewType("PairKey", str)`; `LinkError = Literal["damaged", "unreadable"]`; `By(login: FreeText, name: FreeText)`; `LinkEntry(linked: bool, at: FreeText | None, ts: float | None, by: By | None)`; `LinkFile` as one of `LinkMissing()`, `LinkRead(entries: Mapping[PairKey, LinkEntry], original: bytes)`, `LinkDamaged(original: bytes)`, `LinkUnreadable()`; `LinkValue(linked: bool, error: LinkError | None, at: FreeText | None, by: By | None)`. `FreeText` is `limn.platform.text.FreeText`.
- Produces, in `link_parse.py`: `FORMAT = "limn-pairs/1"`, `parse_links(data: bytes) -> LinkRead | LinkDamaged`, `link_value(file: LinkFile, key: PairKey) -> LinkValue`, `next_bytes(file: LinkFile, declared: Sequence[PairKey], key: PairKey, linked: bool, at: str, ts: float, by: Mapping[str, str]) -> bytes | None` (`None`: readable file, same value — write nothing).
- Produces, in `link_queries.py`: `read_links(path: Path) -> LinkFile` (never writes; warns once on stderr per damaged content through `limn.platform.diagnostics`).
- Produces, in `store.py`: `PinStore.write_link(links: bytes, backup: bytes | None, md: Callable[[Sequence[Pin]], str]) -> None | PinsMdNotWritten` — under `self.lock`: read pins, prepare the new `pins.md` text with `md` (the caller's renderer, which draws with the link value about to be written — the file on disk still holds the old one), then, when `backup` is given, keep it as `pairs.json.corrupt-<when>.bak` (`unique_path`, the naming `_keep_corrupt` uses), `atomic_write(pairs_json)`, `atomic_write(pins_md)`. A failure before the first write changes nothing; a failure of the second answers `PinsMdNotWritten(error)`.

- [ ] **Step 1: Write the failing file tests** (`test_link_file.py`), one per row of the spec §2 table and its sentences: `test_no_file_reads_every_declared_pair_as_linked`; `test_a_readable_file_answers_the_entry_or_linked`; `test_not_json_another_format_or_a_wrong_field_reads_every_pair_as_unlinked_and_damaged` (not JSON, `format` other than `limn-pairs/1`, `links` not an object, `linked` not a JSON boolean); `test_a_file_that_cannot_be_opened_reads_every_pair_as_unlinked_and_unreadable` (mode 000; a directory in its place); `test_reading_never_changes_the_file`; `test_the_same_value_on_a_readable_file_writes_nothing`; `test_a_damaged_file_is_rewritten_with_every_declared_pair_named` (two pairs declared, the asked pair gets the asked value, the other `false`, so it does not come back linked); `test_an_entry_of_an_undeclared_key_is_not_read_and_not_deleted`; `test_unknown_entry_fields_and_undeclared_keys_survive_a_write` (Review Focus 4, including a reversed pair `en=ms` starting linked); `test_the_written_entry_has_linked_at_ts_and_by` (`{"login": "alice@example.com", "name": "Alice Kim"}`).
- [ ] **Step 2: Write the failing store tests** (`test_store.py`): `test_write_link_replaces_pairs_json_then_pins_md`; `test_a_failure_while_preparing_changes_neither_file`; `test_a_pins_md_failure_leaves_the_new_link_and_says_so` (make `pins.md`'s replacement fail; `pairs.json` holds the new value, the answer is `PinsMdNotWritten`); `test_the_original_bytes_of_a_damaged_file_are_kept_as_a_bak`; `test_write_link_is_fenced_when_the_run_stops` (after `RuntimeResources.stop()` the write is refused like any pin write).
- [ ] **Step 3: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_link_file.py src/limn/pins/tests/test_store.py` — Expected: FAIL.
- [ ] **Step 4: Implement.** `isinstance` checks stay in `link_parse.py`. `link_queries.read_links` opens without following a link at the last component and tells "no such file" from every other `OSError`.
- [ ] **Step 5: Run** the two files, then `uv run python tools/check_fitness.py` — Expected: PASS; `pins/store.py` counts unchanged.
- [ ] **Step 6: Commit** — `feat(pairing): the link state file pairs.json, written by the pin store before pins.md`.

---

### Task 8: This run's pair memory — alignment by file identity, one computation at a time

**Files:**
- Create: `src/limn/pins/pairing/service.py`
- Modify: `src/limn/pins/pairing/model.py`, `src/limn/pins/runtime.py`, `src/limn/pins/application.py`
- Test: `src/limn/pins/pairing/tests/test_service.py`

**Interfaces:**
- Consumes: `read_document` (Task 3), `align` (Task 4), `read_links`, `link_value` (Task 7), `RunConfig.pairs` (Task 5).
- Produces:

```python
@dataclass(frozen=True)
class PairDocs:
    decl: PairDecl
    source: Doc
    translation: Doc


@dataclass(frozen=True)
class Aligned:
    alignment: Alignment
    source: ReadDoc
    translation: ReadDoc  # what one computation read and made


AlignedNow = Aligned | TooLarge | Unreadable


class PairService:
    def __init__(
        self,
        pairs: Callable[[], Sequence[PairDocs]],
        links_file: Callable[[], Path],
        root: Callable[[], Path],
        state: Callable[[], Path],
        floats: Callable[[], frozenset[EnvName]],
        parser: LatexParser,
        clock: Callable[[], float],
    ) -> None: ...
    def pair_for(self, doc_key: str) -> PairDocs | None: ...
    def link(self, pair: PairDocs) -> LinkValue: ...  # reads pairs.json now
    def aligned(
        self, pair: PairDocs
    ) -> AlignedNow: ...  # computes when memory is not about today's files; single flight
    def remembered(
        self, pair: PairDocs
    ) -> AlignedNow | None: ...  # memory only when a stat says it is about today's files; never computes
    def rev(self, pair: PairDocs) -> str: ...  # pair_rev, 12 hex characters
```

The memory lives in the `PairService` the pins assembly creates once per run (the precedent is the `RangeBoxCache` `assemble_builds` creates in `src/limn/builds/application.py`); no module-level state and no new `RuntimeResources` field.

- [ ] **Step 1: Write the failing tests:** `test_the_second_ask_reads_no_file` (count reads through a recording parser); `test_a_changed_mtime_size_or_inode_computes_again` (each of the three, on a main file and on an `\input` file); `test_a_file_that_appears_where_an_input_named_one_computes_again`; `test_one_result_is_kept_per_pair` (a second pair does not evict the first; a pair's new result replaces its old one); `test_two_asks_at_once_wait_for_one_computation` (two threads, a parser that blocks on an event: `read_document` runs once per document); `test_remembered_never_computes_and_answers_none_after_an_edit`; `test_rev_changes_with_the_link_the_identities_and_nothing_else` (same inputs → same string; flip the link → another; touch a file and recompute → another).
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_service.py` — Expected: FAIL.
- [ ] **Step 3: Implement.** The key is the tuple of both `ReadDoc.files` identities; freshness re-stats exactly those files (`ManuscriptFile.identity()`), which is a stat per file and no read. Single flight: a per-pair lock around the computation, with the memory re-checked inside it. `rev` is `hashlib.blake2s` over a canonical text of the link value, the link error, the identities in memory (or `-` when none) and, from Task 16 on, the lag digest.
- [ ] **Step 4: Wire it.** `PinCommands` gains a field `pairs: PairService`; `assemble_pins` builds it from `settings().pairs`, the documents, `settings().envs` and the parser of Task 3.
- [ ] **Step 5: Run** the test file and `uv run pytest -q src/limn/pins/tests/test_application.py` — Expected: PASS.
- [ ] **Step 6: Commit** — `feat(pairing): keep one alignment per pair for the run, keyed by file identity`.

---

### Task 9: `pins.md` — the pair line, the guidance clause, the marker and `## 번역 짝`

**Files:**
- Modify: `src/limn/pins/pairing/model.py`, `src/limn/pins/pairing/service.py`, `src/limn/pins/listing/render.py`, `src/limn/pins/listing/markdown.py`, `src/limn/pins/maintenance.py`, `src/limn/pins/runtime.py` (`maintenance_files`, line 320), `src/limn/pins/application.py`
- Test: `src/limn/pins/tests/test_render.py`, `src/limn/pins/pairing/tests/test_md_facts.py`, `src/limn/pins/tests/test_application.py`, `tests/contracts/test_pair_pins_md.py` (new)

**Interfaces:**
- Consumes: `PairService.link`, `PairService.remembered`, `block_rules.overlapping`, `align_rules.place_of`.
- Produces, in `model.py`: `PinId = NewType("PinId", int)`; `PairLine(source_name: FreeText, source_key: DocKey, translation_name: FreeText, translation_key: DocKey, linked: bool, link_error: LinkError | None, places_pending: bool, lag: LagLine)` with `LagLine = Literal["none", "pending", "unavailable"]` (Task 17 sets the last two; this task always passes `"none"`); `PinPlace(doc: DocKey, place: Place)`; `PairsMd(lines: tuple[PairLine, ...], places: Mapping[PinId, PinPlace])` (Task 17 adds the list's sections).
- Produces, in `service.py`: `AnchorStands = Callable[[Pin, Sequence[SourceLine]], bool]`, bound in `pins/runtime.py` to `mapping.anchor_stands` on the pin's stored `anchor`, `lo`, `hi`; `PairService.md_facts(pins: Sequence[Pin], stands: AnchorStands, links: LinkFile | None = None) -> PairsMd | None` — `None` when no pair is declared. It reads the link file now (or draws with `links`, which Task 12 passes for the value about to be written); it uses `remembered` only; a pin gets a place only when it is an open line pin of a linked pair's document and `stands(pin, lines)` holds on the lines the alignment read. `PairService.refresh() -> None` (for each linked pair, `aligned(pair)`); `PairService.watched() -> set[Path]` (every file both documents of every pair read).
- Produces, in `maintenance.py`: `PinMaintenance.before_lock: Callable[[], None] = lambda: None`, called in `run()` after `_running` is taken and before `with store.lock`.
- Produces, in `render.py`: `PinsMdInput.pairs: PairsMd | None = None`; constants `PAIR_MARKER = "번역 짝"`, `PAIR_LEGEND`, `PAIR_GUIDANCE`, the three head-line forms and the `## 번역 짝` row forms — all copied from spec §7.

- [ ] **Step 1: Write the failing render tests** (`test_render.py`), asserting whole lines against the spec's strings:
  - `test_without_pairs_the_text_is_byte_identical` (`pairs=None` equals today's output for the existing fixtures).
  - `test_a_pair_line_follows_the_document_line_in_declared_order`: `` 번역 짝: 본문(한글)(`ms`) → 본문(영어)(`en`) · 연결 켜짐 ``; off: `` … · 연결 꺼짐 — 핀이 찍힌 문서만 고친다 ``; unreadable or damaged state file: `` … · 연결 꺼짐(연결 상태 파일을 읽지 못함) — 핀이 찍힌 문서만 고친다 ``.
  - `test_an_unlinked_pair_adds_only_its_line` (no guidance clause, no marker, no section — with one pin on each document).
  - `test_a_linked_pair_without_a_fresh_alignment_says_so`: the line ends with ` · 짝 자리: 다시 계산 중`, and there is no marker and no `## 번역 짝` row for that pair.
  - `test_the_guidance_clause_is_appended_with_a_middle_dot_when_a_pair_is_linked` (the full sentence of spec §7, after every existing clause).
  - `test_the_marker_comes_after_the_other_markers_and_before_the_suggestion_marker`; `test_the_legend_entry_comes_before_the_suggestion_legend` (`'번역 짝' = 다른 언어판에 짝 자리가 있다, 아래 '## 번역 짝' 에서 찾는다`).
  - `test_the_pair_section_lists_open_pins_with_a_place_in_number_order`, the three row forms: `` - #7 · `en` · manuscript/1st/paper_en.tex L47-L47 · 문단 ``, `` - #9 · `ms` · manuscript/1st/paper_kr.tex L108-L116 · 구간 — 짝 문단을 가리지 못했다, 이 범위에서 찾는다 ``, `` - #12 · `en` · manuscript/1st/paper_en.tex L61 뒤 · 구간 — 이 언어판에는 짝이 없다 ``; several ranges joined with a comma; `section` reads `절`.
  - `test_section_order` — open tables, `## 번역 짝`, `## 제안 문안`, `## 검토 대기` last.
  - `test_two_pairs_one_linked` — both lines, places only for the linked pair.
- [ ] **Step 2: Write the failing fact tests** (`test_md_facts.py`): `test_a_pin_whose_anchor_does_not_stand_gets_no_place`; `test_a_region_pin_a_closed_pin_and_a_pin_of_an_unpaired_document_get_no_place`; `test_md_facts_never_reads_a_manuscript_file` (after an edit it answers `places_pending=True` and reads nothing); `test_an_unreadable_document_file_does_not_stop_the_pins_md_write` (Review Focus 3).
- [ ] **Step 3: Write the failing contract test** (`tests/contracts/test_pair_pins_md.py`, on the real app): `test_every_path_that_writes_pins_md_uses_the_same_rule` — after a manuscript edit and before the next maintenance run, a pin POST (`transact`), `refresh_pins_md`, the clear (`PinStore.clear`) and startup each write a `pins.md` whose pair line carries `짝 자리: 다시 계산 중` and no pair place; after `maintain()` the places are back. `test_the_link_is_read_inside_the_pin_lock` — a link written while a render waits for the lock is the one the render writes. `test_get_pins_md_follows_the_same_rule`.
- [ ] **Step 4: Run** `uv run pytest -q src/limn/pins/tests/test_render.py src/limn/pins/pairing/tests/test_md_facts.py tests/contracts/test_pair_pins_md.py` — Expected: FAIL.
- [ ] **Step 5: Implement.** `PinMarkdown.pins_md_input` (`pins/listing/markdown.py`) gathers `pairs.md_facts(...)` at the edge, like the other facts; `pins_md_text` (`render.py`) stays a pure function of `PinsMdInput`. `assemble_pins` passes `before_lock=commands.pairs.refresh` to `PinMaintenance`, so a run after an edit draws with a new alignment (add `test_before_lock_runs_outside_the_pin_lock` to `test_application.py`); `maintenance_files()` adds `pairs.watched()`, so an edit of a file no pin stands in still starts a run.
- [ ] **Step 6: Run** the three files and `uv run pytest -q tests/contracts/test_contract_snapshot.py` — Expected: PASS, snapshots unchanged.
- [ ] **Step 7: Commit** — `feat(pins.md): the translation pair line, guidance, marker and pair places`.

---

### Task 10: The pin's `pair` field

**Files:**
- Modify: `src/limn/pins/listing/projection.py` (`pin_view`, line 192; `pins_payload`), `src/limn/pins/listing/service.py`, `src/limn/pins/pairing/service.py`
- Test: `src/limn/pins/listing/tests/test_pair_field.py` (new), `tests/contracts/test_saved_pin_reads.py`

**Interfaces:**
- Consumes: `PairService.aligned`, `PairService.link`, `block_rules.overlapping`, `align_rules.place_of`, `AnchorStands` (Task 9).
- Produces: `PairService.pin_place(pin: Pin, stands: AnchorStands) -> PinPlace | None` (may compute the alignment: a GET fills the bounded memory, inside its compute slot); `place_wire(place: Place) -> dict[str, object]` in `pairing/http.py` (Task 11 creates the file; create it here with this one function) giving `ranges`, `level`, `how` and, only when present, `more`, `after`, `before`; `pin_view(..., pair: PinPlace | None = None)`.

- [ ] **Step 1: Write the failing tests:** `test_a_line_pin_of_a_linked_pair_carries_pair` — exactly `{"doc": "en", "ranges": [{"file": "...paper_en.tex", "lo": 47, "hi": 47}], "level": "block", "how": "tokens"}`; `test_pair_sits_after_boxes_and_before_suggest_state` (key order of the record); `test_pair_has_no_page_and_no_boxes`; `test_a_pin_over_three_blocks_answers_the_joined_range_and_the_least_precise_level`; `test_no_pair_when_the_anchor_does_not_stand` (an open pin the maintenance run has not followed yet; a done pin after an edit; a lost pin); `test_a_done_pin_whose_anchor_stands_carries_pair`; `test_no_pair_when_unlinked_unpaired_a_region_pin_or_too_large`; `test_pair_is_never_stored` (`pins.jsonl` bytes unchanged after the GETs); `test_a_pin_get_moves_no_stored_line_number`; `test_get_pin_by_id_carries_the_same_pair`; in `test_saved_pin_reads.py`: `test_an_instance_without_pairs_answers_pin_records_byte_identical`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/listing/tests/test_pair_field.py tests/contracts/test_saved_pin_reads.py` — Expected: FAIL.
- [ ] **Step 3: Implement.** In `pin_view`, set `pair` after `line_marks` has set `boxes` and before `suggest_state` is moved to the end (line 223). The anchor check reads the lines the alignment already holds, so it needs no build and no second read of the file.
- [ ] **Step 4: Run** the two files and `uv run pytest -q src/limn/pins/listing src/limn/pins/tests/test_view.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(api): pins of a linked translation pair carry their pair place`.

---

### Task 11: `pair` on document entries, and `GET /api/pair`

**Files:**
- Create: `src/limn/pins/pairing/input.py`, `src/limn/pins/pairing/routes.py`; extend `src/limn/pins/pairing/http.py`
- Modify: `src/limn/pins/pairing/service.py`, `src/limn/pins/application.py` (`PinSubsystem.pairs`, routes), `src/limn/documents/reads.py` (`doc_brief`, `docs_payload`, `meta`), `src/limn/documents/service.py`, `src/limn/documents/application.py`, `src/limn/server.py`, `src/limn/security/access.py` (`READ_PATHS`), `src/limn/viewer/ui_en.json`
- Test: `src/limn/pins/pairing/tests/test_pair_http.py`, `src/limn/documents/tests/test_meta.py`, `src/limn/documents/tests/test_light_poll_reads.py`, `tests/contracts/test_get_write_guard.py`

**Interfaces:**
- Produces: `PairService.brief(doc_key: str) -> dict[str, object] | None` — memory and the link file only, no alignment: `{"doc": <the other key>, "role": "source"|"translation", "linked": bool, "pair_rev": str}` plus `link_error`, `at`, `by` when they exist (Task 16 adds `lag_state`, `lag_n`); `PinSubsystem.pairs: Callable[[str], dict[str, object] | None]`; `documents.reads.doc_brief(D, state_dir, builds, pair_of=no_pair)`, the same parameter on `docs_payload` and `meta`, `no_pair = lambda key: None`; `pairing.routes.PAIR_PATH = "/api/pair"`; `pairing.input.parse_pair_page(q: Query) -> PairPage | InputRejected` (`offset` ≥ 0, default 0, else `bad_offset`; `limit` 1–200, default 200, else `bad_limit`); `pairing.http.pair(service, doc, page) -> dict[str, object]`.
- New reason codes, each with a Korean `error` sentence at its `HTTPError` and an English sentence in `ui_en.json`: `no_pair` (404), `bad_offset` (400). `bad_limit` exists (`src/limn/revisions/input.py:122`); reuse its code and add no second English sentence.

- [ ] **Step 1: Write the failing tests:**
  - `test_meta.py`: `test_a_paired_document_entry_carries_pair` (both documents, roles `source` and `translation`), `test_an_unpaired_document_entry_has_no_pair`, `test_the_light_meta_carries_pair_too`, `test_link_error_at_and_by_appear_only_when_they_exist`, `test_without_pairs_docs_and_meta_are_byte_identical`.
  - `test_light_poll_reads.py`: `test_a_poll_with_pairs_reads_no_manuscript_file_and_runs_no_git` (count `open` of manuscript files and calls of `limn.platform.git.run_git`: both zero; the only extra read is `pairs.json`).
  - `test_pair_http.py`: `test_pair_answers_the_facts_and_the_block_counts` (`{"pair": {...}, "blocks": {"block": n, "group": n, "section": n}}`), `test_a_document_in_no_pair_is_404_no_pair`, `test_no_doc_means_the_first_document`, `test_an_unknown_doc_is_404_unknown_doc`, `test_bad_offset_and_bad_limit`.
  - `test_get_write_guard.py`: `/api/pair` is covered by `test_all_registered_reads_preserve_trees` once it is in `READ_PATHS`; add a representative to `test_read_route_family_inventory` if that test asks for one.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_pair_http.py src/limn/documents/tests tests/contracts/test_get_write_guard.py src/limn/web/tests/test_errors.py src/limn/viewer/tests/test_i18n.py` — Expected: FAIL.
- [ ] **Step 3: Implement.** `server.py` passes `pins.pairs` to `assemble_documents`; `documents` imports nothing from `pins`. Register `"/api/pair"` in `READ_PATHS`. Add the two English sentences.
- [ ] **Step 4: Run** the same command plus `uv run python tools/check_boundaries.py` — Expected: PASS.
- [ ] **Step 5: Measure the light poll (spec open item 3).** On a two-document instance with and without `--pair`, time 200 `GET /api/meta?light=1` each, alternating the two servers request by request; report the two medians in the PR body. A difference above the noise between runs is a finding to fix before the task is done (the brief reads memory and one small file).
- [ ] **Step 6: Commit** — `feat(api): pair facts on document entries and GET /api/pair`.

---

### Task 12: `POST /api/pair-link`

**Files:**
- Modify: `src/limn/pins/pairing/input.py`, `src/limn/pins/pairing/http.py`, `src/limn/pins/pairing/routes.py`, `src/limn/pins/pairing/service.py`, `src/limn/pins/application.py` (`pin_route_bundle`: one more `PostDocRoute`), `src/limn/security/access.py` (`DOCUMENT_OPERATIONS`, line 732–738), `src/limn/viewer/ui_en.json`
- Test: `src/limn/pins/pairing/tests/test_link_http.py`, `src/limn/security/tests/test_access.py`, `tests/contracts/test_pair_link.py` (new)

**Interfaces:**
- Consumes: `PinStore.write_link` (Task 7), `next_bytes`, `PairService.aligned`, `PinMarkdown.pins_md_text`, `require_authority` (`src/limn/security/access.py:859`), `who` (`src/limn/pins/context.py:123`).
- Produces: `routes.PAIR_LINK_PATH = "/api/pair-link"`; `DOCUMENT_OPERATIONS["/api/pair-link"] = "pair-link"`; `input.parse_link_body(body: Json) -> LinkRequest | InputRejected` (`linked` must be a JSON boolean, else `bad_linked`); `PairService.set_link(pair: PairDocs, linked: bool, actor: Mapping[str, object], authority: PostAuthority, doc: Doc) -> dict[str, object]` answering the brief of the changed pair.
- New reason codes with Korean and English sentences: `bad_linked` (400), `pins_md_not_written` (500), `pair_state_unreadable` (503). `viewer_only` (403) and `doc_mismatch` (400) are the existing checks, reached unchanged.

- [ ] **Step 1: Write the failing tests:**
  - Roles (`test_access.py`): `test_owner_editor_and_agent_may_change_the_link`, `test_a_viewer_is_refused_with_viewer_only`, `test_the_authority_is_bound_to_the_document_and_the_operation` (an authority made for `hold`, or for another document, is `403 invalid_authority`).
  - `test_link_http.py`: `test_the_answer_is_the_changed_pairs_brief`; `test_either_key_of_the_pair_names_it`; `test_the_same_value_writes_nothing_and_answers_200` (`pairs.json` mtime unchanged; no person recorded); `test_a_changed_value_records_who_and_when`, and `people.json` has the editor afterwards — the handler's `_record` (`src/limn/web/handler.py:277`) does it, as for any change; `test_linked_must_be_a_json_boolean` (`"true"`, `1`, `null`, absent → `400 bad_linked`); `test_a_document_in_no_pair_is_404_no_pair`; `test_doc_in_query_and_body_must_agree`; `test_an_unreadable_state_file_is_503_and_nothing_is_written`; `test_a_damaged_state_file_is_rewritten_even_for_the_same_value`.
  - `tests/contracts/test_pair_link.py` (real app, two documents): `test_switching_off_rewrites_the_pins_md_line_and_drops_the_places`; `test_switching_on_writes_places_in_the_same_request` (the alignment is computed before the lock is taken, so the `pins.md` of that request has `## 번역 짝`); `test_a_pins_md_failure_is_500_pins_md_not_written_and_the_value_stands` (`GET /pins.md` and `/api/docs` show the new value; the next `maintain()` repairs the file on disk); `test_two_requests_at_once_leave_the_last_value` (two threads; the file parses and holds one of the two values, and `pins.md` agrees with it); `test_no_alignment_and_no_git_inside_the_pin_lock` (a parser and a `run_git` that fail when `RT.pin_lock` is held by the calling thread).
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_link_http.py src/limn/security/tests/test_access.py tests/contracts/test_pair_link.py src/limn/web/tests/test_errors.py src/limn/viewer/tests/test_i18n.py` — Expected: FAIL.
- [ ] **Step 3: Implement** in this order inside `set_link`: `require_authority(authority, scope, "pair-link", doc)`; read the link file (`LinkUnreadable` → `503`); when switching on, `aligned(pair)` now, outside the lock; then `PinStore.write_link(...)`, whose `md` callable renders inside the lock with `md_facts(..., links=<the file about to be written>)`; `PinsMdNotWritten` → log the system text to stderr and raise `500 pins_md_not_written`.
- [ ] **Step 4: Run** the same command and `uv run pytest -q tests/contracts/test_get_write_guard.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(api): POST /api/pair-link switches a pair's link under the pin lock`.

---

### Task 13: `GET /api/pair-place`

**Files:**
- Modify: `src/limn/pins/pairing/input.py`, `src/limn/pins/pairing/http.py`, `src/limn/pins/pairing/routes.py`, `src/limn/pins/pairing/service.py`, `src/limn/pins/runtime.py` (two adapters), `src/limn/pins/application.py`, `src/limn/security/access.py` (`READ_PATHS`), `src/limn/viewer/ui_en.json`
- Test: `src/limn/pins/pairing/tests/test_place_http.py`, `src/limn/pins/location/tests/test_pair_place_tex.py` (real TeX, in the CI `tex` job like `test_pick_corpus.py`)

**Interfaces:**
- Consumes: `PinLocationService.resolve` (`src/limn/pins/location/service.py`) and `parse_pick`'s checks (`src/limn/pins/location/input.py`) for a point; `parse_source_range` and `web.parse.source_file` for a line request; `PinCommands.line_boxes` (`src/limn/pins/runtime.py:239`) and `mapping.mark_wire` for where a range prints.
- Produces, in `input.py`: `PointRequest(page: int, x: float, y: float, pdf_build: str | None)`, `LineRequest(file: ManuscriptFile, lo: int, hi: int)`, `parse_place(q: Query, facts) -> PointRequest | LineRequest | InputRejected`, where `facts` is the same facts object `parse_pick` and `parse_source_range` take — a mix of the two shapes, or neither complete, is `bad_pair_request`; point values reuse the existing codes and their existing Korean sentences (`bad_page`, `frac_outside_page` from `src/limn/pins/editing/location.py:216,298`; `page_out_of_range`, `bad_frac`, `bad_pdf_build` from `parse_pick`); line values reuse `bad_file`, `file_outside_manuscript`, `file_not_found`, `range_outside_file`, `not_integer`.
- Produces, in `pins/runtime.py`: `PinCommands.pair_locate(doc: Doc, point: PointRequest) -> Located | NoTextHere | NoSourceHere | SourceUnreadable | BuildGone` (types declared in `pairing/model.py`; `Located(file: FileRel, lo: LineNo, hi: LineNo)` is `Picked.traced.raw_lo..raw_hi` in today's lines) and `PinCommands.pair_printed(doc: Doc, span: Span) -> Printed | NotPrinted` (`Printed(page, y, pdf_build, boxes)`; `y` is the top of the first piece as a fraction of its page's height, taken from the same pieces `mark_wire` serializes; `NotPrinted(error)` with `no_build` or `not_in_build`). Both sides of an answer come from it: `from` for the leaving range and `to` for the pair range carry `page`, `y`, `pdf_build` and `boxes`, or `place_error` (spec §4 and §승인 기록, 승인 뒤 보충 3); each side's `pdf_build` is the build that side was measured on. For an empty pair side it is asked for the one line of `after` (else `before`), and `to` carries that line's `page`, `y`, `pdf_build` and an empty `boxes` (보충 4).
- Produces: `routes.PAIR_PLACE_PATH = "/api/pair-place"`; `PROBES` in `pairing/service.py`: the point itself, then at the same height 0.2 of the page width to the left and to the right, then the same three 0.03 and 0.06 of the page height lower — nine points, clamped to the page, first hit wins.
- New reason codes with Korean and English sentences: `bad_pair_request` (400), `file_not_in_doc` (400).

- [ ] **Step 1: Compare the input-file lists.** If `main` (after stage 1) has a per-document input-file predicate, list for the made-up pair the files it names and the files `ReadDoc.files` names; report any difference in the PR body. `file_not_in_doc` stays on `ReadDoc.files`.
- [ ] **Step 2: Write the failing tests** (`test_place_http.py`, with `pair_locate` and `pair_printed` stubbed):
  - Requests: `test_a_point_request_and_a_line_request_are_both_answered`; `test_mixing_the_two_shapes_or_filling_neither_is_400_bad_pair_request`; `test_point_values_are_refused_with_the_existing_codes`; `test_line_values_are_refused_with_the_existing_codes`; `test_a_file_the_document_does_not_read_is_400_file_not_in_doc`; `test_a_document_in_no_pair_is_404_no_pair`.
  - Answers: `test_the_answer_shape` (the spec §4 example, key for key: `pair`, `linked`, `level`, `how`, `from{ranges,page,y,pdf_build,boxes}`, `to{ranges,page,y,pdf_build,boxes}`); `test_a_line_request_answers_from_page_y_pdf_build_and_boxes` (the leaving document's display build); `test_each_sides_pdf_build_names_the_build_it_was_measured_on`; `test_leaving_lines_that_are_not_printed_answer_from_place_error` (`no_build`, `not_in_build`; `to` is still answered); `test_from_translation_to_source_uses_the_same_rule`; `test_ranges_of_one_file_join_and_more_than_eight_answer_more`; `test_an_empty_side_answers_after_or_before`; `test_an_empty_side_is_placed_at_its_after_or_before_line` (`to.page`, `to.y`, `to.pdf_build` of that line, `to.boxes == []`); `test_a_pair_document_without_a_build_answers_lines_and_place_error_no_build`; `test_lines_the_build_does_not_print_answer_place_error_not_in_build`; `test_partial_is_true_when_a_document_read_only_64_files`; `test_a_file_past_the_64_file_limit_answers_none_pair_too_large` (`200`, not `400 file_not_in_doc`, when the read was partial and the file is not among the files read).
  - `level: "none"`: one test per reason, each `200`: `unlinked`, `pdf_build_gone`, `no_text_here`, `no_source_here`, `source_unreadable`, `pair_too_large`.
  - Probing: `test_a_point_in_the_margin_takes_the_first_text_to_its_left_then_right_then_below`; `test_a_point_between_two_columns_takes_the_left_column`; `test_an_answer_outside_every_block_is_probed_past` (a blank line, a comment, a line of the preamble).
  - Guards: `test_pair_place_writes_nothing_and_runs_no_git` (and it is in `READ_PATHS`, so `test_all_registered_reads_preserve_trees` covers it).
- [ ] **Step 3: Mind the partial read.** When a document read only its first 64 files (`partial`), a `file` beyond them may be one the document reads and is not in `ReadDoc.files`. `400 file_not_in_doc` is answered only when the read was complete; a file that is not among the files of a partial read answers `200`, `level: "none"`, `reason: "pair_too_large"`, and a pin on such a file carries no `pair` (spec §3 한도, §8, and §승인 기록, 승인 뒤 보충 2). Add `test_a_pin_on_a_file_past_the_limit_carries_no_pair` to Task 10's `test_pair_field.py`.
- [ ] **Step 4: Write the real-TeX test** (`test_pair_place_tex.py`): build the made-up pair, ask `pair-place` for a point inside a Korean paragraph `expected.json` pairs, and assert `to.ranges` is the expected English block and `to.page`, `to.y`, `to.boxes` lie on the page that prints it; edit the Korean file above that paragraph without rebuilding and assert the same answer (the build's line record carries the lines); a two-column variant of the pair asserts the left column.
- [ ] **Step 5: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_place_http.py src/limn/pins/location/tests/test_pair_place_tex.py src/limn/web/tests/test_errors.py src/limn/viewer/tests/test_i18n.py -rs` — Expected: FAIL (the TeX test may only be skipped where no TeX is installed; it must run in CI's `tex` job).
- [ ] **Step 6: Implement.** A point becomes a `PickRequest` whose box has no width and no height at that point (`by_synctex` samples at least a 2 × 2 grid, so it asks SyncTeX at that point) and goes through `PinLocationService.resolve` — the path a pin's location takes, the build's line record included. `from.pdf_build` and `to.pdf_build` are the builds the two `Printed` answers were measured on.
- [ ] **Step 7: Run** the same command and `uv run pytest -q tests/contracts/test_get_write_guard.py` — Expected: PASS.
- [ ] **Step 8: Commit** — `feat(api): GET /api/pair-place answers where a point or a line range lies in the pair document`.

---

## Split point

**Everything up to here — Tasks 1–13 — can merge first, as its own PR, with a consistent add-only contract and green checks.** It holds because:

- Tasks 1–13 never call git and add no background work: the only new write is `pairs.json`, under the pin lock.
- What they add is complete on its own: the declaration, the switch, pair places in `pins.md`, on pins and by `pair-place`, and the pair facts on document entries. The agent's working rule (edit both documents or one) stands on those alone.
- Nothing they add names the list: the pair brief has no `lag_state` and `lag_n`, `GET /api/pair` has no `lag` keys, `pins.md` has no `원문이 앞선 문단` suffix or section. Tasks 14–17 only add those keys, lines and sections, so the second part is add-only against the first.
- An instance without pairs is byte-identical after either part.

If the split is taken: run Tasks 18–21 for the first part with the list left out of the skill, the Handbook, `README` and `CHANGELOG`, and merge; then run Tasks 14–17 and add the list to the same documents in the second PR. The ADR is written once, in the first part, as `제안` with all of its decisions, and stays `제안` until the last commit of the second part promotes it. If the split is not taken, go on to Task 14.

---

### Task 14: A read-only git path for the maintenance run

**Files:**
- Modify: `src/limn/platform/git.py`
- Test: `src/limn/platform/tests/test_gitrun.py`

**Interfaces:**
- Produces: `git_env(environ=None, extra=None, read_only: bool = False)` — the three values `GIT_NO_LAZY_FETCH="1"`, `GIT_ALLOW_PROTOCOL=""`, `GIT_OPTIONAL_LOCKS="0"` are set when `read_only or is_reading()`; `read_git(args: Sequence[str], cwd: Path, timeout: float) -> tuple[int | None, str, str]` — `git(...)` with that environment, callable outside a read scope.

- [ ] **Step 1: Write the failing tests:** `test_read_git_sets_the_read_only_environment_outside_a_read_scope` (a fake `git` on `PATH` that prints its environment); `test_git_outside_a_read_scope_is_unchanged`; `test_read_only_git_writes_nothing` (spec open item 1) — a real temporary repository with two commits; make the index stat-dirty (rewrite a tracked file with the same bytes and a new mtime); record every file's bytes, size and mtime under `.git`; run `blame --porcelain`, `diff -U0 <commit> --`, `rev-list --topo-order HEAD`, `rev-parse` through `read_git`; assert the record is unchanged and no new file exists (the way `tests/contracts/test_get_write_guard.py::TestComparisonReads` compares trees); `test_read_git_in_a_partial_clone_fetches_nothing` (a promisor remote that fails the test when contacted).
- [ ] **Step 2: Run** `uv run pytest -q src/limn/platform/tests/test_gitrun.py` — Expected: FAIL (`read_git` missing).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the test file and `uv run pytest -q tests/contracts/test_get_write_guard.py` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(platform): a git call with the read-only environment named explicitly`.

---

### Task 15: The lag decision and its git reads

**Files:**
- Create: `src/limn/pins/pairing/lag_rules.py`, `src/limn/pins/pairing/git_queries.py`
- Modify: `src/limn/pins/pairing/model.py`
- Test: `src/limn/pins/pairing/tests/test_lag_rules.py`, `src/limn/pins/pairing/tests/test_lag_git.py`

**Interfaces:**
- Produces, in `model.py`: `LagWhy = Literal["changed", "untranslated", "source_removed", "unsure"]`; `LagState = Literal["ready", "pending", "off", "unavailable"]`; `LagError = Literal["no_git", "git_failed", "timeout", "too_much_history", "pair_too_large"]`; `Base = CommitId | Worktree` (`Worktree` a frozen dataclass: an uncommitted line); `Since(commit: CommitId, short: FreeText, at: FreeText)`; `LagRow(why: LagWhy, level: Level, source: Place, translation: Place, head: FreeText | None, since: Since | None)`; `Changed(lines: frozenset[tuple[FileRel, LineNo]], removed_after: frozenset[tuple[FileRel, LineNo]])` — today's source lines added or modified since a base, and today's lines after which lines were removed; `LagFacts(blame: Mapping[FileRel, tuple[Base, ...]], rank: Mapping[CommitId, Rank], since_base: Mapping[Base, Changed], uncommitted_source: Changed, commits: Mapping[CommitId, Since])`, `Rank = NewType("Rank", int)` (0 is `HEAD`'s newest).
- Produces, in `lag_rules.py`: `ROWS_HEAD = 80`; `bases_wanted(alignment: Alignment, blame: Mapping[FileRel, tuple[Base, ...]], rank: Mapping[CommitId, Rank]) -> frozenset[Base]`; `lag_rows(alignment: Alignment, facts: LagFacts) -> tuple[LagRow, ...]` in the source's reading order.
- Produces, in `git_queries.py`: `BASES_MAX = 256`, `GIT_SECONDS = 20.0`; `class Budget` (monotonic seconds left); `repository(root: Path, budget: Budget) -> Repository | LagError` (`rev-parse --show-toplevel --absolute-git-dir --git-common-dir --symbolic-full-name HEAD`; `Repository(top, head_file, ref_file, packed_refs, prefix)`); `blame(repo, file: Path, budget) -> tuple[Base, ...] | LagError` (`blame --porcelain`; a file git does not track is all `Worktree`); `order(repo, budget) -> Mapping[CommitId, Rank] | LagError` (`rev-list --topo-order HEAD`); `changed_since(repo, base: CommitId | None, files: Sequence[Path], budget) -> Changed | LagError` (`diff --no-ext-diff --no-renames -U0 <base or HEAD> -- <files>`; a hunk whose changed lines are all blank or comment-only is skipped); `commit_facts(repo, commits, budget) -> Mapping[CommitId, Since] | LagError` (`log --no-walk --format=%H%x00%h%x00%cI`). Every call goes through `platform.git.read_git`, with `-c core.quotepath=off` and paths relative to the repository root.

- [ ] **Step 1: Write the failing rule tests** (`test_lag_rules.py`, facts built by hand — no git), one per row and sentence of spec §6:
  - `test_a_pair_lists_when_the_source_block_changed_after_the_translation_blocks_newest_commit` (`why == "changed"`, `since` is that commit).
  - `test_a_group_takes_the_translation_block_changed_longest_ago` (editing one unrelated translation paragraph of the group does not drop the row; the row's level is `group`).
  - `test_an_empty_translation_side_takes_the_older_of_the_neighbouring_translation_blocks` (`untranslated`); `test_a_source_only_block_older_than_its_neighbours_is_not_listed` (the Korean-only symbol table).
  - `test_an_empty_source_side_lists_when_lines_were_removed_there` (`source_removed`).
  - `test_a_removed_line_inside_a_source_block_counts`; `test_blank_and_comment_only_changes_do_not_count`.
  - `test_an_uncommitted_translation_line_makes_the_worktree_the_base` (not listed); `test_uncommitted_changes_on_both_sides_are_unsure` (`since is None`).
  - `test_a_translation_only_change_is_not_listed`; `test_a_later_unrelated_translation_edit_drops_the_row` (fixes that falling out is the rule).
  - `test_two_commits_of_one_second_are_told_apart_by_order` (ranks, not times).
  - `test_rows_are_in_the_sources_reading_order`; `test_head_is_the_first_80_characters_of_the_first_source_block_and_absent_for_an_empty_source_side`.
- [ ] **Step 2: Write the failing git tests** (`test_lag_git.py`, real temporary repositories made by a helper that commits with fixed author and committer dates): the spec's verification list end to end through `git_queries` + `lag_rows` — source only edited; only a line removed from the source; a source paragraph removed whole; translation committed first, source after; both in one commit; both uncommitted; one translation paragraph of a group edited; two commits in one second; an unrelated translation edit afterwards; a folder that is no repository (`no_git`); a `git` that exits non-zero (`git_failed`); a `git` that sleeps past the budget (`timeout`); 257 distinct base commits (`too_much_history`, and no row is answered). Plus `test_paths_are_relative_to_the_repository_root` (Review Focus 1: the manuscript is `repo/paper/`), `test_a_file_name_with_spaces_and_hangul_is_listed` (Review Focus 5), `test_blame_runs_once_per_translation_file` (count the calls), `test_an_untracked_translation_file_is_all_uncommitted`.
- [ ] **Step 3: Run** `uv run pytest -q src/limn/pins/pairing/tests/test_lag_rules.py src/limn/pins/pairing/tests/test_lag_git.py` — Expected: FAIL.
- [ ] **Step 4: Implement `lag_rules.py`** (pure): a base is the newest commit (lowest rank) among a translation block's lines, `Worktree` when any line is uncommitted; the table of spec §6 picks whose base a bundle uses.
- [ ] **Step 5: Implement `git_queries.py`.** One budget object is passed down a whole computation; each call's timeout is what is left of it.
- [ ] **Step 6: Run** the two files — Expected: PASS.
- [ ] **Step 7: Measure (spec open item 2).** Generate a repository of 2,000 commits over a made-up pair of 600 lines each, 300 of them touching the translation; time one whole computation ten times and count the `git diff` calls. Report the numbers in the PR body. If the median is above two seconds, stop and report before going on: the starting limits are the spec's and a change of them is the owner's.
- [ ] **Step 8: Commit** — `feat(pairing): decide from blame and diff where the source moved ahead of the translation`.

---

### Task 16: The maintenance run computes pairs before the lock; the list reaches the API

**Files:**
- Modify: `src/limn/pins/maintenance.py`, `src/limn/pins/pairing/service.py`, `src/limn/pins/runtime.py` (`maintenance_files`, line 320), `src/limn/pins/application.py`, `src/limn/pins/pairing/http.py`
- Test: `src/limn/pins/pairing/tests/test_lag_service.py`, `src/limn/pins/tests/test_application.py`, `tests/contracts/test_pair_maintenance.py` (new), `src/limn/pins/pairing/tests/test_pair_http.py`, `src/limn/documents/tests/test_meta.py`

**Interfaces:**
- Consumes: `PinMaintenance.before_lock`, `PairService.refresh`, `PairService.watched` (Task 9); `read_git` (Task 14); `lag_rows` and `git_queries` (Task 15).
- Produces, in `maintenance.py`: `PinMaintenance.due: Callable[[], bool] = lambda: False` (one more reason for `watch` to call `run`).
- Produces, in `service.py`: `LAG_EVERY = 15.0`; `refresh` also computes the list, after the alignment, when its inputs changed and it is allowed now; `PairService.lag_due() -> bool`; `watched` also names the repository's `HEAD` file, the branch file it names and `packed-refs`; `PairService.lag(pair) -> LagNow` with `LagNow(state: LagState, error: LagError | None, rows: tuple[LagRow, ...])` — from memory, `pending` unless the remembered result is about today's file identities and the `HEAD` commit last read; `brief` gains `lag_state` and `lag_n` (`null` unless `ready`); `rev` takes the rows' digest.
- Produces, in `http.py`: `GET /api/pair` gains `lag_state`, `lag_n`, `lag_error`, `lag` (rows `{why, level, source: {ranges, head?, after?, before?}, translation: {ranges, after?, before?}, since: {commit, at} | null}`), `offset`, `next_offset`.

- [ ] **Step 1: Write the failing service tests** (`test_lag_service.py`, with a fake clock and a recording git): `test_the_list_is_computed_once_after_the_inputs_change`; `test_while_inputs_keep_changing_it_is_computed_at_most_every_15_seconds` (state is `pending` between, and `lag_due()` turns true when the 15 s are over even though no file changes again); `test_an_unlinked_pair_is_off_and_runs_no_git`; `test_a_failed_or_over_limit_computation_is_unavailable_with_its_error_and_no_rows`; `test_pair_too_large_makes_the_list_unavailable`; `test_the_commit_order_is_read_again_only_when_head_moved` (`rev-list` runs once across two computations with one `HEAD`); `test_lag_is_pending_after_an_edit_until_the_next_refresh`; `test_rev_changes_when_a_row_changes_and_the_count_does_not`.
- [ ] **Step 2: Write the failing run tests:** in `test_application.py`, `test_due_makes_the_watch_run`; in `tests/contracts/test_pair_maintenance.py` (real app, real temporary repository): `test_a_commit_is_noticed_within_one_check` (commit, tick the watch once, the list is `ready` with the row); `test_a_commit_in_a_linked_worktree_is_noticed` (Review Focus 1: `.git` is a file, `HEAD` and the branch file are in two folders); `test_a_packed_ref_update_is_noticed` (`git pack-refs --all`, then commit); `test_the_run_after_an_edit_writes_pins_md_with_new_places` and `test_a_pin_post_between_the_edit_and_the_run_writes_recomputing` (spec §11, both halves); `test_the_link_switched_off_after_the_computation_and_before_the_lock_wins` (the run computed for a linked pair, the link is switched off before it takes the lock: the `pins.md` it writes says `연결 꺼짐` and has no place and no list); `test_a_failing_pair_computation_does_not_stop_pin_maintenance`; `test_no_get_runs_git` (every path of `READ_PATHS` on a paired instance with `limn.platform.git.run_git` replaced by a function that fails).
- [ ] **Step 3: Write the failing API tests:** `test_pair_http.py`: `test_lag_rows_and_paging` (`limit` 1–200, default 200, `next_offset` the next `offset` or `null`), `test_lag_n_is_a_number_only_when_ready`, `test_since_is_null_for_a_worktree_base`, `test_an_empty_side_has_empty_ranges_and_after_or_before`; `test_meta.py`: `test_the_document_entry_carries_lag_state_lag_n_and_pair_rev`.
- [ ] **Step 4: Run** `uv run pytest -q src/limn/pins/pairing/tests src/limn/pins/tests/test_application.py tests/contracts/test_pair_maintenance.py src/limn/documents/tests/test_meta.py` — Expected: FAIL.
- [ ] **Step 5: Implement.** `assemble_pins` passes `due=commands.pairs.lag_due` to `PinMaintenance`. `refresh` swallows nothing silently: a failure becomes `unavailable` with its `LagError`, and an unexpected exception is reported through `limn.platform.diagnostics` and leaves the pin pass to run.
- [ ] **Step 6: Run** the same command and `uv run pytest -q tests/contracts` — Expected: PASS.
- [ ] **Step 7: Commit** — `feat(pairing): the maintenance run computes the lag list outside the pin lock`.

---

### Task 17: `pins.md` — the list's suffixes and `## 원문이 앞선 문단`

**Files:**
- Modify: `src/limn/pins/pairing/model.py` (`LagSection`), `src/limn/pins/pairing/service.py` (`md_facts`), `src/limn/pins/listing/render.py`
- Test: `src/limn/pins/tests/test_render.py`, `tests/contracts/test_pair_pins_md.py`

**Interfaces:**
- Produces: `LagSection(source_key: DocKey, translation_key: DocKey, rows: tuple[LagRow, ...], total: Count)`; `PairsMd.lag: tuple[LagSection, ...] = ()`; `MD_ROWS = 50`; `md_facts` fills `PairLine.lag` (`"pending"` → suffix ` · 원문이 앞선 문단: 다시 계산 중`; `"unavailable"` → ` · 원문이 앞선 문단: 확인 불가(git 이력을 읽지 못함)`) and `PairsMd.lag` (one section per linked pair whose list is `ready` and has rows, in declared order).

- [ ] **Step 1: Write the failing tests**, whole lines against spec §7:
  - `test_the_two_lag_suffixes`; `test_both_suffixes_can_follow_one_line` (`짝 자리: 다시 계산 중` first).
  - `test_the_lag_section_heading_and_its_guidance_paragraph`: `` ## 원문이 앞선 문단 3곳 — `ms` → `en` ``, a blank line, then the paragraph beginning `확인할 후보다, 이 목록에 없다고 두 문서의 뜻이 같다는 보증은 아니다 · …` exactly as the spec has it.
  - `test_the_four_row_forms`: `- manuscript/1st/paper_kr.tex L48-L48 → manuscript/1st/paper_en.tex L47-L47 · 원문 바뀜 · 번역문 a1b2c3d(2026-12-11) 뒤`; `- … L88-L94 → … L61 뒤 · 번역 없음`; `- … L130 뒤 → … L120-L124 · 원문에서 지워짐 · 번역문 a1b2c3d(2026-12-11) 뒤`; `- … L140-L140 → … L133-L133 · 가리지 못함`. The date is the date part of `since.at`; the commit is `since.short`.
  - `test_a_group_row_ends_with_group` (` · 구간`).
  - `test_fifty_rows_then_one_line_for_the_rest`: `` 외 N곳 — GET <base>/api/pair?doc=ms ``.
  - `test_no_section_when_the_list_is_empty_pending_unavailable_or_the_pair_is_unlinked`.
  - `test_section_order_with_the_list`: open tables, `## 번역 짝`, `## 제안 문안`, `## 원문이 앞선 문단 …` in declared order, `## 검토 대기` last.
  - Contract: `test_a_stale_list_is_never_written` (after an edit and before the next run, a pin POST writes the suffix `원문이 앞선 문단: 다시 계산 중` and no section).
- [ ] **Step 2: Run** `uv run pytest -q src/limn/pins/tests/test_render.py tests/contracts/test_pair_pins_md.py` — Expected: FAIL.
- [ ] **Step 3: Implement.** The lag sections go between `suggestions_md(...)` and `review_md(...)` in `pins_md_text`.
- [ ] **Step 4: Run** the same command and `uv run pytest -q tests/contracts/test_contract_snapshot.py` — Expected: PASS, snapshots unchanged.
- [ ] **Step 5: Commit** — `feat(pins.md): list the paragraphs where the source moved ahead of the translation`.

---

### Task 18: The skill and the README, in both languages

**Files:**
- Modify: `skill/SKILL.md`, `skill/SKILL.ko.md`, `README.md`, `README.ko.md`, `docs/README.md`, `docs/README.ko.md` (the published user guide)

- [ ] **Step 1: Add the section "Translation pair documents" / "번역 짝 문서"** to both skill files, every bullet of spec §10 in the same order: read the `번역 짝:` line; linked — decide first whether the edit changes meaning, read `## 번역 짝`, edit both manuscripts in one commit, or only the pinned document for wording; a pair place is where the pair starts, read the neighbouring paragraphs, and for `구간` / `절` find the paragraph yourself; **re-read the `번역 짝:` line and check the pair document's open pins right before editing it** (`처리 중(…)`, `→ @이름`), and when blocked leave a pin at the pair place and name its number in the reply; `changes` lists every file actually edited; the existing rules come first (question pins, suggested edits, pins assigned to a person, pins in review); unlinked — edit only the pinned document; `## 원문이 앞선 문단` only when the user asks, never edit the source, the list is candidates and an empty list is not "the two manuscripts agree"; `POST /api/pair-link` when the user asks to switch. Add one sentence for spec open item 6: for Limn pins of a linked pair, `pins.md`'s guidance and this skill come before a writing rule that says to leave the sibling language file alone.
- [ ] **Step 2: Add the `번역 짝` marker** to the skill's number-cell marker list in both files, and the three limits an agent must know (spec §3 남는 한계 1–3, §6 "이 목록이 말하지 않는 것" 1–5) in one short list each.
- [ ] **Step 3: Add one paragraph "writing a manuscript in two languages"** to `README.md` and `README.ko.md`, and a section to the two user-guide files: declare with `limn doc pair`, what the switch changes, what `pins.md` then says.
- [ ] **Step 4: Run** `npm run format:check` and `uv run pytest -q tests/architecture` — Expected: PASS.
- [ ] **Step 5: Commit** — `docs(skill): translation pair documents, in English and Korean`.

---

### Task 19: Handbook, CHANGELOG and the ADR (as `제안`)

**Files:**
- Modify: `docs/handbook/instances.md` (§명령, §설정 키, new section after §그림 문서의 빌드 명령, §업데이트와 되돌리기), `docs/handbook/operations.md` (§실행 인자, §상태 파일 배치), `docs/handbook/domain.md` (new section "번역 짝": alignment blocks and how they differ from the range ladder, the evidence rules, each constant with its reason, the list's decision, the remaining limits), `docs/handbook/api.md` (§역할, §엔드포인트, §핀 레코드 스키마, §pins.md 형식, §오류 응답, new section for `limn-pairs/1`, §GET의 영속 무효과), `docs/handbook/build-sync.md` (§git 프로세스, §요청과 독립된 핀 유지), `docs/handbook/architecture.md` (the new state file, what the maintenance run computes and where), `docs/handbook/viewer.md` (only `pair_rev` as a fact the poll carries; the screens are the viewer plan's), `docs/handbook/index.md`, `CHANGELOG.md`
- Create: `docs/adr/NNNN-translation-pair-documents.md`; modify `docs/adr/index.md`

- [ ] **Step 1: Write the Handbook topics** in Korean, present tense, with no dates, no before/after numbers and no progress notes (`docs/handbook/workflow.md` §문서 동기화). Every contract string, field, state name and limit is copied from the spec. `instances.md` §업데이트와 되돌리기 gains the spec's rollback row (an older manager does not read `PAIRS`; its `limn doc add`/`remove`/`build` drops the line; `pairs.json` stays).
- [ ] **Step 2: Write the CHANGELOG entry** in English under the release heading on top: what an agent can notice (new head line, guidance clause, marker, two sections in `pins.md`; `pair` on pins and document entries; three new paths; seven new reason codes), and that nothing is removed or renamed and an instance without pairs is unchanged.
- [ ] **Step 3: Write the ADR as `제안`.** The number is the next free one at this moment (check `docs/adr/` after rebasing; do not reserve one earlier). Decisions, from the spec: a pair is configuration and the link is state; `limn-pairs/1` and its four file states; alignment by structure with no marks in the manuscript; a one-to-one pair only with its own evidence; the list is computed from git and no state is kept for it; the link is switched by owner, editor and agent; the head line stays when the link is off. Sources: the spec and its approval record. Add its row to `docs/adr/index.md`.
- [ ] **Step 4: Run** `uv run pytest -q tests/architecture` and `npm run format:check` — Expected: PASS; `test_handbook_refs.py` finds every section the code and the documents cite.
- [ ] **Step 5: Commit** — `docs: Handbook, changelog and a proposed ADR for translation pair documents`.

---

### Task 20: Real-path check on a running server

Unit and contract tests do not replace this. It follows the repository's way of checking a real server: a temporary manuscript and state folder, `uv run limn serve` from the checkout, HTTP by `curl`. **Never use port 18391 — it belongs to another process.** Do not touch any other running Limn server or a production instance; stop this server when done.

- [ ] **Step 1: Make the manuscript and start the server.**

```bash
W="$(mktemp -d)"
mkdir -p "$W/paper/manuscript" "$W/state"
cp tests/data/pair-corpus/made-up/paper_kr.tex tests/data/pair-corpus/made-up/paper_en.tex "$W/paper/manuscript/"
git -C "$W/paper" init -q
git -C "$W/paper" add manuscript
git -C "$W/paper" -c user.name=Test -c user.email=test@example.com commit -qm "both manuscripts"
PORT=18377
lsof -nP -iTCP:"$PORT" -sTCP:LISTEN && echo "port in use: choose another one, never 18391"
uv run limn serve --manuscript "$W/paper" \
  --doc 'ms=본문(한글):manuscript/paper_kr.tex' --doc 'en=본문(영어):manuscript/paper_en.tex' \
  --pair ms=en --port "$PORT" --state-dir "$W/state" --ui-lang ko --label PairCheck &
B="http://127.0.0.1:$PORT"
until curl -sf "$B/api/build?doc=en" | grep -q '"building": *false'; do sleep 2; done
```

Expected: the server starts; both documents build.

- [ ] **Step 2: The head line and the facts.** `curl -s "$B/pins.md" | grep '^번역 짝:'` — Expected: `` 번역 짝: 본문(한글)(`ms`) → 본문(영어)(`en`) · 연결 켜짐 ``. `curl -s "$B/api/docs"` — Expected: both entries carry `pair` with `linked: true`, roles `source` and `translation`, `lag_state: "ready"`, `lag_n: 0`. `test ! -e "$W/state/pairs.json"` — Expected: true (no file until the switch is pressed).
- [ ] **Step 3: A pin and its place.** `curl -s -X POST "$B/api/pin?doc=ms" -H 'Content-Type: application/json' -d "{\"file\":\"$W/paper/manuscript/paper_kr.tex\",\"lo\":<a paired paragraph's line>,\"hi\":<the same>,\"note\":\"check\"}"`; then `curl -s "$B/api/pins?doc=ms"` — Expected: the pin has `pair.doc == "en"`, `level == "block"`, and the range `expected.json` names. `curl -s "$B/pins.md"` — Expected: the `번역 짝` marker in the number cell, the guidance clause, and a `## 번역 짝` row for the pin.
- [ ] **Step 4: Switch off, then on.** `curl -s -X POST "$B/api/pair-link" -H 'Content-Type: application/json' -d '{"doc":"ms","linked":false}'` — Expected: `200`, `linked: false`. `grep '^번역 짝:' "$W/state/pins.md"` — Expected: `… · 연결 꺼짐 — 핀이 찍힌 문서만 고친다`; no `## 번역 짝` in the file; `curl -s "$B/api/pins?doc=ms"` has no `pair`; `curl -s "$B/api/pair-place?doc=ms&file=manuscript/paper_kr.tex&lo=<line>&hi=<line>"` answers `level: "none"`, `reason: "unlinked"`. Switch on with `"linked":true` — Expected: the same request's `pins.md` on disk has the place again.
- [ ] **Step 5: `pair-place`.** The line request of Step 4 while linked — Expected: `to.ranges` as `expected.json`, `to.page`, `to.y`, `to.pdf_build`, `to.boxes`. A point request with `page`, `x`, `y` inside that paragraph on the Korean PDF and `pdf_build` from `/api/meta?doc=ms` — Expected: the same `to.ranges`.
- [ ] **Step 6: The lagging paragraph.** Change one sentence of a paired paragraph in `paper_kr.tex`, `git -C "$W/paper" commit -qam "source only"` (with the `-c user.*` options of Step 1), wait four seconds, then `curl -s "$B/api/pair?doc=ms"` — Expected: `lag_state: "ready"`, `lag_n: 1`, one row with `why: "changed"` and the two ranges; `grep -A4 '^## 원문이 앞선 문단' "$W/state/pins.md"` — Expected: `` ## 원문이 앞선 문단 1곳 — `ms` → `en` `` and the row ending `· 원문 바뀜 · 번역문 <7 hex>(<date>) 뒤`. Edit the English paragraph and commit — Expected: within four seconds `lag_n: 0` and the section is gone. Edit both files without committing — Expected: one row with `why: "unsure"`, `· 가리지 못함` in `pins.md`.
- [ ] **Step 7: The repository was not written.** `git -C "$W/paper" status --porcelain` shows only the edits of Step 6, and `git -C "$W/paper" fsck --no-dangling` is clean.
- [ ] **Step 8: Stop and clean up.** `kill %1` (or the server's PID), confirm `lsof -nP -iTCP:"$PORT" -sTCP:LISTEN` prints nothing, `rm -rf "${W:?}"`.
- [ ] **Step 9: Put the commands' outputs** (the lines named above, not whole bodies) in the PR body. No commit.

---

### Task 21: Gates, review, PR — the ADR is promoted last

- [ ] **Step 1: Rebase on `main`** and re-check the stage-1 table at the top of this plan.
- [ ] **Step 2: Run the full gate, one command at a time, one gate run at a time.** Never start a second run while one is going.

```bash
uv sync --group dev
uv run pytest -q -rs
bash src/limn/administration/tests/test_instances.sh
uv run ruff check
uv run ruff format --check
uv run shellcheck src/limn/administration/instances.sh src/limn/administration/instance_*.sh src/limn/administration/tests/test_instances.sh
uv run python tools/check_boundaries.py
uv run python tools/check_fitness.py
uv run python tools/check_types.py
npm ci --ignore-scripts && npm run typecheck
npm run build:check
uv run python tools/page_elements.py --check
npm run format:check
npm test
uv run python tools/strict_ratchet.py
```

Expected: every command passes. A skip in `-rs` that is new is explained in the PR body. If `check_fitness.py` or `check_types.py` reports a count below its baseline, commit the lowered baseline; a count above it is a defect to fix, never a baseline to raise.

- [ ] **Step 3: Independent review** of the last commit in a separate session; fix regressions of this branch, and list what is left as a known limit.
- [ ] **Step 4: Open the PR.** Its body carries: the Task 4 comparison table (made-up pair in full, private pair as counts only), the Task 11 and Task 15 measurements, the Task 20 outputs, the points the spec settled after its approval (§승인 기록, 승인 뒤 보충) and where each is implemented, and the files that overlapped stage 1.
- [ ] **Step 5: After every review round is closed, promote the ADR** `제안 → 승인됨` (date, the owner's decision, the PR number) in the ADR file and `docs/adr/index.md`. This is the **very last commit**: an approved ADR is frozen, so no wording fix can follow it. Commit — `docs(adr): approve the translation pair documents record`.

---

## Points settled after the spec's approval

Writing this plan turned up two places the approved text left open. Both are settled in the spec (§승인 기록, 승인 뒤 보충), and this plan follows it. Neither changes a decision the owner made, and neither adds a path or a `reason` value.

1. **The score of two environment blocks of different environment names** (`equation` against `align`) is the shared share of weight times 0.5. The prototype measured with this factor (`~/scratch/limn-bilingual-2026-12-18/align/align2.py:71`), the numbers in the spec's §탐색 결과 are its result, and the approved text had left it out. → Task 4 (`OTHER_ENV`, `block_score`).
2. **A file of a document that was not read to its end.** For a document that reads more than 64 files, a `file` past the limit may be one the document reads; the server cannot tell. `pair-place` answers `200`, `level: "none"`, `reason: "pair_too_large"` there, and `400 file_not_in_doc` only when the read was complete. The existing follower has the same blind spot: `src/limn/pins/location/resolve.py:439` (`_inputs_read`) stops at its own limit with `NotAllRead`. → Task 13 Step 3.

The same record settles two answers the viewer plan depends on: `from` has the shape of `to` on both request forms (보충 3), and an empty pair side is placed at its `after` or `before` line (보충 4). → Task 13.

## Assumptions this plan makes

- `GET /pins.md` renders by the same rule as the disk writes (memory only when a stat says it is fresh, else `다시 계산 중`), because spec §11 says every path that draws `pins.md` uses one rule, though it lists only the paths that write the file.
- `from.pdf_build` in a `pair-place` answer is the build the `from` place was measured on (the leaving document's build on screen), as `to.pdf_build` is defined for the pair document.
- "Records who asked" (spec §2) means the `by` of the entry and the person recorded by the handler after a change, as for every other change; no new `audit.jsonl` action is added, because the audit actions are a closed contract list the spec does not extend.
- The file identity of the memory key is `limn.platform.files.FileIdentity` (path, device, inode, size, mtime, ctime) — the spec's four values and two more.
- The probe points of a point request (0.2 of the width left and right, 0.03 and 0.06 of the height lower) are starting values; the spec says "a few fixed points" and leaves them to the implementation.

## Spec contract → task

| Spec | Contract item | Implemented in | Tested in |
| --- | --- | --- | --- |
| §1 | `--pair <source>=<translation>`, repeatable | Task 5 | `test_serve_documents.py` |
| §1 | Startup refusal: unknown key, same document, not LaTeX from source, a document in two pairs | Task 5 | `test_serve_documents.py` |
| §1 | `PAIRS="a=b;…"`, `limn run` passes each as `--pair`, not without `DOCS` | Task 6 | `test_instances.sh` 10c |
| §1 | `limn doc pair`, `unpair`, `list`; `remove` drops the pair and says so | Task 6 | `test_instances.sh` 10c |
| §1 | Every command that rewrites the config keeps `PAIRS` | Task 6 | `test_instances.sh` 10c |
| §1 | Tab names are unrelated to pairs | — (nothing changes) | Task 11 `test_without_pairs_docs_and_meta_are_byte_identical` |
| §2 | `<state_dir>/pairs.json`, `limn-pairs/1`, key `<source>=<translation>`, undeclared keys kept | Task 7 | `test_link_file.py` |
| §2 | Four file states and their next write | Task 7 | `test_link_file.py`, `test_store.py` |
| §2 | Reading never repairs; one stderr warning | Task 7 | `test_reading_never_changes_the_file` |
| §2 | `POST /api/pair-link` body and answer | Task 12 | `test_link_http.py` |
| §2 | Owner, editor, agent allowed; viewer `403 viewer_only` | Task 12 | `test_access.py` |
| §2 | Same value on a readable file writes nothing; a damaged file is rewritten | Task 7, 12 | `test_link_file.py`, `test_link_http.py` |
| §2 | Under the pin lock, both prepared, `pairs.json` then `pins.md`; `500 pins_md_not_written` | Task 7, 12 | `test_store.py`, `test_pair_link.py` |
| §2 | The request that changed the value records who asked | Task 12 | `test_a_changed_value_records_who_and_when` |
| §3 | Alignment blocks (heading, environment, wrappers, list items, paragraphs; blank and comment lines) | Task 2 | `test_blocks.py` |
| §3 | `\input` / `\include` in reading order; macro-named inputs not followed | Task 3 | `test_reading.py` |
| §3 | A pin's range is every block it overlaps | Task 2, 10 | `test_blocks.py`, `test_pair_field.py` |
| §3 | What survives translation; weights; score | Task 4 | `test_tokens.py` |
| §3 | Evidence for one-to-one: label rule and its four sub-rules; floor 0.34 and margin 0.10 | Task 4 | `test_align.py`, `test_counter_cases.py` |
| §3 | Order of matching 1–5, absorb share 0.50, in-order only | Task 4 | `test_align.py`, `test_corpus.py` |
| §3 | `level` / `how`, least precise level, `mixed` | Task 4 | `test_places.py` |
| §3 | Limits: 64 files, 4 MiB, 250,000, 4,000,000 | Task 3, 4 | `test_reading.py`, `test_align.py` |
| §3 | Memory per pair by file identity; one computation shared | Task 8 | `test_service.py` |
| §3 | Remaining limits 1–3 stated to agents | Task 18, 19 | Review of the skill and `domain.md` |
| §4 | Point request and line request; `400 bad_pair_request` | Task 13 | `test_place_http.py` |
| §4 | Point to lines by the pin location path, probing left, right, below; the build's line record | Task 13 | `test_place_http.py`, `test_pair_place_tex.py` |
| §4 | Answer: `ranges` (join, 8, `more`), `page`/`y`/`pdf_build`/`boxes` or `place_error` on `to` and on `from`, `after`/`before` and where an empty side is placed | Task 4, 13 | `test_places.py`, `test_place_http.py` |
| §4 | `level: "none"` and its six reasons | Task 13 | `test_place_http.py` |
| §5 | `pair` on `GET /api/pins` and `/api/pins/{id}`, after `boxes`, before `suggest_state` | Task 10 | `test_pair_field.py` |
| §5 | Only when the `anchor` stands; any status; never stored; no stored number moved | Task 10 | `test_pair_field.py`, `test_saved_pin_reads.py` |
| §5 | Absent when unlinked, unpaired, a region pin, or `none` | Task 10 | `test_pair_field.py` |
| §6 | The question, the base commit, the change after it, removed lines, blank and comment lines | Task 15 | `test_lag_rules.py`, `test_lag_git.py` |
| §6 | The four bundle rows and their words; `가리지 못함`; translation-only edits | Task 15 | `test_lag_rules.py` |
| §6 | GET runs no git; computed by the maintenance run outside the pin lock | Task 16 | `test_pair_maintenance.py` |
| §6 | Watches `HEAD`, the branch file, `packed-refs`; 60 s re-read | Task 16 | `test_pair_maintenance.py` |
| §6 | Once after a change, at most every 15 s while changing | Task 16 | `test_lag_service.py` |
| §6 | Read-only git environment named explicitly in `platform/git.py` | Task 14 | `test_gitrun.py` |
| §6 | Limits: one blame per file, 256 bases, 20 s; `too_much_history`; no partial list | Task 15 | `test_lag_git.py` |
| §6 | `lag_state` and `lag_error` values | Task 15, 16 | `test_lag_service.py`, `test_pair_http.py` |
| §6 | What the list does not say, 1–5, stated to agents | Task 17, 18 | `test_render.py` (guidance paragraph), review of the skill |
| §7 | No pair declared → byte-identical `pins.md` | Task 9 | `test_without_pairs_the_text_is_byte_identical` |
| §7 | Head line, three forms, declared order; an unlinked pair adds only its line | Task 9 | `test_render.py` |
| §7 | Suffixes `짝 자리: 다시 계산 중`, `원문이 앞선 문단: 다시 계산 중`, `… 확인 불가(…)` | Task 9, 17 | `test_render.py` |
| §7 | Guidance clause | Task 9 | `test_render.py` |
| §7 | Marker `번역 짝` and its legend entry, their positions | Task 9 | `test_render.py` |
| §7 | Section order | Task 9, 17 | `test_section_order`, `test_section_order_with_the_list` |
| §7 | `## 번역 짝` rows and their end words | Task 9 | `test_render.py` |
| §7 | `## 원문이 앞선 문단` heading, paragraph, rows, 50 rows, `외 N곳`, ` · 구간` | Task 17 | `test_render.py` |
| §8 | `pair` on `/api/docs` and `/api/meta` (light too); memory only | Task 11, 16 | `test_meta.py`, `test_light_poll_reads.py` |
| §8 | `pair_rev` | Task 8, 16 | `test_service.py`, `test_lag_service.py` |
| §8 | `GET /api/pair`: `pair`, `blocks`, lag fields, rows, paging | Task 11, 16 | `test_pair_http.py` |
| §8 | `READ_PATHS` for the two GETs; `DOCUMENT_OPERATIONS["/api/pair-link"] = "pair-link"` | Task 11, 12, 13 | `test_get_write_guard.py`, `test_access.py` |
| §8 | `doc` rules: first document, `404 unknown_doc`, `400 doc_mismatch` | Task 11, 12 | `test_pair_http.py`, `test_link_http.py` |
| §8 | `file` passes the tree check and must be a file the document reads | Task 13 | `test_place_http.py` (a partial read: `test_a_file_past_the_64_file_limit_answers_none_pair_too_large`) |
| §8 | Error table: `no_pair`, `bad_pair_request`, `file_not_in_doc`, `bad_linked`, `bad_limit`, `bad_offset`, `viewer_only`, `pins_md_not_written`, `pair_state_unreadable`, and the existing point and line codes | Task 11, 12, 13 | The three HTTP test files |
| §8 | An English sentence in `viewer/ui_en.json` for every new code | Task 11, 12, 13 | `src/limn/web/tests/test_errors.py`, `src/limn/viewer/tests/test_i18n.py` |
| §8 | Without pairs, document entries and pin records are unchanged | Task 10, 11 | The two byte-identity tests |
| §9 | Viewer | Not in this plan (`2026-12-18-translation-pair-viewer.md`) | — |
| §10 | The skill section, English and Korean | Task 18 | `npm run format:check`, review |
| §11 | Pure alignment and lag modules; git and `pairs.json` read at the edge; the pin store writes | Task 2, 4, 7, 15 | `tools/check_fitness.py`, `tools/check_boundaries.py` |
| §11 | Every path that draws `pins.md` uses one rule; link read inside the lock; stale results never written | Task 9, 17 | `test_pair_pins_md.py` |
| §11 | No alignment and no git inside the lock | Task 12, 16 | `test_no_alignment_and_no_git_inside_the_pin_lock` |
| §11 | The maintenance run computes before the lock | Task 9, 16 | `test_pair_maintenance.py` |
| §11 | Switching on computes the alignment before the lock | Task 12 | `test_switching_on_writes_places_in_the_same_request` |
| §11 | Two PRs: server and contract, then viewer | This plan is the first | — |
