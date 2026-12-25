// ------------------------------------------------ Side by side: the translation pair's place in the side pane
// While the side pane shows the main document's linked translation partner as pages, [짝 자리로] in its head
// (split/view.ts drawSplitPair) moves the side pane - and only the side pane - to the pair place of the paragraph the
// main pane is reading (docs/handbook/viewer.md §나란히 보기, 번역 짝과의 이음매): the server answers where the main
// pane's reading point stands in the partner (GET /api/pair-place), and that place stands at the side pane's own reading
// depth and flashes there. The main pane's document, meta, scroll and kept view are never touched. The press is the
// person's own, so unlike a tab switch's answer (documents/flow-pair.ts) this one has no time limit: it holds while the
// visits it was asked in do.
import { DOC, META, SWITCHSEQ } from '../app/state.ts';
import { $, findMaybe } from '../platform/dom.ts';
import { lineNote } from '../platform/notices.ts';
import { NOTICE_KIND, NOTICE_LIFE } from '../platform/tables.ts';
import { docInfo } from '../documents/state.ts';
import { askPlaceAtPoint } from '../documents/api-pair.ts';
import {
  PAIR_TIMING,
  arrivalNote,
  linkedPartner,
  placeHeight,
  placeOnPage,
  wholeDepth,
} from '../documents/rules-pair.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { PLACE_GAP, flashPairBoxes, pairReadingPoint } from '../pdf/view-pair-place.ts';
import { SPLIT } from './state.ts';
import { keepCurrentSideSpot } from './flow.ts';
import { placePageSpot } from './view-pages.ts';
import { drawnFromSource } from './view.ts';

// The source the side pane's pair-place note is said under: the next press's note takes its place.
const SIDE_PAIR_SOURCE = 'split-pair';
// The visits of the press of [짝 자리로] that waits for its answer - the main pane's switch count and the side pane's
// visit -, or null: another press asks nothing until it comes, unless one of the two has moved on, which drops it.
let SIDE_PAIR_ASKING: { switchCount: number; visit: number } | null = null;

// The side pane's box of page `page`, or null when the pane draws none.
function sidePageBox(page: number) {
  return findMaybe($('#split-body'), '.sp-pg[data-page="' + page + '"]', HTMLElement);
}
// Marks [짝 자리로] as waiting for its answer (aria-busy) or not.
function markSidePairBusy(busy: boolean) {
  const button = findMaybe($('#split-head'), '#split-pair', HTMLElement);
  if (!button) return;
  if (busy) button.setAttribute('aria-busy', 'true');
  else button.removeAttribute('aria-busy');
}
// Puts y down page `page` of the side pane at its reading depth - PAIR_TIMING.pointDepth of the pane's height under its
// top, as the reading point stands in the main pane, or whole in the pane when it is `tall` (a fraction of the page) and
// fits (wholeDepth) -, flashes boxes on the side pane's pages and keeps the pane's spot
// there, so a redraw or a close keeps it. False when the pane draws no box of that page.
function placeSidePair(page: number, y: number, tall: number, boxes: MarkPiece[]) {
  const pageBox = sidePageBox(page);
  if (!pageBox) return false;
  const height = pageBox.getBoundingClientRect().height,
    room = $('#split-body').clientHeight,
    depth = wholeDepth(room * PAIR_TIMING.pointDepth, tall * height, PLACE_GAP, room - PLACE_GAP);
  placePageSpot({ page, frac: height > 0 ? y - depth / height : y });
  flashPairBoxes(boxes, sidePageBox);
  keepCurrentSideSpot();
  return true;
}
// [짝 자리로]: asks where the main pane's reading point stands in its linked partner (askPlaceAtPoint, on the build the
// main pane shows) and moves the side pane to that place (placeOnPage). Nothing is asked unless the side pane shows
// that partner's pages, the connection holds (offlineNow), no press of these visits waits and a page of a build stands
// under the reading point. The answer is put only while the visits it was asked in hold - the side pane's (its document and
// visit: another document chosen, the pane closed and a redraw for a new build each start a new one) and the main
// pane's (its document and switch count) -, the link is still on, and it gives a place on a page (not level none, no
// to.place_error) measured on the build the side pane shows. An answer that gives no place, or none on a page, leaves
// the side pane where it is and says why (arrivalNote) while those visits hold, as a group or section place says it
// came to the start once it is put; any other answer is dropped unsaid, as is a request that fails.
async function moveSideToPair() {
  const side = SPLIT.doc;
  if (!SPLIT.open || !side || !META || offlineNow()) return;
  if (SIDE_PAIR_ASKING?.switchCount === SWITCHSEQ && SIDE_PAIR_ASKING.visit === SPLIT.visit) return;
  if (linkedPartner(docInfo(DOC)) !== side || drawnFromSource(side) || !SPLIT.meta || !sidePageBox(1)) return;
  const point = pairReadingPoint(),
    main = DOC,
    switchCount = SWITCHSEQ,
    visit = SPLIT.visit;
  if (!point || !main) return;
  const asking = { switchCount, visit };
  SIDE_PAIR_ASKING = asking;
  markSidePairBusy(true);
  let answer: PairPlaceAnswer;
  try {
    answer = await askPlaceAtPoint(main, point, META.pages_build);
  } catch (error) {
    return; // silent, as a tab switch's: the side pane stays where it is
  } finally {
    if (SIDE_PAIR_ASKING === asking) {
      SIDE_PAIR_ASKING = null;
      markSidePairBusy(false);
    }
  }
  if (!SPLIT.open || SPLIT.doc !== side || SPLIT.visit !== visit || DOC !== main || SWITCHSEQ !== switchCount) return;
  const to = answer.to,
    place = placeOnPage(to);
  if (
    linkedPartner(docInfo(DOC)) === side &&
    answer.level !== 'none' &&
    to &&
    !to.place_error &&
    SPLIT.meta &&
    to.pdf_build === SPLIT.meta.pages_build &&
    place
  ) {
    if (!placeSidePair(place.page, place.y, placeHeight(to), to.boxes || [])) return;
  } else if (answer.level !== 'none' && !(to && to.place_error)) return;
  const note = arrivalNote(answer);
  if (note)
    lineNote(note, NOTICE_KIND.INFO, null, { literal: true, source: SIDE_PAIR_SOURCE, life: NOTICE_LIFE.TIMER });
}

export { moveSideToPair };
