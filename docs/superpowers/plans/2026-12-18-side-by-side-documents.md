# Side-by-side documents Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Open a second, read-only pane beside the viewer's document area that shows any document of the instance, scrolls and zooms on its own, and trades places with the main pane in one press.

**Architecture:** A new viewer feature `split` (`src/limn/viewer/js/split/`) owns the side pane: its markup sits beside `#pdf-center` in `#pdf-body`, it reads its document with the existing GET paths and draws PDF-kind documents as the server's page images, Markdown with the Markdown renderer in a render context of its own, and text as its lines. The main pane is unchanged; the side pane never writes the main pane's state, and the swap goes through `switchDoc` and the kept views (`VIEW_BY`).

**Tech Stack:** TypeScript ES modules built to `dist/viewer.js` (Rollup, `npm run build`), CSS fragments, Python stdlib server (unchanged), pytest + Playwright Chromium/Firefox browser tests, node harness tests.

**Spec:** `docs/superpowers/specs/2026-12-18-side-by-side-documents-design.md` (승인됨, approved revision `21b21f09`, Q1 = A).

## Global Constraints

- No server, HTTP API, `pins.md` or state-folder change (spec §비목표; architecture.md 불변식 3).
- No iframe; the page policy stays `frame-src 'none'; frame-ancestors 'none'` (불변식 9).
- No new dependency (불변식 2). Two Lucide icons are added to `LUCIDE` in `src/limn/viewer/assemble.py` from `lucide-static@1.47.0`: `columns-2`, `arrow-left-right`; the vendor README's table gets their rows.
- No `style` attribute; runtime values go through CSSOM. Colors and sizes through tokens (viewer.md §토큰, §컴포넌트 규격).
- Every Korean UI string has its `ui_en.json` entry; document names are drawn `translate="no"`.
- No rounded container with a one-sided accent line; no arrow next to link or button text; no production notes on screen.
- Page id changes regenerate `src/limn/viewer/types/page.d.ts` (`uv run python tools/page_elements.py`), committed with them.
- Every module change rebuilds `dist/viewer.js` (`npm run build`) in the same commit.
- Commits: `git commit -F <file>` without `-s`; the message ends with `Signed-off-by: <user.name> <<user.email>>` and `I agree to the Limn CLA (CLA.md).`; `git add <paths>` is its own call.
- When the split is closed, every existing layout test passes unchanged except where the new nav button takes room (Task 6 says which).
- Threshold values (spec §8, recommended until the owner picks at the PoC): side by side when the document area is at least `720` px wide (each pane ≥ `360` px), else stacked; pane ratio default `0.5`, grip range `0.25`–`0.75`.

## Review Focus

1. A swap while the main pane holds a selection, a draft or an unsaved edit card: the draft stays with its document, the edit card stays in the list, nothing is lost (switchDoc's rules). Test in Task 5.
2. The side pane's document rebuilds while the user reads it: the side pane keeps its page and fraction and never jumps to the top. Test in Task 3.
3. A hash with an unknown or removed `side=` key on load: the split stays closed, the hash loses `&side=`, and the main document opens as before. Test in Task 5.
4. The side pane on the same document as the main pane: two independent spots; scrolling one never moves the other; the main pane's kept view (`pinDocView`) is untouched by the side pane. Test in Task 5.
5. Closing the split restores the main pane's full width and its reading spot (`topAnchor`) — no jump. Test in Task 6.

---

## File Structure

| Path | Responsibility |
| --- | --- |
| `src/limn/viewer/js/split/rules.ts` | Pure decisions: orientation, first side document, fit scale, zoom step, hash in/out, top page from page boxes |
| `src/limn/viewer/js/split/state.ts` | `SPLIT` state (open, doc, visit, meta, scale, spots, ratio) and its setters; the side spots in sessionStorage `splitDocView` |
| `src/limn/viewer/js/split/api.ts` | `GET /api/meta?doc=` and `GET /api/source?doc=` for the side document |
| `src/limn/viewer/js/split/view.ts` | The head (document chooser, page, zoom, swap, close), showing and hiding the pane, orientation classes |
| `src/limn/viewer/js/split/view-pages.ts` | PDF-kind body: page boxes with lazy images, sizing, spot read/restore, page indicator |
| `src/limn/viewer/js/split/view-source.ts` | Markdown body (apart parse + `renderTokens` with its own context) and text body (lines) |
| `src/limn/viewer/js/split/flow.ts` | open, close, choose document, swap, refresh on docs poll, hash follow, relayout |
| `src/limn/viewer/js/split/input.ts` | grip drag and keys, scroll tracking, chooser change |
| `src/limn/viewer/js/markdown/flow-apart.ts` | The apart parse + draw moved out of `revisions/view-rendered-compare.ts` (`parseApart`, `stopApartParse`, `buildApart`), shared by the compare and the side pane |
| `src/limn/viewer/css/split.css` | The pane, head, grip, both orientations, four bands |
| `src/limn/viewer/index.html` | `#split-open` in `#doc-nav`, `#split-grip` + `#split` after `#pdf-center`, `#m-split` row in `#more` |
| `src/limn/viewer/assemble.py` | `STYLESHEETS` gets `css/split.css`; `LUCIDE` gets two icons |
| `tools/check_viewer_boundaries.mjs` | `FEATURES.split` and its `ALLOWED` directions |
| `src/limn/viewer/js/documents/state-seams.ts`, `documents/flow-polling.ts` | seam `SplitPane.docsNoted()` called at the end of `noteOtherDocs` |
| `src/limn/viewer/js/documents/view-tabs.ts` | `setHash` keeps `&side=<key>`; `sideHash()`/`setSideHash()` exported |
| `src/limn/viewer/js/documents/flow-switch.ts` | `keptView(doc)` and `keepView(doc, view)` exported for the swap |
| `src/limn/viewer/js/markdown/state.ts`, `markdown/view-images.ts` | `RenderContext.doc` (optional): images of the side document resolve against that document |
| `src/limn/viewer/js/main.ts` | `data-act` cases, seam registration, relayout listener |
| `src/limn/viewer/tests/test_viewer_split.py` | Browser tests (Chromium; one Firefox keyboard test) |
| `src/limn/viewer/tests/test_viewer_split_rules.py` | node harness tests of `split/rules.ts` |
| `docs/handbook/viewer.md`, `docs/handbook/index.md`, `docs/adr/0066-…md`, `docs/adr/index.md`, `CHANGELOG.md`, `src/limn/vendor/lucide/README.md`, `src/limn/viewer/ui_en.json` | Docs and strings |

---

### Task 1: Pure rules of the side pane

**Files:**
- Create: `src/limn/viewer/js/split/rules.ts`
- Modify: `tools/check_viewer_boundaries.mjs` (FEATURES.split; ALLOWED `split→layout`, `split→documents`, `split→pdf`, `split→markdown`, `split→text`, each with a reason)
- Test: `src/limn/viewer/tests/test_viewer_split_rules.py`

**Interfaces:**
- Produces (all pure, exported):
  - `splitOrientation(areaWidth: number): 'row' | 'stack'` — `'row'` when `areaWidth >= 720`.
  - `firstSideDoc(keys: string[], main: string | null, remembered: string | null): string | null` — `remembered` if in `keys`, else the key after `main` in `keys` (wrapping), else `null` for fewer than 2 keys.
  - `fitScale(paneWidth: number, widths: number[], figure: boolean): number` — CSS px per point: `paneWidth / W` where `W` is the widest page, or for a figure document the most common width (same rule as `pdf/view-pages.ts commonWidth`, reused by import); `0` for no pages or no room.
  - `zoomStep(scale: number, fit: number, steps: number): number` — multiply by `1.25 ** steps`, clamp to `[fit * 0.5, 4 * 96 / 72]`.
  - `readSideHash(hash: string): string | null` and `writeSideHash(hash: string, side: string | null): string` — `side=` keys match `[a-z0-9-]{1,24}` like `doc=`; writing keeps `doc=` first and drops `side` for `null`.
  - `topPageSpot(tops: number[], heights: number[], scrollTop: number): { page: number; frac: number }` — the page under the pane top and the fraction of it scrolled past (page 1-based; `{page:1, frac:0}` for none).
  - `ratioClamp(ratio: number): number` — clamp to `[0.25, 0.75]`, `0.5` for non-finite.

- [ ] **Step 1: Write failing node-harness tests** in `test_viewer_split_rules.py` using `extract_js_fn`/`run_node` (as `test_viewer_doc_overflow.py` does for its pure functions):
  - `splitOrientation(719) == 'stack'`, `splitOrientation(720) == 'row'`.
  - `firstSideDoc(['ms','en','fig'],'ms',None) == 'en'`, `firstSideDoc(['ms','en','fig'],'fig',None) == 'ms'`, `firstSideDoc(['ms','en'],'ms','en') == 'en'`, `firstSideDoc(['ms','en'],'ms','gone') == 'en'`, `firstSideDoc(['ms'],'ms',None) is None`, `firstSideDoc(['ms','en'],'en','en') == 'en'` (same document allowed when remembered).
  - `fitScale(600,[612,612],False) == 600/612`; `fitScale(600,[300,300,900],True) == 2.0`; `fitScale(0,[612],False) == 0`.
  - `zoomStep(1,1,1) == 1.25`, `zoomStep(1,1,-10) == 0.5`, `zoomStep(5,1,1) == 4*96/72`.
  - `readSideHash('#doc=ms&side=en') == 'en'`, `readSideHash('#doc=ms') is None`, `readSideHash('#doc=ms&side=EN!') is None`; `writeSideHash('#doc=ms','en') == '#doc=ms&side=en'`, `writeSideHash('#doc=ms&side=en',None) == '#doc=ms'`, `writeSideHash('#doc=ms&side=en','fig') == '#doc=ms&side=fig'`.
  - `topPageSpot([0,1000],[990,990],1495) == {page:2, frac:0.5}`; `topPageSpot([],[],0) == {page:1, frac:0}`.
- [ ] **Step 2: Run** `uv run pytest -q src/limn/viewer/tests/test_viewer_split_rules.py` — Expected: FAIL (functions not found).
- [ ] **Step 3: Implement** `split/rules.ts` (banner comment 'Side-by-side view: pure decisions'), add `split` to `FEATURES` with "the side pane: a second, read-only document beside the main pane" and the five ALLOWED rows, import it from `main.ts` only through Task 5's flow (until then, a temporary `import './split/rules.ts'` is not allowed — the build reports unreached modules, so Task 1 also adds the `split/flow.ts` stub that imports rules and is imported by `main.ts`).
- [ ] **Step 4: Run** the test file, `npm run build`, `node tools/check_viewer_boundaries.mjs` — Expected: PASS, no boundary error.
- [ ] **Step 5: Commit** `feat(viewer): pure rules of the side pane` (rules, stub flow, boundaries table, test, dist).

### Task 2: Markup, styles, icons and the empty pane

**Files:**
- Modify: `src/limn/viewer/index.html`, `src/limn/viewer/assemble.py` (`STYLESHEETS`, `LUCIDE`), `src/limn/vendor/lucide/README.md`, `src/limn/viewer/types/page.d.ts` (regenerated), `src/limn/viewer/ui_en.json`
- Create: `src/limn/viewer/css/split.css`, `src/limn/viewer/js/split/state.ts`, `src/limn/viewer/js/split/view.ts`
- Test: `src/limn/viewer/tests/test_viewer_split.py` (class `SplitBase`, `OpenAndClose`)

**Interfaces:**
- Produces:
  - Page ids: `#split-open` (nav button, `data-act="split"`, `aria-pressed`, `hidden` for one document), `#split-grip` (`role=separator`, `aria-orientation` set by orientation, `tabindex=0`, hidden while closed), `#split` (`<section aria-label="옆 칸">`, hidden while closed) holding `#split-head` (`<select id="split-doc">`, `#split-page`, `#split-zoom-out`/`#split-zoom-in` `data-act="split-zoom"` with `data-step="-1|1"`, `#split-swap` `data-act="split-swap"`, `#split-close` `data-act="split"`) and `#split-body` (`tabindex=0`, `role=region`); `#m-split` row in `#more` (`data-act="split"`).
  - `SPLIT: { open: boolean; doc: string | null; visit: number; meta: Meta | null; scale: number; fit: boolean; ratio: number }` with setters `setSplitOpen`, `setSplitDoc`, `nextSplitVisit(): number`, `setSplitMeta`, `setSplitScale(scale, fit)`, `setSplitRatio`; `sideSpot(doc): SideSpot | null`, `keepSideSpot(doc, spot)`; `type SideSpot = { page: number; frac: number } | { line: number; off: number }`.
  - `showSplit(open: boolean): void`, `drawSplitHead(): void`, `applyOrientation(): 'row' | 'stack'` in `view.ts`. Body classes: `split-open`, `split-row` | `split-stack`.
- Strings (Korean → English): `나란히 보기` → `Side by side`; `옆 칸` → `Side pane`; `옆 칸 문서` → `Side pane document`; `옆 칸 확대` → `Zoom in the side pane`; `옆 칸 축소` → `Zoom out the side pane`; `자리 바꾸기` → `Swap panes`; `두 칸의 문서를 맞바꿉니다. 각자 보던 자리는 그대로입니다` → `Swaps the two documents; each keeps its place`; `나란히 보기 닫기` → `Close side by side`; `다른 문서를 옆 칸에 열어 함께 봅니다` → `Opens another document beside this one`; `옆 칸 폭` → `Side pane width`; `끌어서 두 칸의 폭을 바꿉니다. 두 번 누르면 반반으로 돌아갑니다. ←/→ 키로 바꿀 수 있습니다` → `Drag to change the two panes' widths. Double-click to split them evenly. ←/→ keys also work`.

- [ ] **Step 1: Write failing browser tests** `OpenAndClose` in `test_viewer_split.py`, with `SplitBase(BrowserBase)` serving three documents — `ms` (LaTeX, a 3-page build of `blank_png(1275,1650)`), `en` (view-only PDF, 3 pages), `md` (Markdown, 400 lines) — in the pattern of `test_viewer_doc_overflow.py`'s `ManyDocsBase` (`helpers_figure.startup_documents.make_docs`, and a three-page variant of its local `put_pdf_build` for every PDF document):
  - `test_one_document_hides_the_button`: an instance with only `ms` → `#split-open` hidden, `#m-split` hidden.
  - `test_open_shows_the_next_document_beside`: desktop 1440×900, press `#split-open` → `#split` visible, `#split-doc` value `en`, `aria-pressed=true`, `#split` right edge ≤ `#grip` left edge, `#pdf-center` right edge ≤ `#split` left edge.
  - `test_close_restores_the_main_width_and_spot`: scroll main to page 2, open, close → `#pdf-center` width equals its width before opening (±1px), `topAnchor()` page and frac equal before (±0.01).
- [ ] **Step 2: Run** them — Expected: FAIL (`#split-open` missing).
- [ ] **Step 3: Implement**: markup and icons (fetch exact `<svg>` inner elements of `columns-2` and `arrow-left-right` from `npm pack lucide-static@1.47.0` in a scratch folder, verify the tarball sha256 in the README), `split.css` (pane `flex: 0 0 var(--split-w)`; stacked mode puts `#pdf-body` in a grid: outline and its grip span both rows, `#pdf-center` row 1, `#split-grip` + `#split` row 2; head height `--row-h` with nav-bar button metrics; one rule line between panes, no accent bar), `state.ts`, `view.ts`, the `data-act="split"` toggle in `main.ts` calling a `toggleSplit()` stub in `flow.ts` that only shows/hides. `npm run build`; `uv run python tools/page_elements.py`.
- [ ] **Step 4: Run** the tests, plus `uv run pytest -q src/limn/viewer/tests/test_viewer_files.py src/limn/viewer/tests/test_i18n.py src/limn/viewer/tests/test_viewer_page_elements.py src/limn/viewer/tests/test_viewer_csp.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(viewer): the side pane's markup and frame`.

### Task 3: PDF-kind documents in the side pane

**Files:**
- Create: `src/limn/viewer/js/split/api.ts`, `src/limn/viewer/js/split/view-pages.ts`
- Modify: `src/limn/viewer/js/split/flow.ts`, `split/input.ts` (create), `documents/state-seams.ts`, `documents/flow-polling.ts`, `main.ts`
- Test: `test_viewer_split.py` class `SidePages`

**Interfaces:**
- Consumes: Task 1 rules, Task 2 state/view.
- Produces:
  - `readSideMeta(doc: string): Promise<Meta>` (api.ts; `api('GET /api/meta', {query: withDocQuery('', doc), what: '옆 칸 문서 열기', silent: true})`).
  - `drawSidePages(meta: Meta, doc: string): void`, `readPageSpot(): {page, frac}`, `placePageSpot(spot): void`, `sizeSidePages(): void`, `drawSidePage(): void` (page indicator `n / N`).
  - `openSideDoc(doc: string, spot?: SideSpot | null): Promise<void>` in flow.ts — bumps `SPLIT.visit`, reads meta, draws if the visit is still current.
  - Seam `SplitPane { docsNoted(): void }` in `documents/state-seams.ts` with `setSplitPane()`/`splitPane()`, called at the end of `noteOtherDocs`; registered in `main.ts` before `boot()` as `{ docsNoted: refreshSide }`.
  - `refreshSide(): void` — when `docInfo(SPLIT.doc).pages_build !== SPLIT.meta.pages_build`, re-read meta and redraw at `readPageSpot()`.
  - A read that fails while cut off leaves what is drawn and puts one line in `#split-body`: `연결이 끊겨 이 문서를 읽지 못했습니다` → `Lost the connection; could not read this document` (the offline copy answers first when it has one, through `api()` as for the main pane).
- Page markup: `div.sp-pg[data-n]` with `img` (`loading=lazy`, `decoding=async`, `alt=""`, `draggable=false`) whose `src` is `withDocQuery('/pages/' + build + '/' + name, doc)`; size by CSSOM `width`/`height` = `pt * scale`.

- [ ] **Step 1: Write failing tests** `SidePages`:
  - `test_pages_fill_the_pane_width`: open `en` → every `.sp-pg` width equals `#split-body` content width (±1px); image `src` contains `doc=en`.
  - `test_panes_scroll_apart`: scroll `#split-body` by 1500px → `#left.scrollTop` unchanged; scroll `#left` → `#split-body.scrollTop` unchanged.
  - `test_zoom_buttons_zoom_only_the_side_pane`: `[+]` → `.sp-pg` width × 1.25 (±1px); main `PAGE_SCALE` unchanged.
  - `test_rebuild_keeps_the_spot`: scroll side to page 2 frac 0.5, swap the `en` build to a new `pages_build` on disk and let the light poll note it → new images (src has the new build), `readPageSpot()` still page 2 frac 0.5 (±0.02).
  - `test_page_indicator_follows_scroll`: after scrolling to page 3, `#split-page` text `3 / 3`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** api.ts, view-pages.ts, `openSideDoc`, scroll tracking in input.ts (rAF-throttled `scroll` on `#split-body` → `drawSidePage()` and `keepSideSpot`), the seam and its call, `refreshSide`; fit on open and on `ResizeObserver` of `#split-body` while `SPLIT.fit`.
- [ ] **Step 4: Run** `SidePages` and `uv run pytest -q src/limn/viewer/tests/test_viewer_documents_seams.py src/limn/viewer/tests/test_viewer_platform_seams.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(viewer): PDF pages in the side pane`.

### Task 4: Markdown and text documents in the side pane

**Files:**
- Create: `src/limn/viewer/js/markdown/flow-apart.ts`, `src/limn/viewer/js/split/view-source.ts`
- Modify: `src/limn/viewer/js/revisions/view-rendered-compare.ts` (use flow-apart; behaviour unchanged), `markdown/state.ts` (`RenderContext.doc?: string`), `markdown/view-images.ts` (resolve against `context.doc` when set), `markdown/view-math.ts` (export `hasMath`, `loadTexRenderer` if not exported), `split/api.ts`, `split/flow.ts`
- Test: `test_viewer_split.py` class `SideSource`; existing `test_viewer_md_compare.py` unchanged and passing

**Interfaces:**
- Produces:
  - `parseApart(text: string): Promise<MarkdownParse | null>`, `stopApartParse(): void`, `buildApart(tokens, lines, live, options: { linkTip: string; doc?: string; tex: boolean }): Promise<HTMLElement | null>` — moved bodies of `parseSide`/`stopSideParse`/`buildSide`; the compare passes `{linkTip: '비교 화면에서는 문서 안 링크를 따라가지 않습니다', tex: false}`; each caller owns its worker (the module keeps one worker per caller key `'compare' | 'side'`).
  - `readSideSource(doc: string): Promise<SourceAnswer>` (api.ts).
  - `drawSideMarkdown(doc, lines): Promise<void>`, `drawSideText(doc, lines, ends): void`, `readLineSpot(): {line, off}`, `placeLineSpot(spot)`.
  - Link tip for the side pane: `옆 칸에서는 문서 안 링크를 따라가지 않습니다` → `The side pane does not follow links inside the document`.
  - Limits: over `MARKDOWN_LIMITS.lines`/bytes (413) → the same limit text the main surface shows (`limitText`).
  - `refreshSide` also redraws when `docInfo(doc).src_mtime` changes for a Markdown or text side document, at `readLineSpot()`.

- [ ] **Step 1: Write failing tests** `SideSource`:
  - `test_markdown_is_drawn_with_headings`: side `md` → `#split-body .md h1` text equals the source's first heading; no element in `#split-body` has an `id`; `MARKDOWN_VIEW.shown` unchanged.
  - `test_markdown_links_inside_do_not_navigate`: click an in-document link in the side pane → `DOC` and `location.hash` unchanged; the link has the side tip.
  - `test_text_lines_are_drawn`: side `tx` (a `.txt` document added to `SplitBase`) → `.ln` count equals the source line count.
  - `test_markdown_reedit_keeps_the_line`: scroll side to source line ~200, rewrite the file, poll → the line at the pane top is within ±2 of 200.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement** the move (pure move first, run `test_viewer_md_compare.py` green, then the options), `RenderContext.doc`, the side drawing.
- [ ] **Step 4: Run** `SideSource`, `test_viewer_md_compare.py`, `test_viewer_markdown*.py`, `test_viewer_source.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(viewer): Markdown and text in the side pane`.

### Task 5: Swap, choosing, address and keyboard

**Files:**
- Modify: `split/flow.ts`, `split/input.ts`, `split/view.ts`, `documents/view-tabs.ts` (`setHash` keeps `side`; export `currentSideKey()` reading `readSideHash`-equivalent regex — documents may not import split, so the `side` key regex lives in `documents` and `split/rules.ts` imports nothing from documents for it: put `SIDE_HASH` in `app/rules-tables.ts` and use it in both), `documents/flow-switch.ts` (export `keptView(doc)`, `keepView(doc, view)`), `main.ts`
- Test: `test_viewer_split.py` classes `Swap`, `Address`, `Keyboard` (Firefox for one keyboard test)

**Interfaces:**
- Produces:
  - `swapPanes(): Promise<void>` — `saveView()`; `mainView = keptView(DOC)`; `sideSpot = current side spot`; if `SPLIT.doc !== DOC`: `keepView(SPLIT.doc, toKeptView(sideSpot))`, `await switchDoc(SPLIT.doc)`, and only if `DOC` is now the old side document, `openSideDoc(oldMain, fromKeptView(mainView))`; if the same document: `restoreView(toKeptView(sideSpot))` on the main pane and place the side at `mainView`.
  - `chooseSideDoc(doc: string): Promise<void>` — from `#split-doc` `change`; remembers `prefs().splitDoc` per instance via `savePrefs({ splitDoc: doc })`.
  - `openSplit(doc?: string)`, `closeSplit()`, `toggleSplit()`; `followSideHash()` on `hashchange` and at boot after `initialDoc()`.
  - Address: open → `#doc=<main>&side=<side>`; close → `#doc=<main>`; main switches keep `&side=`; an unknown `side` key is dropped.
- [ ] **Step 1: Write failing tests**:
  - `Swap.test_swap_trades_documents_and_spots`: main `ms` at page 2 frac 0.3, side `en` at page 3 frac 0.1 → press `#split-swap` → `DOC=='en'`, main `topAnchor()` page 3 frac 0.1 (±0.02), `#split-doc` value `ms`, side `readPageSpot()` page 2 frac 0.3 (±0.02).
  - `Swap.test_swap_keeps_the_draft_with_its_document`: a typed note in the composer on `ms`, swap → composer of `en` empty; swap back → the note is back.
  - `Swap.test_same_document_trades_spots`: side set to `ms`, scroll the two panes apart, swap → spots traded; `sessionStorage.pinDocView` after the swap holds `ms` at the main pane's new spot only.
  - `Address.test_reload_reopens_both_panes`: open with `en`, reload → `#split` visible with `en`, `DOC=='ms'`.
  - `Address.test_unknown_side_key_is_dropped`: goto `#doc=ms&side=zz` → split closed, `location.hash=='#doc=ms'`.
  - `Address.test_main_switch_keeps_side`: open, click the `md` doc link → hash `#doc=md&side=en`.
  - `Keyboard.test_side_body_scrolls_with_keys` (Chromium and Firefox): focus `#split-body`, PageDown → `#split-body.scrollTop` grew, `#left.scrollTop` unchanged; Ctrl+PageDown still switches the main document.
  - `Keyboard.test_dragging_on_the_side_pane_makes_no_pin`: mouse drag across a side page → no `#composer` opened, `COMPOSE.current` null, cursor `default`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**.
- [ ] **Step 4: Run** the classes and `test_viewer_document_visit.py`, `test_viewer_async_visits.py`, `test_viewer_cross_doc_actions.py` — Expected: PASS.
- [ ] **Step 5: Commit** `feat(viewer): swap the panes; the address names the side document`.

### Task 6: Layout in the four device groups and the width grip

**Files:**
- Modify: `split/css`, `split/view.ts` (`applyOrientation` on relayout via `onRelayout({ widthsApplied })`), `split/input.ts` (grip: Pointer Events, `setPointerCapture`, ←/→ by 0.05, double-click → 0.5, remembered in `pinPrefs.splitRatio` keyed by layout band), `main.ts`
- Test: `test_viewer_split.py` class `Bands`; `test_viewer_doc_overflow.py` expectations updated only where `#split-open` takes the room

**Interfaces:**
- Produces: `applyOrientation()` returns and sets `body.split-row | split-stack`; `--split-ratio` on `#pdf-body` via CSSOM.
- [ ] **Step 1: Write failing tests** `Bands` (viewports from `helpers_browser.VIEWPORTS`: desktop 1440×900, phone 390×844 and 320×720, tablet 768×1024 and 1024×768, foldable 344×882, 673×841, 841×673):
  - for each: after opening, both panes are fully inside the viewport, no horizontal page scroll (`document.scrollingElement.scrollWidth <= innerWidth`), orientation `row` exactly when the document area ≥ 720px, and each pane's width (row) or height (stack) ≥ 160px.
  - desktop: dragging `#split-grip` 200px left → side pane wider by 200px (±2); double-click → ratio 0.5; reload → kept.
  - phone: `#split-open` absent from the bar (no nav), `#m-split` opens the split; the bottom sheet still opens over both panes.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement**; run `test_viewer_doc_overflow.py`, `test_viewer_narrow_bar.py`, `test_viewer_band_switch.py` and update any expectation that changed only because `#split-open` takes room in the bar (record each changed case and its viewport in the PR body).
- [ ] **Step 4: Run** `Bands` and the layout tests — Expected: PASS.
- [ ] **Step 5: Commit** `feat(viewer): side by side in every band, with a width grip`.

### Task 7: Handbook, ADR, changelog

**Files:**
- Modify: `docs/handbook/viewer.md` (new `## 나란히 보기` after `## 여러 문서 전환`; links from 한눈에; §아이콘 rows via vendor README; §닫힌 값 표 if a new table), `docs/handbook/index.md` (file map row `src/limn/viewer/js/split/**`), `docs/adr/0066-side-by-side-view-with-a-read-only-pane.md` (상태: 제안), `docs/adr/index.md`, `CHANGELOG.md` (`## Unreleased`), `src/limn/vendor/lucide/README.md`
- Test: `uv run pytest -q tests/architecture/`

- [ ] **Step 1: Write** the topic in present tense (what the pane shows per kind, open/close/swap, address, keyboard, layout rule and thresholds, what it does not do, its known limits), with the ADR cited; ADR context/decision/trade-offs/alternatives B·C·D/results.
- [ ] **Step 2: Run** `uv run pytest -q tests/architecture/` — Expected: PASS (handbook refs, naming, no dates in topic prose).
- [ ] **Step 3: Commit** `docs: the side-by-side view in the handbook, ADR-0066`.

### Task 8: Gates, real server, PoC, review, PR

- [ ] **Step 1:** run every command in `CLAUDE.md` §검증 once, one gate run at a time; fix failures in the task that owns them.
- [ ] **Step 2:** real server in `~/scratch/limn-side-by-side-2026-12-18/` (made-up KR/EN manuscript + figure document), port outside 18391/18393; check KR/EN side by side and figure + body by hand; capture both.
- [ ] **Step 3:** PoC: main vs branch, four device groups, side by side `now | candidate`, marks per the global rule; ask the owner Q2/Q3 with the captures.
- [ ] **Step 4:** Codex review (`gpt-6.3-astra`, effort high) of the branch; fix; narrowed re-review (medium/low).
- [ ] **Step 5:** PR; required checks green; owner decisions; ADR `승인됨` as the last commit; merge with `gh pr merge N --merge`.

## What the build changed from this plan

The tasks above are kept as written; the build departed from them in these places, each for the reason given.

- **Pure rules.** `split/rules.ts` exports `standsSideBySide(areaWidth): boolean` (720px), `firstSideDoc`, `sideTopSpot`, `splitShare` and `SPLIT_SHARE`. The orientation is a closed value, `SPLIT_ORIENT` (`row` · `stack`) in `app/rules-tables.ts`, because the viewer compares modes only through frozen tables and a feature's rules may not import `app`. The side pane zooms with the main pane's own `openScale`, `ZOOM_STEP` and `widthBounds` instead of a `fitScale`/`zoomStep` of its own. The address helpers are `hashSide()` and `docHash(doc, side)` in `documents/view-tabs.ts`, since the documents feature owns the address.
- **The orientation threshold** is the whole document area (720px or more) rather than 360px a pane, which is the same rule stated once.
- **The chooser** is the browser's `<select>`, not a popover like `#doc-pop`.
- **The bar button gives way first** (`data-bar-yield`): it stands only when every document link fits beside it, so no existing layout test changes; on a crowded bar [⋯] keeps the row.
- **A relayout step of its own**, `areaShared`, stands the two panes after the panel's and outline's widths and before the main pane fits its pages; every listener's first step stays unique.
- **Markdown in the side pane** is drawn by `markdown/flow-apart.ts`, which the changes view's rendered compare now shares.
- **The pair seam** is `chooseSideDoc`, `placePageSpot` and `placeLineSpot`; no highlight boxes are built.
- **File names.** The ADR is `docs/adr/0066-side-by-side-read-only-pane.md`; the handbook section is `### 나란히 보기` under `## 여러 문서 전환`, beside `### 문서 링크가 넘칠 때`.
- **After the review (Task 8 step 4).** The end room of 60vh is a trailing spacer (`::after`) in the side pane, and in the main pane while the panes stand one under the other: a scroller is never shorter than its padding, so the padding pushed a short stacked pane over the one below. A swap gives way to a document chosen, or the pane closed, while the main pane's switch is under way (`SPLIT.turn`), and a switch that fails puts back the view the main pane kept for the side document (`forgetView`). The main pane's spot for the swap is read as it is (`mainSpotNow`: the top of a Markdown document, the kept spot under the changes view). A redraw reads the pane's spot as the drawing goes in, and the poll compares the documents' stamps with what the pane shows (`SIDE_DRAWN`), so a refused or failed read is tried again. The address's `side` follows the pane through `SplitPane.sideDoc()`, so a history step or a link's new entry keeps it; when the address itself changes, the pane follows it first (`SplitPane.addressChanged()`, from `followHash`), since a switch to a document already read writes the address at once. The pane's own `hashchange` listener is gone.
