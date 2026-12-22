// ----------------------------------- Mark badges on the pages: inside or beside a mark, and how far a press reaches
import { $, findAll } from '../platform/dom.ts';
import { pageInk } from './view-quote.ts';
import { COARSE_POINTER_QUERY } from '../app/state.ts';
// Whether a mark's number badge goes inside the mark (docs/handbook/viewer.md §모바일 레이아웃): markLeft is the mark's
// left as a fraction of the page, pageWidth the page width, pad the room left of the page in the PDF scroller (its
// margin) and reach how far the badge hangs left of the mark (the measured width plus 2px for longer numbers). Only when the margin
// and the offset together are short of the reach would the badge be clipped, and only then does it sit in the mark's
// top-left corner - inside, it covers the text the mark points at. Pure.
function markBadgeIn(markLeft: number, pageWidth: number, pad: number, reach: number) {
  return markLeft * pageWidth + pad < reach;
}
// A page's room: the room left of it in the PDF scroller, in scroll coordinates (a horizontal scroll does not count),
// its width, and the badge's reach for the primary pointer: {pad, w, reach}. Pages have their own widths and a narrower
// page is centred, so each page has its own margin. null for a page that is not laid out (the changes view hides the
// pages).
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
// boxes touch or overlap. Pure.
function markHitRooms(boxes: { x: number; y: number; w: number; h: number }[], reach: number) {
  const rooms = boxes.map(() => ({ t: null, r: null, b: null, l: null }));
  const cut = (room: HitRoom, side: keyof HitRoom, value: number) => {
    room[side] = room[side] === null ? value : Math.min(room[side], value);
  };
  boxes.forEach((box, index) => {
    for (let j = index + 1; j < boxes.length; j++) {
      const other = boxes[j];
      const apartX = other.x + other.w / 2 - (box.x + box.w / 2),
        apartY = other.y + other.h / 2 - (box.y + box.h / 2);
      if (Math.abs(apartX) >= reach || Math.abs(apartY) >= reach) continue;
      if (Math.abs(apartY) >= Math.abs(apartX)) {
        const room = Math.max(0, (Math.abs(apartY) - (box.h + other.h) / 2) / 2);
        cut(rooms[index], apartY >= 0 ? 'b' : 't', room);
        cut(rooms[j], apartY >= 0 ? 't' : 'b', room);
      } else {
        const room = Math.max(0, (Math.abs(apartX) - (box.w + other.w) / 2) / 2);
        cut(rooms[index], apartX >= 0 ? 'r' : 'l', room);
        cut(rooms[j], apartX >= 0 ? 'l' : 'r', room);
      }
    }
  });
  return rooms;
}
// Fit the number in the nearest gap at this height. Account for both columns
// and for any numbers already placed, without moving the underlying annotation.
interface Obstacle {
  x: number;
  y: number;
  w: number;
  h: number;
}
function badgeGap(box: Obstacle, top: number, left: number, right: number, obstacles: Obstacle[], gap: number) {
  let start = left,
    nearest: number | undefined;
  const consider = (end: number) => {
    if (end - start < box.w) return;
    const x = Math.max(start, Math.min(box.x, end - box.w));
    if (nearest === undefined || Math.abs(x - box.x) < Math.abs(nearest - box.x)) nearest = x;
  };
  for (const other of obstacles) {
    if (other.y >= top + box.h + 2 || other.y + other.h <= top - 2) continue;
    consider(Math.min(other.x - gap, right));
    start = Math.max(start, other.x + other.w + gap);
  }
  consider(right);
  return nearest;
}

// Gives every drawn badge its sides' room (markHitRooms) as --room-t/-r/-b/-l, which the badge's ::after caps its reach
// by (components.css); a side no neighbour limits has no property and reaches the whole way. The boxes are read in the
// viewport, so badges on two pages are neighbours too; the press area is the touch one, 44px (a mouse's 24px lies
// inside it). Badges that are not laid out (the changes view hides the pages) have no boxes to read: nothing is set,
// and setViewMode measures when the pages show again.
function markHitSides() {
  const badges = findAll(document, '.mark button.mark-jump', HTMLElement);
  if (!badges.length || badges.some((badge) => !badge.getClientRects().length)) return;
  // Two nearby paragraphs can share the same badge position at a small zoom. Separate
  // their numbers before dividing tap targets, without moving the highlighted text.
  const boxes = badges.map((badge) => {
    const rect = badge.getBoundingClientRect();
    const origin = rect.top - (parseFloat(badge.style.marginTop) || 0);
    const page = badge.parentElement?.parentElement;
    const initial = rect.left - (parseFloat(badge.style.translate) || 0);
    return { x: initial, initial, y: origin, w: rect.width, h: rect.height, origin, page };
  });
  const pane = $('#left');
  const start = pane.getBoundingClientRect().left + pane.clientLeft - pane.scrollLeft;
  const end = start + pane.clientWidth;
  const ink = new Map<HTMLElement, Obstacle[]>();
  const placed: typeof boxes = [];
  for (const box of [...boxes].sort((left, right) => left.origin - right.origin)) {
    if (box.page && /^p[1-9]\d*$/.test(box.page.id)) {
      const rect = box.page.getBoundingClientRect();
      let lines = ink.get(box.page);
      if (!lines) {
        lines = pageInk(Number(box.page.id.slice(1))).map(([x, y, width, height]) => ({
          x: rect.left + x * rect.width,
          y: rect.top + y * rect.height,
          w: width * rect.width,
          h: height * rect.height,
        }));
        ink.set(box.page, lines);
      }
      if (lines.length) {
        const obstacles = lines
          .concat(placed.filter((other) => other.page === box.page))
          .sort((first, second) => first.x - second.x);
        const left = Math.max(start, rect.left - box.w - 2),
          right = Math.min(Math.max(rect.right, end), rect.right + box.w + 2);
        const offsets = [0, 1, -1, 2, -2, 3, -3];
        for (const step of offsets) {
          const y = box.origin + step * (box.h + 2);
          if (step && (y < rect.top || y + box.h > rect.bottom)) continue;
          const x = badgeGap(box, y, left, right, obstacles, 3) ?? badgeGap(box, y, left, right, obstacles, 1);
          if (x === undefined) continue;
          box.x = x;
          box.y = y;
          break;
        }
        placed.push(box);
        continue;
      }
    }
    // Scan in each direction once. Do not push the number far away from its paragraph.
    const neighbours = placed.filter(
      (other) => other.page === box.page && other.x < box.x + box.w && box.x < other.x + other.w,
    );
    const overlaps = (top: number, other: typeof box) => top + 0.5 < other.y + other.h && top + box.h > other.y + 0.5;
    let below = box.origin;
    for (const other of neighbours) if (overlaps(below, other)) below = other.y + other.h + 2;
    if (below !== box.origin && box.page) {
      let above = box.origin;
      for (const other of neighbours.reverse()) if (overlaps(above, other)) above = other.y - box.h - 2;
      const page = box.page.getBoundingClientRect();
      const distance = (top: number) => Math.abs(top - box.origin);
      const free = [below, above]
        .sort((left, right) => distance(left) - distance(right))
        .find((top) => top >= page.top && top + box.h <= page.bottom && distance(top) <= 2.5 * box.h);
      if (free !== undefined) box.y = free;
    }
    const next = placed.findIndex((other) => other.y > box.y);
    if (next < 0) placed.push(box);
    else placed.splice(next, 0, box);
  }
  const rooms = markHitRooms(boxes, 44);
  badges.forEach((badge, index) => {
    const room = rooms[index],
      px = (value: number | null) => (value === null ? '' : value + 'px'); // '' takes the property off
    const offset = boxes[index].y - boxes[index].origin;
    const shift = boxes[index].x - boxes[index].initial;
    badge.style.translate = shift ? shift + 'px' : '';
    badge.style.marginTop = offset ? offset + 'px' : '';
    badge.style.setProperty('--room-t', px(room.t));
    badge.style.setProperty('--room-r', px(room.r));
    badge.style.setProperty('--room-b', px(room.b));
    badge.style.setProperty('--room-l', px(room.l));
  });
}
export { markBadgeRoom, markBadgeIn, markHitSides };
