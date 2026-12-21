// ------------------------------------------------ The translation pair's place on the pages
// What documents' pairPlaces seam (documents/state-seams.ts) asks of the pages: the reading point a switch asks the
// pair place of and its depth, the scroll that brings the answer's place to the depth that point stood at, and the
// flash on the answer's boxes as the pages arrive.
import { $, findAll } from '../platform/dom.ts';
import { arrivalWatch, endJumpForScroll, glideTo } from '../layout/flow-scroll.ts';
import { META } from '../app/state.ts';
import { PAIR_TIMING } from '../documents/rules-pair.ts';
import type { ReadingPoint } from '../documents/state-seams.ts';
import { popoverFreeArea } from './view-area.ts';
import { pointedX } from './input-pair-point.ts';
import { boxOnFrac, newBox } from './input-selection.ts';
// How long a flash box stays when no animation runs to end it (reduced motion): the two pulses of `.sel.flash`.
const PAIR_FLASH_MS = 1200;

// The height, in the viewport, of the reading point: PAIR_TIMING.pointDepth of the free PDF area (popoverFreeArea)
// down.
function readingHeight(area: { top: number; bottom: number }) {
  return area.top + (area.bottom - area.top) * PAIR_TIMING.pointDepth;
}
// How far under the PDF pane's top the reading point stands (px).
function pairReadingDepth() {
  return readingHeight(popoverFreeArea()) - $('#left').getBoundingClientRect().top;
}
// The reading point: PAIR_TIMING.pointDepth of the free PDF area's height (popoverFreeArea) down, on the page under the
// area's middle at that height, read there. Across that page it stands where the person last pointed on the main
// pane's pages (pdf/input-pair-point.ts pointedX: a mouse move, a tap, the focus) - the column being read, on a page
// set in two columns - while that x lies within the free area; at the area's middle otherwise (nothing pointed at yet,
// or the place pointed at is scrolled or zoomed out of view); a point across it where pointed carries the middle too,
// to ask when that column has no text there (documents/api-pair.ts askPlaceAtPoint). Null when no page is under the
// point, or no build is on screen (the document is drawn from its source or has never built), or the pages are not
// laid out (the changes view hides the PDF area: every box is empty).
function pairReadingPoint(): ReadingPoint | null {
  if (!META || !META.pages_build) return null;
  const area = popoverFreeArea(),
    middle = (area.left + area.right) / 2,
    y = readingHeight(area),
    pointed = pointedX();
  for (const pageElement of findAll($('#doc'), '.pg', HTMLElement)) {
    const rect = pageElement.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    if (middle < rect.left || middle > rect.right || y < rect.top || y > rect.bottom) continue;
    const across = pointed === null ? middle : rect.left + pointed * rect.width,
      x = across >= area.left && across <= area.right ? across : middle,
      point: ReadingPoint = {
        page: Number(pageElement.dataset.page),
        x: (x - rect.left) / rect.width,
        y: (y - rect.top) / rect.height,
        depth: y - $('#left').getBoundingClientRect().top,
        pageHeight: rect.height,
      };
    if (x !== middle) point.middle = (middle - rect.left) / rect.width;
    return point;
  }
  return null;
}
// #left's scrollTop that puts the place y down a page box depth px under the PDF pane's top, as far as the pages
// scroll.
function depthScrollTop(pageBox: HTMLElement, y: number, depth: number) {
  const pdfArea = $('#left'),
    rect = pageBox.getBoundingClientRect(),
    want = pdfArea.getBoundingClientRect().top + depth;
  return Math.max(
    0,
    Math.min(
      pdfArea.scrollHeight - pdfArea.clientHeight,
      Math.round(pdfArea.scrollTop + rect.top + y * rect.height - want),
    ),
  );
}
// Glides the pages to the place y down page `page`, depth px under the PDF pane's top, and watches the arrival as a
// page jump does (pdf/view-page-jump.ts arrivePage): a page that settles elsewhere is glided the rest. Instant, the
// pages stand there at once, as a kept view is restored (layout/flow.ts restoreAnchor), after the jump on its way is
// ended (endJumpForScroll), whose settling would take them back to its own place: nothing is on its way to watch.
function placeAtDepth(page: number, y: number, depth: number, instant?: boolean) {
  const pageBox = document.getElementById('p' + page);
  if (!pageBox) return;
  if (instant) {
    endJumpForScroll();
    $('#left').scrollTop = depthScrollTop(pageBox, y, depth);
    return;
  }
  glideTo(depthScrollTop(pageBox, y, depth));
  arrivalWatch(() => {
    const currentBox = document.getElementById('p' + page);
    return currentBox ? depthScrollTop(currentBox, y, depth) : null;
  });
}
// Takes the flash boxes away, in the main pane and the side pane, and stops waiting for the press that would.
function clearPairFlash() {
  document.removeEventListener('pointerdown', clearPairFlash, true);
  for (const box of findAll(document, '.sel[data-pair-flash]', HTMLElement)) box.remove();
}
// The main pane's box of page `page`, or null while it is not drawn.
function mainPageBox(page: number) {
  return document.getElementById('p' + page);
}
// Flashes a box over each piece on its page box (pageBox: the main pane's, or the side pane's for split/flow-pair.ts),
// as a composer's box is drawn (newBox) and pulsed (pdf/view-figure.ts showElementBox), marked data-pair-flash. The
// boxes are no selection: the selection is the composer's own box (COMPOSE.box), which these never become. They go when
// the flash ends and at the next press, whichever comes first; a flash replaces the one before it, in either pane.
function flashPairBoxes(boxes: MarkPiece[], pageBox: (page: number) => HTMLElement | null = mainPageBox) {
  clearPairFlash();
  let drawn = 0;
  for (const piece of boxes) {
    const pageElement = pageBox(piece.page);
    if (!pageElement) continue;
    drawn += 1;
    const box = newBox(pageElement);
    box.dataset.pairFlash = '';
    boxOnFrac(box, piece.frac);
    void box.offsetWidth;
    box.classList.add('flash');
    box.addEventListener('animationend', () => box.remove(), { once: true });
    if (!box.getAnimations().length) setTimeout(() => box.remove(), PAIR_FLASH_MS);
  }
  if (drawn) document.addEventListener('pointerdown', clearPairFlash, { capture: true, once: true });
}
export { flashPairBoxes, pairReadingDepth, pairReadingPoint, placeAtDepth };
