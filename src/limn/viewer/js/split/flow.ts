// ------------------------------------------------ Side by side: opening, choosing, swapping, closing
// The side pane (docs/handbook/viewer.md §나란히 보기, ADR-0066): [나란히 보기] opens it on a document of the instance
// beside the main pane, its head chooses another, [⇄] trades the two documents with their reading spots, [×] closes
// it. The main pane stays the viewer it is - pins, selection, search, zoom, the changes view, rebuilds - and the swap
// goes through the main pane's own switch (switchDoc), which keeps a draft and an edit with their document. The
// address names both documents (#doc=<main>&side=<side>), so a reload opens both again.
import { DOC, DOCS, LAYOUT, showsSourceLines } from '../app/state.ts';
import { prefs, savePrefs } from '../platform/prefs.ts';
import { translate } from '../platform/i18n.ts';
import { isRefusal } from '../platform/api.ts';
import { $ } from '../platform/dom.ts';
import { docInfo, isMarkdownDoc } from '../documents/state.ts';
import { hashSide, multiDoc, setSideHash } from '../documents/view-tabs.ts';
import { keepView, keptView, saveView, switchDoc } from '../documents/flow-switch.ts';
import type { KeptView } from '../documents/flow-switch.ts';
import { relayout, restoreAnchor, topAnchor } from '../layout/flow.ts';
import { readSpot, readingAnchor, restoreReadingAnchor } from '../markdown/view-reading.ts';
import { readSideMeta, readSideSource } from './api.ts';
import {
  SPLIT,
  keepSideSpot,
  loadSideSpots,
  nextSplitVisit,
  setSplitDoc,
  setSplitMeta,
  setSplitMtime,
  setSplitOpen,
  setSplitShare,
  sideSpot,
} from './state.ts';
import type { SideSpot } from './state.ts';
import { firstSideDoc, splitShare } from './rules.ts';
import { applyOrientation, drawSplitHead, drawnFromSource, fitSplitHead, offerSplit, showSplit } from './view.ts';
import {
  drawSidePage,
  drawSidePages,
  placePageSpot,
  readPageSpot,
  refitSidePages,
  zoomSidePages,
} from './view-pages.ts';
import { buildSideSource, placeLineSpot, readLineSpot, sideNotice, stopSideParse } from './view-source.ts';

// The build or source stamp of the side document being read now (refreshSide), so that a light poll in the meantime
// does not start the same read again.
let SIDE_READING: string | null = null;
// The side pane's spot in the document it shows now: its page and place, or its source line; null before it is drawn.
function currentSideSpot(): SideSpot | null {
  if (!SPLIT.doc) return null;
  if (drawnFromSource(SPLIT.doc)) return $('#split-body').querySelector('.sp-md') ? readLineSpot() : null;
  return SPLIT.meta ? readPageSpot() : null;
}
// Keeps the spot of the document the pane shows, for its next visit there (sideSpot).
function keepCurrentSideSpot() {
  const spot = currentSideSpot();
  if (SPLIT.doc && spot) keepSideSpot(SPLIT.doc, spot);
}
// The side document's stamp as the light poll last noted it: its build for a PDF document, its source's for one drawn
// from its source.
function noteStamp(doc: string) {
  const entry = docInfo(doc);
  if (!entry) return null;
  return drawnFromSource(doc) ? 'src:' + entry.src_mtime : 'build:' + entry.pages_build;
}
// Reads document doc for the pane's visit and draws it at spot, unless the visit is over by then (another document,
// the pane closed). What is drawn stays until the new drawing is ready, so a redraw never blinks or jumps. A read that
// fails says so in the pane's place.
async function drawSideDoc(doc: string, visit: number, spot: SideSpot | null) {
  const live = () => SPLIT.open && SPLIT.doc === doc && SPLIT.visit === visit,
    body = $('#split-body');
  SIDE_READING = noteStamp(doc);
  try {
    if (drawnFromSource(doc)) {
      const answer = await readSideSource(doc);
      if (!live()) return;
      if (isRefusal(answer)) {
        body.replaceChildren(sideNotice(translate('이 문서는 너무 커서 옆 칸에 그리지 않습니다')));
        setSplitMtime(null);
        return;
      }
      const text = showsSourceLines((docInfo(doc) || { kind: '' }).kind),
        root = await buildSideSource(doc, answer.lines.map(String), text, live);
      if (!root || !live()) return;
      body.replaceChildren(root);
      setSplitMtime(answer.src_mtime);
      placeLineSpot(spot && typeof spot.line === 'number' ? spot : null);
    } else {
      const meta = await readSideMeta(doc);
      if (!live()) return;
      setSplitMeta(meta);
      if (!meta.pages.length) {
        body.replaceChildren(sideNotice(translate('이 문서에는 아직 그린 쪽이 없습니다')));
        return;
      }
      drawSidePages(meta, doc, spot && typeof spot.page === 'number' ? spot : null);
    }
    keepCurrentSideSpot();
  } catch (error) {
    if (live()) body.replaceChildren(sideNotice(translate('이 문서를 읽지 못했습니다. 연결을 확인해 주세요')));
  } finally {
    if (SPLIT.visit === visit) SIDE_READING = null;
  }
}
// Shows document doc in the pane at spot: the document it leaves keeps its spot, a parse of it still waiting ends.
function openSideDoc(doc: string, spot: SideSpot | null) {
  keepCurrentSideSpot();
  stopSideParse();
  setSplitDoc(doc);
  drawSplitHead();
  const body = $('#split-body');
  body.scrollTop = 0;
  const wait = document.createElement('div');
  wait.className = 'md-wait dim';
  wait.textContent = translate('문서를 읽는 중입니다.');
  body.replaceChildren(wait);
  $('#split-page').textContent = '';
  setSideHash(doc);
  return drawSideDoc(doc, SPLIT.visit, spot);
}
// The document the pane showed last on this device, kept in pinPrefs.splitDoc.
function rememberedSideDoc() {
  const doc = prefs().splitDoc;
  return typeof doc === 'string' ? doc : null;
}
// Opens the pane on document doc, or - with none - on the one it showed last, else on the document after the main
// one. The main pane takes its new width at its reading spot, as when the outline opens.
function openSplit(doc?: string | null) {
  if (!multiDoc() || SPLIT.open) return;
  const side =
    doc && docInfo(doc)
      ? doc
      : firstSideDoc(
          DOCS.map((entry) => entry.key),
          DOC,
          rememberedSideDoc(),
        );
  if (!side) return;
  const anchor = topAnchor();
  setSplitOpen(true);
  showSplit(true);
  applyOrientation();
  relayout();
  restoreAnchor(anchor);
  savePrefs({ splitDoc: side });
  void openSideDoc(side, sideSpot(side));
}
// Closes the pane: its spot is kept for the next time, the main pane takes the whole area back at its reading spot,
// and a focus in the pane goes to [나란히 보기].
function closeSplit() {
  if (!SPLIT.open) return;
  keepCurrentSideSpot();
  stopSideParse();
  const focusInside = $('#split').contains(document.activeElement),
    anchor = topAnchor();
  setSplitOpen(false);
  nextSplitVisit();
  showSplit(false);
  $('#split-body').replaceChildren();
  relayout();
  restoreAnchor(anchor);
  setSideHash(null);
  if (focusInside) {
    const button = $('#split-open');
    (button.getClientRects().length ? button : $('#left')).focus({ preventScroll: true });
  }
}
function toggleSplit() {
  if (SPLIT.open) closeSplit();
  else openSplit();
}
// The head's chooser picked document doc.
function chooseSideDoc(doc: string) {
  if (!SPLIT.open || !docInfo(doc) || doc === SPLIT.doc) return;
  savePrefs({ splitDoc: doc });
  void openSideDoc(doc, sideSpot(doc));
}
// A side spot as the main pane keeps a view (KeptView): a page spot without a scale, so the main pane fits the page
// to its own width; a line spot in the layout on screen.
function asKeptView(spot: SideSpot): KeptView {
  return typeof spot.page === 'number'
    ? { page: spot.page, frac: spot.frac, lay: null }
    : { line: spot.line, off: spot.off, lay: LAYOUT };
}
// The main pane's kept view as a side spot; null for none.
function fromKeptView(view: KeptView | undefined): SideSpot | null {
  if (!view) return null;
  if (typeof view.page === 'number') return { page: view.page, frac: view.frac };
  return typeof view.line === 'number' ? { line: view.line, off: view.off } : null;
}
// [⇄]: the two panes trade documents, each at the spot the other had. Two documents: the main pane switches to the
// side's (switchDoc: the draft and an edit stay with the document left) at the side's spot, and the pane then shows
// the document the main pane left, at its spot. One document in both panes: the two spots trade.
async function swapPanes() {
  if (!SPLIT.open || !SPLIT.doc || !DOC) return;
  const main = DOC,
    side = SPLIT.doc,
    sideHere = currentSideSpot();
  if (side === main) {
    swapSpots(sideHere);
    return;
  }
  saveView();
  const mainView = keptView(main);
  if (sideHere) keepView(side, asKeptView(sideHere));
  await switchDoc(side);
  if (DOC !== side || !SPLIT.open) return; // the switch did not happen: both panes stay as they were
  savePrefs({ splitDoc: main });
  await openSideDoc(main, fromKeptView(mainView));
}
// One document in both panes: the main pane goes to the side's spot and the side to the main's.
function swapSpots(sideHere: SideSpot | null) {
  let mainHere: SideSpot | null = null;
  if (isMarkdownDoc()) {
    const anchor = readingAnchor();
    if (anchor) mainHere = { line: anchor.line, off: anchor.off };
    if (sideHere && typeof sideHere.line === 'number') {
      restoreReadingAnchor({ line: sideHere.line, off: sideHere.off, top: 0 });
      readSpot(true);
    }
  } else {
    const anchor = topAnchor();
    if (anchor) mainHere = { page: anchor.page, frac: anchor.frac };
    if (sideHere && typeof sideHere.page === 'number') restoreAnchor({ page: sideHere.page, frac: sideHere.frac });
  }
  saveView();
  if (mainHere && typeof mainHere.page === 'number') placePageSpot(mainHere);
  else placeLineSpot(mainHere && typeof mainHere.line === 'number' ? mainHere : null);
  keepCurrentSideSpot();
}
// [−]/[+] in the head.
function zoomSide(steps: number) {
  zoomSidePages(steps);
  keepCurrentSideSpot();
}
// The light poll noted the documents (documents/flow-polling.ts): the side document is drawn again, at its spot, once
// its build or source is not the one drawn - and not already being read.
function refreshSide() {
  if (!SPLIT.open || !SPLIT.doc) return;
  const doc = SPLIT.doc,
    entry = docInfo(doc),
    stamp = noteStamp(doc);
  if (!entry || stamp === null || stamp === SIDE_READING) return;
  const drawn = drawnFromSource(doc)
    ? SPLIT.mtime === null || entry.src_mtime === SPLIT.mtime
    : !SPLIT.meta || !entry.pages_build || entry.pages_build === SPLIT.meta.pages_build;
  if (drawn) return;
  void drawSideDoc(doc, nextSplitVisit(), currentSideSpot());
}
// A relayout of the frame (layout/flow.ts relayout, its areaShared step: before the main pane fits its pages to what is
// left): the panes stand as the new width allows.
function standSplitPanes() {
  if (SPLIT.open) applyOrientation();
}
// The pane's width or height changed: a PDF document's pages fit again; a document drawn from its source, which
// reflowed already, goes back to the line it was at.
function sideResized() {
  if (!SPLIT.open || !SPLIT.doc) return;
  fitSplitHead();
  if (!drawnFromSource(SPLIT.doc)) {
    refitSidePages();
    drawSidePage();
    return;
  }
  const spot = sideSpot(SPLIT.doc);
  if (spot && typeof spot.line === 'number') placeLineSpot(spot);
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
// The address changed by hand or by a history step: a side document it names is shown (the pane opens for it).
function followSideHash() {
  const side = hashSide();
  if (!side || !docInfo(side)) return;
  if (!SPLIT.open) openSplit(side);
  else if (side !== SPLIT.doc) chooseSideDoc(side);
}
// At boot, once the main document is drawn: the kept spots and share, [나란히 보기] offered with two documents or more,
// and the pane opened for a side document the address names.
function bootSplit() {
  loadSideSpots();
  setSplitShare(splitShare(prefs().splitShare));
  offerSplit(multiDoc());
  const side = hashSide();
  if (side && docInfo(side) && multiDoc()) openSplit(side);
  else if (side) setSideHash(null);
  window.addEventListener('hashchange', followSideHash);
}

export {
  bootSplit,
  chooseSideDoc,
  closeSplit,
  refreshSide,
  setShare,
  sideResized,
  sideScrolled,
  standSplitPanes,
  swapPanes,
  toggleSplit,
  zoomSide,
};
