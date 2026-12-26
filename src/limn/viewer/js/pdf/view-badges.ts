// ----------------------------------- Mark badges on the pages: inside or beside a mark, and how far a press reaches
import { $, findAll } from '../platform/dom.ts';
import { pageInk } from './view-quote.ts';
import { linkRooms, stepOffLinks } from './rules-badge-link.ts';
import type { Box } from './rules-badge-link.ts';
import { COARSE_POINTER_QUERY } from '../app/state.ts';
// Whether a badge starts at its box's own left edge (docs/handbook/viewer.md §모바일 레이아웃): markLeft is the box's
// left as a fraction of the page, pageWidth the page width, pad the room left of the page in the PDF scroller (its
// margin) and reach how far the badge hangs left of the box (markBadgeReach for a mark's number). Only when the margin
// and the offset together are short of the reach would the badge be clipped, and only then does it move in, over the
// text the box points at. Pure.
function markBadgeIn(markLeft: number, pageWidth: number, pad: number, reach: number) {
  return markLeft * pageWidth + pad < reach;
}
// How far a mark's number hangs left of the mark: its drawn width less what lies over the mark (components.css
// --badge-over), so a longer number needs more room than a short one.
const MARK_BADGE_OVER = 6;
/** The room a mark's number needs left of the mark, in px. Without a number (a mark's later pieces) it is 0. */
function markBadgeReach(mark: Element): number {
  const badge = mark.querySelector('button.mark-jump');
  return badge instanceof HTMLElement ? Math.max(0, badge.offsetWidth - MARK_BADGE_OVER) : 0;
}
// A page's room: the room left of it in the PDF scroller, in scroll coordinates (a horizontal scroll does not count),
// its width, and the reach of a pending box's '+' for the primary pointer: {pad, w, reach}. Pages have their own widths
// and a narrower page is centred, so each page has its own margin. null for a page that is not laid out (the changes
// view hides the pages).
function markBadgeRoom(page: Element | null) {
  const pane = $('#left');
  if (!pane || !page || !page.getClientRects().length) return null;
  const rect = page.getBoundingClientRect();
  return {
    pad: rect.left - pane.getBoundingClientRect().left - pane.clientLeft + pane.scrollLeft,
    w: rect.width,
    reach: COARSE_POINTER_QUERY.matches ? 28 : 24,
  };
}
// A badge's room on each side (markHitRooms): the px a neighbour leaves it, null where none limits it.
type HitRoom = { t: number | null; r: number | null; b: number | null; l: number | null };
// How far each mark badge's press area may reach on each side (docs/handbook/viewer.md §모바일 레이아웃): boxes are the
// badges' drawn boxes {x,y,w,h} in one coordinate space and reach the press area's full size. Two badges whose press
// areas would overlap split the gap between their drawn boxes in half, along the axis on which their centres are
// further apart - so a press goes to the nearer badge, and a badge with no close neighbour keeps its whole area.
// Returns one {t,r,b,l} per box: the room in px on that side, or null where no neighbour limits it; 0 where the drawn
// boxes touch or overlap. The boxes are taken from the top down, so a badge meets only those whose centres are within
// reach below it: a book's thousands of badges stand on hundreds of pages, and comparing every two of them froze the
// tab. Pure.
function markHitRooms(boxes: { x: number; y: number; w: number; h: number }[], reach: number) {
  const rooms = boxes.map(() => ({ t: null, r: null, b: null, l: null }));
  const cut = (room: HitRoom, side: keyof HitRoom, value: number) => {
    room[side] = room[side] === null ? value : Math.min(room[side], value);
  };
  const middle = (at: number) => boxes[at].y + boxes[at].h / 2;
  const down = boxes.map((_, at) => at).sort((first, second) => middle(first) - middle(second));
  down.forEach((upper, place) => {
    for (let next = place + 1; next < down.length && middle(down[next]) - middle(upper) < reach; next++) {
      // of two badges on one spot, the first in boxes is the upper one
      const index = Math.min(upper, down[next]),
        later = Math.max(upper, down[next]),
        box = boxes[index],
        other = boxes[later];
      const apartX = other.x + other.w / 2 - (box.x + box.w / 2),
        apartY = other.y + other.h / 2 - (box.y + box.h / 2);
      if (Math.abs(apartX) >= reach) continue;
      if (Math.abs(apartY) >= Math.abs(apartX)) {
        const room = Math.max(0, (Math.abs(apartY) - (box.h + other.h) / 2) / 2);
        cut(rooms[index], apartY >= 0 ? 'b' : 't', room);
        cut(rooms[later], apartY >= 0 ? 't' : 'b', room);
      } else {
        const room = Math.max(0, (Math.abs(apartX) - (box.w + other.w) / 2) / 2);
        cut(rooms[index], apartX >= 0 ? 'r' : 'l', room);
        cut(rooms[later], apartX >= 0 ? 'l' : 'r', room);
      }
    }
  });
  return rooms;
}
// A number's place when its corner has printed text under it: straight left or right to the nearest room free of the
// text (and of the numbers already placed) at the same height, but no further than its own height - a mark at the start
// of a line has the margin right there. null when no room is that near: a number moved out of the middle of a line
// would land in the page's margin, away from the mark it names. left and right bound the search. Pure.
const TEXT_GAP = 3; // between the number and the text beside it, in px
function badgeStep(badge: Box, left: number, right: number, text: Box[]): number | null {
  const beside = text
    .filter((other) => other.y < badge.y + badge.h && other.y + other.h > badge.y)
    .sort((first, second) => first.x - second.x);
  let start = left,
    nearest: number | null = null;
  const consider = (end: number) => {
    if (end - start < badge.w) return;
    const x = Math.max(start, Math.min(badge.x, end - badge.w));
    if (nearest === null || Math.abs(x - badge.x) < Math.abs(nearest - badge.x)) nearest = x;
  };
  for (const other of beside) {
    consider(Math.min(other.x - TEXT_GAP, right));
    start = Math.max(start, other.x + other.w + TEXT_GAP);
  }
  consider(right);
  return nearest !== null && Math.abs(nearest - badge.x) <= badge.h ? nearest : null;
}
// Gives every drawn badge its sides' room (markHitRooms) as --room-t/-r/-b/-l, which the badge's ::after caps its reach
// by (components.css); a side no neighbour limits has no property and reaches the whole way. The boxes are read in the
// viewport, so badges on two pages are neighbours too; the press area is the touch one, 44px (a mouse's 24px lies
// inside it). A link on the page takes its own place out of the press area, and a number that would hide a link moves
// off it (rules-badge-link.ts). Badges that are not laid out (the changes view hides the pages) have no boxes to read:
// nothing is set, and setViewMode measures when the pages show again.
function markHitSides() {
  const badges = findAll(document, '.mark button.mark-jump', HTMLElement);
  if (badges.some((badge) => !badge.getClientRects().length)) return;
  // Two nearby paragraphs can share the same badge position at a small zoom. Separate
  // their numbers before dividing tap targets, without moving the highlighted text.
  const boxes = badges.map((badge) => {
    const rect = badge.getBoundingClientRect();
    const origin = rect.top - (parseFloat(badge.style.marginTop) || 0);
    const page = badge.parentElement?.parentElement;
    const corner = rect.left - (parseFloat(badge.style.translate) || 0);
    return { x: corner, corner, y: origin, w: rect.width, h: rect.height, origin, page };
  });
  const pane = $('#left');
  const start = pane.getBoundingClientRect().left + pane.clientLeft - pane.scrollLeft;
  const end = start + pane.scrollWidth; // the pages can be wider than the pane once zoomed
  const printed = new Map<HTMLElement, Box[]>();
  // The numbers already placed on each page, from the top down, and each page's box: nothing moves before every place is
  // known, so one reading of a page serves all of its numbers.
  const placedOn = new Map<Element | null | undefined, typeof boxes>();
  const pageRects = new Map<HTMLElement, DOMRect>();
  const pageRect = (page: HTMLElement) => {
    const rect = pageRects.get(page) ?? page.getBoundingClientRect();
    pageRects.set(page, rect);
    return rect;
  };
  const linked = new Map<HTMLElement, Box[]>();
  for (const box of [...boxes].sort((left, right) => left.origin - right.origin)) {
    const placed = placedOn.get(box.page) ?? [];
    placedOn.set(box.page, placed);
    if (box.page && /^p[1-9]\d*$/.test(box.page.id)) {
      const page = pageRect(box.page);
      let text = printed.get(box.page);
      if (!text) {
        text = pageInk(Number(box.page.id.slice(1))).map(([x, y, width, height]) => ({
          x: page.left + x * page.width,
          y: page.top + y * page.height,
          w: width * page.width,
          h: height * page.height,
        }));
        printed.set(box.page, text);
      }
      const aside = text.length
        ? badgeStep(box, Math.max(start, page.left - box.w), Math.min(end, page.right + box.w), text.concat(placed))
        : null;
      if (aside !== null) box.x = aside;
    }
    // Scan in each direction once. Do not push the number far away from its paragraph.
    const neighbours = placed.filter((other) => other.x < box.x + box.w && box.x < other.x + other.w);
    const overlaps = (top: number, other: typeof box) => top + 0.5 < other.y + other.h && top + box.h > other.y + 0.5;
    let below = box.origin;
    for (const other of neighbours) if (overlaps(below, other)) below = other.y + other.h + 2;
    if (below !== box.origin && box.page) {
      let above = box.origin;
      for (const other of neighbours.reverse()) if (overlaps(above, other)) above = other.y - box.h - 2;
      const page = pageRect(box.page);
      const distance = (top: number) => Math.abs(top - box.origin);
      const free = [below, above]
        .sort((left, right) => distance(left) - distance(right))
        .find((top) => top >= page.top && top + box.h <= page.bottom && distance(top) <= 2.5 * box.h);
      if (free !== undefined) box.y = free;
    }
    if (box.page) {
      let links = linked.get(box.page);
      if (!links) {
        links = findAll(box.page, '.pdf-ref', HTMLElement).map((link) => {
          const { x, y, width, height } = link.getBoundingClientRect();
          return { x, y, w: width, h: height };
        });
        linked.set(box.page, links);
      }
      const { x, y, width, height } = pageRect(box.page);
      const from = Math.max(start, x - box.w); // the number may hang in the page's margin
      const aside = stepOffLinks(box, links, placed, { x: from, y, w: x + width - from, h: height });
      if (aside) Object.assign(box, { x: aside.x, y: aside.y });
    }
    const next = placed.findIndex((other) => other.y > box.y);
    if (next < 0) placed.push(box);
    else placed.splice(next, 0, box);
  }
  const rooms = markHitRooms(boxes, 44).map((room, index) => {
    const { page, ...box } = boxes[index],
      links = (page && linked.get(page)) || [];
    const reach = (44 - box.h) / 2; // the touch area's reach past the drawn number
    const cut = linkRooms(box, links, {
      t: room.t ?? reach,
      r: room.r ?? reach,
      b: room.b ?? reach,
      l: room.l ?? reach,
    });
    const kept = (side: keyof HitRoom) => (cut[side] < (room[side] ?? reach) ? cut[side] : room[side]);
    return { t: kept('t'), r: kept('r'), b: kept('b'), l: kept('l') };
  });
  badges.forEach((badge, index) => {
    const room = rooms[index],
      px = (value: number | null) => (value === null ? '' : value + 'px'); // '' takes the property off
    const offset = boxes[index].y - boxes[index].origin;
    const shift = boxes[index].x - boxes[index].corner;
    badge.style.translate = shift ? shift + 'px' : '';
    badge.style.marginTop = offset ? offset + 'px' : '';
    badge.style.setProperty('--room-t', px(room.t));
    badge.style.setProperty('--room-r', px(room.r));
    badge.style.setProperty('--room-b', px(room.b));
    badge.style.setProperty('--room-l', px(room.l));
  });
}
export { markBadgeRoom, markBadgeReach, markBadgeIn, markHitSides };
