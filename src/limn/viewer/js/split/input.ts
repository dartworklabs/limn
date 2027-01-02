// ------------------------------------------------ Side by side: the grip, the chooser, the pane's scroll and size
// The grip between the panes moves the side pane's share of the document area: dragged (a pointer of any kind), with
// ←/→ (↑/↓ when the panes stand one under the other) by a step, Home/End to the bounds, and back to half on a double
// press. The pane itself scrolls as any scroller does - a wheel, a finger, its keys once it has the focus - and
// nothing on it picks or pins.
import { $, namesButtons, releaseLost, withModifier } from '../platform/dom.ts';
import { endPress, hideTip } from '../platform/tooltip.ts';
import { SPLIT_ORIENT } from '../app/rules-tables.ts';
import { SPLIT } from './state.ts';
import { listenToTabDrops } from './input-tabs.ts';
import { listenToSideSearch } from './flow-search.ts';
import { SPLIT_SHARE } from './rules.ts';
import { chooseSideDoc, setShare, sideResized, sideScrolled, standSplitPanes } from './flow.ts';

// Keep the initial pointer offset, including presses on the extended hit area. Only the two panes share
// the available distance, so the divider's own thickness never contributes to a drag.
function startGripDrag(event: PointerEvent, pending: boolean) {
  const row = SPLIT.orient === SPLIT_ORIENT.ROW,
    size = row ? 'width' : 'height',
    axis = row ? 'clientX' : 'clientY',
    distance = $('#pdf-center').getBoundingClientRect()[size] + $('#split').getBoundingClientRect()[size],
    start = event[axis],
    share = SPLIT.share;
  return {
    pointer: event.pointerId,
    buttons: namesButtons(event),
    pending,
    crossedThreshold: (move: PointerEvent) => Math.abs(move[axis] - start) >= 8,
    shareAt: (move: PointerEvent) => share - (move[axis] - start) / distance,
  };
}
function listenToSplitGrip() {
  const grip = $('#split-grip'),
    swap = $('#split-swap');
  let dragging: ReturnType<typeof startGripDrag> | null = null,
    suppressSwap = false;
  const activate = () => {
    hideTip();
    endPress();
    grip.classList.add('on');
    document.body.classList.add('resizing');
  };
  const move = (event: PointerEvent) => {
    if (dragging?.pointer !== event.pointerId) return;
    // Its release never came: the share stays where the hand left it, and the next press goes to what is under it. Such a
    // move comes to the window alone (letHandleGo in layout/input.ts).
    if (releaseLost(dragging.buttons, event)) {
      for (const control of controls)
        if (control.hasPointerCapture(event.pointerId)) control.releasePointerCapture(event.pointerId);
      end(event);
      return;
    }
    if (dragging.pending) {
      if (!dragging.crossedThreshold(event)) return;
      dragging.pending = false;
      suppressSwap = true;
      activate();
    }
    hideTip();
    setShare(dragging.shareAt(event), false);
  };
  const end = (event: PointerEvent) => {
    if (dragging?.pointer !== event.pointerId) return;
    const pending = dragging.pending;
    dragging = null;
    if (pending) return;
    grip.classList.remove('on');
    document.body.classList.remove('resizing');
    setShare(SPLIT.share, true);
  };
  const controls: HTMLElement[] = [grip, swap];
  for (const control of controls) {
    control.addEventListener('pointerdown', (event: PointerEvent) => {
      if (dragging || !event.isPrimary || (event.pointerType === 'mouse' && event.button !== 0)) return;
      suppressSwap = false;
      dragging = startGripDrag(event, control === swap);
      if (!dragging.pending) {
        event.preventDefault();
        activate();
      }
      try {
        control.setPointerCapture(event.pointerId);
      } catch (_) {}
    });
    control.addEventListener('pointerup', end);
    control.addEventListener('pointercancel', end);
  }
  window.addEventListener('pointermove', move);
  // Capture can deliver a click to the button after a drag. Keyboard clicks have no pointer sequence.
  swap.addEventListener('click', (event) => {
    if (suppressSwap && event.detail) event.stopPropagation();
  });
  grip.addEventListener('dblclick', () => setShare(SPLIT_SHARE.start, true));
  grip.addEventListener('keydown', (event: KeyboardEvent) => {
    if (withModifier(event)) return;
    const row = SPLIT.orient === SPLIT_ORIENT.ROW,
      less = row ? 'ArrowRight' : 'ArrowDown',
      more = row ? 'ArrowLeft' : 'ArrowUp',
      next =
        event.key === less
          ? SPLIT.share - SPLIT_SHARE.step
          : event.key === more
            ? SPLIT.share + SPLIT_SHARE.step
            : event.key === 'Home'
              ? SPLIT_SHARE.min
              : event.key === 'End'
                ? SPLIT_SHARE.max
                : null;
    if (next === null) return;
    event.preventDefault();
    setShare(next, true);
  });
}
/** Bind the pane's grip, search and tab gestures once at boot. */
function listenToSplit() {
  listenToSplitGrip();
  listenToTabDrops();
  listenToSideSearch();
  $('#split-doc').addEventListener('change', () => chooseSideDoc($('#split-doc').value));
  let frame = 0;
  $('#split-body').addEventListener(
    'scroll',
    () => {
      if (frame) return;
      frame = requestAnimationFrame(() => {
        frame = 0;
        sideScrolled();
      });
    },
    { passive: true },
  );
  // A floating pin panel reveals its grip without resizing the document. A docked one
  // changes the available width. Both affect the direction shown before the split opens.
  const launch = new ResizeObserver(() => {
    if (!SPLIT.open) standSplitPanes();
  });
  launch.observe($('#grip'));
  launch.observe($('#pdf-center'));
  // Closed or behind the changes view the pane has no width. Showing it again is a change even at the width it had.
  let width = 0;
  new ResizeObserver(() => {
    const now = $('#split-body').clientWidth;
    if (now === width) return;
    width = now;
    if (now) sideResized();
  }).observe($('#split-body'));
}

export { listenToSplit };
