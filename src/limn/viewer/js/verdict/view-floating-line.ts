import { findMaybe, $$, $ } from '../platform/dom.ts';
import { cardsOverArea } from './view-panel.ts';

// Where what the PDF area shows ends, in px down the window: its lower edge less what covers it - the sheet's bar or the
// open sheet (--pv-inset, components.css) and a keyboard laid over the page (--pv-kb-over, stickReadingLine).
function areaViewEnd(area: HTMLElement, areaRect: DOMRect): number {
  const cover =
    (parseFloat(getComputedStyle(document.body).getPropertyValue('--pv-inset')) || 0) +
    (parseFloat(area.style.getPropertyValue('--pv-kb-over')) || 0);
  return areaRect.top + area.clientHeight - cover;
}

// Where a floating line that shows every row of its state ends, in px down the window: --pv-gap over the end of what the
// area shows. One with rows under that end (sinkLaterRows) stands lower by them.
function floatingLineEnd(line: HTMLElement, area: HTMLElement, areaRect: DOMRect): number {
  return areaViewEnd(area, areaRect) - (parseFloat(getComputedStyle(line).getPropertyValue('--pv-gap')) || 0);
}

// The reason popover's side (placePopover): above its line, as drawn - unless the room above inside what the PDF area
// shows (under the section strip) is too short for it while the room below holds it: then under the line
// (.pv-pop-below). Where neither holds it, the larger side, the popover no taller than that (--pv-pop-max; it scrolls).
// So near the top an in-place line's popover never opens under the strip and the top bar.
function placePopover() {
  const pop = findMaybe(document, '#doc .pv>.pv-pop', HTMLElement);
  $$('#doc .pv.pv-pop-below').forEach((line) => {
    if (!pop || line !== pop.parentElement) line.classList.remove('pv-pop-below');
  });
  const line = pop && pop.parentElement;
  if (!pop || !line) return;
  const area = $('#left'),
    areaRect = area.getBoundingClientRect();
  if (line.id === 'pv-panel') {
    line.classList.remove('pv-pop-below');
    line.style.removeProperty('--pv-pop-max');
    return;
  } // in the panel's flow, under its state
  let top = Math.max(areaRect.top, 0);
  const strip = document.getElementById('section-strip');
  if (strip && strip.getClientRects().length) {
    const stripRect = strip.getBoundingClientRect();
    if (stripRect.bottom > top && stripRect.top <= top + 1) top = stripRect.bottom;
  }
  const bottom = areaViewEnd(area, areaRect);
  if (line.style.getPropertyValue('--pv-pop-max')) line.style.removeProperty('--pv-pop-max');
  const lineRect = line.getBoundingClientRect(),
    height = pop.offsetHeight,
    above = lineRect.top - 8 - top,
    below = bottom - (lineRect.bottom + 8);
  const under = height > above && (height <= below || below > above);
  line.classList.toggle('pv-pop-below', under);
  if (height > Math.max(above, below))
    line.style.setProperty('--pv-pop-max', Math.max(0, Math.floor(under ? below : above)) + 'px');
}

// Room to read a page's end under its open reason popover. The popover stands above its line, so where the line stands
// in its place under the page the popover covers the page's end - a figure's caption, written under the plot - and no
// scroll would uncover it, since the line and the popover with it go on with the page. While a popover is open above a
// line in the pages, that line's block holds a room as tall as what the popover covers there (.pv-roomy, --pv-room: an
// empty box after the line whose negative margin gives its height back, so no page and no block moves), and the line's
// top edge is sticky where it stands (--pv-hold, its top). Scrolling on, the line and the popover stay while the page's end
// comes up from under them by the room, then go on with the page. The line only ever stands lower than its own place,
// never higher; scrolled back, it goes down with the page, and wherever it then stands unheld - lower, or floating - is
// where it holds next (also when the field's focus folds the line and the page moves on a phone). Held lower it floats
// over the gap and the next page's top, set off as a floating line is (isHeldLow). A sticky top wins over the floating
// bottom, so the top is never lower than the floating place (a keyboard laid over the page raises that). Opening and
// closing move nothing and nothing scrolls: closed, the line keeps standing lower than its place, or its words would come
// under a second press of [저장]. From there it goes back to its page as the pages scroll, whichever way: every pixel they
// go takes two (ROOM_LET_GO) off how much lower it stands, so nothing jumps and its words do not go on over the next
// figure. The room goes with the last of it, or once the line is out of view. A room that grows - the reason opened again
// on that way back, the popover taller as it is typed in - lets no line down either: it is held where it stands then. The
// panel's popover is in the panel's flow, beside the page: it covers nothing. line -> the room its block holds (px), that
// block, and, as the last pass left them, how much lower than its place the line stood and its page's bottom edge
const POPOVER_ROOM: Map<HTMLElement, { room: number; blk: HTMLElement; low: number; pageBottom: number }> = new Map();
const ROOM_LET_GO = 2;

// The gap between a page and its line in its own place: the page's bottom margin and the line's top margin, collapsed.
function lineOwnGap(line: HTMLElement, pageElement: HTMLElement) {
  const pageMargin = parseFloat(getComputedStyle(pageElement).marginBottom) || 0,
    lineMargin = parseFloat(getComputedStyle(line).marginTop) || 0;
  return Math.max(pageMargin, lineMargin, 0) + Math.min(pageMargin, lineMargin, 0);
}

// How much lower than its own place, in px, a line stands (its top edge at `top`, its page's bottom at `pageBottom`), held
// there by a reason's room; 0 or less in its place and over its page.
function heldLowBy(line: HTMLElement, pageElement: HTMLElement, top: number, pageBottom: number) {
  return POPOVER_ROOM.has(line) ? top - pageBottom - lineOwnGap(line, pageElement) : 0;
}

// Whether a line stands lower than its own place, held there by a reason's room.
function isHeldLow(line: HTMLElement, pageElement: HTMLElement, top: number, pageBottom: number) {
  return heldLowBy(line, pageElement, top, pageBottom) > 0.5;
}

// How much higher, in px, a line starts for the row of a failed save over its words (placeSaveError); 0 without one.
function raisedBySaveError(line: HTMLElement): number {
  return parseFloat(line.style.getPropertyValue('--pv-err-up')) || 0;
}

// Starts a line `up` px higher, the row of a failed save over its words (.pv-err-up, --pv-err-up: its place and the top
// it is held by alike, components.css); 0 puts it back, the row under them.
function raiseForSaveError(line: HTMLElement, up: number) {
  line.classList.toggle('pv-err-up', up > 0);
  if (up) line.style.setProperty('--pv-err-up', up + 'px');
  else line.style.removeProperty('--pv-err-up');
}

// The row of a line's failed save is gone, as the line was filled: the line comes down with it, before the layout is
// read. Still raised, without the row, it would make the document shorter by the row until the next pass, and an area
// scrolled near its end would scroll back by that.
function settleSaveError(line: HTMLElement) {
  if (!line.querySelector(':scope>.pv-err:not([hidden])')) raiseForSaveError(line, 0);
}

// The row that says a save failed (.pv-err) moves none of the words it is about: a second press at the same spot tries
// again. It stands under them where the line with it ends inside what the PDF area shows. Where it does not - the line
// floats, or has less than that left under it in its place - it stands over them, and the line starts higher by it
// (raiseForSaveError). Which of the two is read off where the line would end with the row under its words, the same
// whichever side it is on, so it never goes to and fro. Only the reading line floats: any other's row is under its words.
function placeSaveError(line: HTMLElement, pageElement: HTMLElement, area: HTMLElement, areaRect: DOMRect) {
  const error = line.querySelector(':scope>.pv-err:not([hidden])');
  let up = 0;
  if (error && line.classList.contains('reading')) {
    const rect = line.getBoundingClientRect(),
      pageBottom = pageElement.getBoundingClientRect().bottom,
      top = isHeldLow(line, pageElement, rect.top, pageBottom) ? rect.top : pageBottom + lineOwnGap(line, pageElement);
    if (top + raisedBySaveError(line) + rect.height > floatingLineEnd(line, area, areaRect) + 0.5)
      up = error.getBoundingClientRect().height + (parseFloat(getComputedStyle(line).rowGap) || 0);
  }
  raiseForSaveError(line, up);
}

// Whether a line (its box `rect`), with the ring its floating look paints around it, reaches over the next page's top.
function reachesNextPage(line: HTMLElement, rect: DOMRect) {
  const block = line.parentElement,
    nextBlock = block && block.nextElementSibling,
    nextPage = nextBlock && nextBlock.querySelector(':scope>.pg');
  if (!nextPage) return false;
  return (
    nextPage.getBoundingClientRect().top <
    rect.bottom + (parseFloat(getComputedStyle(line).getPropertyValue('--pv-ring')) || 0)
  );
}

// Where a line's top edge is held (--pv-hold), in px from the top of what a sticky line keeps within, a failed save's row
// over its words left out; NaN where it is not held.
function heldTop(line: HTMLElement): number {
  return parseFloat(line.style.getPropertyValue('--pv-hold'));
}

function dropPopoverRoom(line: HTMLElement) {
  const room = POPOVER_ROOM.get(line);
  POPOVER_ROOM.delete(line);
  line.style.removeProperty('--pv-hold');
  line.classList.remove('pv-over');
  if (room) {
    room.blk.classList.remove('pv-roomy');
    room.blk.style.removeProperty('--pv-room');
  }
} // its block, also once the line is gone from it (the side panel took it)

// The reason popover open above a line in the pages; null while none is (the panel's is beside the page).
function openLinePopover(): HTMLElement | null {
  const pop = findMaybe(document, '#doc .pv>.pv-pop', HTMLElement);
  return pop && pop.parentElement && pop.parentElement.id !== 'pv-panel' ? pop : null;
}

// Brings every line held low by a reason that is closed nearer to its page, by what the pages went since the last pass.
// Before the lines' places are read (stickReadingLine): the pass that brings one home marks it as a line in its place -
// marked before, it kept a floating line's band, and on a phone its first row alone, until the next scroll.
function letRoomsGo(area: HTMLElement, areaRect: DOMRect) {
  if (!POPOVER_ROOM.size) return;
  const pop = openLinePopover(),
    open = pop && pop.parentElement;
  POPOVER_ROOM.forEach((room, line) => {
    if (line === open) return;
    const pageElement = line.previousElementSibling;
    if (!line.isConnected || !(pageElement instanceof HTMLElement) || line.parentElement !== room.blk) {
      dropPopoverRoom(line);
      return;
    }
    const rect = line.getBoundingClientRect(),
      pageBottom = pageElement.getBoundingClientRect().bottom,
      low = Math.min(
        heldLowBy(line, pageElement, rect.top, pageBottom),
        room.low - ROOM_LET_GO * Math.abs(pageBottom - room.pageBottom),
      );
    if (low <= 0.5 || rect.bottom <= areaRect.top || rect.top >= areaRect.top + area.clientHeight) {
      dropPopoverRoom(line);
      return;
    }
    if (low < room.low) {
      room.room = low;
      room.blk.style.setProperty('--pv-room', low + 'px');
    }
    room.low = low;
    room.pageBottom = pageBottom;
  });
}

// The room under the line whose reason is open, and where every line that has one is held. Whether it lifted a held
// line (its floating place rose above it): the popover's side is chosen again then (stickReadingLine).
function placePopoverRoom(area: HTMLElement, areaRect: DOMRect): boolean {
  const pop = openLinePopover(),
    open = pop && pop.parentElement;
  if (!open && !POPOVER_ROOM.size) return false;
  const style = getComputedStyle(area),
    top0 = areaRect.top + area.clientTop + (parseFloat(style.paddingTop) || 0),
    // what a sticky line keeps within
    end = areaRect.top + area.clientTop + area.clientHeight - (parseFloat(style.paddingBottom) || 0);
  if (open) {
    const previous = open.previousElementSibling,
      pageElement = previous instanceof HTMLElement ? previous : null,
      block = open.parentElement;
    const want =
      pop && pageElement && block && block.classList.contains('pgw')
        ? Math.ceil(-pop.offsetTop - lineOwnGap(open, pageElement))
        : 0; // under its line: 0 or less
    let had = POPOVER_ROOM.get(open);
    if (had && had.blk !== block) {
      dropPopoverRoom(open);
      had = undefined;
    }
    if (!had && want > 0 && block) {
      had = { room: 0, blk: block, low: 0, pageBottom: 0 };
      POPOVER_ROOM.set(open, had);
      block.classList.add('pv-roomy');
    }
    if (had && pageElement) {
      const rect = open.getBoundingClientRect(),
        stands = rect.top + raisedBySaveError(open) - top0;
      if (want > had.room) {
        // more room would let a line down that stands at the end of what it had
        if (heldTop(open) > stands) open.style.setProperty('--pv-hold', stands + 'px');
        had.room = want;
        had.blk.style.setProperty('--pv-room', want + 'px');
      } // a taller popover: more room, never less while it is open
      // Its top is sticky where it stands - and lower where it comes to stand without being held (the page moved down:
      // a scroll back, or the line growing or shrinking as the field takes the focus), so the room is under it wherever
      // the person turns to read on.
      had.pageBottom = pageElement.getBoundingClientRect().bottom;
      had.low = heldLowBy(open, pageElement, rect.top, had.pageBottom);
      if (had.low <= 0.5 && !(heldTop(open) >= stands)) open.style.setProperty('--pv-hold', stands + 'px');
    }
  }
  let lifted = false;
  POPOVER_ROOM.forEach((_, line) => {
    const bottom = getComputedStyle(line).bottom;
    if (bottom === 'auto') return; // a floating line: its top stays above where it floats
    const height = line.getBoundingClientRect().height - raisedBySaveError(line),
      most = end - (parseFloat(bottom) || 0) - height - top0;
    if (heldTop(line) > most) {
      line.style.setProperty('--pv-hold', most + 'px');
      lifted = true;
    }
  });
  return lifted;
}

// A stacked line that floats shows one row of its state (.pv-lean, components.css): what its later rows hold goes under
// the PDF area's end (sinkLaterRows), so the first row holds what must be seen now. While a take-back's [되돌리기] or a
// save's words stand on the line, the rest of what comes before them steps out of it, and on a phone [판정 취소] always
// does - the line in its place and the card offer it, with its 44px -; what followed closes up. The line keeps its height
// all the same (--pv-t-h, fitPageLines), so the next page does not jump under the finger as the line crosses its page's
// end. Hysteresis keeps it from flipping at a page's end: shown, it leans once the line floats; leaning, it is shown again
// only when the line fits whole in its place under the page - by the height it has now: one kept from before a zoom or a
// save would leave it leaning in its place, its later rows unseen. A line held lower than its place by a reason's room
// (isHeldLow) stands by its top, not at the area's end: it leans where its later rows are under that end, and nowhere
// else - asked as one that floats, it leaned at one pass and was shown at the next. A line in one row leans on a phone
// only. Returns whether the line leans or stopped leaning by this: its rows have other parts then.
function leanFloatingLine(
  line: HTMLElement,
  pageElement: HTMLElement,
  rect: DOMRect,
  area: HTMLElement,
  areaRect: DOMRect,
): boolean {
  const leans = line.classList.contains('pv-lean'),
    mayLean = document.body.classList.contains('band-phone') || line.classList.contains('pv-stack');
  let lean = false;
  if (mayLean && line.classList.contains('reading')) {
    const pageBottom = pageElement.getBoundingClientRect().bottom,
      place = pageBottom + lineOwnGap(line, pageElement),
      end = floatingLineEnd(line, area, areaRect),
      sunk = parseFloat(line.style.getPropertyValue('--pv-low')) || 0;
    if (isHeldLow(line, pageElement, rect.top, pageBottom)) lean = rect.bottom > end + 0.5;
    else lean = leans ? place + rect.height > end + sunk : rect.top < place - 4;
  }
  line.classList.toggle('pv-lean', lean);
  return lean !== leans;
}

// Lets a stacked line's state rows after the first go under the PDF area's end while the line floats: under the sheet's
// bar on a phone, under the window's end elsewhere (a phone on its side, a low window). That line is held by its bottom,
// its words over its state: a second row - an earlier verdict's link on a narrow page, a long reason - would lift the
// words from under the finger as a press brought it. So the reading line stands lower by those rows' height (--pv-low,
// components.css), and what is in them is marked (.pv-low), neither seen nor focused there. In its place under the page the
// line shows every row, and it has the same height either way. The first row is known by its middle, where '판정 #4 채택'
// stands in it. Read for the line, then written.
function sinkLaterRows(lines: HTMLElement[]) {
  for (const line of lines) {
    const state = line.matches('.reading.pv-stack') ? line.querySelector(':scope>.pv-t') : null,
      head = state && state.querySelector(':scope>.pv-s');
    let low = 0,
      later: Element[] = [];
    if (state && head) {
      const stateRect = state.getBoundingClientRect(),
        headRect = head.getBoundingClientRect(),
        firstRowEnd = headRect.top + headRect.bottom - stateRect.top,
        rowsUnder = stateRect.bottom - firstRowEnd;
      // to a hundredth of a px: a row of text alone is no whole number of them, and the words would move by the rest
      if (rowsUnder > 0.5) low = Math.round(rowsUnder * 100) / 100;
      later = [...state.querySelectorAll(':scope>*,:scope>*>*')].filter((part) => {
        const rect = part.getBoundingClientRect();
        return part.getClientRects().length > 0 && (rect.top + rect.bottom) / 2 > firstRowEnd;
      });
    }
    const want = low ? low + 'px' : '';
    if (!want && !line.style.getPropertyValue('--pv-low')) continue; // the usual line: nothing sunk before or now
    if (line.style.getPropertyValue('--pv-low') !== want) line.style.setProperty('--pv-low', want);
    line.querySelectorAll('.pv-low').forEach((part) => {
      if (!later.includes(part)) part.classList.remove('pv-low');
    });
    later.forEach((part) => part.classList.add('pv-low'));
  }
}

// How far, in px, the closed pin panel's cards stand over their own place at the PDF area's foot now (liftCards).
let CARDS_UP = 0;
const CARDS_GAP = 12;

// With the pin panel closed its cards - the state chips, a banner, the status line - float over the PDF area's bottom
// right (cardsOverArea). The lines end before them (measureInsetRight), but not before a message on the status line: it
// comes and goes within seconds, and a line cut short for it took its words from under the hand and gave them back.
// Where a card would lie over a line, or over what the line has open above it (its reason popover, its pressed word's
// context), the cards stand CARDS_GAP over that instead (--cards-up on their frame, #right). Again at every scroll:
// once the line has left their place they are back in it. Where they would leave the area at its top they stay at its
// foot. The panel beside the pages keeps above them itself (findPanelFoot).
function liftCards(lines: HTMLElement[]) {
  const cards = lines.length ? cardsOverArea().map((card) => card.getBoundingClientRect()) : [];
  let up = 0;
  if (cards.length) {
    const area = $('#left').getBoundingClientRect(),
      boxes = lines
        .filter((line) => line.id !== 'pv-panel')
        .flatMap((line) => [line, ...line.querySelectorAll(':scope>:is(.pv-pop,.pv-onhint)')])
        .map((element) => element.getBoundingClientRect())
        .filter((box) => box.height > 0 && box.bottom > area.top && box.top < area.bottom);
    // How far up they clear every box they would meet standing `at` px up, `at` itself where they meet none.
    const clear = (at: number) =>
      boxes
        .flatMap((box) =>
          cards.map((card) => ({ box, card, top: card.top + CARDS_UP, bottom: card.bottom + CARDS_UP })),
        )
        .filter(
          ({ box, card, top, bottom }) =>
            box.left < card.right &&
            box.right > card.left &&
            box.top - CARDS_GAP < bottom - at &&
            box.bottom + CARDS_GAP > top - at,
        )
        .reduce((most, { box, bottom }) => Math.max(most, Math.ceil(bottom + CARDS_GAP - box.top)), at);
    // over one line they may meet the one above it
    for (let next = clear(up); next > up; next = clear(up)) up = next;
    if (Math.min(...cards.map((card) => card.top)) + CARDS_UP - up < area.top) up = 0;
  }
  if (up === CARDS_UP) return;
  CARDS_UP = up;
  if (up) $('#right').style.setProperty('--cards-up', up + 'px');
  else $('#right').style.removeProperty('--cards-up');
}

export {
  areaViewEnd,
  isHeldLow,
  leanFloatingLine,
  letRoomsGo,
  liftCards,
  placePopover,
  placePopoverRoom,
  placeSaveError,
  reachesNextPage,
  settleSaveError,
  sinkLaterRows,
};
