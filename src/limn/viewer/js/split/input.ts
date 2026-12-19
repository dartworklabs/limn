// ------------------------------------------------ Side by side: the grip, the chooser, the pane's scroll and size
// The grip between the panes moves the side pane's share of the document area: dragged (a pointer of any kind), with
// ←/→ (↑/↓ when the panes stand one under the other) by a step, Home/End to the bounds, and back to half on a double
// press. The pane itself scrolls as any scroller does - a wheel, a finger, its keys once it has the focus - and
// nothing on it picks or pins.
import { $ } from '../platform/dom.ts';
import { hideTip } from '../platform/tooltip.ts';
import { SPLIT_ORIENT } from '../app/rules-tables.ts';
import { SPLIT } from './state.ts';
import { SPLIT_SHARE } from './rules.ts';
import { chooseSideDoc, setShare, sideResized, sideScrolled } from './flow.ts';

// Keep the initial pointer offset, including presses on the extended hit area. Only the two panes share
// the available distance, so the divider's own thickness never contributes to a drag.
function startGripDrag(event: PointerEvent) {
  const row = SPLIT.orient === SPLIT_ORIENT.ROW,
    size = row ? 'width' : 'height',
    axis = row ? 'clientX' : 'clientY',
    distance = $('#pdf-center').getBoundingClientRect()[size] + $('#split').getBoundingClientRect()[size],
    start = event[axis],
    share = SPLIT.share;
  return {
    pointer: event.pointerId,
    shareAt: (move: PointerEvent) => share - (move[axis] - start) / distance,
  };
}
function listenToSplitGrip() {
  const grip = $('#split-grip');
  let dragging: ReturnType<typeof startGripDrag> | null = null;
  grip.addEventListener('pointerdown', (event: PointerEvent) => {
    if (dragging || (event.pointerType === 'mouse' && event.button !== 0)) return;
    event.preventDefault();
    hideTip();
    dragging = startGripDrag(event);
    try {
      grip.setPointerCapture(event.pointerId);
    } catch (_) {}
    grip.classList.add('on');
    document.body.classList.add('resizing');
  });
  grip.addEventListener('pointermove', (event: PointerEvent) => {
    if (dragging?.pointer !== event.pointerId) return;
    hideTip();
    setShare(dragging.shareAt(event), false);
  });
  const end = (event: PointerEvent) => {
    if (dragging?.pointer !== event.pointerId) return;
    dragging = null;
    grip.classList.remove('on');
    document.body.classList.remove('resizing');
    setShare(SPLIT.share, true);
  };
  grip.addEventListener('pointerup', end);
  grip.addEventListener('pointercancel', end);
  grip.addEventListener('dblclick', () => setShare(SPLIT_SHARE.start, true));
  grip.addEventListener('keydown', (event: KeyboardEvent) => {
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
function listenToSplit() {
  listenToSplitGrip();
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
  let width = 0;
  new ResizeObserver(() => {
    const now = $('#split-body').clientWidth;
    if (!now || now === width) return;
    width = now;
    sideResized();
  }).observe($('#split-body'));
}

export { listenToSplit };
