// ------------------------------------------------ Drag selection (mouse/touch/pen - one Pointer Events path)
// Mouse: a drag follows text or draws an area. Touch/pen: the same gesture works only in selection mode
// (SELMODE), and a tap does quick selection; outside selection mode, scroll/pinch zoom work as usual and a
// long-press does quick selection. Only pages get touch-action:none in selection mode (a one-finger drag is
// handled by this code, two fingers by the app zoom - §PDF 영역 전용 확대).
// Coordinates are computed as fractions within the page from clientX/Y and getBoundingClientRect on the same
// basis (the layout viewport), so they stay correct even during a pinch zoom.
import { dismissReference } from './view-reference.ts';
import {
  DOC,
  PAGE_SCALE,
  LAYOUT,
  META,
  knownMeta,
  REPICK,
  setRepickBox,
  REPLY,
  SELMODE,
  SIDE_OPEN,
  isFigureKind,
  COMPOSE,
  EDITOR,
  setComposeBox,
} from '../app/state.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { translate } from '../platform/i18n.ts';
import { SWALLOW_CLICK, setSwallowClick } from '../platform/tooltip.ts';
import { dragPage, followedText, inTime, initialChoice, selectMode } from './view-quote.ts';
import type { DragChoice, Stroke } from './view-quote.ts';
import type { SearchPage } from './flow.ts';
import { columnAt, paragraphStroke, passageSeed, passageTextAt } from './view-passage.ts';
import { fitScale, zoomTo } from './view-pages.ts';
import { $, eventElement, namesButtons, releaseLost } from '../platform/dom.ts';
import { LAYOUT_MODE } from '../app/rules-tables.ts';
import { isMarkdownDoc } from '../documents/state.ts';
import { LONGPRESS_MS } from '../layout/input.ts';
import { endJumpForScroll } from '../layout/flow-scroll.ts';
import { markBadgeIn, markBadgeRoom } from './view-badges.ts';
import { pageSelection } from './state-seams.ts';

// The pin a badge drag is placing again: its number, the box it stands on (a region pin's, which moves whole; empty
// for a line pin, whose drag sends a probe instead - docs/adr/0051-pin-badge-drag-reposition.md D3, D7), and which of
// the two it is. On the drag itself, `began` marks a re-place the drag turned on, so cancelling it turns that off
// again. `buttons`: namesButtons of its press.
type BadgeMove = { id: number; frac: number[]; region: boolean };
let DRAG: {
    pg: HTMLElement;
    sx: number;
    sy: number;
    id: number;
    mouse: boolean;
    buttons: boolean;
    cx: number;
    cy: number;
    box: HTMLElement | null;
    badge?: boolean;
    move?: BadgeMove | null;
    began?: boolean;
    lastText?: Stroke;
  } | null = null,
  LONG_PRESS: { id: number; pg: HTMLElement; cx: number; cy: number; t: ReturnType<typeof setTimeout> } | null = null;
const clampUnit = (value: number) => Math.min(1, Math.max(0, value));
const TAP_SLOP = 8,
  QUICK_HALF_WIDTH = 0.07,
  QUICK_HALF_HEIGHT = 0.006,
  QUICK_FIGURE_HALF = 0.004;
function fracAt(pageElement: HTMLElement, clientX: number, clientY: number) {
  const rect = pageElement.getBoundingClientRect();
  return [clampUnit((clientX - rect.left) / rect.width), clampUnit((clientY - rect.top) / rect.height)];
}
function newBox(pageElement: HTMLElement) {
  const box = document.createElement('div');
  box.className = 'sel';
  pageElement.appendChild(box);
  return box;
}
// The pending box's badge - the composer's '새 핀', a re-place's '새 위치': a '+' outside the box's left edge at its
// top, or in its top-left corner when the page margin has no room (pendingBadgeSide). The name is for screen readers
// only: a visible tag above the box would cover the text line above it.
function pendingBadge(box: HTMLElement, name: string) {
  setHtml(box, html`<i aria-hidden="true">${lucideIcon('plus')}</i><span class="sr-only">${translate(name)}</span>`);
  pendingBadgeSide(box);
}
// Decides a pending box's badge side by the mark rule (markBadgeIn) for its left edge, its page's width and margin now.
function pendingBadgeSide(box: HTMLElement) {
  const room = markBadgeRoom(box.parentElement);
  if (room)
    box.classList.toggle('in', markBadgeIn((parseFloat(box.style.left) || 0) / 100, room.w, room.pad, room.reach));
}
// Sizes a box (page fractions) between the drag's start point and the point (x, y).
function drawBox(box: HTMLElement, startX: number, startY: number, x: number, y: number) {
  Object.assign(box.style, {
    left: Math.min(startX, x) * 100 + '%',
    top: Math.min(startY, y) * 100 + '%',
    width: Math.abs(x - startX) * 100 + '%',
    height: Math.abs(y - startY) * 100 + '%',
  });
}
// Which pending box a piece box beside it belongs to: the composing selection's '새 핀' or a re-place's '새 위치'. The
// two can be open at once - a re-place drops only an unfinished selection - so each piece box names its owner and is
// only ever taken off by it (docs/adr/0051-pin-badge-drag-reposition.md D5).
type PendingOwner = 'compose' | 'repick';
// A box of a pending box's range other than the pending box itself. The lines a range covers may print as several
// blocks, and each is drawn as a box of its own on the page it stands on; the pending box is the first of them, so
// everything that is the one place - the identity a click-off compares, the box the note popover belongs to - stays
// that box. The popover stands by every piece in view, the pending box and these (placeSelectionPopover).
// The boxes beside it carry .sel-part and their owner's name, which is how they are found again and taken off.
function newSelectionPart(pageElement: HTMLElement, owner: PendingOwner) {
  const part = document.createElement('div');
  part.className = 'sel pending sel-part';
  part.dataset.owner = owner;
  pageElement.appendChild(part);
  return part;
}
/** The boxes drawn beside the owner's pending box for its range's other pieces, in document order (page by page, and
 * on a page in the order they were drawn); empty when the range prints as one piece. */
function selectionParts(owner: PendingOwner) {
  return document.querySelectorAll('.sel-part[data-owner=' + owner + ']');
}
function clearSelectionParts(owner: PendingOwner) {
  selectionParts(owner).forEach((part) => part.remove());
}
// Puts the composing selection on the pieces its chosen lines print as (docs/adr/0049-pin-marks-follow-the-range.md):
// its own box on the first piece whose page is drawn, a box beside it for each piece after that, each appended to the
// page its piece names. A piece on a page that is not drawn gets nothing.
//
// With no piece to draw, a box that stands on pieces goes back to the rectangle that was dragged, so a range the
// server has no answer for never leaves the person looking at lines the pin will not carry; a box that never left the
// drag is not touched at all, which is what a selection on a build with nothing to measure against draws.
function snapSelectionBox(
  box: HTMLElement | null,
  pieces: MarkPiece[],
  dragged: { page: number; frac: number[] } | null,
  owner: PendingOwner,
  quoted = false,
) {
  if (!box) return;
  clearSelectionParts(owner);
  let drew = false;
  for (const piece of pieces) {
    const pageElement = document.getElementById('p' + piece.page);
    if (!pageElement) continue;
    if (!drew) boxOnPage(box, pageElement);
    const part = drew ? newSelectionPart(pageElement, owner) : box;
    if (drew && quoted) part.classList.add('quoted');
    boxOnFrac(part, piece.frac);
    drew = true;
  }
  if (drew) {
    box.dataset.snap = '1';
    pendingBadgeSide(box);
    return;
  }
  if (!box.dataset.snap) return;
  const pageElement = dragged && document.getElementById('p' + dragged.page);
  if (!dragged || !pageElement) return; // the drag's page is not drawn: the box keeps its mark, to be put back later
  delete box.dataset.snap;
  boxOnPage(box, pageElement);
  boxOnFrac(box, dragged.frac);
  pendingBadgeSide(box);
}
// Moves a box onto the page it belongs to, and only then: a box put back where it already is would go last among that
// page's children on every redraw, over the pin marks it stood under, and an animation running on it would be cut.
function boxOnPage(box: HTMLElement, pageElement: HTMLElement) {
  if (box.parentElement !== pageElement) pageElement.appendChild(box);
}
// Sizes a box over one page box [x, y, w, h], the shape a piece and a drag are both kept in. The four numbers are
// written as they are rather than turned into two corners for drawBox and back: x + w - x is not w in binary, so the
// round trip would leave a box put back on the drag a hair's breadth off the one the drag itself drew.
function boxOnFrac(box: HTMLElement, frac: number[]) {
  Object.assign(box.style, {
    left: frac[0] * 100 + '%',
    top: frac[1] * 100 + '%',
    width: frac[2] * 100 + '%',
    height: frac[3] * 100 + '%',
  });
}
// Ends the drag under way without a selection: its box goes, and a re-place it turned on ends.
function cancelDrag() {
  if (DRAG && DRAG.box) DRAG.box.remove();
  if (DRAG) badgeDragUndo(DRAG);
  setMovingPin(null);
  DRAG = null;
}
// Whether the drag under way can no longer end in a selection: its release never came (releaseLost), or its page left the
// screen (a build with another page count, another document), where no point of the page can be measured. The caller
// cancels it.
function dragLost(drag: NonNullable<typeof DRAG>, event: PointerEvent) {
  return !drag.pg.isConnected || (event.type === 'pointermove' && releaseLost(drag.buttons, event));
}
function cancelLongPress() {
  if (LONG_PRESS) {
    clearTimeout(LONG_PRESS.t);
    LONG_PRESS = null;
  }
}
// Prevents the default behavior of a mouse press on a page (focus shift, image dragging), so the note field keeps its
// focus.
$('#doc').addEventListener('mousedown', (event: MouseEvent) => {
  const target = eventElement(event);
  if (event.button === 0 && target && target.closest('.pg')) event.preventDefault();
});
// A quick selection made by a long-press or a [선택]-mode tap opens the panel or sheet under the finger, and the click
// that follows the touch would land on it (it would open an edit, switch the kind, focus the note) - that one click is
// swallowed (SWALLOW_CLICK). LONG_PRESS_PICKED = the pointer whose long-press already picked. TAP/LAST_TAP = double-tap
// zoom (touch, outside [선택] mode).
let LONG_PRESS_PICKED: number | null = null,
  TAP: { id: number; pg: HTMLElement; x: number; y: number; t: number } | null = null,
  LAST_TAP: { t: number; x: number; y: number } | null = null;
// ------------------------------------------------ A pin's number badge dragged to place the pin again
// docs/adr/0051-pin-badge-drag-reposition.md. The badge is the handle (D1); the mark boxes keep pointer-events:none, so
// a drag across one is a new selection as it always was.
//
// The box a badge drag of a region pin puts the pin's box at: `place` = the pin's box [x, y, w, h] on its page, moved
// by moveX, moveY (fractions of that same page). The box keeps its size and stays on the page - a drop that would push
// an edge past it slides the box back inside - so a drag moves the pin within its page and a drop is never off it (D4,
// D7). The moved ends are rounded to six places (under a thousandth of a pixel on any page), so a box put back where
// it was reads as the fractions it came with and not as their floating-point dust. Pure.
function badgeDrop(place: number[], moveX: number, moveY: number) {
  const width = place[2],
    height = place[3],
    round = (value: number) => Math.round(value * 1e6) / 1e6;
  return [
    round(Math.min(Math.max(0, place[0] + moveX), Math.max(0, 1 - width))),
    round(Math.min(Math.max(0, place[1] + moveY), Math.max(0, 1 - height))),
    width,
    height,
  ];
}
// How far a press that started at (startX, startY) has come to (x, y), as fractions of page pageElement - read on
// fracAt's basis (the layout viewport), so a pinch zoom leaves it right. A page with no size on screen has moved
// nothing.
function fracMove(pageElement: HTMLElement, startX: number, startY: number, x: number, y: number) {
  const rect = pageElement.getBoundingClientRect();
  return [rect.width ? (x - startX) / rect.width : 0, rect.height ? (y - startY) / rect.height : 0];
}
// The rectangle badge drag `drag` asks the server about with the pointer at (x, y), as the two corners
// [x0, y0, x1, y1] finishRect takes. A line pin sends the probe a tap and a long-press already send - about one text
// line at the pointer (quickBox), clamped into the page - because the pin's own first piece is as tall as its whole
// paragraph: moved by less than its own height it covers the old paragraph and the new one alike, and which of them
// the server's sample grid lands in most is not something a person can aim (D3). A region pin has no line range to
// measure, and the area it covers is itself what the pin points at, so its box moves whole (D7).
function badgeAt(drag: { pg: HTMLElement; cx: number; cy: number; move?: BadgeMove | null }, x: number, y: number) {
  const move = drag.move;
  if (!move) return [0, 0, 0, 0];
  if (!move.region) {
    const [atX, atY] = fracAt(drag.pg, x, y);
    return quickBox(atX, atY, false);
  }
  const [moveX, moveY] = fracMove(drag.pg, drag.cx, drag.cy, x, y),
    place = badgeDrop(move.frac, moveX, moveY);
  return [place[0], place[1], place[0] + place[2], place[1] + place[3]];
}
// The pin a press on badge `badge` would place again, or null when this press moves nothing. Which pins may be placed
// again, and where each stands now, is the re-place's own judgement (composer/flow-repick.ts badgeMovePin, reached
// through the seam since the pages may not import the composer): a figure document, a pin whose place is fixed, one
// with no usable box, a region pin whose box has no size to move, and a finger outside the re-place mode for that very
// pin all answer null there. The badge keeps the two gestures a finger already has on it - the long-press tooltip and,
// in [선택] mode, starting a box - and the mouse, which had none on it, places the pin (D1).
function badgeMove(badge: HTMLElement, mouse: boolean): BadgeMove | null {
  const id = Number(badge.dataset.id),
    at = Number.isInteger(id) ? pageSelection().badgeMove(id, mouse) : null;
  return at ? { id, frac: at.frac, region: at.region } : null;
}
// The pin whose badge is under the hand right now, or null. Its marks stand back while the drag runs (.mark.moving,
// components.css), so the place the pin is leaving reads as the place it is leaving: the probe the hand carries is one
// text line, and without this the pin's own mark - as tall as its whole paragraph - is the louder of the two.
let MOVING_PIN: number | null = null;
function movingPin() {
  return MOVING_PIN;
}
// Says which pin is being moved and shows it at once. The marks are redrawn whenever the pin list is read again, and
// marks() asks movingPin() as it draws, so a redraw mid-drag keeps the pin standing back.
function setMovingPin(id: number | null) {
  MOVING_PIN = id;
  for (const mark of document.querySelectorAll('.mark'))
    mark.classList.toggle('moving', id !== null && mark instanceof HTMLElement && mark.dataset.pin === String(id));
}
// A badge drag has passed the slop and is placing its pin: with the re-place mode already on for that pin (a finger's,
// turned on by [위치 다시 잡기]) nothing changes, and a mouse drag turns it on here. `began` marks the mode as this
// drag's, so cancelling the drag ends it again. A pin this tab has lost meanwhile (the list was read again mid-drag)
// has no mode to turn on and nothing to place: the drag goes on as the drawn rectangle it would have been.
function badgeDragBegin(drag: NonNullable<typeof DRAG>) {
  const move = drag.move;
  if (!move) return;
  if (REPICK && REPICK.id === move.id) {
    pageSelection().restartRepick(move.id); // the place it was offering is not the one this drag is choosing
    setMovingPin(move.id);
    return;
  }
  pageSelection().repickFromBadge(move.id);
  if (REPICK) {
    drag.began = true;
    setMovingPin(move.id);
  } else drag.move = null;
}
// Whether the re-place a badge drag carries is gone from under it: Esc (the banner's own way out), the banner's [취소],
// a cancelled selection or a document switch end the mode while the finger or button is still down. The drag then
// drops its box and nothing else - without this the drop would fall through to the other branch and open a '새 핀'
// composer over the pin the person was moving, which is the opposite of the cancel they asked for.
function badgeDragGone(drag: NonNullable<typeof DRAG>) {
  return !!drag.move && !(REPICK && REPICK.id === drag.move.id);
}
// Ends a re-place this drag turned on, for a gesture that ended without a drop (a second finger, a cancelled pointer).
// A mode the person turned on themselves with [위치 다시 잡기] is left alone: they asked for it, and their next drag is
// the new place.
function badgeDragUndo(drag: NonNullable<typeof DRAG>) {
  if (drag.began && drag.move && REPICK && REPICK.id === drag.move.id) pageSelection().cancelRepick();
}
// BADGE_HOLD = the SWALLOW_CLICK a drag from a badge armed at its release (0 for none). A pen's drag is followed by a
// click, but a finger's is not, so the hold would outlive the gesture and swallow the next tap, on another badge: the
// next press retires it (a click always comes before the next press) - unless another hold has taken SWALLOW_CLICK over
// since, which is not this one's to end.
let BADGE_HOLD = 0;
window.addEventListener(
  'pointerdown',
  () => {
    if (SWALLOW_CLICK === BADGE_HOLD) setSwallowClick(0);
    BADGE_HOLD = 0;
  },
  true,
);
// The finger that leads on the PDF area while the first one on the screen rests elsewhere. The browser calls that first
// finger the primary one wherever it is, so the thumb that holds a tablet, resting on the panel, would make every finger
// on the pages a second one, which here means a pinch. The first to land on the area after it leads instead, until it
// lifts. PRIMARY_AWAY = the primary finger landed off the area.
let PRIMARY_AWAY = false,
  LEAD: number | null = null;
function leadsOnPdf(event: PointerEvent) {
  return event.isPrimary || event.pointerId === LEAD;
}
window.addEventListener(
  'pointerdown',
  (event) => {
    if (event.pointerType !== 'touch') return;
    const onPdf = event.target instanceof Node && $('#left').contains(event.target);
    if (event.isPrimary) {
      PRIMARY_AWAY = !onPdf;
      LEAD = null;
    } else if (PRIMARY_AWAY && onPdf && LEAD === null) LEAD = event.pointerId;
  },
  true,
);
for (const eventType of ['pointerup', 'pointercancel'] as const)
  window.addEventListener(
    eventType,
    (event) => {
      if (event.pointerId === LEAD) LEAD = null;
    },
    true,
  );
// A finger in [선택] mode that lands on a pin's number badge - its 44px press area reaches over the page's text - still
// starts a box (DRAG.badge) once it moves: on a small page the badges' areas cover much of its left edge, where no drag
// could start otherwise. A tap stays the badge's (its click), and so does a press that never passes TAP_SLOP, with the
// mouse too: the badge's click is what jumps to its card. A badge drag that places the pin instead (badgeMove) draws no
// box of its own until the slop is passed, so a press that stays a click leaves nothing behind.
$('#doc').addEventListener('pointerdown', (event: PointerEvent) => {
  const element = eventElement(event);
  if (!element) return;
  const badge = element.closest('.mark [data-act=mark-jump]'),
    mouse = event.pointerType === 'mouse',
    leads = leadsOnPdf(event);
  const move = badge instanceof HTMLElement && (mouse || (SELMODE && leads)) ? badgeMove(badge, mouse) : null;
  if (badge && !move && (mouse || !SELMODE || !leads)) return;
  // A second finger is a pinch: the box being drawn is discarded.
  if (!leads) {
    cancelDrag();
    cancelLongPress();
    TAP = null;
    LAST_TAP = null;
    return;
  }
  const pageElement = element.closest('.pg');
  if (!(pageElement instanceof HTMLElement)) return;
  if (mouse && event.button !== 0) return;
  if (mouse || SELMODE) {
    if (DRAG) cancelDrag(); // its release never came
    if (!REPICK && !move) dragPage(Number(pageElement.dataset.page));
    const [startX, startY] = fracAt(pageElement, event.clientX, event.clientY);
    DRAG = {
      pg: pageElement,
      sx: startX,
      sy: startY,
      id: event.pointerId,
      mouse,
      buttons: namesButtons(event),
      cx: event.clientX,
      cy: event.clientY,
      box: mouse && !badge ? newBox(pageElement) : null,
      badge: !!badge,
      move,
    };
    // A badge keeps the press until it moves: a tap is its click.
    if (!mouse && !badge) {
      try {
        pageElement.setPointerCapture(event.pointerId);
      } catch (_) {}
    }
    return;
  }
  cancelLongPress();
  dragPage(Number(pageElement.dataset.page)); // for a long press's paragraph and a double tap's column
  TAP = { id: event.pointerId, pg: pageElement, x: event.clientX, y: event.clientY, t: performance.now() };
  LONG_PRESS = {
    id: event.pointerId,
    pg: pageElement,
    cx: event.clientX,
    cy: event.clientY,
    t: setTimeout(() => {
      const longPress = LONG_PRESS;
      LONG_PRESS = null;
      // A page that left the screen under the finger has no place to pick.
      if (longPress?.pg.isConnected) {
        LONG_PRESS_PICKED = longPress.id;
        quickPick(longPress.pg, longPress.cx, longPress.cy);
      }
    }, LONGPRESS_MS),
  };
});
// Resolve a cold text layer once, using the latest pointer position when it arrives.
let hover: { host: HTMLElement; x: number; y: number } | null = null;
function hoverCursor(event: PointerEvent) {
  const host = eventElement(event)?.closest('.pg');
  if (hover && (REPICK || hover.host !== host)) hover.host.classList.remove('text-hit');
  if (!(host instanceof HTMLElement) || REPICK || !$('#doc').contains(host)) {
    hover = null;
    return;
  }
  const read = dragPage(Number(host.dataset.page));
  const [x, y] = fracAt(host, event.clientX, event.clientY);
  const entered = host !== hover?.host;
  hover = { host, x, y };
  host.classList.toggle('text-hit', !!read?.page && passageTextAt(read.page, x, y));
  if (entered && read && !read.page)
    void read.ready.then((page) => {
      if (page && !DRAG && !REPICK && hover?.host === host && read === dragPage(Number(host.dataset.page)))
        host.classList.toggle('text-hit', passageTextAt(page, hover.x, hover.y));
    });
}
// Keep the last readable endpoint across gutters, other cells and page margins.
// The raw pointer is still needed for the tools and an explicit area choice. `read` is followedText while the pointer
// moves, which is all a step draws, and initialChoice on release.
function strokeAt<Read extends Pick<DragChoice, 'text' | 'held'>>(
  drag: NonNullable<typeof DRAG>,
  x: number,
  y: number,
  read: (page: SearchPage, frac: number[], downhill: boolean, last?: Stroke) => Read,
) {
  const number = Number(drag.pg.dataset.page);
  const page = !REPICK && dragPage(number)?.page;
  if (!page) return;
  const { sx: startX, sy: startY } = drag;
  if (!drag.lastText) {
    const seed = passageSeed(page, startX, startY);
    if (seed) drag.lastText = { frac: seed, downhill: true };
  }
  const frac = dragRect(number, startX, startY, x, y);
  const downhill = (x - startX) * (y - startY) >= 0;
  const choice = read(page, frac, downhill, drag.lastText);
  if (choice.text && !choice.held) drag.lastText = { frac, downhill };
  return choice;
}
window.addEventListener('pointermove', (event) => {
  if (DRAG && event.pointerId === DRAG.id && dragLost(DRAG, event)) cancelDrag();
  if (!DRAG && event.pointerType === 'mouse') hoverCursor(event);
  if (
    LONG_PRESS &&
    event.pointerId === LONG_PRESS.id &&
    Math.hypot(event.clientX - LONG_PRESS.cx, event.clientY - LONG_PRESS.cy) > 10
  )
    cancelLongPress();
  if (TAP && event.pointerId === TAP.id && Math.hypot(event.clientX - TAP.x, event.clientY - TAP.y) > TAP_SLOP)
    TAP = null;
  if (!DRAG || event.pointerId !== DRAG.id) return;
  const moved = Math.hypot(event.clientX - DRAG.cx, event.clientY - DRAG.cy) >= TAP_SLOP;
  if (moved) dismissReference();
  if (!DRAG.box) {
    if (!moved) return;
    DRAG.box = newBox(DRAG.pg);
    if (DRAG.move) badgeDragBegin(DRAG);
  }
  // the re-place ended under the hand: the pin stays where it is
  if (badgeDragGone(DRAG)) {
    if (DRAG.box) DRAG.box.remove();
    setMovingPin(null);
    DRAG = null;
    return;
  }
  if (DRAG.move) {
    const corners = badgeAt(DRAG, event.clientX, event.clientY);
    drawBox(DRAG.box, corners[0], corners[1], corners[2], corners[3]);
    return;
  } // the pin's own box, moved, or the probe at the pointer
  const [x, y] = fracAt(DRAG.pg, event.clientX, event.clientY);
  const { box, sx: startX, sy: startY } = DRAG;
  const text = strokeAt(DRAG, x, y, followedText)?.text;
  if (DRAG.mouse) DRAG.pg.classList.toggle('text-hit', !!text);
  box.classList.toggle('reading', !!text);
  if (text) {
    box.replaceChildren(
      ...text.pieces.map((piece) => {
        const part = document.createElement('span');
        part.className = 'sel quoted';
        boxOnFrac(part, piece);
        return part;
      }),
    );
  } else {
    if (box.firstChild) box.replaceChildren();
    drawBox(box, startX, startY, x, y);
  }
});
window.addEventListener('pointerup', (event) => {
  const off = PRESS_OFF && PRESS_OFF.id === event.pointerId ? PRESS_OFF : null;
  // This press, if it could be a click-off.
  PRESS_OFF = null;
  // A long press has already picked: its release is no tap.
  const picked = LONG_PRESS_PICKED === event.pointerId;
  if (LONG_PRESS && event.pointerId === LONG_PRESS.id) cancelLongPress();
  if (picked) {
    LONG_PRESS_PICKED = null;
    setSwallowClick(Date.now() + 400);
  }
  // Touch outside [선택] mode: whether the press stayed under TAP_SLOP, and whether it is a double tap.
  let tapped = false,
    doubled = false;
  if (TAP && event.pointerId === TAP.id) {
    const tap = TAP,
      now = performance.now();
    TAP = null;
    tapped = !picked;
    if (now - tap.t < 300) {
      const tapNow = { t: now, x: event.clientX, y: event.clientY };
      if (isDoubleTap(LAST_TAP, tapNow)) {
        LAST_TAP = null;
        doubled = true;
        clickOffStop();
        void doubleTapZoom(tap.pg, tapNow.x, tapNow.y);
      } else LAST_TAP = tapNow;
    }
  }
  // A finger's tap waits out the double-tap window first.
  if (off && !off.mouse && tapped && !doubled) clickOffSoon(off.box);
  // A press off the pages.
  if (
    off &&
    off.mouse &&
    !(DRAG && event.pointerId === DRAG.id) &&
    Math.hypot(event.clientX - off.x, event.clientY - off.y) < TAP_SLOP
  )
    clickOffNow(off.box);
  if (!DRAG || event.pointerId !== DRAG.id) return;
  if (dragLost(DRAG, event)) {
    cancelDrag();
    return;
  }
  const drag = DRAG;
  DRAG = null;
  setMovingPin(null); // the hand is off the badge: the pin stands at its own strength again, moved or not
  // A tap in selection mode is a quick selection (on a badge, the badge's).
  if (!drag.box) {
    if (drag.badge) return;
    quickPick(drag.pg, event.clientX, event.clientY);
    setSwallowClick(Date.now() + 400);
    return;
  }
  // A drag from a badge is a box or a re-place, never the badge's click as well: the click is held off from the
  // release, which it follows, however long the drag ran.
  if (drag.badge) setSwallowClick((BADGE_HOLD = Date.now() + 400));
  // the re-place ended under the hand (Esc): no pin moved, and no '새 핀' from its drop
  if (badgeDragGone(drag)) {
    drag.box.remove();
    return;
  }
  if (drag.move) {
    const corners = badgeAt(drag, event.clientX, event.clientY);
    finishRect(drag.pg, drag.box, corners[0], corners[1], corners[2], corners[3]);
    return;
  } // the dropped place goes through the same pick, banner and confirm as a drawn '새 위치'
  const [x, y] = fracAt(drag.pg, event.clientX, event.clientY);
  const choice = strokeAt(drag, x, y, initialChoice);
  if (drag.mouse) hoverCursor(event);
  drag.box.classList.remove('reading');
  // Too small for a box: a click.
  if (!finishRect(drag.pg, drag.box, drag.sx, drag.sy, x, y, false, choice) && off && off.mouse) clickOffNow(off.box);
});
window.addEventListener('pointercancel', (event) => {
  if (PRESS_OFF && PRESS_OFF.id === event.pointerId) PRESS_OFF = null;
  if (LONG_PRESS && event.pointerId === LONG_PRESS.id) cancelLongPress();
  if (DRAG && event.pointerId === DRAG.id) cancelDrag();
  if (TAP && event.pointerId === TAP.id) TAP = null;
  if (LONG_PRESS_PICKED === event.pointerId) LONG_PRESS_PICKED = null;
});
// ------------------------------------------------ Click-off: a short press outside the selection cancels it
// With a selection open (the dashed box and the composer), a short press on the PDF area outside the box is [취소]/Esc
// (discardSelection, so a typed note keeps its `선택 취소됨 · [되돌리기]`). Short: the mouse moves under a drag
// (finishRect's size, the one that makes a box), the finger under TAP_SLOP and is not a long press (that picks a
// paragraph). Never a cancel: a press inside the box or its badge, on a pin mark, on a control, one that becomes a drag
// (a new selection) or a pinch, a double tap (app zoom) and - on touch - any tap in [선택] mode (a quick selection: it
// is no TAP, so it never reaches clickOffSoon). A finger's cancel waits CLICKOFF_WAIT_MS, past the 300ms double-tap
// window (isDoubleTap), so the first tap of a double tap does not close the composer under the zoom. PRESS_OFF is the
// press that may become one (set on pointerdown, resolved on pointerup); CLICKOFF_TIMER the finger's wait.
const CLICKOFF_WAIT_MS = 350;
let PRESS_OFF: { id: number; mouse: boolean; x: number; y: number; box: HTMLElement | null } | null = null,
  CLICKOFF_TIMER: ReturnType<typeof setTimeout> | null = null;
// Whether the point (x, y) lies in one of rects ({left, top, right, bottom}), each grown by pad px. Pure.
function hitsAny(rects: DOMRect[], x: number, y: number, pad: number) {
  return rects.some(
    (rect) => x >= rect.left - pad && x <= rect.right + pad && y >= rect.top - pad && y <= rect.bottom + pad,
  );
}
// A selection is open and nothing above it is the thing to close first - Esc's order: a re-place, a reply, an edit,
// then the selection.
function selectionOpen() {
  return !!(COMPOSE.current || !$('#composer').hidden) && !REPICK && !REPLY && !EDITOR.current;
}
// Whether a pointerdown press is outside the open selection on the PDF area, so it can cancel it: not on a control or a
// pin's number badge, not on the scrollbar, and not in the box, any box drawn beside it for another piece of its range,
// its badge, its note popover (composer/view-selection-popover.ts, which counts as the box) or a pin mark (their boxes
// ignore the pointer, so the page is what the press lands on). Every piece counts as inside: a press on the second
// block of a range is a press on the selection, as much as one on the block the popover hangs from.
function pressOutsideSelection(event: PointerEvent) {
  const target = eventElement(event);
  if (!target || !selectionOpen()) return false;
  // A press on the Markdown surface picks (markdown/view.ts), never cancels.
  if (isMarkdownDoc() && target.closest('#md')) return false;
  if (
    target.closest(
      '.mark [data-act=mark-jump],button,a,input,textarea,select,[data-act],[role=button],#sel-pop,#pick-tools',
    )
  )
    return false;
  const pdfArea = $('#left');
  if (target === pdfArea && (event.offsetX >= pdfArea.clientWidth || event.offsetY >= pdfArea.clientHeight))
    return false;
  const inside = [
    ...document.querySelectorAll('.mark'),
    ...(COMPOSE.box ? [COMPOSE.box, ...COMPOSE.box.querySelectorAll('i'), ...selectionParts('compose')] : []),
    ...(pageSelection().popoverOpen() ? [pageSelection().popover()] : []),
  ].map((element) => element.getBoundingClientRect());
  return !hitsAny(inside, event.clientX, event.clientY, 0);
}
$('#left').addEventListener('pointerdown', (event: PointerEvent) => {
  PRESS_OFF =
    leadsOnPdf(event) && pressOutsideSelection(event)
      ? {
          id: event.pointerId,
          mouse: event.pointerType === 'mouse',
          x: event.clientX,
          y: event.clientY,
          box: COMPOSE.box,
        }
      : null;
});
// Cancels the selection the press began on, if it is still the one open and still the thing to close.
function clickOffNow(box: HTMLElement | null) {
  if (!selectionOpen() || COMPOSE.box !== box) return;
  pageSelection().discard();
  // The panel may move under the click that follows.
  setSwallowClick(Date.now() + 400);
}
// Stops a finger's pending click-off.
function clickOffStop() {
  if (CLICKOFF_TIMER !== null) {
    clearTimeout(CLICKOFF_TIMER);
    CLICKOFF_TIMER = null;
  }
}
// A finger's click-off: cancels the selection once the double-tap window has passed without a second tap.
function clickOffSoon(box: HTMLElement | null) {
  clickOffStop();
  CLICKOFF_TIMER = setTimeout(() => {
    CLICKOFF_TIMER = null;
    clickOffNow(box);
  }, CLICKOFF_WAIT_MS);
}
// Double-tap on the PDF (touch, outside [선택] mode - the browser's own double-tap zoom is off there): a second tap
// within 300ms and 24px of the first. At fit width it zooms to the tapped column of a page set in two, or to 2x, from
// any other width back to fit width - all around the tapped point.
function isDoubleTap(
  previous: { t: number; x: number; y: number } | null,
  latest: { t: number; x: number; y: number },
) {
  return (
    !!previous &&
    !!latest &&
    latest.t - previous.t <= 300 &&
    Math.hypot(latest.x - previous.x, latest.y - previous.y) <= 24
  );
}
// Whether a scale (or width) is the fit width, within 5%. Pure.
function atFitWidth(width: number, fit: number) {
  return Math.abs(width - fit) <= fit * 0.05;
}
// The scale (or width) a double tap goes to: 2x from fit width, fit width from any other. Pure.
function doubleTapWidth(width: number, fit: number) {
  return atFitWidth(width, fit) ? fit * 2 : fit;
}
// The white space left on each side of a column that fills the PDF area, and the most a column is enlarged by: one of a
// few short entries would fill the screen with a word.
const COLUMN_EDGE_PX = 12;
const COLUMN_GAIN_MAX = 3;
// Zooms around (x, y): from fit width to the column of text under it, whole between the PDF area's edges - at 2x the
// lines of a two-column page are cut at both - and otherwise to doubleTapWidth() of the scale. The first tap has begun
// reading the page; one that is not read in time has no known column. Landing on the screen's own scale, compact stops
// counting as zoomed and re-fits again (markZoomed, in zoomTo).
async function doubleTapZoom(host: HTMLElement, x: number, y: number) {
  const scale = PAGE_SCALE,
    fit = fitScale(),
    [across, down] = fracAt(host, x, y),
    read = atFitWidth(scale, fit) ? dragPage(Number(host.dataset.page)) : null,
    text = read && (read.page ?? (await inTime(read.ready)));
  if (PAGE_SCALE !== scale || !host.isConnected) return; // another zoom or a new build came first
  const column = text && columnAt(text, across, down);
  if (!column) return zoomTo(doubleTapWidth(scale, fit), x, y);
  const pdfArea = $('#left'),
    width = (column[1] - column[0]) * host.getBoundingClientRect().width,
    gain = Math.min(COLUMN_GAIN_MAX, (pdfArea.clientWidth - 2 * COLUMN_EDGE_PX) / width);
  zoomTo(PAGE_SCALE * gain, x, y);
  const pageRect = host.getBoundingClientRect(),
    middle = pageRect.left + ((column[0] + column[1]) / 2) * pageRect.width;
  pdfArea.scrollLeft += middle - (pdfArea.getBoundingClientRect().left + pdfArea.clientWidth / 2);
}
// Quick selection: a long press, or a tap in [선택] mode. On a printed paragraph it is a drag from the paragraph's first
// letter to its last (quickParagraph), so the whole of what is picked is marked and quoted. Elsewhere - a figure, a table
// cell, a page whose text is not read in time, a re-place - it asks /api/pick with a small box around the point
// (quickBox), and the server's default level is used as it is: the environment inside a figure or table, the element
// under the point on a figure document. Both are then widened or narrowed via the range ladder.
function quickPick(host: HTMLElement, clientX: number, clientY: number) {
  const [x, y] = fracAt(host, clientX, clientY),
    read = REPICK ? null : dragPage(Number(host.dataset.page));
  const pick = (page: SearchPage | null | undefined) => {
    if (!host.isConnected || (page && quickParagraph(host, page, x, y))) return;
    const [startX, startY, endX, endY] = quickBox(x, y, isFigureKind(META ? META.kind : undefined));
    finishRect(host, newBox(host), startX, startY, endX, endY, true);
  };
  if (!read || read.page) pick(read?.page);
  else void inTime(read.ready).then(pick);
}
// Picks the printed paragraph at a point; false where the page has none there.
function quickParagraph(host: HTMLElement, page: SearchPage, x: number, y: number) {
  const stroke = REPICK ? null : paragraphStroke(page, x, y);
  if (!stroke) return false;
  const { frac, downhill } = stroke,
    [left, top, width, height] = frac,
    [startX, endX] = downhill ? [left, left + width] : [left + width, left];
  return finishRect(host, newBox(host), startX, top, endX, top + height, false, initialChoice(page, frac, downhill));
}
// The box a quick selection sends around the point (x, y), as page fractions [x0, y0, x1, y1]: about one text line on a
// manuscript page (page width +-7%, height +-0.6%); on a figure a small box of +-0.4% of the page width by +-0.4% of
// its height (a rectangle on a page that is not square), which the map reads as the point - the deepest element holding
// it (docs/handbook/viewer.md §모바일 레이아웃). A line-shaped strip would cross a figure's small elements and resolve
// to an outer one.
function quickBox(x: number, y: number, figure: boolean) {
  const halfWidth = figure ? QUICK_FIGURE_HALF : QUICK_HALF_WIDTH,
    halfHeight = figure ? QUICK_FIGURE_HALF : QUICK_HALF_HEIGHT;
  return [clampUnit(x - halfWidth), clampUnit(y - halfHeight), clampUnit(x + halfWidth), clampUnit(y + halfHeight)];
}
// A pending pick belongs to its box. A late reply cannot act on a newer gesture.
interface ReleasedDrag {
  pg: HTMLElement;
  x: number;
  y: number;
  region: MarkPiece;
  choice?: DragChoice;
}
const releases = new WeakMap<HTMLElement, ReleasedDrag>();
function releasedDrag(box: HTMLElement | null) {
  return box ? releases.get(box) : undefined;
}
function paintRelease(box: HTMLElement, drag: ReleasedDrag) {
  const { choice, region } = drag;
  const passage = choice && choice.mode !== 'area' && choice[choice.mode];
  box.classList.toggle('quoted', !!passage);
  snapSelectionBox(
    box,
    passage ? passage.pieces.map((frac) => ({ page: region.page, frac })) : [],
    region,
    'compose',
    !!passage,
  );
}
function changePendingMode(box: HTMLElement, mode: string | undefined) {
  const drag = releasedDrag(box);
  if (!drag?.choice || !selectMode(drag.choice, mode)) return false;
  paintRelease(box, drag);
  return true;
}
// A horizontal or vertical stroke needs the same nonempty rectangle during the drag and on release.
function dragRect(page: number, startX: number, startY: number, x: number, y: number) {
  const width = Math.abs(x - startX),
    height = Math.abs(y - startY);
  const pageInfo = knownMeta().pages[page - 1];
  const span = width || Math.min(1, 1 / pageInfo.pt_w);
  const depth = height || Math.min(1, 1 / pageInfo.pt_h);
  const left = width ? Math.min(startX, x) : Math.max(0, Math.min(1 - span, x - span / 2));
  const top = height ? Math.min(startY, y) : Math.max(0, Math.min(1 - depth, y - depth / 2));
  return [left, top, span, depth];
}
// Turns a drawn rectangle into a selection and asks the server for its lines. Returns false, drawing nothing and
// removing the box, when the rectangle is smaller than a drag (under 0.4% of the page in both directions) - a click,
// not a selection.
function finishRect(
  pageElement: HTMLElement,
  box: HTMLElement,
  startX: number,
  startY: number,
  x: number,
  y: number,
  quick = false,
  choice?: DragChoice,
) {
  const width = Math.abs(x - startX),
    height = Math.abs(y - startY);
  if (width < 0.004 && height < 0.004) {
    box.remove();
    return false;
  }
  dismissReference();
  const page = Number(pageElement.dataset.page),
    meta = knownMeta(),
    pageInfo = meta.pages[page - 1],
    repick = !!REPICK;
  const area = dragRect(page, startX, startY, x, y);
  // Locate the source under the ink even when the pointer was released far outside the text.
  const frac = choice?.held?.text.frac ?? area;
  const [left, top, span, depth] = frac;
  const downhill = repick || quick ? undefined : (x - startX) * (y - startY) >= 0;
  drawBox(box, left, top, left + span, top + depth);
  box.classList.add('pending');
  if (REPICK) {
    if (REPICK.box) REPICK.box.remove();
    setRepickBox(REPICK, box);
    pendingBadge(box, '새 위치');
  } else {
    clearSelectionParts('compose');
    if (COMPOSE.box) COMPOSE.box.remove();
    setComposeBox(box);
    pendingBadge(box, '새 핀');
    if (downhill !== undefined) {
      const drag = {
        pg: pageElement,
        x,
        y,
        region: { page, frac: area },
        choice,
      };
      releases.set(box, drag);
      paintRelease(box, drag);
    }
  }
  pageSelection().pick(
    {
      page,
      x0: left * pageInfo.pt_w,
      y0: top * pageInfo.pt_h,
      x1: (left + span) * pageInfo.pt_w,
      y1: (top + depth) * pageInfo.pt_h,
      frac,
      pdf_build: meta.pages_build || undefined,
      doc: DOC || undefined,
    },
    choice?.held?.text.downhill ?? downhill,
  );
  // A mouse drag's note popover (composer/view-selection-popover.ts); pick() has opened the composer.
  if (!repick) pageSelection().openPopover(box);
  return true;
}
// If the sheet or panel covers the selection box, the body scrolls up until the box is visible (compact only; with
// wide, in every layout - the Markdown surface's chosen lines after a reflow, keepReadingSpot). The view's top is 28px
// into the PDF area, or 8px under the select mode's bar while it shows, so the box never stays under the bar
// (selectionRoom).
function revealBox(box: HTMLElement | Range | null, wide?: boolean) {
  if (
    !box ||
    (LAYOUT === LAYOUT_MODE.WIDE && !wide) ||
    !document.contains(box instanceof Range ? box.commonAncestorContainer : box)
  )
    return;
  const pdfArea = $('#left'),
    boxRect = box.getBoundingClientRect(),
    { top, bottom } = selectionRoom();
  if (boxRect.top >= top && boxRect.bottom <= bottom - 8) return;
  endJumpForScroll();
  pdfArea.scrollTop += boxRect.top - top - Math.max(0, (bottom - top - boxRect.height) / 3);
}
// The part of the document area a chosen place can be seen in, as viewport y's: from 28px under the area's top (or 8px
// under the select mode's bar) down to the area's bottom - or to the sheet's top, where the narrow sheet is open over
// it.
function selectionRoom(): { top: number; bottom: number } {
  const areaRect = $('#left').getBoundingClientRect(),
    bar = $('#sel-bar');
  let bottom = areaRect.bottom;
  if (LAYOUT === LAYOUT_MODE.NARROW && SIDE_OPEN) bottom = Math.min(bottom, $('#right').getBoundingClientRect().top);
  return {
    top: Math.max(areaRect.top + 28, bar.getClientRects().length ? bar.getBoundingClientRect().bottom + 8 : 0),
    bottom,
  };
}
export {
  boxOnFrac,
  cancelDrag,
  cancelLongPress,
  clearSelectionParts,
  drawBox,
  movingPin,
  newBox,
  pendingBadge,
  pendingBadgeSide,
  revealBox,
  selectionParts,
  selectionRoom,
  releasedDrag,
  changePendingMode,
  snapSelectionBox,
};
