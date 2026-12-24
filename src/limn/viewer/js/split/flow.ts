// ------------------------------------------------ Side by side: opening, choosing, swapping, closing
// The side pane (docs/handbook/viewer.md §나란히 보기, ADR-0066): [나란히 보기] opens it on a document of the instance
// beside the main pane, its head chooses another, [⇄] trades the two documents with their reading spots, [×] closes
// it. Each PDF has its own search. The main pane keeps pins, selection, the changes view and rebuilds. The swap
// goes through the main pane's own switch (switchDoc), which keeps a draft and an edit with their document. The
// address names both documents (#doc=<main>&side=<side>), so a reload opens both again.
import { preparePictures } from '../markdown/view-figures.ts';
import { keepOpenSources, prepareDiagrams } from '../markdown/view-diagrams.ts';
import { LAYOUT_MODE } from '../app/rules-tables.ts';
import { DOC, DOCS, LAYOUT, SIDE_OPEN, showsSourceLines } from '../app/state.ts';
import { prefs, savePrefs } from '../platform/prefs.ts';
import { translate } from '../platform/i18n.ts';
import { isRefusal } from '../platform/api.ts';
import { $ } from '../platform/dom.ts';
import { docInfo, isMarkdownDoc } from '../documents/state.ts';
import { linkedPartner } from '../documents/rules-pair.ts';
import { drawTabHints, hashSide, multiDoc, setSideHash } from '../documents/view-tabs.ts';
import { forgetView, keepView, keptView, saveView, switchDoc, switchPending } from '../documents/flow-switch.ts';
import type { KeptView } from '../documents/flow-switch.ts';
import { keptSpot } from '../documents/flow-rebuild.ts';
import { foldOutlineForSplit, relayout, restoreAnchor, setSide, topAnchor } from '../layout/flow.ts';
import { MARKDOWN_VIEW } from '../markdown/state.ts';
import { lineOfPlace } from '../markdown/rules-location.ts';
import { readSpot, readingAnchor, restoreReadingAnchor } from '../markdown/view-reading.ts';
import { readSideMeta, readSideSource } from './api.ts';
import {
  SPLIT,
  keepSideSpot,
  loadSideSpots,
  nextSplitVisit,
  setSplitDoc,
  setSplitLines,
  setSplitMeta,
  setSplitOpen,
  setSplitShare,
  sideSpot,
} from './state.ts';
import type { SideSpot } from './state.ts';
import { firstSideDoc, splitShare } from './rules.ts';
import {
  applyOrientation,
  drawSplitHead,
  drawSplitPair,
  drawnFromSource,
  fitSplitHead,
  offerSplit,
  showSplit,
} from './view.ts';
import {
  drawSidePage,
  drawSidePages,
  placePageSpot,
  readPageSpot,
  refitSidePages,
  retrySidePictures,
  zoomSidePages,
} from './view-pages.ts';
import {
  buildSideSource,
  placeLineSpot,
  readLineSpot,
  sideNotice,
  sideParserCame,
  stopSideParse,
} from './view-source.ts';
import { releaseSideSearch } from './flow-search.ts';

// The build or source stamp of the side document being read now (refreshSide), so that a light poll in the meantime
// does not start the same read again; and the stamp of what the pane shows for it - the drawing, the notice of a
// document too large or of no pages yet - so that the poll reads again once the document changed. A read that failed
// leaves none: the next poll tries again.
let SIDE_READING: string | null = null,
  SIDE_DRAWN: string | null = null;
// Whether the pane has booted (bootSplit): before, the address's side document is the one to keep (sideDoc).
let BOOTED = false;
// The swap waiting for the main pane to show its document, or null: that document, the pane's turn it was pressed in and
// what takes the view it lent back. [⇄] pressed again meanwhile does nothing. Once the person has moved on - another
// document in either pane, a step through the history - it hands nothing over any more: a new press takes its loan back
// first, so that the lent view is never taken for the document's own.
let SWAPPING: { side: string; turn: number; takeBack: () => void } | null = null;
// The side pane's spot in the document it shows now: its page and place, or its source line; null while no drawing of
// it is in the pane (before the first, or a notice in its place: a page list read with no page would say page 1, and
// a redraw or a close would take that for the person's spot). Behind the changes view nothing in the pane can be
// measured, and the spot is the one it had as it was covered.
function currentSideSpot(): SideSpot | null {
  if (!SPLIT.doc) return null;
  const body = $('#split-body');
  if (!body.getClientRects().length) return sideSpot(SPLIT.doc);
  if (drawnFromSource(SPLIT.doc)) return body.querySelector('.sp-md') ? readLineSpot() : null;
  return SPLIT.meta && body.querySelector('.sp-pg') ? readPageSpot() : null;
}
// Keeps the spot of the document the pane shows, for its next visit there (sideSpot).
function keepCurrentSideSpot() {
  const spot = currentSideSpot();
  if (SPLIT.doc && spot) keepSideSpot(SPLIT.doc, spot);
}
// Document doc's stamp: its build for a PDF document, its source's for one drawn from its source (mark); null without
// one. Pure.
function sideStamp(doc: string, source: boolean, mark: unknown) {
  return mark === undefined || mark === null || mark === ''
    ? null
    : doc + (source ? ' src:' : ' build:') + String(mark);
}
// The side document's stamp as the light poll last noted it.
function noteStamp(doc: string) {
  const entry = docInfo(doc),
    source = drawnFromSource(doc);
  return entry ? sideStamp(doc, source, source ? entry.src_mtime : entry.pages_build) : null;
}
/** Retire the previous visit's search, then draw the document if the visit is still current: at the pane's spot as the
 * drawing goes in, or - with a notice in its place - at the one kept for the document (sideSpot). A failure leaves an
 * explanation in place of the pages. */
async function drawSideDoc(doc: string, visit: number) {
  const live = () => SPLIT.open && SPLIT.doc === doc && SPLIT.visit === visit,
    at = () => currentSideSpot() || sideSpot(doc),
    body = $('#split-body'),
    asked = noteStamp(doc);
  SIDE_READING = asked;
  releaseSideSearch();
  $('#split-search-open').hidden = true;
  try {
    if (drawnFromSource(doc)) {
      const answer = await readSideSource(doc);
      if (!live()) return;
      if (isRefusal(answer)) {
        body.replaceChildren(sideNotice(translate('이 문서는 너무 커서 옆 칸에 그리지 않습니다')));
        SIDE_DRAWN = asked;
        return;
      }
      const text = showsSourceLines((docInfo(doc) || { kind: '' }).kind),
        lines = answer.lines.map(String),
        root = await buildSideSource(doc, lines, text, live);
      if (!root || !live()) return;
      const spot = at();
      keepOpenSources(body, root, SPLIT.lines, lines);
      body.replaceChildren(root);
      setSplitLines(lines);
      preparePictures(root);
      const line = spot && typeof spot.line === 'number' ? spot : null;
      prepareDiagrams(root, line ? lineOfPlace(line, lines) : 0);
      SIDE_DRAWN = sideStamp(doc, true, answer.src_mtime);
      placeLineSpot(line);
    } else {
      const meta = await readSideMeta(doc);
      if (!live()) return;
      const spot = at();
      setSplitMeta(meta);
      SIDE_DRAWN = sideStamp(doc, false, meta.pages_build);
      if (!meta.pages.length) {
        body.replaceChildren(sideNotice(translate('이 문서에는 아직 그린 쪽이 없습니다')));
        return;
      }
      drawSidePages(meta, doc, spot && typeof spot.page === 'number' ? spot : null);
      $('#split-search-open').hidden = false;
      fitSplitHead();
    }
    keepCurrentSideSpot();
  } catch (error) {
    if (!live()) return;
    SIDE_DRAWN = null;
    body.replaceChildren(sideNotice(translate('이 문서를 읽지 못했습니다. 연결을 확인해 주세요')));
  } finally {
    if (SPLIT.visit === visit) SIDE_READING = null;
  }
}
/** Show doc at spot, or without one where the pane last had it, preserving the departing document's place and stopping
 * its pending parse. The spot is kept at once, so a first read that fails or gives way to a newer build does not lose it. */
function openSideDoc(doc: string, spot: SideSpot | null = null) {
  keepCurrentSideSpot();
  if (spot) keepSideSpot(doc, spot);
  stopSideParse();
  setSplitDoc(doc);
  drawTabHints();
  drawSplitHead();
  const body = $('#split-body');
  body.scrollTop = 0;
  const wait = document.createElement('div');
  wait.className = 'md-wait dim';
  wait.textContent = translate('문서를 읽는 중입니다.');
  body.replaceChildren(wait);
  $('#split-page').textContent = '';
  setSideHash(doc);
  SIDE_DRAWN = null;
  return drawSideDoc(doc, SPLIT.visit);
}
// The document the pane showed last on this device, kept in pinPrefs.splitDoc.
function rememberedSideDoc() {
  const doc = prefs().splitDoc;
  return typeof doc === 'string' ? doc : null;
}
// Opens the pane on document doc, or - with none - on the main document's linked translation partner, else on the one
// it showed last, else on the document after the main one. The main pane takes its new width at its reading spot, as
// when the outline opens.
function openSplit(doc?: string | null) {
  if (!multiDoc() || SPLIT.open) return;
  const side =
    doc && docInfo(doc)
      ? doc
      : firstSideDoc(
          DOCS.map((entry) => entry.key),
          DOC,
          rememberedSideDoc(),
          linkedPartner(docInfo(DOC)),
        );
  if (!side) return;
  const anchor = topAnchor();
  foldOutlineForSplit(true);
  setSplitOpen(true);
  showSplit(true);
  applyOrientation();
  relayout();
  restoreAnchor(anchor);
  savePrefs({ splitDoc: side });
  void openSideDoc(side);
}
/** Keep both reading spots, stop side search and parsing, and return focus inside the pane to the split control. */
function closeSplit() {
  if (!SPLIT.open) return;
  keepCurrentSideSpot();
  stopSideParse();
  const focusInside = document.activeElement?.closest('#split, .split-divider'),
    anchor = topAnchor();
  releaseSideSearch();
  setSplitOpen(false);
  nextSplitVisit();
  showSplit(false);
  foldOutlineForSplit(false);
  drawTabHints();
  $('#split-body').replaceChildren();
  relayout();
  restoreAnchor(anchor);
  setSideHash(null);
  if (focusInside) {
    const button = [$('#split-open'), $('#btn-split')].find((entry) => entry.getClientRects().length);
    (button || $('#left')).focus({ preventScroll: true });
  }
}
function toggleSplit() {
  if (SPLIT.open) closeSplit();
  else {
    // Otherwise the open sheet can hide the entire second document and its controls.
    if (LAYOUT === LAYOUT_MODE.NARROW && SIDE_OPEN) setSide(false);
    openSplit();
  }
}
// The head's chooser picked document doc.
function chooseSideDoc(doc: string) {
  if (!SPLIT.open || !docInfo(doc) || doc === SPLIT.doc) return;
  savePrefs({ splitDoc: doc });
  void openSideDoc(doc);
}
// A side spot as the main pane keeps a view (KeptView): a page spot without a scale, so the main pane fits the page
// to its own width; a line spot in the layout on screen.
function asKeptView(spot: SideSpot): KeptView {
  return typeof spot.page === 'number'
    ? { page: spot.page, frac: spot.frac, lay: null }
    : { line: spot.line, off: spot.off, lines: spot.lines, lay: LAYOUT };
}
// The main pane's reading spot now, as a side spot. While the pane shows: its top page and how far into it, or the
// line at its top (line 0 at a Markdown or text document's very top). While the changes view hides it: the spot it
// keeps for the way back (keptSpot; the column's MARKDOWN_VIEW.spot, readingAnchor). Null for none (the
// document not drawn yet).
function mainSpotNow(): SideSpot | null {
  const shown = $('#left').getClientRects().length > 0;
  if (isMarkdownDoc()) {
    const anchor = MARKDOWN_VIEW.shown === DOC ? readingAnchor() : null;
    return anchor && { line: anchor.line, off: anchor.off, lines: anchor.lines };
  }
  const anchor = shown ? topAnchor() : keptSpot();
  return anchor ? { page: anchor.page, frac: anchor.frac } : null;
}
// [⇄]: the two panes trade documents, each at the spot the other had. Two documents: the main pane switches to the
// side's (switchDoc: the draft and an edit stay with the document left) at the side's spot, and the pane then shows
// the document the main pane left, at its spot. A switch that does not happen leaves both panes as they were, the
// view the main pane kept for the side's document too (unless a view was kept for it since). A side document still being
// read has no spot of its own yet, and goes over at the one kept for it (sideSpot). A document chosen in the
// pane, the pane closed or another document opened in the main pane while the switch was under way stays as it is. The
// pane takes its document as the main pane draws its own, not when switchDoc ends: that waits for the latest meta of a
// document whose kept one it has drawn. One document in both panes: the two spots trade.
async function swapPanes() {
  if (!SPLIT.open || !SPLIT.doc || !DOC) return;
  const main = DOC,
    side = SPLIT.doc,
    sideHere = currentSideSpot() || sideSpot(side),
    mainHere = mainSpotNow();
  if (side === main) {
    swapSpots(sideHere, mainHere);
    return;
  }
  if (SWAPPING) {
    if (SWAPPING.turn === SPLIT.turn && switchPending(SWAPPING.side)) return;
    SWAPPING.takeBack();
  }
  const before = keptView(side),
    turn = SPLIT.turn,
    lent = sideHere ? asKeptView(sideHere) : null,
    takeBack = () => {
      if (!lent || keptView(side) !== lent) return; // a view kept since stays
      if (before) keepView(side, before);
      else forgetView(side);
    },
    swap = { side, turn, takeBack };
  if (lent) keepView(side, lent);
  SWAPPING = swap;
  let arrived = false;
  try {
    await switchDoc(side, {
      arrive: () => {
        arrived = true;
        SWAPPING = null;
        if (SPLIT.turn !== turn) return; // moved on since: what the person did stays
        savePrefs({ splitDoc: main });
        void openSideDoc(main, mainHere);
      },
      // [다시 시도] is this press again, or the document alone once the pane shows another
      retry: () => void (SPLIT.turn === turn ? swapPanes() : switchDoc(side)),
    });
  } finally {
    if (!arrived) {
      if (SWAPPING === swap) SWAPPING = null;
      takeBack();
    }
  }
}
// One document in both panes: the main pane goes to the side's spot and the side to the main's. While the changes view
// hides the main pane, only the side moves: the main pane's way back stays its own.
function swapSpots(sideHere: SideSpot | null, mainHere: SideSpot | null) {
  if ($('#left').getClientRects().length) {
    if (isMarkdownDoc()) {
      if (sideHere && typeof sideHere.line === 'number') {
        restoreReadingAnchor(sideHere);
        readSpot(true);
      }
    } else if (sideHere && typeof sideHere.page === 'number')
      restoreAnchor({ page: sideHere.page, frac: sideHere.frac });
    saveView();
  }
  if (mainHere && typeof mainHere.page === 'number') placePageSpot(mainHere);
  else placeLineSpot(mainHere && typeof mainHere.line === 'number' ? mainHere : null);
  keepCurrentSideSpot();
}
// [−]/[+] in the head.
function zoomSide(steps: number) {
  zoomSidePages(steps);
  keepCurrentSideSpot();
}
// The document links were drawn again (documents/view-tabs.ts drawDocTabs, SplitPane.docsDrawn): the main pane's
// document, a pair's link or the connection may have moved, and [짝 자리로] follows them - it stands, goes or cannot be
// pressed as they say now -, the head fitted again when it came or went.
function followMainPane() {
  if (SPLIT.open && SPLIT.doc && drawSplitPair()) fitSplitHead();
}
// The light poll noted the documents (documents/flow-polling.ts): [짝 자리로] follows a moved pair (followMainPane), and
// the side document is read again (drawSideDoc) once its build or source is not the one the pane shows (a read that
// failed shows none), unless it is being read already. For the one it shows, only the page pictures that did not come
// are asked for again.
function refreshSide() {
  if (!SPLIT.open || !SPLIT.doc) return;
  followMainPane();
  const doc = SPLIT.doc,
    stamp = noteStamp(doc);
  if (stamp === null || stamp === SIDE_READING) return;
  if (stamp === SIDE_DRAWN) {
    retrySidePictures();
    void retrySideParser(doc, SPLIT.visit);
  } else void drawSideDoc(doc, nextSplitVisit());
}
// The side document stands as its lines because the parser's code did not come: asks for it again and draws the document
// once it is there, as the main pane does (markdown/view.ts retryMarkdownParser). The lines stay until then.
async function retrySideParser(doc: string, visit: number) {
  if ((await sideParserCame()) && SPLIT.open && SPLIT.visit === visit) void drawSideDoc(doc, nextSplitVisit());
}
// The document the side pane shows, for the address (documents/view-tabs.ts setHash): null while it is closed,
// undefined before it boots.
function shownSideDoc() {
  if (!BOOTED) return undefined;
  return SPLIT.open ? SPLIT.doc : null;
}
// A relayout of the frame (layout/flow.ts relayout, its areaShared step: before the main pane fits its pages to what is
// left): the panes stand as the new width allows.
function standSplitPanes() {
  if (multiDoc()) applyOrientation();
}
// The pane's width changed, or the changes view uncovered it, maybe with a drawing made meanwhile: a PDF document's pages
// fit again; a document drawn from its source, which reflowed already, goes back to its line. Either stands at the kept
// spot, which every scroll keeps.
function sideResized() {
  if (!SPLIT.open || !SPLIT.doc) return;
  fitSplitHead();
  const spot = sideSpot(SPLIT.doc);
  if (!drawnFromSource(SPLIT.doc)) refitSidePages(spot && typeof spot.page === 'number' ? spot : null);
  else if (spot && typeof spot.line === 'number') placeLineSpot(spot);
}
// The pane scrolled: its page indicator and its kept spot follow.
function sideScrolled() {
  if (!SPLIT.open) return;
  drawSidePage();
  keepCurrentSideSpot();
}
// The grip moved the pane's share (held within bounds): the panes stand again, and the share is kept on this device.
function setShare(share: number, keep: boolean) {
  setSplitShare(splitShare(share));
  const anchor = topAnchor();
  applyOrientation();
  relayout();
  restoreAnchor(anchor);
  if (keep) savePrefs({ splitShare: SPLIT.share });
}
// The address changed by hand or by a history step (documents/flow-switch.ts followHash, before the main pane's switch):
// a side document it names is shown (the pane opens for it). Nothing before the pane boots.
function followSideHash() {
  if (!BOOTED) return;
  const side = hashSide();
  if (!side || !docInfo(side)) return;
  if (!SPLIT.open) openSplit(side);
  else if (side !== SPLIT.doc) chooseSideDoc(side);
}
// At boot, once the main document is drawn: the kept spots and share, [나란히 보기] offered with two documents or more,
// and the pane opened for a side document the address names.
function bootSplit() {
  BOOTED = true;
  loadSideSpots();
  setSplitShare(splitShare(prefs().splitShare));
  offerSplit(multiDoc());
  standSplitPanes();
  const side = hashSide();
  if (side && docInfo(side) && multiDoc()) openSplit(side);
  else if (side) setSideHash(null);
}

export {
  bootSplit,
  chooseSideDoc,
  closeSplit,
  followMainPane,
  followSideHash,
  keepCurrentSideSpot,
  refreshSide,
  setShare,
  shownSideDoc,
  sideResized,
  sideScrolled,
  standSplitPanes,
  swapPanes,
  toggleSplit,
  zoomSide,
};
