// Panel width handle - mouse, touch and pen all share one Pointer Events path. The handle has touch-action:none, so
// dragging it never fights browser scrolling, and setPointerCapture keeps tracking it even outside the handle. While
// dragging, only the width changes (the body's page width stays put); relayout runs once on release. Where the drag
// lands is snapSide(): the width follows, stops at the minimum (the handle turns primary), or - past half the minimum -
// previews a collapse (the panel's contents at 40%, a w-resize cursor) that a release carries out; a draft blocks that
// zone (not-allowed cursor, release = minimum).
// A collapsed wide panel leaves the handle as a 6px rail at the right edge: dragging it left past half the minimum
// opens the panel at the minimum and then follows; one click or tap opens it at the saved width. A tap
// or click on an open handle closes it. Keys follow gripKey() (WAI-ARIA window splitter).
import { LAYOUT, MID_OVERLAY, REDUCED_MOTION_QUERY, SIDE_OPEN } from '../app/state.ts';
import { SWALLOW_CLICK, endPress, hideTip, setSwallowClick } from '../platform/tooltip.ts';
import {
  SHEET_CLOSE_FRACTION,
  SHEET_FRACTIONS,
  SHEET_MIN_FRACTION,
  applySheet,
  applySideWidth,
  currentSideWidth,
  gripKey,
  SHEET_KEPT,
  keepSheet,
  setSheetKept,
  outlineBounds,
  sheetFraction,
  showOutlineWidth,
  sideBounds,
  snapSide,
} from './flow-panel-size.ts';
import { showSideWidth } from './view-panel-grip.ts';
import { cycleSheet, cycleSideWidth, setOutlineWidth, setSheetFraction, setSideWidth } from './flow-panel-actions.ts';
import {
  applyOutlineState,
  SLIDE_MS,
  applySide,
  coachSideCollapsed,
  draftOpen,
  finishSideSlide,
  focusSideToggle,
  relayout,
  setSide,
  toggleSide,
  frameHost,
  closeTopLayer,
} from './flow.ts';
import { $, eventElement, findElement, namesButtons, releaseLost, withModifier } from '../platform/dom.ts';
import { LAYOUT_MODE } from '../app/rules-tables.ts';
import { watchBackLayer } from './flow-back.ts';
import { dragSample, dragSpeed } from './rules-release.ts';
import type { DragSample } from './rules-release.ts';
const LONGPRESS_MS = 450;
// A handle's drag ends here without a release when a move says that one was lost (releaseLost): the handle lets the mouse
// go, or the next press would come to it wherever it is made, and the drag ends as the browser's own cancel ends it. That
// move is heard on the window: Chromium has taken the capture from the handle by then, and gives it no move to end on.
function letHandleGo(handle: HTMLElement, event: PointerEvent, cancel: (event: PointerEvent, cancelled: true) => void) {
  if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
  cancel(event, true);
}

(function () {
  const grip = $('#grip');
  let drag: {
    id: number;
    x: number;
    w: number;
    rail: boolean;
    moved: boolean;
    mouse: boolean;
    buttons: boolean;
    zone: string | null;
  } | null = null;
  // The drag's cues: the handle turns primary once it stops at the minimum; the collapse preview fades the panel's
  // contents (never #right itself - see §펼친 화면 레이아웃) and the blocked zone shows not-allowed.
  const cue = (zone: string | null, rail?: boolean) => {
    const body = document.body;
    grip.classList.toggle(
      'snap-min',
      !!zone && zone !== 'follow' && !(rail && (zone === 'collapse' || zone === 'blocked')),
    );
    body.classList.toggle('side-snap-collapse', zone === 'collapse' && !rail);
    body.classList.toggle('side-snap-blocked', zone === 'blocked' && !rail);
  };
  // A drag from the rail shows the panel without deciding anything yet (the release does).
  const preview = (on: boolean) => {
    document.body.classList.toggle('side-open', on);
  };
  grip.addEventListener('pointerdown', (event: PointerEvent) => {
    if (LAYOUT === LAYOUT_MODE.NARROW || (event.pointerType === 'mouse' && event.button !== 0)) return;
    event.preventDefault();
    // The drag is the first finger's: another that touches the handle meanwhile neither takes it over nor taps it.
    if (drag && drag.id !== event.pointerId) return;
    hideTip();
    // Pressing the departing handle settles it. Only a press on the collapsed rail should reopen it.
    const closing = document.body.classList.contains('side-closing');
    finishSideSlide();
    if (closing) return;
    drag = {
      id: event.pointerId,
      x: event.clientX,
      w: SIDE_OPEN ? currentSideWidth() : 0,
      rail: !SIDE_OPEN,
      moved: false,
      mouse: event.pointerType === 'mouse',
      buttons: namesButtons(event),
      zone: null,
    };
    try {
      grip.setPointerCapture(event.pointerId);
    } catch (_) {}
    grip.classList.add('on');
    document.body.classList.add('resizing');
  });
  window.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    if (releaseLost(drag.buttons, event) || LAYOUT === LAYOUT_MODE.NARROW) {
      letHandleGo(grip, event, end);
      return;
    }
    const deltaX = drag.x - event.clientX;
    if (!drag.moved && Math.abs(deltaX) < 4) return;
    drag.moved = true;
    const bounds = sideBounds(LAYOUT, window.innerWidth),
      snap = snapSide(drag.w + deltaX, bounds, draftOpen());
    drag.zone = snap.zone;
    if (drag.rail) preview(snap.zone === 'follow' || snap.zone === 'min');
    showSideWidth(snap.w, bounds);
    cue(snap.zone, drag.rail);
  });
  // The release: a cancel restores the state before the drag, and so does the panel having become the sheet meanwhile
  // (a phone or a fold turned under the finger); a tap opens the rail or closes the panel; a rail drag opens past half
  // the minimum; an open drag collapses in the collapse zone and otherwise saves the width (the minimum in the min and
  // blocked zones).
  const end = (event: PointerEvent, cancelled = event.type === 'pointercancel' || LAYOUT === LAYOUT_MODE.NARROW) => {
    if (!drag || event.pointerId !== drag.id) return;
    const released = drag;
    drag = null;
    grip.classList.remove('on');
    document.body.classList.remove('resizing');
    cue(null);
    // A cancel goes back to exactly how it was before the drag.
    if (cancelled) {
      applySide();
      applySideWidth();
      relayout();
      return;
    }
    if (!released.moved) {
      if (Date.now() < SWALLOW_CLICK) return;
      if (released.rail) setSide(true, true, true);
      else toggleSide();
      // The tap moved the panel: the click that follows would land on whatever is under the finger now.
      if (!released.mouse) setSwallowClick(Date.now() + 400);
      return;
    }
    if (released.rail) {
      if (released.zone === 'collapse' || released.zone === 'blocked') {
        applySide();
        applySideWidth();
        return;
      }
      const width = currentSideWidth(); // opening re-fits the page, and draws the saved width for it
      setSide(true, true);
      setSideWidth(width);
      return;
    }
    if (released.zone === 'collapse') {
      setSwallowClick(Date.now() + 400);
      setSide(false, true, true);
      focusSideToggle();
      coachSideCollapsed();
      return;
    }
    setSideWidth(currentSideWidth());
  };
  grip.addEventListener('pointerup', end);
  grip.addEventListener('pointercancel', end);
  grip.addEventListener('keydown', (event: KeyboardEvent) => {
    if (LAYOUT === LAYOUT_MODE.NARROW || withModifier(event)) return;
    const action = gripKey(event.key, currentSideWidth(), sideBounds(LAYOUT, window.innerWidth), !SIDE_OPEN);
    if (!action) return;
    event.preventDefault();
    // Enter and Space held down are one press; the arrows go on with the key's repeats.
    if (event.repeat && action.act !== 'width') return;
    if (action.act === 'collapse' || action.act === 'open') toggleSide();
    else if (action.act === 'cycle') cycleSideWidth();
    else {
      if (!SIDE_OPEN) setSide(true, true, true);
      setSideWidth(action.w);
    }
  });
})();
// Outline width is independent of the right work panel's handle. While dragging, only the width changes; the PDF
// position is restored when it ends.
(function () {
  const grip = $('#outline-grip'),
    close = findElement(document, '.outline-close', HTMLButtonElement);
  let drag: { id: number; x: number; w: number; moved: boolean; buttons: boolean; handle: HTMLElement } | null = null;
  const start = (event: PointerEvent) => {
    if (
      LAYOUT !== LAYOUT_MODE.WIDE ||
      drag ||
      document.body.classList.contains('outline-collapsed') ||
      (event.pointerType === 'mouse' && event.button !== 0)
    )
      return;
    event.preventDefault();
    drag = {
      id: event.pointerId,
      x: event.clientX,
      w: Math.round($('#outline').getBoundingClientRect().width),
      moved: false,
      buttons: namesButtons(event),
      handle: event.currentTarget === close ? close : grip,
    };
    try {
      drag.handle.setPointerCapture(event.pointerId);
    } catch (_) {}
    grip.classList.add('on');
    document.body.classList.add('resizing');
  };
  const move = (event: PointerEvent) => {
    if (!drag || event.pointerId !== drag.id) return;
    if (releaseLost(drag.buttons, event)) {
      letHandleGo(drag.handle, event, end);
      return;
    }
    const deltaX = event.clientX - drag.x;
    if (!drag.moved && Math.abs(deltaX) < 4) return;
    drag.moved = true;
    showOutlineWidth(drag.w + deltaX);
  };
  const end = (event: PointerEvent, cancelled = event.type === 'pointercancel') => {
    if (!drag || event.pointerId !== drag.id) return;
    const released = drag;
    drag = null;
    grip.classList.remove('on');
    document.body.classList.remove('resizing');
    if (cancelled) {
      applyOutlineState();
      relayout();
    } else if (released.moved) {
      // Both the rail and its chevron resize. Only a plain press on the button should also click it.
      if (released.handle === close) setSwallowClick(Date.now() + 400);
      setOutlineWidth($('#outline').getBoundingClientRect().width);
    }
  };
  window.addEventListener('pointermove', move);
  const handles: HTMLElement[] = [grip, close];
  for (const handle of handles) {
    handle.addEventListener('pointerdown', start);
    handle.addEventListener('pointerup', end);
    handle.addEventListener('pointercancel', end);
  }
  grip.addEventListener('keydown', (event: KeyboardEvent) => {
    if (LAYOUT === LAYOUT_MODE.NARROW || withModifier(event)) return;
    const bounds = outlineBounds(),
      width = Math.round($('#outline').getBoundingClientRect().width);
    const next = { ArrowLeft: width - 16, ArrowRight: width + 16, Home: bounds.min, End: bounds.max }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      setOutlineWidth(next);
    }
  });
})();
type SheetRelease = { f: number; close?: undefined } | { close: true; f?: undefined };
// Where the phone sheet settles when a drag ends (docs/handbook/viewer.md §패널 폭과 시트 높이). fraction = the sheet
// height as a fraction of the screen, deltaY = the whole move (down positive), speed = the release speed (px/ms, down
// positive), keep = the height to save when it stays (shownSheetFraction). Below 25% or a downward fling (more than
// 24px at 0.5px/ms or faster) collapses it - or, while a draft is open, stops it at 30% (a drag never hides a draft);
// an upward fling goes to the next height stop; otherwise it stays where it was let go. Returns {close:true} or {f}.
function sheetRelease(
  fraction: number,
  deltaY: number,
  speed: number,
  composing: boolean,
  keep: number | undefined,
): SheetRelease {
  if (fraction < SHEET_CLOSE_FRACTION || (deltaY > 24 && speed >= 0.5))
    return composing ? { f: SHEET_MIN_FRACTION } : { close: true };
  if (deltaY < -24 && speed <= -0.5) {
    const nextStop = SHEET_FRACTIONS.find((stop) => stop > fraction + 0.02);
    return { f: nextStop === undefined ? 1 : nextStop };
  }
  return { f: Math.max(SHEET_MIN_FRACTION, Math.min(1, keep === undefined ? fraction : keep)) };
}
// A released sheet's height for sheetRelease: f, the height it shows over the screen, which the close and fling
// thresholds are judged on; keep, the height it stays at when it stays - 1 when it is held at its highest (max-height,
// the visible height less --sheet-gap: under the document bar, the keyboard up or down), else the shown height plus
// half a pixel, which saved at 1/10000 (setSheetFraction) CSS redraws on the same whole pixel (it rounds down).
function shownSheetFraction() {
  const panel = $('#right'),
    height = panel.getBoundingClientRect().height,
    maxHeight = parseFloat(getComputedStyle(panel).maxHeight);
  return { f: height / window.innerHeight, keep: height >= maxHeight - 1 ? 1 : (height + 0.5) / window.innerHeight };
}
// Carries out sheetRelease() for the height the sheet shows (shownSheetFraction) and the draft state now: collapse the
// sheet (remembered) or set its height.
function settleSheet(shown: ReturnType<typeof shownSheetFraction>, deltaY: number, speed: number) {
  const outcome = sheetRelease(shown.f, deltaY, speed, draftOpen(), shown.keep);
  if (outcome.close) {
    applySheet();
    setSide(false, true);
  } else setSheetFraction(outcome.f);
}
// How the sheet stands when a drag takes it: open or folded, whether a height set while composing keeps it from the
// composing lift, and whether it is low for a pin's place (pin-room) - all of which the drag changes as it goes.
interface SheetStand {
  open: boolean;
  kept: boolean;
  room: boolean;
}
function sheetStand(): SheetStand {
  return { open: SIDE_OPEN, kept: SHEET_KEPT, room: document.body.classList.contains('pin-room') };
}
// A cancelled drag puts the sheet back to how it stood.
function putSheetBack(stood: SheetStand) {
  setSheetKept(stood.kept);
  if (SIDE_OPEN === stood.open) applySide();
  else setSide(stood.open);
  document.body.classList.toggle('pin-room', stood.room);
  applySheet();
}
// The height a dragged sheet shows: never below 12% - or 30% while a draft is open, where it will stop anyway. A drag
// ends the composing lift (keepSheet): from here the finger sets the height.
function dragSheetTo(height: number) {
  keepSheet();
  document.documentElement.style.setProperty(
    '--sheet-f',
    String(Math.max(draftOpen() ? SHEET_MIN_FRACTION : 0.12, height / window.innerHeight)),
  );
}
// Sheet height (narrow): the handle in the tool bar's row and the whole tool bar move the sheet. On the handle a drag
// starts at once (6px); on the tool bar a vertical move of more than 8px on a button turns into a sheet drag and
// swallows that button's click. Dragging up opens a collapsed sheet; the release is sheetRelease(). A tap on the handle
// opens it or cycles the heights, and swallows the ghost click that would otherwise land on whatever moved under the
// finger.
(function () {
  const grip = $('#sheet-grip'),
    bar = $('#bar1');
  let drag: {
    id: number;
    x: number;
    y: number;
    h: number;
    moved: boolean;
    lazy: boolean;
    buttons: boolean;
    el: HTMLElement;
    stood: SheetStand;
    pts: DragSample[];
  } | null = null;
  // grab = the drag owns the pointer (capture, cues); down = the handle grabs at once, the tool bar only once the move
  // is vertical (lazy - its buttons keep their taps); end = settle by sheetRelease(), or a handle tap.
  const grab = (event: PointerEvent) => {
    if (!drag) return;
    try {
      drag.el.setPointerCapture(event.pointerId);
    } catch (_) {}
    drag.el.classList.add('on');
    document.body.classList.add('resizing');
  };
  const down = (event: PointerEvent, lazy: boolean) => {
    if (LAYOUT !== LAYOUT_MODE.NARROW || !event.isPrimary || (event.pointerType === 'mouse' && event.button !== 0))
      return;
    // A field keeps its press, and the handle (inside the bar) has already grabbed.
    if (lazy && eventElement(event)?.closest('input,textarea,select,#sheet-grip')) return;
    drag = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      h: $('#right').getBoundingClientRect().height,
      moved: false,
      lazy,
      buttons: namesButtons(event),
      el: lazy ? bar : grip,
      stood: sheetStand(),
      pts: [[event.timeStamp, event.clientY]],
    };
    if (!lazy) {
      event.preventDefault();
      grab(event);
    }
  };
  grip.addEventListener('pointerdown', (event: PointerEvent) => down(event, false));
  bar.addEventListener('pointerdown', (event: PointerEvent) => down(event, true));
  window.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.id) return;
    if (releaseLost(drag.buttons, event) || LAYOUT !== LAYOUT_MODE.NARROW) {
      letHandleGo(drag.el, event, end);
      return;
    }
    const deltaY = drag.y - event.clientY;
    if (!drag.moved) {
      if (Math.abs(deltaY) < (drag.lazy ? 8 : 6)) return;
      if (drag.lazy && Math.abs(event.clientX - drag.x) > Math.abs(deltaY)) {
        drag = null;
        return;
      }
      drag.moved = true;
      if (drag.lazy) {
        grab(event);
        hideTip();
        endPress();
      }
    }
    dragSample(drag.pts, event.timeStamp, event.clientY);
    if (!SIDE_OPEN && deltaY > 0) setSide(true);
    if (SIDE_OPEN) dragSheetTo(drag.h + deltaY);
  });
  // The sheet having become a panel meanwhile (the screen turned under the finger) ends the drag as a cancel does, but
  // the panel stands as the new layout has it.
  const end = (event: PointerEvent, cancelled = event.type === 'pointercancel' || LAYOUT !== LAYOUT_MODE.NARROW) => {
    if (!drag || event.pointerId !== drag.id) return;
    const released = drag;
    drag = null;
    released.el.classList.remove('on');
    document.body.classList.remove('resizing');
    if (cancelled) {
      if (released.moved && LAYOUT === LAYOUT_MODE.NARROW) putSheetBack(released.stood);
      else applySheet();
      return;
    }
    if (!released.moved) {
      if (released.lazy || Date.now() < SWALLOW_CLICK) return;
      if (!SIDE_OPEN) setSide(true, true);
      else cycleSheet();
      setSwallowClick(Date.now() + 400);
      return;
    }
    setSwallowClick(Date.now() + 400); // a drag that started on a tool-bar button never also presses it
    if (!SIDE_OPEN) {
      applySheet();
      return;
    }
    settleSheet(shownSheetFraction(), event.clientY - released.y, dragSpeed(released.pts, event.timeStamp));
  };
  window.addEventListener('pointerup', end);
  window.addEventListener('pointercancel', end);
  grip.addEventListener('keydown', (event: KeyboardEvent) => {
    if (LAYOUT !== LAYOUT_MODE.NARROW || withModifier(event)) return;
    const fraction = sheetFraction();
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      setSheetFraction(fraction + 0.05);
    } else if (event.key === 'ArrowDown') {
      event.preventDefault();
      setSheetFraction(fraction - 0.05);
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      if (!event.repeat) cycleSheet(); // held down it is one press
    }
  });
})();
// Whether `from`, or a box between it and `box`, is scrolled down: a pull-down on it scrolls that inner box back first.
function scrolledWithin(from: Element | null, box: HTMLElement) {
  for (let element = from; element && element !== box; element = element.parentElement)
    if (element.scrollTop > 0) return true;
  return false;
}
// A pull-down that a scroll box at its top hands to its sheet (the phone sheet's content, the documents sheet): touch
// events, because the browser cancels a pointer stream as soon as it starts its own scroll. The first move decides -
// down, mostly vertical, the box and every list inside it under the finger at scrollTop 0 (scrolledWithin), not in a
// text field - and from then on the move is the sheet's (preventDefault). ok(event) filters the touchstart;
// onMove(deltaY) follows; onEnd(deltaY, speed) settles (deltaY null = cancelled; speed in px/ms, down positive).
function pullDown(
  box: HTMLElement,
  ok: (event: TouchEvent) => boolean,
  onStart: () => void,
  onMove: (deltaY: number) => void,
  onEnd: (deltaY: number | null, speed: number) => void,
) {
  let pull: { x: number; y: number; on: boolean; from: Element | null; pts: DragSample[] } | null = null;
  box.addEventListener(
    'touchstart',
    (event: TouchEvent) => {
      if (pull && pull.on) onEnd(null, 0);
      pull = null;
      const touch = event.touches[0],
        from = eventElement(event);
      // A second finger cancels a pull. The order control does not scroll and heads the list, where a pull starts, so
      // it is not skipped like the other segment controls.
      if (event.touches.length !== 1 || !ok(event) || from?.closest('textarea,input,select:not(#list-order),pre,.seg'))
        return;
      pull = { x: touch.clientX, y: touch.clientY, on: false, from, pts: [[event.timeStamp, touch.clientY]] };
    },
    { passive: true },
  );
  box.addEventListener(
    'touchmove',
    (event: TouchEvent) => {
      if (!pull) return;
      const touch = event.touches[0],
        deltaX = touch.clientX - pull.x,
        deltaY = touch.clientY - pull.y;
      if (!pull.on) {
        if (Math.hypot(deltaX, deltaY) < 8) return;
        const down = deltaY > 0 && deltaY > Math.abs(deltaX);
        if (!(down && box.scrollTop <= 0 && !scrolledWithin(pull.from, box) && event.cancelable)) {
          pull = null;
          return;
        }
        pull.on = true;
        onStart();
      }
      event.preventDefault();
      dragSample(pull.pts, event.timeStamp, touch.clientY);
      onMove(deltaY);
    },
    { passive: false },
  );
  const end = (event: TouchEvent) => {
    if (!pull) return;
    const released = pull;
    pull = null;
    if (!released.on) return;
    onEnd(
      event.type === 'touchcancel' ? null : event.changedTouches[0].clientY - released.y,
      dragSpeed(released.pts, event.timeStamp),
    );
  };
  box.addEventListener('touchend', end);
  box.addEventListener('touchcancel', end);
}
// The phone sheet: pulling its content down at the top lowers the sheet (nested scroll hand-off); the release is
// sheetRelease().
(function () {
  let startHeight = 0,
    stood = sheetStand();
  pullDown(
    $('#right'),
    (event) => {
      const element = eventElement(event);
      return LAYOUT === LAYOUT_MODE.NARROW && SIDE_OPEN && element !== null && !element.closest('#bar1,#sheet-grip');
    },
    () => {
      startHeight = $('#right').getBoundingClientRect().height;
      stood = sheetStand();
      document.body.classList.add('resizing');
      hideTip();
      endPress();
    },
    (deltaY) => dragSheetTo(startHeight - deltaY),
    (deltaY, speed) => {
      document.body.classList.remove('resizing');
      if (LAYOUT !== LAYOUT_MODE.NARROW) {
        applySheet();
        return;
      } // the sheet became a panel under the finger
      if (deltaY === null) {
        putSheetBack(stood);
        return;
      }
      setSwallowClick(Date.now() + 400);
      settleSheet(shownSheetFraction(), deltaY, speed);
    },
  );
})();
// The bottom sheets follow a pull-down and close on a release past 35% of their height or a flick (dismissOutcome):
// [더보기] and the documents sheet always, help and the Trash where they are bottom sheets too (compact; the desktop
// centres them).
function sheetPull(sheet: HTMLDialogElement, always: boolean) {
  pullDown(
    sheet,
    () => sheet.open && (always || LAYOUT !== LAYOUT_MODE.WIDE),
    () => {},
    (deltaY) => {
      sheet.style.transform = 'translateY(' + Math.max(0, Math.round(deltaY)) + 'px)';
    },
    (deltaY, speed) => {
      const close = deltaY !== null && dismissOutcome(deltaY, sheet.getBoundingClientRect().height, speed) === 'close';
      sheet.style.transform = '';
      if (close) sheet.close();
    },
  );
}
sheetPull($('#nav-sheet'), true);
sheetPull($('#more'), true);
sheetPull($('#help'), false);
sheetPull($('#trash'), false);
sheetPull($('#access'), false);

// ------------------------------------------------ The overlay panel's swipe (701-900px, touch)
// The overlay panel is dismissed by a rightward swipe (docs/handbook/viewer.md §펼친 화면 레이아웃). swipeAxis() waits
// for 10px and then takes only a mostly horizontal, rightward drag; the panel follows the finger through right (never a
// transform, which would move the fixed tool bar with it), and dismissOutcome() decides the release: slide out
// (remembered like [핀]) or spring back, 0.18s each. A draft only rubber-bands (swipeFollow). Gestures that start in a
// horizontal scroller (.seg, pre.nowrap), a text field, the handle or the tool bar are theirs, and a press held still
// for 450ms is a text selection. 901-1099px (beside the document) has no swipe - only the handle - and outside taps
// never close the overlay (it is not modal, and a long-press re-pick needs the PDF).
function swipeAxis(deltaX: number, deltaY: number) {
  if (Math.hypot(deltaX, deltaY) < 10) return null;
  return deltaX > 0 && Math.abs(deltaX) > 1.5 * Math.abs(deltaY) ? 'x' : 'none';
}
// How far the panel follows a rightward drag: the finger itself, or while a draft is open a rubber band (a quarter, at
// most 24px).
function swipeFollow(deltaX: number, composing: boolean) {
  deltaX = Math.max(0, deltaX);
  return composing ? Math.min(24, deltaX * 0.25) : deltaX;
}
// A dismiss gesture's release (the panel swipe, the documents sheet): distance = the distance moved toward closing,
// size = the panel's size along it, speed = the release speed toward closing in px/ms. Past 35% of the size, or a fling
// (more than 24px at 0.5px/ms or faster), closes.
function dismissOutcome(distance: number, size: number, speed: number) {
  return distance >= 0.35 * size || (distance > 24 && speed >= 0.5) ? 'close' : 'back';
}
(function () {
  const panel = $('#right'),
    SKIP = '.seg,pre.nowrap,textarea,input,select,#grip,#bar1';
  let swipe: {
    id: number;
    x: number;
    y: number;
    t: number;
    axis: string | null;
    w: number;
    pts: DragSample[];
  } | null = null;
  // setX moves the panel (and handle) by px through --swipe-x; settle ends a swipe - 'close' slides it out and
  // collapses it (remembered), 'back' springs it back - and always leaves --swipe-x at 0.
  const setX = (px: number) => document.documentElement.style.setProperty('--swipe-x', Math.round(px) + 'px');
  const settle = (out: 'close' | 'back') => {
    const body = document.body,
      ms = REDUCED_MOTION_QUERY.matches ? 0 : SLIDE_MS;
    body.classList.remove('side-swiping');
    const done = () => {
      body.classList.remove('side-settling');
      if (out === 'close') {
        setSide(false, true);
        focusSideToggle();
      }
      setX(0);
    };
    if (!ms) {
      done();
      return;
    }
    body.classList.add('side-settling');
    setX(out === 'close' ? currentSideWidth() : 0);
    setTimeout(done, ms);
  };
  // The panel lies over the page, where a swipe dismisses it.
  const overlaid = () => LAYOUT === LAYOUT_MODE.MID && MID_OVERLAY && SIDE_OPEN;
  panel.addEventListener('pointerdown', (event: PointerEvent) => {
    // A second finger ends the swipe.
    if (!event.isPrimary) {
      if (swipe && swipe.axis === 'x') settle('back');
      swipe = null;
      return;
    }
    swipe = null;
    if (event.pointerType === 'mouse' || !overlaid()) return;
    if (eventElement(event)?.closest(SKIP)) return;
    swipe = {
      id: event.pointerId,
      x: event.clientX,
      y: event.clientY,
      t: event.timeStamp,
      axis: null,
      w: 0,
      pts: [[event.timeStamp, event.clientX]],
    };
  });
  window.addEventListener('pointermove', (event) => {
    if (!swipe || event.pointerId !== swipe.id) return;
    const deltaX = event.clientX - swipe.x,
      deltaY = event.clientY - swipe.y,
      now = event.timeStamp;
    if (!swipe.axis) {
      const axis = swipeAxis(deltaX, deltaY);
      if (axis === null) return;
      // A scroll, a leftward drag, or a still press that selects text.
      if (axis !== 'x' || now - swipe.t >= LONGPRESS_MS) {
        swipe = null;
        return;
      }
      swipe.axis = axis;
      swipe.w = currentSideWidth();
      document.body.classList.add('side-swiping');
      hideTip();
      endPress();
    }
    dragSample(swipe.pts, now, event.clientX);
    setX(swipeFollow(deltaX, draftOpen()));
  });
  const end = (event: PointerEvent) => {
    if (!swipe || event.pointerId !== swipe.id) return;
    const released = swipe;
    swipe = null;
    if (released.axis !== 'x') return;
    // Not overlaid any more: the screen turned under the finger, and the panel it became is not the swipe's to close.
    if (event.type === 'pointercancel' || draftOpen() || !overlaid()) {
      settle('back');
      return;
    }
    settle(
      dismissOutcome(Math.max(0, event.clientX - released.x), released.w, dragSpeed(released.pts, event.timeStamp)),
    );
  };
  window.addEventListener('pointerup', end);
  window.addEventListener('pointercancel', end);
})();

// ------------------------------------------------ The back gesture closes the top layer (touch)
watchBackLayer(
  closeTopLayer,
  (doc) => frameHost().setHash(doc),
  () => frameHost().addressNamesPin(),
);
export { LONGPRESS_MS };
