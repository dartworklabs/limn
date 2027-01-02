// ------------------------------------------------ Marks a badge or card covers
// A pin's mark on the page sits under its badge, the open composer or the panel: where the badge stands (markBadgeSides),
// which marks something covers, and bringing a covered mark into view; the mark Tab stops among them.
import { syncReadingMark } from './view-walk.ts';
import { pageNoSides } from '../pdf/view-pages.ts';
import { $, findAll } from '../platform/dom.ts';
import { pagesBetween } from '../layout/view-page-boxes.ts';
import { markBadgeRoom, markBadgeReach, markBadgeIn, markHitSides } from '../pdf/view-badges.ts';
import { pendingBadgeSide } from '../pdf/input-selection.ts';
import { MARK_HIDDEN, TIP_AT, armedTipElement, hideTip, keyInput } from '../platform/tooltip.ts';
import { endJumpForScroll } from '../layout/flow-scroll.ts';
// Re-decides every page number's place (pageNoSides) and every drawn mark's badge side for its page's width and margin
// now (a zoom, a re-fit or a band change moves both), then how far each badge's press area reaches (markHitSides: the
// badges' distances follow the same width). A mark on a page that is not laid out keeps its side until the page shows
// again.
function markBadgeSides() {
  pageNoSides();
  syncReadingMark();
  const rooms = new Map<HTMLElement | null, ReturnType<typeof markBadgeRoom>>();
  const marks = findAll(document, '.mark', HTMLElement),
    reach = new Map(marks.map((mark) => [mark, markBadgeReach(mark)])); // every width before any class changes
  marks.forEach((mark) => {
    const page = mark.parentElement;
    if (!rooms.has(page)) rooms.set(page, markBadgeRoom(page));
    const room = rooms.get(page);
    if (room) mark.classList.toggle('in', markBadgeIn(Number(mark.dataset.fx), room.w, room.pad, reach.get(mark) ?? 0));
  });
  findAll(document, '.sel.pending', HTMLElement).forEach(pendingBadgeSide);
  markHitSides();
  markCoverSkip();
} // the pending boxes' '+' badges follow the same rule
// A badge no scroll can show is no stop for the keyboard (docs/handbook/viewer.md §모바일 레이아웃): otherwise Tab
// would put the ring on a mark the person cannot see, and its tooltip would float over the box that hides it. The
// covers are the boxes drawn over the pages, each where it is laid out (MARK_COVERS): the panel (#right: the sheet, the
// overlay panel, the closed sheet's bar) and the phone's search rows (#doc-search) when they replace the closed bar.
// A badge is a stop while the pages can scroll it, up or down within their ends, to where it stands whole in the
// pages' view (#left's box within the window) clear of every cover in its columns (markShift) - wherever it stands now,
// so Tab meets the badges under the sheet in turn and brings each out (markReveal). Were the badges a cover is over at
// that moment passed over, Tab from #3 would go past #4 and #5 to #6, whose scroll then shows the two it passed. No
// stop: a badge under the overlay panel (it runs the pages' height), one at the last page's foot the pages end before
// bringing above the sheet, every badge with the sheet pulled up to the document bar. A scroll moves a badge and the
// room it can go to alike, so it moves no stop. A badge off the view's side, on a page zoomed wider than the view, is
// judged where a sideways scroll brings it (markSlide): off to the side it has no cover in its columns, and brought in
// by the browser alone it came to stand under one. A badge whose centre a cover is over now (or one out of view with
// nowhere to show) is hidden (MARK_HIDDEN): a script's focus or the person's scroll can leave the focus on it, and its
// description does not show (platform/tooltip.ts showTip) - one standing over it goes. The boxes are compared, not
// hit-tested: a hit test per badge is too slow for a pass that a scroll pays every frame with many badges on screen;
// the comparison is cheap. Every box is read before any stop is written, and only a stop that changes is written.
const MARK_COVERS = ['#right', '#doc-search'],
  MARK_EDGE = 8; // MARK_EDGE: px a revealed badge keeps clear of a cover or the view's edge
/** The pages' view: #left's box within the window. */
function markView(): { left: number; top: number; right: number; bottom: number } {
  const rect = $('#left').getBoundingClientRect();
  return {
    left: Math.max(rect.left, 0),
    top: Math.max(rect.top, 0),
    right: Math.min(rect.right, window.innerWidth),
    bottom: Math.min(rect.bottom, window.innerHeight),
  };
}
/** The covers' boxes laid out over the view, each cut to it. */
function markCoverBoxes(view: { left: number; top: number; right: number; bottom: number }) {
  const out: { left: number; top: number; right: number; bottom: number }[] = [];
  for (const selector of MARK_COVERS) {
    const cover = $(selector);
    if (!cover || !cover.getClientRects().length) continue;
    const rect = cover.getBoundingClientRect();
    const x0 = Math.max(rect.left, view.left),
      y0 = Math.max(rect.top, view.top),
      x1 = Math.min(rect.right, view.right),
      y1 = Math.min(rect.bottom, view.bottom);
    if (x1 > x0 && y1 > y0) out.push({ left: x0, top: y0, right: x1, bottom: y1 });
  }
  return out;
}
// How far the pages scroll down (px, up negative) to bring the badge's box into a part of the view that none of the
// covers is over in the badge's columns, the scroll kept within [minScroll, maxScroll] (what the pages can still scroll
// up and down): the least such distance, null where no part can hold it. A badge wholly in such a part already is 0 -
// it is not moved, as the browser leaves a control in view - and one brought in stands MARK_EDGE px clear of that
// part's ends where the part has the room. Pure.
function markShift(
  badge: { left: number; top: number; right: number; bottom: number },
  view: { left: number; top: number; right: number; bottom: number },
  covers: { left: number; top: number; right: number; bottom: number }[],
  minScroll: number,
  maxScroll: number,
): number | null {
  let spans = [[view.top, view.bottom]];
  for (const cover of covers) {
    if (cover.right <= badge.left || cover.left >= badge.right) continue;
    spans = spans.flatMap(([top, bottom]) =>
      cover.bottom <= top || cover.top >= bottom
        ? [[top, bottom]]
        : [...(cover.top > top ? [[top, cover.top]] : []), ...(cover.bottom < bottom ? [[cover.bottom, bottom]] : [])],
    );
  }
  const height = badge.bottom - badge.top;
  let best: number | null = null;
  for (const [top, bottom] of spans) {
    if (bottom - top < height) continue;
    const margin = badge.top >= top && badge.bottom <= bottom ? 0 : Math.min(MARK_EDGE, (bottom - top - height) / 2);
    const shift = Math.min(
      maxScroll,
      Math.max(
        minScroll,
        badge.top < top + margin
          ? badge.top - top - margin
          : badge.bottom > bottom - margin
            ? badge.bottom - bottom + margin
            : 0,
      ),
    );
    // the pages end before the badge gets there
    if (badge.top - shift < top - 0.5 || badge.bottom - shift > bottom + 0.5) continue;
    if (best === null || Math.abs(shift) < Math.abs(best)) best = shift;
  }
  return best;
}
// How far the pages scroll sideways (px, left negative) to bring the badge's box into the view's columns, MARK_EDGE px
// clear of their ends where there is room, the scroll kept within [minSlide, maxSlide]: 0 for a badge that stands in them
// already. The columns of a cover that runs the view's height (the overlay panel) are not among them. Pure.
function markSlide(
  badge: { left: number; top: number; right: number; bottom: number },
  view: { left: number; top: number; right: number; bottom: number },
  covers: { left: number; top: number; right: number; bottom: number }[],
  minSlide: number,
  maxSlide: number,
): number {
  if (badge.left >= view.left && badge.right <= view.right) return 0;
  let { left, right } = view;
  for (const cover of covers) {
    if (cover.top > view.top || cover.bottom < view.bottom) continue;
    if (cover.left > left) right = Math.min(right, cover.left);
    else left = Math.max(left, cover.right);
  }
  const margin = Math.max(0, Math.min(MARK_EDGE, (right - left - (badge.right - badge.left)) / 2));
  const slide = badge.left < left + margin ? badge.left - left - margin : Math.max(0, badge.right - right + margin);
  return Math.min(maxSlide, Math.max(minSlide, slide));
}
/** What the pages can still scroll, up and to the left negative. */
function markReach() {
  const pane = $('#left');
  return {
    left: -pane.scrollLeft,
    right: pane.scrollWidth - pane.clientWidth - pane.scrollLeft,
    up: -pane.scrollTop,
    down: pane.scrollHeight - pane.clientHeight - pane.scrollTop,
  };
}
/** How far the pages scroll sideways (markSlide) and down (markShift) to bring a badge to where it shows; down is null
 * where they cannot. Pure. */
function markWay(
  badge: { left: number; top: number; right: number; bottom: number },
  view: { left: number; top: number; right: number; bottom: number },
  covers: { left: number; top: number; right: number; bottom: number }[],
  reach: { left: number; right: number; up: number; down: number },
) {
  const slide = markSlide(badge, view, covers, reach.left, reach.right),
    slid = { left: badge.left - slide, top: badge.top, right: badge.right - slide, bottom: badge.bottom };
  return { slide, shift: markShift(slid, view, covers, reach.up, reach.down) };
}
// The pages that stood in the view, or MARK_PAST px off it, when the covers were last compared.
let COVERED_PAGES: readonly Element[] = [];
const MARK_PAST = 200; // more than a badge hangs past its page
/** Decide which badges are stops for the keyboard and which ones a cover hides now.
 * @param scrolled the pages only scrolled since the last pass: that moves no stop, and hides or shows only the badges of
 * the pages in the view then or now, so no other badge is measured */
function markCoverSkip(scrolled = false) {
  if (!$('#left')) return;
  const view = markView(),
    covers = markCoverBoxes(view),
    reach = markReach();
  const pages = pagesBetween(view.top - MARK_PAST, view.bottom + MARK_PAST),
    drawn = '.mark button.mark-jump';
  const badges = scrolled
    ? [...new Set([...COVERED_PAGES, ...pages])].flatMap((page) => findAll(page, drawn, HTMLElement))
    : findAll(document, drawn, HTMLElement);
  COVERED_PAGES = pages;
  const at = badges.map((badge) => {
    const rect = badge.getBoundingClientRect();
    if (!rect.width) return { stop: 0, hid: false };
    const centerX = rect.left + rect.width / 2,
      centerY = rect.top + rect.height / 2;
    // a stop while the pages can bring it to where it shows, whether in view or not
    const stop = markWay(rect, view, covers, reach).shift === null ? -1 : 0;
    return {
      stop,
      hid:
        centerX >= view.left && centerX < view.right && centerY >= view.top && centerY < view.bottom
          ? covers.some(
              (cover) =>
                centerX >= cover.left && centerX < cover.right && centerY >= cover.top && centerY < cover.bottom,
            )
          : stop < 0,
    };
  });
  badges.forEach((badge, index) => {
    const state = at[index];
    if (badge.tabIndex !== state.stop) badge.tabIndex = state.stop;
    if (state.hid) MARK_HIDDEN.add(badge);
    else MARK_HIDDEN.delete(badge);
  });
  for (const tipTarget of [TIP_AT && TIP_AT.el, armedTipElement])
    if (tipTarget && MARK_HIDDEN.has(tipTarget)) {
      hideTip();
      break;
    }
}
// Scrolls the pages to bring a badge to where it shows (markWay), when they can. It shows something, so a jump on its
// way ends first (endJumpForScroll): its settling would glide the pages back.
function markReveal(badge: HTMLElement) {
  const pane = $('#left'),
    view = markView(),
    rect = badge.getBoundingClientRect();
  if (!rect.width) return;
  const { slide, shift } = markWay(rect, view, markCoverBoxes(view), markReach());
  if (shift === null || !(shift || slide)) return;
  endJumpForScroll();
  pane.scrollBy({ left: slide, top: shift, behavior: 'instant' });
}
// Tab and Shift+Tab bring the badge they reach to where it shows. The browser scrolls a focused control into the pages'
// box only, and on the tablet's or the phone's sheet, under its status line or its closed bar, that can be out of
// sight: the focus would stay under the cover and its description over it. The key moves the focus as its default
// action, in its own task, so a focus that arrives while MARK_TAB is set is the walk's; a focus a script puts on a
// badge (focusPlace, without a scroll) is left where it is. The focus events come before the browser's own scroll for
// the focus, which then finds the badge in view.
let MARK_TAB = false;
function markTabKey(event: KeyboardEvent) {
  if (event.key !== 'Tab') return;
  MARK_TAB = true;
  setTimeout(() => {
    MARK_TAB = false;
  }, 0);
}
// What the covers cover changes without the marks being drawn again: the sheet opens, closes or is dragged to another
// height, the status line comes or goes, the overlay panel slides in, the window is resized, or the pages scroll under
// them. The covers' sizes are watched (the sheet's open and closed heights differ, a status line goes from none to its
// line); a scroll asks again at most once a frame. The keyboard's focus on a badge a cover has come over (the sheet a
// press of Enter on it opened, Ctrl+\ or a height chosen) is brought out again, as the keyboard's focus in a field is
// kept above the touch keyboard; a badge the person scrolls under a cover keeps the focus where it is, as a control
// scrolled out of the window does, and only its description goes - scrolling the pages back would undo the person's own
// scroll, and moving the focus would lose their place in the Tab order. The next Tab goes on from it.
function markCoversMoved() {
  markCoverSkip();
  const focused = document.activeElement;
  if (focused instanceof HTMLElement && MARK_HIDDEN.has(focused) && keyInput()) markReveal(focused);
}
export { markBadgeSides, MARK_COVERS, markCoverSkip, markReveal, MARK_TAB, markTabKey, markCoversMoved };
