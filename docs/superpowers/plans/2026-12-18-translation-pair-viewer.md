# Translation pair documents — viewer (PR 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

> **Start condition:** 서버 PR 이 main 에 들어간 뒤 그 위에서 시작한다. Branch from the `origin/main` that holds the server and contract PR (PR 1) and the prerequisite fix for two LaTeX documents in one folder. Task 0 checks both before any code is written.

**Goal:** In the viewer, a paired LaTeX document shows a shared link switch. While the link is on, a user tab switch lands on the paragraph that matches the one being read. A pin card can open its pair place, and a sidebar section lists the paragraphs whose source is ahead of the translation. Unpaired and unlinked instances look and behave as they do today.

**Architecture:**
- All new viewer code lives in the `documents` feature:
  - `rules-pair.ts` (pure decisions and text);
  - `state-pair.ts` (one remembered pair-place answer, the lag rows, a user-interaction counter);
  - `api-pair.ts` (the three requests);
  - `flow-pair.ts` (tab switch, prefetch, pin and row jumps, switch press, re-read on `pair_rev`);
  - `view-pair-switch.ts` and `view-pair-lag.ts`.
- `documents` cannot import `pdf`. Measuring the reading point, placing a page position and flashing boxes go through a new `PairPlaces` seam in `documents/state-seams.ts`. The seam is implemented by a new `pdf/view-pair-place.ts` and registered in `main.ts` before `boot()`.
- `switchDoc` gains an optional `arrive` callback, run right after its first draw. The tab-switch path is a new `switchDocByTab`; every other caller of `switchDoc` is untouched.
- The viewer draws only what the server answers. It never computes pair places or lagging paragraphs.

**Tech Stack:** TypeScript ES modules built into the committed `src/limn/viewer/dist/viewer.js` (`npm run build`); pytest node harnesses (`tests/support/helpers.py` `extract_js_fn`); Playwright browser tests (`tests/support/helpers_browser.py` `BrowserBase`, `MetaPatch`); Lucide icons inlined by `src/limn/viewer/assemble.py` `LUCIDE`.

**Spec:** `docs/superpowers/specs/2026-12-18-translation-pair-documents-design.md`. The viewer is §9; it reads the contract in §2, §4, §5 and §8. The orchestrator recorded the owner's approval in the commit "docs: record the owner's approval of the translation pair design".

### Current authority and state (from the spec, viewer-relevant rows)

| role | path | what holds |
| --- | --- | --- |
| viewer | `docs/handbook/viewer.md` §여러 문서 전환 | Switching must be instant: a cached document draws without waiting. An async answer changes the screen only while the visit that started it is still current. Each document remembers where it was being read. |
| viewer | `docs/handbook/viewer.md` §목록 구획 | The list section rules the lag section follows. |
| contract | `docs/handbook/api.md` §역할 | `viewer` makes no state-changing POST. |
| contract | `docs/handbook/api.md` §줄 핀의 상자 | A pin's `boxes`, and so its `pair`, exist only while its anchor stands. |
| workflow | `docs/handbook/workflow.md` §화면 변경은 PoC를 먼저 보인다 | A four-device-group PoC is shown before `main`. |

### Invariants this plan keeps (spec §지켜야 할 현재 불변식)

- Document keys and a pin's `doc` never change. A pair is named by keys.
- A pin GET never moves stored lines. The viewer shows `pin.pair` only when the server sends it.
- "전환이 즉각적이어야 한다." A cached document draws without waiting for any pair answer.
- An instance with no pair declared answers exactly as today, so the viewer must draw exactly as today.

### Conflicts and unknowns that touch the viewer (spec §충돌·미확인, §미확인과 열린 질문)

- The prerequisite fix for two LaTeX documents in one folder must already be on `main` (Task 0).
- 미확인 5: the reading point, the 250 ms window and prefetch are tuned in the PoC (Task 12). This includes whether the left-column rule on two-column pages matches where the reader was. The values in this plan are the spec's starting values and live in one table (`PAIR_TIMING`, Task 1), so the PoC can change them in one place.

## Global Constraints

**Contract and source of truth**
- The viewer draws only what the server answers. It does not compute pair places, levels or lagging paragraphs, and does not guess a page from a line.
- The spec's contract is literal:
  - field names `pair`, `role`, `linked`, `link_error`, `at`, `by`, `lag_state`, `lag_n`, `pair_rev`;
  - values `source|translation`, `block|group|section|none`, `ready|pending|off|unavailable`, `changed|untranslated|source_removed|unsure`;
  - endpoints `GET /api/pair`, `GET /api/pair-place`, `POST /api/pair-link`.
  - Build test fixtures from the spec's JSON examples, not from guesses.

**Speed, scope and fallbacks**
- Tab switching must not get slower. A cached document's first draw happens in the same task as today, before any pair request answers.
- The same-paragraph rule applies only to user tab switches: `#doc-links`, `#doc-pop`, the navigation sheet's document list, `#doc-select`, Ctrl+PgUp/PgDn and Alt+digit. Pin jumps, hash/address and link-driven switches, revisions, offline and update switches keep calling `switchDoc` unchanged.
- With the link off, or with no pair declared, nothing pair-related appears except the switch (and the switch only on paired documents). Behaviour is byte-for-byte as today.
- Offline (`offlineNow()`): the switch and every `짝 자리 보기` cannot be pressed; tab switches go to the remembered spot.

**Roles and copy**
- The roles `owner`, `editor` and `agent` can change the switch. For `viewer` it is shown but cannot be pressed (`isViewer()`).
- Copy:
  - Korean is canonical; each string has an English entry in `src/limn/viewer/ui_en.json` (`tests/test_i18n.py`).
  - Use §9's words exactly: `짝 자리 보기`, `원문 바뀜`, `번역 없음`, `원문에서 지워짐`, `가리지 못함`. §9's `구간(절)` names the two levels, so the arrival note says `구간` for `group` and `절` for `section` (Task 0 Step 3 #8).
  - Every other string is the one listed in Task 0 Step 3. The owner reads them on the rendered PoC (Task 12), and a change is applied in Task 13.

**Design**
- No one-sided accent line on a rounded container.
- No arrows beside link or button text.
- No production notes on screen.
- Use existing tokens, `.sel`/`.flash`, `.lsec`/`.sec-head`/`.sec-tg`, `.btn-sm`, `.badge`, `lineNote`. Add no new colour.
- On and off must read through icon and name, not colour alone.

**Code rules**
- Names are whole words (`tools/viewer-names.json`, ESLint `limn/plain-names`). Comments carry no history (`limn/no-history-comment`).
- New modules follow `tools/check_viewer_boundaries.mjs`: documents may import only layout, app and platform. The pdf side is reached only through the seam.
- Every changed `index.html` id needs `uv run python tools/page_elements.py`, committed with `types/page.d.ts`.
- New icons go through the vendor procedure in `src/limn/vendor/lucide/README.md`, at the pinned `lucide-static@1.47.0`.

**Language, commits and privacy**
- Code, comments and commit messages are in English. The Handbook is in Korean, present tense, with no dates or before/after numbers. Update `README.md` and `README.ko.md` together.
- Every commit: `git commit -s`, with the message ending in `I agree to the Limn CLA (CLA.md).` Do not hand-write `Signed-off-by`.
- No real emails, home paths, host names or org names in tracked files. Fixtures use `alice@example.com`.
- Out of scope: side pane changes beyond Task 9b, a per-pin language choice, and any server, API, `pins.md`, instance-script or skill change. Server reason sentences in `ui_en.json` belong to PR 1; this plan adds only viewer strings.

## Review Focus

1. **The user returns to the document they left while the answer is still in flight** (A → B → A inside 250 ms). The late answer must not move A. The test `PairSwitch.test_a_late_answer_after_leaving_and_coming_back_is_dropped` belongs to Task 7.
2. **A rebuild finishes between the request and the answer.** The answer's `to.pdf_build` differs from the arrival's `META.pages_build`, so it is dropped and the view stays at the remembered spot. Test: `PairSwitch.test_an_answer_for_another_build_is_dropped` (Task 7).
3. **The arrival flash must not become a selection.** Its `div.sel` boxes must not be picked up by the composer, by select mode or by "save", and must be gone after the animation or on the next pointer press. Test: `PairPlace.test_arrival_boxes_are_not_a_selection` (Task 6).
4. **The shown document has no PDF build**, either because it is drawn from source or has never built (`META.pages_build` empty). No point request is sent and the tab switch behaves exactly as today. Test: `PairSwitch.test_no_build_sends_no_point_request` (Task 7).
5. **The link is switched off elsewhere while this tab holds a remembered answer.** The next light poll's new `pair_rev` drops the remembered answer, and the following tab switch makes no pair request. Test: `PairPoll.test_a_new_pair_rev_forgets_the_remembered_answer` (Task 4).
6. **The side pane button moves only the side pane.** It never changes `DOC`, `META`, the main pane's scroll or its kept view, and an answer that arrives after the side pane's visit moved on (another document chosen, closed, a redraw for a new build) changes nothing. Test: `PairSide.test_a_late_answer_after_the_side_document_changed_is_dropped` (Task 9b).

## Changes after side by side (#604) landed

Side by side (ADR-0066, `docs/handbook/viewer.md` §나란히 보기) reached `main` before this plan started. Its last bullet, 「번역 짝과의 이음매」, says the side pane takes any two documents and calls no pair API, and that the pair feature adds choosing the partner as the first side document and moving the side pane to the pair place by calling the side pane's chooser (`chooseSideDoc`) and spot placement (`placePageSpot`, `placeLineSpot`). This section changes the plan to fit it. Where it and a task below disagree, this section wins.

1. **Start gate (Task 0) is met.** `origin/main` 559eb282 holds the server and contract (#605), the lag list (#607) and the fix for two LaTeX documents in one folder (ADR-0065). Step 2's three facts hold on that commit:
   - (a) a line request's `from.page`, `from.y`, `from.pdf_build` and `from.boxes`: the real-server kit `verify_pair.sh` checks them (its "from.page, from.y and from.pdf_build come with a line request" and "from.boxes comes with a line request");
   - (b) an empty side's `to.page`, `to.y`, `to.pdf_build` at its `after`/`before` line with `to.boxes: []`: `limn/pins/pairing/place_answer.py` `side_wire`;
   - (c) the light meta's `docs[].pair`: `limn/documents/tests/test_meta.py::test_the_light_meta_carries_pair_too`.
   Answers may also carry `partial: true` (a document read only to the file limit). The viewer ignores it; type it as optional.
2. **Line numbers in the tasks predate #604.** `main.ts`, `documents/view-tabs.ts`, `documents/flow-switch.ts`, `app/rules-tables.ts`, `index.html`, `ui_en.json` and `viewer.md` changed. Find each place by its name (function, `case`, id), not by the line given. `switchDoc` now answers `Promise<boolean>` (whether the switch happened; `split/flow.ts swapPanes` reads it). Keep that answer when adding `arrive`.
3. **The pair code stays out of the side pane's files except for Task 9b.** The side pane's spot keys (`splitDocView`), its visit counter (`SPLIT.visit`) and its elements (`.sp-pg`, no ids) are its own. Tasks 4–9 do not touch `js/split/`. The documents feature still cannot import `split`. The side pane reaches the pair facts through `documents` (allowed: split → documents, split → pdf).
4. **New Task 9b (below, after Task 9): the side pane and the pair.** It adds two things:
   - when the side pane opens without a named document and the main document has a linked partner, the partner is the first side document (before `pinPrefs.splitDoc` and the next document);
   - a side pane head button, `짝 자리로`, shown while the side document is the main document's linked partner. It moves the side pane, and only the side pane, to the pair place of the main pane's reading point.
   The spec of side by side (§10, 번역 짝과의 이음매) left three options open for this: (a) one button in the side pane head, (b) the side pane follows every scroll of the main pane, (c) nothing. This plan builds (a), the option that spec recommends: (b) is the scroll coupling that spec rules out, and it would jump on group answers. The owner sees (a) on the PoC (Task 12, area 5) and can choose (c).
5. **Commits.** Write the message to a file ending in the two lines `Signed-off-by: Wonjun Choi <99017069+wonjun-lab@users.noreply.github.com>` and `I agree to the Limn CLA (CLA.md).`, and run `git commit -F <file>` without `-s` (with `-s` the sign-off appears twice). This replaces the commit rule under Global Constraints. `git add <path>` runs alone; never `git add -A` or `git add .`.
6. **Review.** The independent review of Task 11 Step 2 runs Codex with the model `gpt-6.3-astra`. Re-reviews cover only the changed lines.
7. **Handbook.** Task 10 also rewrites §여러 문서 전환's paragraph **번역 짝** (it says the viewer does not use the pair values; after this change it does) and §나란히 보기's bullet **번역 짝과의 이음매**, both in the present tense.

---

### Task 0: Start gate — STOP until the facts below are on `main`

**Files:** none (orchestrator task). Every later task waits on this one.

- [ ] **Step 1: Check `main`.** Run `git log --oneline origin/main` and look for:
  - the merged server PR, which adds `GET /api/pair`, `GET /api/pair-place`, `POST /api/pair-link`, the document entry `pair` and the pin `pair`;
  - the prerequisite fix for two LaTeX documents in one folder.

  Expected: both are present. If not, STOP.
- [ ] **Step 2: Check the server answers the viewer depends on.** Start a temporary instance on a temporary folder and port (not 18391) with a declared pair, call each endpoint once, and take the instance down. The checks:
  - (a) A **line** request to `/api/pair-place` answers `from.page`, `from.y`, `from.pdf_build` and `from.boxes`, or `from.place_error`. Task 9's row press "goes to the source paragraph" needs them, and the viewer has no other line-to-page route.
  - (b) When `to.ranges` is empty, `to.page`, `to.y` and `to.pdf_build` describe the `after` (else `before`) line and `to.boxes` is empty.
  - (c) A light `GET /api/meta?light=1` carries `docs[].pair`.

  The spec says (a) and (b) in §4 (recorded under §승인 기록, 승인 뒤 보충 3 and 4), and the server plan tests them in its Task 13. If any check fails: STOP. Record it under 열린 질문 and do not guess in the viewer.
- [ ] **Step 3: Take the copy §9 leaves open from this list.** The implementation uses these strings as they are. They are not asked in a text dialog: the owner reads them on the rendered PoC (Task 12), and a change is applied in Task 13. Items 1–4 and 7 come from the spec §7 strings.
  1. Switch name and state names:
     - candidates `연결 켜짐` / `연결 꺼짐`;
     - aria-label `번역 짝 연결`.
  2. Switch tip saying who and when:
     - candidate `{name}님이 {at}에 켰습니다` / `…껐습니다`;
     - with no `by`: `처음부터 켜져 있습니다`;
     - `link_error: damaged|unreadable`: `연결 꺼짐(연결 상태 파일을 읽지 못함)`;
     - viewer role: append `· 보기 권한은 바꿀 수 없습니다`.
  3. `level: none` notes per `reason`:
     - `unlinked` → `연결이 꺼져 있어 기억한 자리로 왔습니다`;
     - `pdf_build_gone` → `빌드가 바뀌어 짝 자리를 찾지 못했습니다`;
     - `no_text_here` → `이 자리에서 본문 줄을 찾지 못했습니다`;
     - `no_source_here` → `이 자리의 원고 줄을 찾지 못했습니다`;
     - `source_unreadable` → `원고 파일을 읽지 못했습니다`;
     - `pair_too_large` → `원고가 커서 짝을 맞추지 못했습니다`.
  4. `to.place_error` notes:
     - `no_build` → `짝 문서에 빌드가 없어 기억한 자리로 왔습니다`;
     - `not_in_build` → `짝 자리가 빌드에 없어 기억한 자리로 왔습니다`.

     `from.place_error` notes, for a list row that goes to its own document (Task 9):
     - `no_build` → `빌드가 없어 기억한 자리로 왔습니다`;
     - `not_in_build` → `그 자리가 빌드에 없어 기억한 자리로 왔습니다`.
  5. Lag section head: candidate `원문이 앞선 문단`, with `계산 중` for pending and `확인 불가({까닭})` for unavailable, using these reasons:
     - `no_git` → `git 저장소가 아님`;
     - `git_failed` → `git 이력을 읽지 못함`;
     - `timeout` → `시간 초과`;
     - `too_much_history` → `이력이 너무 김`;
     - `pair_too_large` → `원고가 너무 큼`.
  6. Lag row date: `since.at` shown as `YYYY-MM-DD`. When `since` is null: `커밋 전`.
  7. Paging control: `더 읽기`.
  8. §9's `구간(절)` names the two levels. One string per level: `짝 문단을 가리지 못해 구간 첫머리로 왔습니다` for `group` and `짝 문단을 가리지 못해 절 첫머리로 왔습니다` for `section`.
  9. **Switch placement on desktop.** §9 leaves the place to the PoC and names two candidates: between the two pair links, or in the tool group of the right panel. The two links need not be adjacent in `DOCS` order, and may be folded into `[+N ▾]`, the name chooser or the icon chooser (§문서 링크가 넘칠 때). Build candidate A as below. The PoC shows it beside candidate B (Task 12), and the owner picks there:
     - links adjacent and both shown: between them;
     - otherwise: right after the source link;
     - links folded: a row at the top of `#doc-pop-list`.
  - Expected: Tasks 5, 7 and 9 use these strings and candidate A.

---

### Task 1: Contract types and closed tables

**Files:**
- Modify: `src/limn/viewer/types/api.d.ts`:
  - `Pin`: add `pair?: PinPair` after `boxes` at line 83;
  - `DocEntry` (line 258): add `pair?: PairFacts`;
  - `ApiAnswers` (820–855);
  - `ApiRefusals` (859–870).
- Modify: `src/limn/viewer/js/app/rules-tables.ts`, adding frozen tables `PAIR_ROLE`, `PAIR_LEVEL`, `LAG_STATE`, `LAG_WHY`, `PAIR_TIMING`.
- Modify: `docs/handbook/viewer.md` §닫힌 값 표 (one row per new table).
- Test: `src/limn/viewer/tests/test_viewer_types.py`:
  - `DeclaredViewShapes` gets the `DocEntry.pair` keys;
  - `DeclaredPinShapes`: add `pair` to `PIN_FROM_HANDLER` if the contract snapshots do not show it;
  - `DeclaredEndpointAnswers` gets flows for the three endpoints.

**Interfaces — Produces:**
- `PairRange {file: string; lo: number; hi: number}`, `PairLine {file: string; line: number}`.
- `PairFacts {doc; role: 'source'|'translation'; linked: boolean; link_error?: 'damaged'|'unreadable'; at?: string; by?: {login: string; name: string}; lag_state: 'ready'|'pending'|'off'|'unavailable'; lag_n: number|null; pair_rev: string}`.
- `PinPair {doc; ranges: PairRange[]; level: 'block'|'group'|'section'; how: string; after?: PairLine; before?: PairLine; more?: true}`.
- `PairPlaceAnswer`:
  - `{pair; linked; level: 'block'|'group'|'section'|'none'; how?; reason?: 'unlinked'|'pdf_build_gone'|'no_text_here'|'no_source_here'|'source_unreadable'|'pair_too_large'}`;
  - `from?: {ranges; page?; y?; pdf_build?; boxes?: MarkPiece[]; place_error?: 'no_build'|'not_in_build'}`;
  - `to?: {ranges; page?; y?; pdf_build?; boxes?: MarkPiece[]; place_error?: 'no_build'|'not_in_build'; after?; before?; more?}`.
- `LagRow {why; level; source: {ranges; head?; after?; before?}; translation: {ranges; after?; before?}; since: {commit: string; at: string} | null}`.
- `PairAnswer {pair: PairFacts; blocks: {block; group; section}; lag_state; lag_n; lag_error: string|null; lag: LagRow[]; offset: number; next_offset: number|null}`.
- `ApiAnswers` entries:
  - `'GET /api/pair': PairAnswer`;
  - `'GET /api/pair-place': PairPlaceAnswer`;
  - `'POST /api/pair-link': PairFacts`.
- `ApiRefusals['POST /api/pair-link']`: `{403: ErrorBody; 500: ErrorBody; 503: ErrorBody}`.
- `PAIR_TIMING = Object.freeze({ waitMs: 250, pointDepth: 1 / 3 })`.

Steps:
- [ ] **Step 1: Write the failing tests** in `test_viewer_types.py`:
  - `test_doc_entry_pair_keys_match_the_handler`: a pair-declared fixture's `/api/docs` entry keys equal the `PairFacts` keys;
  - `test_pair_endpoints_are_exercised`: the three keys are no longer in `ENDPOINT_UNSEEN`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_types.py`. Expected: FAIL, the types are missing.
- [ ] **Step 3: Declare the types and tables.** Tables follow the `Object.freeze` pattern in `app/rules-tables.ts`, with one viewer.md row each.
- [ ] **Step 4: Run** the same test and `npm run typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: declare the translation pair answers and their closed values`.

---

### Task 2: Pure pair rules

**Files:**
- Create: `src/limn/viewer/js/documents/rules-pair.ts`. Rules role: it imports only documents rules, app rules tables and platform.
- Test: `src/limn/viewer/tests/test_viewer_pair_rules.py` (new; node harness via `extract_js_fn`).

**Interfaces — Produces:**
- `partnerOf(entry: DocEntry | null): string | null`: `entry.pair.doc` when the entry has a pair, else `null`.
- `linkedPartner(entry: DocEntry | null): string | null`: the partner only when `pair.linked` is true.
- `pointKey(point: {page: number; x: number; y: number}, build: string, pairRev: string): string`: rounds `x` and `y` to 3 decimals.
- `landingHolds(asked: AskedPlace, now: AskedPlace, answer: PairPlaceAnswer, elapsedMs: number): boolean`. `AskedPlace` is `{seq: number; navigation: number; touches: number; build: string; linked: boolean}`. True only when all hold:
  - `elapsedMs <= PAIR_TIMING.waitMs`;
  - `seq`, `navigation` and `touches` are unchanged;
  - `now.build === answer.to?.pdf_build`;
  - `now.linked`;
  - `answer.level !== 'none'`;
  - no `to.place_error`.
- `arrivalNote(answer: PairPlaceAnswer): string | null`:
  - `null` for `block`;
  - the Task 0 #8 strings for `group`/`section`;
  - the Task 0 #3 note by `reason` for `none`;
  - the Task 0 #4 note by `place_error`.

  Every string goes through `translate`.
- `lagWhyText(why)` gives `원문 바뀜`, `번역 없음`, `원문에서 지워짐` or `가리지 못함`.
- `lagDate(since)` gives `YYYY-MM-DD` or the Task 0 #6 string.
- `lagHead(facts: PairFacts, error: string | null): {count: number | null; say: string | null}`.
- `switchTip(facts: PairFacts, viewer: boolean): string` (Task 0 #2).
- `sectionShown(facts: PairFacts | null): boolean`. Shown when:
  - `linked` and `lag_state` is `pending` or `unavailable`; or
  - `linked`, `lag_state` is `ready` and `lag_n` > 0.

  Otherwise false.

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_landing_holds_only_inside_the_window`: 250 → true, 251 → false;
  - `test_landing_fails_on_any_moved_visit`: a `seq`, `navigation` or `touches` change each give false;
  - `test_landing_fails_on_another_build`;
  - `test_landing_fails_when_unlinked_or_none`;
  - `test_arrival_note_per_level_and_reason`: all six reasons and both place errors map to the Task 0 copy;
  - `test_lag_texts`: the four `why` values, plus `since: null`;
  - `test_section_shown`:
    - off → false;
    - ready with 0 rows → false;
    - ready with 3 rows → true;
    - pending → true;
    - unavailable → true;
  - `test_point_key_rounds_to_three_places`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_pair_rules.py`. Expected: FAIL.
- [ ] **Step 3: Implement** `rules-pair.ts`. Add every new Korean string to `ui_en.json`.
- [ ] **Step 4: Run** the same test, `uv run pytest -q src/limn/viewer/tests/test_i18n.py` and `npm run typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: add the pure rules for pair places and the lag list`.

---

### Task 3: Pair state and requests

**Files:**
- Create: `src/limn/viewer/js/documents/state-pair.ts` (state role).
- Create: `src/limn/viewer/js/documents/api-pair.ts` (api role).
- Test: `src/limn/viewer/tests/test_viewer_pair_rules.py` (class `PairState`).

**Interfaces — Produces:**
- `state-pair.ts`:
  - `PAIR_MEMO: {key: string; doc: string; answer: PairPlaceAnswer} | null`, with `rememberPlace(key, doc, answer)` and `forgetPlace()`;
  - `PAIR_TOUCHES: number`, with `touchPair()`, which adds 1;
  - `LAG: {doc: string; rows: LagRow[]; next: number | null; error: string | null; open: boolean}`, with `setLag(...)`. `open` defaults to true and is kept in memory only, like `#sec-queue`'s `OFFUI.open`.
- `api-pair.ts`:
  - `askPlaceAtPoint(doc, point, build, signal?)` calls `GET /api/pair-place?doc&page&x&y&pdf_build`;
  - `askPlaceOfLines(doc, range: PairRange)` calls `?doc&file&lo&hi`;
  - `readPair(doc, offset)` calls `GET /api/pair?doc&offset&limit=200`;
  - `setLink(doc, linked)` calls `POST /api/pair-link` with `expect: [403, 500, 503]`.

  All four use `api()` from `platform/api.ts`. The query is built with `withDocQuery` semantics: the doc goes in `query`.

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_remember_place_keeps_one_answer`: a second remember replaces the first;
  - `test_touch_pair_counts`;
  - `test_set_link_expects_the_named_refusals`: a stubbed `api` receives `expect` containing 403, 500 and 503.
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** both modules. Setters follow the ADR-0042 D1 pattern ("for another module that changes it").
- [ ] **Step 4: Run** the tests, `npm run typecheck` and `node tools/check_viewer_boundaries.mjs` (it is part of `npm test`; run it alone here). Expected: PASS.
- [ ] **Step 5: Commit** `viewer: keep one pair-place answer and the lag rows, and add the pair requests`.

---

### Task 4: Read `pair` from document entries and re-read on `pair_rev`

**Files:**
- Modify: `src/limn/viewer/js/documents/flow-polling.ts`:
  - `noteOtherDocs(list)` also copies `pair` into each `docInfo(key)` and returns `true` when any entry's `pair_rev` differs from the one held;
  - `pollLightOnce`: `needsPins ||= noteOtherDocs(meta.docs) === true`;
  - on a moved `pair_rev`: `forgetPlace()`, and call `refreshPair()`.
- Create: `src/limn/viewer/js/documents/flow-pair.ts` with `refreshPair(): void`. In this task it is empty; Tasks 5 and 9 fill it with the switch and lag redraws.
- Modify: wherever the full `GET /api/docs`/`/api/meta` answer replaces `DOCS`. Find it with `grep -n "DOCS =" src/limn/viewer/js -r`; it keeps `pair` as it comes.
- Test: `src/limn/viewer/tests/test_viewer_documents_seams.py`, and a new `test_viewer_pair.py` class `PairPoll` (browser).

**Harness lists to update:**
- `test_viewer_documents_seams.py:256` and `:580`, and `test_viewer_async_visits.py:54` and `:103`, stub `noteOtherDocs(){}`. That stub returns `undefined`, so the `=== true` check leaves them as they are. Do not change them.
- If `noteOtherDocs` starts calling `forgetPlace` or `refreshPair`, any harness that extracts `noteOtherDocs` itself must also stub those two. Check with `grep -rn 'extract_js_fn("noteOtherDocs")' src/limn tests`.

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_a_moved_pair_rev_reloads_the_pins`: node harness on `pollLightOnce` with a `noteOtherDocs` stub that returns true; `documentPins().load` is called once even though `pins_rev` and `src_sig` are unchanged;
  - `PairPoll.test_a_new_pair_rev_forgets_the_remembered_answer` (Review Focus 5);
  - `PairPoll.test_an_unpaired_instance_sends_no_pair_request`: a browser test on the plain fixture records every request for 5 s; none goes to `/api/pair*`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_documents_seams.py src/limn/viewer/tests/test_viewer_pair.py -k "pair_rev or Poll"`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command, plus `uv run pytest -q src/limn/viewer/tests/test_viewer_async_visits.py`. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: read each document's pair facts and re-read the pins when they move`.

**Fixture for this and later browser tasks:** create `tests/support/helpers_pair.py` with:
- `PairDocsBase(BrowserBase)`: two LaTeX documents `ms` and `en`, each with a one-page `put_pdf_build`, reusing `ManyDocsBase` and `put_pdf_build` from `test_viewer_doc_overflow.py` and `startup_documents.make_docs` from `helpers_figure`;
- `MetaPatch` adding `pair` to both entries.

Route handlers answer `/api/pair*` with canned JSON copied from spec §4 and §8. A held-route helper `hold(route_glob)` returns a function that fulfils the route later, for the 250 ms tests. Commit the helper with this task.

---

### Task 5: The link switch (copy and placement: Task 0 Step 3 #1, #2 and #9)

**Files:**
- Create: `src/limn/viewer/js/documents/view-pair-switch.ts`, with `drawPairSwitch()`, which places or removes the switch in:
  - `#doc-links`;
  - `#doc-pop-list` (folded links);
  - `#ns-docs-list` (phone move sheet).
- Modify: `src/limn/viewer/js/documents/flow-pair.ts` (created in Task 4), adding:
  - `pressPairSwitch(doc)`: calls `setLink`, redraws from the answer, and says why on a 403, 500 or 503 via `lineNote`;
  - `refreshPair()`: redraws the switch and the lag section.
- Modify: `src/limn/viewer/js/documents/view-tabs.ts`, calling `drawPairSwitch()` at the end of the doc-link, doc-pop and nav-sheet draws (lines near 144, 390, 579).
- Modify: `src/limn/viewer/js/main.ts`, adding a `case 'pair-link'` to the `data-act` switch.
- Modify: `src/limn/viewer/assemble.py` `LUCIDE`: add `link` and `unlink` from `lucide-static@1.47.0`, following `src/limn/vendor/lucide/README.md`, and add a row to its "Icons in use" table.
- Modify: `src/limn/viewer/ui_en.json`.
- Test: `src/limn/viewer/tests/test_viewer_pair.py`, class `PairSwitch`.

**Element (new):** `<button class="btn-sm tg" data-act="pair-link" aria-pressed="true|false">`, holding:
- the `link` or `unlink` icon;
- the state name;
- a `data-tip` from `switchTip()`.

It uses the existing `.btn-sm.tg` toggle; no new CSS. Disabled (`aria-disabled="true"`, inert to clicks) for the viewer role and while `offlineNow()`.

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_switch_shows_only_on_paired_documents`: present for `ms` and `en`; absent on a third, unpaired document and on the plain fixture;
  - `test_state_reads_by_icon_and_name`: `aria-pressed`, the icon name and the visible text all change together;
  - `test_tip_says_who_and_when`: it holds `Alice Kim` and the `at` text;
  - `test_viewer_role_cannot_press`: a click sends no POST;
  - `test_offline_cannot_press`;
  - `test_unreadable_state_file_says_why`: `link_error: "unreadable"`;
  - `test_a_503_says_why_and_keeps_the_state`;
  - `test_a_change_elsewhere_shows_at_the_next_poll`: the light meta's `pair_rev` and `linked` flip, and the switch follows within one poll;
  - `test_phone_switch_is_in_the_move_sheet_document_list`: 390×844.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py -k PairSwitch`. Expected: FAIL.
- [ ] **Step 3: Implement.** Add the icons through the vendor procedure.
- [ ] **Step 4: Run** the same command, `npm run build`, `npm run build:check`, `uv run pytest -q src/limn/viewer/tests/test_i18n.py src/limn/viewer/tests/test_viewer_doc_overflow.py` (the switch must not break the docFit ladder) and `npm run typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: show the translation pair link switch`.

---

### Task 6: Seam for placing and flashing a pair place

**Files:**
- Modify: `src/limn/viewer/js/documents/state-seams.ts`, adding `interface PairPlaces` with `setPairPlaces`/`pairPlaces`. Like the other seams, `pairPlaces()` throws before registration.
- Create: `src/limn/viewer/js/pdf/view-pair-place.ts`, which implements the seam.
- Modify: `src/limn/viewer/js/main.ts`, calling `setPairPlaces({...})` beside `setPageSurface` (line 344) before `boot()`.
- Test:
  - `src/limn/viewer/tests/test_viewer_documents_seams.py`: the seam throws before registration;
  - `test_viewer_pair.py`, class `PairPlace`.

**Interfaces — Produces (`PairPlaces`):**
- `readingPoint(): ReadingPoint | null`.
  - `ReadingPoint` is `{page: number; x: number; y: number; depth: number; pageHeight: number}`.
  - The point is the horizontal centre of `popoverFreeArea()` (`pdf/view-area.ts`), `PAIR_TIMING.pointDepth` down from its top, converted to page fractions on the page element under it.
  - `depth` is that point's distance in px from the pane top; `pageHeight` is the page's px height.
  - Returns `null` when no page is under the point, or when `META.pages_build` is empty.
- `placeAt(page: number, y: number, depth: number): void` scrolls so that `y` on `page` sits `depth` px below the pane top. It uses the same scroll path as `pdf/view-page-jump.ts` `arrivePage`/`spotTop`.
- `flashBoxes(boxes: MarkPiece[]): void`.
  - Adds one `div.sel.flash` per piece, positioned like `pdf/input-selection.ts` `newBox`, marked with `data-pair-flash`.
  - It forces the reflow the same way `pdf/view-figure.ts` `showElementBox` does.
  - It removes the boxes on `animationend` and on the next `pointerdown`.
  - No new CSS: `.sel.flash` and `@keyframes flash` exist in `css/components.css:121–125`.

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_reading_point_is_centre_and_a_third_down`: 1440×900, one page; `x ≈ 0.5`, and `y` matches the fraction at a third of the free area;
  - `test_place_at_puts_y_at_depth` (±2 px);
  - `test_flash_boxes_come_and_go`: present right after the call; none after 1.5 s;
  - `test_arrival_boxes_are_not_a_selection` (Review Focus 3): after `flashBoxes`, the composer has no pick, select mode treats no `.sel` as the current selection, and a pointerdown on the page removes them;
  - `test_seam_throws_before_registration`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py -k PairPlace src/limn/viewer/tests/test_viewer_documents_seams.py`. Expected: FAIL.
- [ ] **Step 3: Implement.** If the selection code finds `.sel` elements without a scope, exclude `[data-pair-flash]` at those queries: `grep -n "'.sel" src/limn/viewer/js -r`.
- [ ] **Step 4: Run** the same command, `npm run build:check` and `npm run typecheck`. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: add the seam that places and flashes a pair place`.

---

### Task 7: Same-paragraph tab switch (note copy: Task 0 Step 3 #3, #4 and #8)

**Files:**
- Modify: `src/limn/viewer/js/documents/flow-switch.ts`:
  - `switchDoc(doc: string, arrive?: () => void)` calls `arrive()` right after `showDoc(...)`, on both the cached and the uncached path, and only while `SWITCHSEQ` is still the switch's own.
  - Move `cycleDoc` to `flow-pair.ts`, keeping its export name so `main.ts:1141` keeps working, and make it call `switchDocByTab`.
- Modify: `src/limn/viewer/js/documents/flow-pair.ts`:
  - `switchDocByTab(doc: string): Promise<void>`;
  - prefetch listeners;
  - interaction listeners.
- Modify: `src/limn/viewer/js/documents/state-seams.ts` `DocumentNavigation` (266–278): add `openTab(doc): Promise<void>`. `main.ts:399` registers `{ open: switchDoc, openTab: switchDocByTab }`.
- Modify: the tab callers:
  - `main.ts:757–766` (`case 'doc'`);
  - `main.ts:1039` (`#doc-select`);
  - `main.ts:1150` (Alt+digit);
  - `view-tabs.ts:508` (Alt+digit in `#doc-pop`), which uses `documentNavigation().openTab`.

  No other caller changes.
- Test: `test_viewer_pair.py`, class `PairSwitch`; `src/limn/viewer/tests/test_viewer.py:543–570`.

**Behaviour of `switchDocByTab(doc)`:**
1. If `linkedPartner(docInfo(DOC)) !== doc`, if offline, or if `readingPoint()` is null: `return switchDoc(doc)`, exactly as today.
2. Read the point. Build `key = pointKey(point, META.pages_build, pair_rev)`.
3. **Memo hit** (`PAIR_MEMO?.key === key && PAIR_MEMO.doc === doc`, and the answer is not `none` and has no `place_error`): call `switchDoc(doc, arrive)`. `arrive` does `placeAt(to.page, to.y, offset)`, then `flashBoxes(to.boxes)`, then `arrivalNote` through `lineNote`. The first draw is the pair place.
4. **Miss:** capture `asked = {seq, navigation, touches, build, linked}` after `switchDoc` has drawn the remembered spot. Ask `askPlaceAtPoint`. On the answer, apply only if `landingHolds(asked, now, answer, elapsed)`; otherwise drop it silently. A `none` answer, or a `place_error` that arrives inside the window, keeps the spot and shows `arrivalNote`.
5. `offset = depth + (from.y − point.y) × pageHeight` when `from.page === point.page` and `from.pdf_build` is the build the point was read on, else `depth`.

**Prefetch:** `pointerenter` and `focusin` on `#doc-links`, `#doc-pop-list` and `#ns-docs-list` controls whose `data-doc` is the linked partner call `askPlaceAtPoint` once per key and `rememberPlace`.

**Interactions:** capture-phase `wheel`, `pointerdown`, `touchstart` and `keydown` on `document` call `touchPair()`. Programmatic scrolls do not count.

**Harness lists to update:**
- `test_viewer.py:543–570`, `test_doc_menu_closes_even_when_switch_doc_is_synchronous_and_cached`, runs `js_case_block("doc")` with a stub `switchDoc(k)`. Rename the stub to `switchDocByTab(k)`, or define both.
- `test_viewer_cross_doc_actions.py:61` and `test_viewer_document_visit.py` extract `switchDoc`. `arrive` is a parameter, not a new free name, so these lists stay as they are. If `switchDoc` gains any new free name, add it to both.
- `test_viewer.py:2799` stubs `switchDoc` for `jumpPin`; it does not change.

Steps:
- [ ] **Step 1: Write the failing tests** (browser; `PairDocsBase` with the held route):
  - `test_a_cached_document_draws_before_any_pair_answer`: hold the pair-place route; the arrival pages are visible before it is fulfilled;
  - `test_an_answer_inside_250ms_moves_to_the_pair_place_and_flashes`: `to.y` sits at the expected depth ±2 px, and `.sel.flash[data-pair-flash]` is present;
  - `test_an_answer_after_250ms_is_dropped`: fulfil after 400 ms; the scroll is unchanged;
  - `test_a_late_answer_after_leaving_and_coming_back_is_dropped` (Review Focus 1);
  - `test_an_answer_for_another_build_is_dropped` (Review Focus 2);
  - `test_a_scroll_in_between_drops_the_answer`: a wheel event before fulfil;
  - `test_a_hovered_link_makes_the_first_draw_the_pair_place`: hover `#doc-links [data-doc=en]`, wait for the answer, click; a counted request log shows no second pair-place request, and the first painted scroll is the pair place;
  - `test_group_level_says_it_came_to_the_start`: the status line holds the Task 0 #8 text;
  - `test_none_stays_and_says_why`;
  - `test_ctrl_pgdn_and_alt_digit_use_the_pair_place`;
  - `test_a_pin_jump_does_not_ask_for_a_pair_place`: `jumpPin` into `en` sends no pair-place request;
  - `test_link_off_switches_as_today`;
  - `test_no_build_sends_no_point_request` (Review Focus 4);
  - `test_offline_goes_to_the_remembered_spot`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py -k PairSwitch`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command, then `uv run pytest -q src/limn/viewer/tests/test_viewer.py -k doc_menu src/limn/viewer/tests/test_viewer_cross_doc_actions.py src/limn/viewer/tests/test_viewer_document_visit.py src/limn/viewer/tests/test_viewer_doc_overflow.py src/limn/viewer/tests/test_viewer_async_visits.py`, and `npm run build:check`. Expected: PASS.
- [ ] **Step 5: Measure that switching is no slower.** Run `uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py -k first_draw_timing`. That test (`test_first_draw_timing_is_unchanged`) runs a paired and an unpaired cached switch on the same fixture and checks that the time from click to the first painted page is within 1 frame (≤ 17 ms) of the unpaired case.
- [ ] **Step 6: Commit** `viewer: a tab switch between linked pair documents lands on the same paragraph`.

---

### Task 8: `짝 자리 보기` on the pin card

**Files:**
- Modify: `src/limn/viewer/js/pins/view-card-parts.ts`: new `pairPress(pin: Pin): {doc: string; disabled: boolean} | null`. It answers `null` without `pin.pair`, and sets `disabled` while `offlineNow()`. Export it.
- Modify: `src/limn/viewer/js/pins/view-cards.ts`:
  - `card(pin)` (line 63) computes `pairPress(pin)` and passes it on;
  - `cardActs(claimed, compact, canDrop, verdict, pair)` (line 267) adds a `<button class="btn-sm" data-act="pair-place" data-id>` labelled `짝 자리 보기`. In the wide order it goes after `view`; in the compact order it goes before `close`.
  - The review card's acts row (line 249) gets the same button.
  - The done archive rows (`doneCard`, 354) do not.
- Modify: `src/limn/viewer/js/documents/flow-pair.ts`, adding `showPairPlace(doc: string, range: PairRange, partner: string)`:
  1. ask `askPlaceOfLines`;
  2. then `switchDoc(partner, arrive)`, where `arrive` places and flashes `to`;
  3. on `none` or `place_error`, switch anyway and say why.

  The button carries `aria-busy` while the request is in flight.
- Modify: `src/limn/viewer/js/main.ts`, adding `case 'pair-place'`.
- Test: `src/limn/viewer/tests/test_viewer.py`, and `test_viewer_pair.py` class `PairCard`.

**Harness lists to update** (the memory note `viewer-node-harness-extract-lists`):
- `test_viewer.py` ~1335–1370 (open card) and ~4880–4905 (review card): add `extract_js_fn("pairPress")` before `extract_js_fn("card")`, and add `function offlineNow(){return false;}` to their stub block.
- `test_viewer.py:1612` concatenates `js_fn_body("card") + extract_js_fn("cardActs")`. Update its assertions for the new `pair` argument.
- `test_viewer.py:831`, `:2049`, `:3345`, `:4062`, `:4141`, `:4811`, `:5033`, `:5281`, `:5333`, `:5667` and `test_viewer_source.py:221` only read `card`'s source. Recheck them, but their assertions should not change.
- `marks()`/`pinPieces` (`test_viewer.py:3343`, `:3426`; `test_viewer_composer_pins_seams.py:269`; `test_viewer_mark_boxes.py:75`) do not change, because this task adds nothing to `marks()`. If an implementation does, add the helper to all four.

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_card_has_pair_button_only_with_pair`;
  - `test_card_pair_button_order_wide_and_compact`;
  - `test_review_card_has_pair_button`;
  - `test_done_row_has_none`;
  - `PairCard.test_press_switches_and_flashes_the_range`;
  - `PairCard.test_offline_cannot_press`;
  - `PairCard.test_link_off_shows_no_button`: the server sends no `pair`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer.py -k pair_button src/limn/viewer/tests/test_viewer_pair.py -k PairCard`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command and then the whole `uv run pytest -q src/limn/viewer/tests/test_viewer.py src/limn/viewer/tests/test_viewer_source.py`, because the harness lists only fail in full runs. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: open a pin's pair place from its card`.

---

### Task 9: The "source ahead" section (head copy: Task 0 Step 3 #5, #6 and #7)

**Files:**
- Modify: `src/limn/viewer/index.html`. Add `<section class="lsec" id="sec-lag" aria-labelledby="lag-h" hidden>` between `#sec-review` and `#sec-done`, modelled on `#sec-queue`:
  - `.sec-head` > `button.sec-tg#lag-toggle[data-act="lag-toggle"][aria-controls="lag-body"]`;
  - `#lag-body` > `#lag-rows`, plus `button.btn-sm#lag-more[data-act="lag-more"] hidden`.

  Then run `uv run python tools/page_elements.py` and commit `types/page.d.ts`.
- Create: `src/limn/viewer/js/documents/view-pair-lag.ts`, with `drawLag()`:
  - `section.hidden = !sectionShown(facts)`;
  - the head is the name plus a `.badge.sec-n` count, or the pending or unavailable text (`lagHead`);
  - there is no `새 N` badge.
  - Each row is a `button[data-act="lag-go"]` holding `source.head`, `lagWhyText`, `lagDate` and, for `level !== 'block'`, `구간`, followed by a `button.btn-sm[data-act="lag-pair"]` labelled `짝 자리 보기`.
- Modify: `src/limn/viewer/js/documents/flow-pair.ts`:
  - `loadLag(reset: boolean)` calls `readPair(doc, offset)`; `refreshPair()` calls it with `reset=true` when `pair_rev` moves;
  - `lag-more` appends `next_offset`;
  - `goToSide(doc, side)` is the one way a row goes to either of its sides, and it reads only `from`, the asked document's own place:
    - it calls `askPlaceOfLines(doc, side.ranges[0])`, or asks for the one line of `side.after` (else `side.before`) when the side has no range (`source_removed` has no source range, `untranslated` no translation range);
    - it switches to `doc` with `switchDoc`, then `placeAt(from.page, from.y, readingDepth)`;
    - it calls `flashBoxes(from.boxes)` only when the side has a range: the answer for an `after` or `before` line describes the neighbouring block, which is not the place;
    - on `from.place_error`, or when the answer has no `from`, it switches anyway and says why with the Task 0 #4 note.

    This depends on Task 0 Step 2a.
  - `lag-go` calls `goToSide(sourceDoc, row.source)`.
  - `lag-pair` calls `goToSide(translationDoc, row.translation)`.
  - `lag-toggle` flips `LAG.open`.
- Modify: `src/limn/viewer/js/main.ts`, adding the cases `lag-toggle`, `lag-go`, `lag-pair` and `lag-more`.
- Test: `test_viewer_pair.py`, class `PairLag`; `src/limn/viewer/tests/test_i18n.py`.

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_no_section_when_off_or_empty`;
  - `test_pending_head_says_computing`;
  - `test_unavailable_head_says_why`: `lag_error: "git_failed"`;
  - `test_rows_show_head_reason_and_date`: the spec §8 example row gives `응답계수를 이용한 …`, `원문 바뀜` and `2026-12-11`;
  - `test_no_new_badge_when_collapsed`;
  - `test_row_press_goes_to_the_source_paragraph`;
  - `test_row_pair_button_goes_to_the_translation`;
  - `test_a_row_without_a_source_range_goes_to_its_after_line_and_flashes_nothing`: a `source_removed` row;
  - `test_a_row_without_a_translation_range_goes_to_its_after_line_and_flashes_nothing`: an `untranslated` row;
  - `test_a_side_that_is_not_printed_switches_and_says_why`: `from.place_error: "not_in_build"`;
  - `test_more_reads_the_next_page`: 201 rows; the first answer has `next_offset: 200`; after `더 읽기` there are 201 rows;
  - `test_a_new_pair_rev_reads_from_the_start`;
  - `test_offline_rows_pair_buttons_cannot_be_pressed`;
  - `test_section_shown_on_both_documents_of_the_pair`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py -k PairLag`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command, `uv run pytest -q src/limn/viewer/tests/test_i18n.py src/limn/viewer/tests/test_viewer_list.py`, `uv run python tools/page_elements.py --check` and `npm run build:check`. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: list the paragraphs whose source is ahead of the translation`.

---

### Task 9b: The side pane and the pair (copy: `짝 자리로`)

**Files:**
- Modify: `src/limn/viewer/js/split/rules.ts`: `firstSideDoc(keys, main, remembered, partner)`. A `partner` that is in `keys` and is not `main` comes first, then the remembered document, then the next one. Pure.
- Modify: `src/limn/viewer/js/split/flow.ts`:
  - `openSplit(doc?)` passes `linkedPartner(docInfo(DOC))` (Task 2, `documents/rules-pair.ts`) when no document is named. A document named by the address (`side=`) or by the caller is opened as today.
  - The light poll's `docsNoted()` path (`refreshSide`) also redraws the head, so the button follows a moved `pair_rev`.
- Create: `src/limn/viewer/js/split/flow-pair.ts` (flow role), with `moveSideToPair(): Promise<void>`:
  1. Return unless the side pane is open on a PDF drawing of `linkedPartner(docInfo(DOC))`, the main pane is online, and `pairPlaces().readingPoint()` (Task 6) is not null.
  2. Capture the side visit (`SPLIT.doc`, `SPLIT.visit`) and the main visit (`DOC`, `SWITCHSEQ`).
  3. `askPlaceAtPoint(DOC, point, META.pages_build)` (Task 3).
  4. Apply only while both visits are unchanged, the link is still on, the answer is not `none`, has no `to.place_error`, and `to.pdf_build` equals the build the side pane shows (`SPLIT.meta.pages_build`). Otherwise say why with `arrivalNote` (Task 2) through `lineNote`, and leave the side pane where it is.
  5. Place: `placePageSpot({page: to.page, frac: to.y − depth / pageHeight})`, where `depth` is `PAIR_TIMING.pointDepth` of the side pane body's height and `pageHeight` the px height of the side page box `to.page`. The pair place then sits at the side pane's reading depth, as the tab switch places it in the main pane.
  6. Flash `to.boxes` inside the side page boxes: one `div.sel.flash[data-pair-flash]` per piece, positioned by page fraction inside its `.sp-pg`, removed on `animationend` and on the next `pointerdown`. The main pane's selection, select mode and composer must not see them (`pdf/input-selection.ts`, `pins/view-mark-covers.ts` query `.sel` on `document`). Exclude `[data-pair-flash]` where they do.
  7. Keep the side spot (`keepCurrentSideSpot`) so a redraw or a close keeps the new place. The button carries `aria-busy` while the request is in flight.
- Modify: `src/limn/viewer/js/split/view.ts` `drawSplitHead()`: place or remove `<button id="split-pair" class="btn-ghost btn-sm hit" data-act="split-pair">` with the `link` icon (Task 5 vendors it) and the visible text `짝 자리로` (a `data-tip` saying what it does), after the page indicator and zoom buttons, before the `.sp` spacer. Present only while the side document is the main document's linked partner (either direction); `aria-disabled="true"` while `offlineNow()`. The head's `tight` rule (`fitSplitHead`) must still keep the document name whole: the button gives up its text before the zoom buttons go (`data-fit` on the button, icon only, `aria-label` keeps the name).
- Modify: `src/limn/viewer/index.html` only if the button is static markup; prefer drawing it in `drawSplitHead()`. If an id is added to `index.html`, run `uv run python tools/page_elements.py` and commit `types/page.d.ts`.
- Modify: `src/limn/viewer/js/main.ts`, adding `case 'split-pair'`.
- Modify: `src/limn/viewer/ui_en.json`.
- Test: `src/limn/viewer/tests/test_viewer_split_rules.py` (the pure rule) and `test_viewer_pair.py` class `PairSide` (browser).

Steps:
- [ ] **Step 1: Write the failing tests:**
  - `test_first_side_doc_prefers_the_linked_partner` (rules): partner first; a partner equal to `main` or missing from `keys` falls back to today's rule;
  - `PairSide.test_opening_beside_a_linked_document_shows_its_partner`: `pinPrefs.splitDoc` names a third document, yet the pane opens on the partner;
  - `PairSide.test_opening_with_the_link_off_is_as_today`;
  - `PairSide.test_button_only_beside_the_linked_partner`: present for `ms` + `en` (both ways), absent for `ms` + a third document and on the plain fixture;
  - `PairSide.test_press_places_the_pair_place_at_the_reading_depth_and_flashes`: `to.y` at a third of the side body ±2 px; `.sel.flash[data-pair-flash]` inside `#split-body`; the main pane's `scrollTop` and `DOC` unchanged;
  - `PairSide.test_a_late_answer_after_the_side_document_changed_is_dropped` (Review Focus 6);
  - `PairSide.test_none_and_place_error_stay_and_say_why`;
  - `PairSide.test_side_flash_is_not_a_selection`;
  - `PairSide.test_offline_cannot_press`;
  - `PairSide.test_phone_head_keeps_the_document_name_whole`: 390×844 and 344×882 with the button present.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_split_rules.py src/limn/viewer/tests/test_viewer_pair.py -k "PairSide or partner"`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command, then `uv run pytest -q src/limn/viewer/tests/test_viewer_split.py src/limn/viewer/tests/test_viewer_split_rules.py`, `node tools/check_viewer_boundaries.mjs` and `npm run build:check`. Expected: PASS.
- [ ] **Step 5: Commit** `viewer: open the side pane on the linked partner and move it to the pair place`.

---

### Task 10: Handbook, README and CHANGELOG

**Files:**
- Modify: `docs/handbook/viewer.md`. Add a new section, `## 번역 짝`, after §여러 문서 전환, covering the switch, the same-paragraph switch rule (which switches count, the reading point, the remembered answer, the 250 ms rule, the flash), `짝 자리 보기`, the lag section and offline behaviour. Add one line to §여러 문서 전환 pointing to it, and the Task 1 rows to §닫힌 값 표. The topic is written in Korean, in the present tense, with no dates or before/after numbers.
- Modify: `README.md` and `README.ko.md`, adding one feature line each, together.
- Modify: `CHANGELOG.md`, adding an Unreleased entry.
- Test: `uv run pytest -q tests/architecture` (no real names, paths or hosts).

Steps:
- [ ] **Step 1: Write** the text.
- [ ] **Step 2: Run** `uv run pytest -q tests/architecture` and `npm run format:check`. Expected: PASS.
- [ ] **Step 3: Commit** `docs: describe the translation pair viewer`.

---

### Task 11: Gates and review (orchestrator)

- [ ] **Step 1:** Run each gate in `CLAUDE.md` §검증 **one at a time**, in its order. Do not start one while another is still running.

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

  Expected: every command exits 0. `strict_ratchet.py` only shrinks; commit the lowered baseline if it drops.
- [ ] **Step 2:** Run an independent Codex review of the branch's last commit. Fix only regressions, and re-review only the lines that changed.
- [ ] **Step 3:** Push the branch. Do not open the PR for merge before Task 12.

---

### Task 12: PoC for the owner — STOP, do not merge before the owner approves

**Files:** none in the repo. Images and scripts go to the PoC kit folder under the orchestrator's scratch area, not into the repo.

- [ ] **Step 1: Serve.** Start a real server from the implementation branch on a temporary folder and port, bound to `127.0.0.1`, with a Korean and English test manuscript pair. One case has two columns and one has a group-level paragraph. The orchestrator handles Tailnet HTTPS serving. Give addresses only through Tailnet HTTPS, never `localhost`. Take the server down after the review.
- [ ] **Step 2: Capture** every changed element at the same scale on the four device groups from `docs/handbook/workflow.md`:

  | Group | Sizes (CSS px) | Pointer |
  | --- | --- | --- |
  | Desktop | 1440×900 | mouse |
  | Phone | 390×844, 320×720 | touch |
  | Tablet | 768×1024, 1024×768 | touch |
  | Foldable | outer 344×882; inner 673×841 and 841×673 | touch |

  Areas, one per image:
  1. The switch in the doc link row, folded into `[+N ▾]`/the chooser, and in the move sheet, each in the on, off, viewer-role and unreadable states. Candidate B of the placement (the tool group of `#bar1`) is rendered from a throwaway patch on a copy of the branch, served by a second temporary server. It does not go into product code as a flag.
  2. The arrival: block flash, group note, none note.
  3. A pin card with `짝 자리 보기`, wide and compact.
  4. The lag section: ready, pending, unavailable, collapsed, and `더 읽기`.
  5. Side by side with a linked pair (Task 9b): the side pane head with `짝 자리로`, and the side pane before and after a press (the flash at the reading depth), on desktop and phone.
- [ ] **Step 3: Mark and lay out.**
  - Each image shows now on the left and the candidate on the right, side by side, never stacked.
  - Each changed element gets a 2px dotted `#c2410c` border (about 90% opacity), 4–5 px outside the element, unfilled and numbered, with a short note beside the number when there is room.
  - Marks go on the captures only, never into product code. For elements inside an open `<dialog>` (the move sheet), put the mark layer inside the dialog.
  - Capture at device scale 3, cropped to the changed area.
  - Use `code-ui-poc` `ui_poc.py compare`.
- [ ] **Step 4: Measure the tuning values** (spec 미확인 5): where the arrival lands against the paragraph the reader was on (one column and two columns), how many answers arrive inside 250 ms on the test pair, and whether prefetch made the first draw the pair place.
- [ ] **Step 5: Send** each candidate with:
  - its marked capture;
  - one line per number saying what changed, with measured values (px, ms, counts);
  - its Tailnet HTTPS address.

  Then ask in one `AskUserQuestion`:
  - switch placement, A (between the pair links, the default) vs B (`#bar1` tool group);
  - the wording of the switch, the arrival notes and the section head (Task 0 Step 3), as it reads on the captures;
  - whether the reading point and the 250 ms window should stay;
  - the lag section's position and default open state;
  - the side pane: keep `짝 자리로` (option a) or drop it (option c), and whether opening beside a linked document shows its partner first.
- [ ] **Step 6: Record** what was shown and chosen in the PR body (workflow.md).

---

### Task 13: Apply the owner's choices

- [ ] **Step 1:** Change only what the owner chose: placement, wording, `PAIR_TIMING` values, section position and open default. Update the matching tests in Tasks 5, 7 and 9 first and watch them fail.
- [ ] **Step 2:** Re-run the gates the change touches, one at a time: `npm run build:check`, `npm test`, `uv run pytest -q src/limn/viewer/tests/test_viewer_pair.py`, `uv run python tools/page_elements.py --check`, and `uv run pytest -q tests/architecture` if docs changed.
- [ ] **Step 3:** Update `docs/handbook/viewer.md` §번역 짝 to match. Commit `viewer: apply the owner's choices from the pair PoC`. The PR becomes ready for merge only after this.

---

## §9 coverage

| §9 behaviour | Implemented in | Tested in |
| --- | --- | --- |
| Document entries carry `pair`; a moved `pair_rev` re-reads pins and pair facts | Task 4 | Task 4 `test_a_moved_pair_rev_reloads_the_pins`, `PairPoll.*` |
| Switch only on paired documents | Task 5 | `PairSwitch.test_switch_shows_only_on_paired_documents` |
| On/off read by icon and name, not colour alone | Task 5 | `test_state_reads_by_icon_and_name` |
| Tip says who and when | Task 2 `switchTip`, Task 5 | `test_tip_says_who_and_when` |
| Viewer role cannot press | Task 5 | `test_viewer_role_cannot_press` |
| Changes elsewhere show at next poll | Tasks 4, 5 | `test_a_change_elsewhere_shows_at_the_next_poll` |
| Unreadable state file says why (`link_error`) | Tasks 2, 5 | `test_unreadable_state_file_says_why`, `test_a_503_says_why_and_keeps_the_state` |
| Phone: switch in the move sheet document list | Task 5 | `test_phone_switch_is_in_the_move_sheet_document_list` |
| Only user tab switches (links, list, Ctrl+PgUp/PgDn, Alt+digit) | Task 7 | `test_ctrl_pgdn_and_alt_digit_use_the_pair_place`, `test_a_pin_jump_does_not_ask_for_a_pair_place` |
| Reading point: centre, a third down | Task 6 | `test_reading_point_is_centre_and_a_third_down` |
| Cached document draws without waiting | Task 7 | `test_a_cached_document_draws_before_any_pair_answer`, `test_first_draw_timing_is_unchanged` |
| Prefetch on pointer/focus, one remembered answer | Tasks 3, 7 | `test_remember_place_keeps_one_answer`, `test_a_hovered_link_makes_the_first_draw_the_pair_place` |
| Remembered answer used only for same point, build, `pair_rev` | Tasks 2, 4, 7 | `test_point_key_rounds_to_three_places`, `test_a_new_pair_rev_forgets_the_remembered_answer` |
| 250 ms and `SWITCHSEQ`/`NAVGEN`/build/linked/no-touch rule | Tasks 2, 7 | `test_landing_*`, `test_an_answer_after_250ms_is_dropped`, `test_a_late_answer_after_leaving_and_coming_back_is_dropped`, `test_an_answer_for_another_build_is_dropped`, `test_a_scroll_in_between_drops_the_answer` |
| Arrival flash draws `to.boxes` with the existing selection flash | Task 6 | `test_flash_boxes_come_and_go`, `test_arrival_boxes_are_not_a_selection` |
| `group`/`section` go to the start and say so; `none` stays and says why | Tasks 2, 7 | `test_arrival_note_per_level_and_reason`, `test_group_level_says_it_came_to_the_start`, `test_none_stays_and_says_why` |
| Pin card `짝 자리 보기` | Task 8 | `test_card_has_pair_button_only_with_pair`, `PairCard.test_press_switches_and_flashes_the_range` |
| Lag section collapsible, absent when no rows or link off | Task 9 | `test_no_section_when_off_or_empty` |
| `pending` / `unavailable` heads | Tasks 2, 9 | `test_pending_head_says_computing`, `test_unavailable_head_says_why` |
| Rows: head, reason, base commit date; press goes to source; per-row `짝 자리 보기` | Task 9 | `test_rows_show_head_reason_and_date`, `test_row_press_goes_to_the_source_paragraph`, `test_row_pair_button_goes_to_the_translation` |
| No `새 N`; head count shows change | Task 9 | `test_no_new_badge_when_collapsed` |
| More than 200 rows load through 더 읽기 | Task 9 | `test_more_reads_the_next_page` |
| Link off: only the switch, behaviour as today | Tasks 5, 7, 8, 9 | `test_link_off_switches_as_today`, `PairCard.test_link_off_shows_no_button`, `test_no_section_when_off_or_empty` |
| No pair declared: no change at all | Tasks 4, 5 | `PairPoll.test_an_unpaired_instance_sends_no_pair_request`, `test_switch_shows_only_on_paired_documents` |
| Offline: switch and `짝 자리 보기` not pressable; tabs go to the remembered spot | Tasks 5, 7, 8, 9 | `test_offline_cannot_press`, `test_offline_goes_to_the_remembered_spot`, `PairCard.test_offline_cannot_press`, `test_offline_rows_pair_buttons_cannot_be_pressed` |
| Side by side: the linked partner opens first; `짝 자리로` moves only the side pane (viewer.md §나란히 보기, 번역 짝과의 이음매) | Task 9b | `test_first_side_doc_prefers_the_linked_partner`, `PairSide.*` |
| Four-device-group PoC before merge | Task 12 | Owner approval recorded in the PR body |
