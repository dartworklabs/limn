// ------------------------------------------------ PDF-area-only zoom - docs/handbook/viewer.md §PDF 영역 전용 확대
// Browser zoom would also enlarge the sidebar and tool bar, so zoom input over the PDF area is intercepted to change
// only the pages' scale (PAGE_SCALE).
// - Desktop: Ctrl(Cmd)+wheel over #left, anchored to the pointer. A trackpad pinch also arrives as a wheel event with
//   ctrlKey set, in Chrome and Firefox.
// - Safari trackpad pinch: gesturestart/gesturechange (the event's scale).
// - Keyboard Ctrl(Cmd) + = / + / - / 0 -> zoom in/out/fit width (never intercepted while an input field has focus -
//   see the key handler).
// - Touch: #left has touch-action:pan-x pan-y, so there is no browser pinch. PAGE_SCALE changes with the ratio of the
//   two-finger distance, and the point under the midpoint of the two fingers follows the fingers (drag while zooming).
//   A page in selection mode has touch-action:none, so it goes through the same path. Only fingers on #left count: a
//   thumb on the panel, as a tablet is held, makes no pinch with one finger on the pages, which scrolls them.
// - A Markdown document (markdown/view.ts) has no pages to scale: every one of these leaves its input to the browser -
//   Ctrl+wheel, a trackpad's gesture and two fingers zoom the page as anywhere else (md-surface.css lets #left pinch
//   there).
import { PAGE_SCALE, SELMODE } from '../app/state.ts';
import { ZOOM_STEP, markZoomed, setScale, zoomAnchor, zoomRestore, zoomTo } from './view-pages.ts';
import { cancelDrag, cancelLongPress } from './input-selection.ts';
import { $ } from '../platform/dom.ts';
import { isMarkdownDoc } from '../documents/state.ts';
// The zoom a key event asks for: 'in', 'out', 'fit' (fit width), or null for any other key.
function zoomKey(event: KeyboardEvent) {
  const key = event.key,
    code = event.code;
  if (key === '=' || key === '+' || code === 'Equal' || code === 'NumpadAdd') return 'in';
  if (key === '-' || key === '_' || code === 'Minus' || code === 'NumpadSubtract') return 'out';
  if (key === '0' || code === 'Digit0' || code === 'Numpad0') return 'fit';
  return null;
}
// The factor for one wheel tick. One mouse-wheel notch (|deltaY| >= 50 pixels, or a line or page unit) gets the same
// ZOOM_STEP as one button press; a trackpad pinch's finely divided deltaY is composed via exp(-deltaY/100) - the
// inverse of the formula Chrome uses to turn pinch scale into wheel events, so it grows in proportion to how far the
// fingers spread. deltaY is clamped to +-18 so a single event never exceeds one button press's worth (ZOOM_STEP ~
// exp(0.18)).
function wheelFactor(deltaY: number, mode: number) {
  if (!deltaY) return 1;
  if (mode === 1 || mode === 2 || Math.abs(deltaY) >= 50) return deltaY < 0 ? ZOOM_STEP : 1 / ZOOM_STEP;
  return Math.exp(-Math.max(-18, Math.min(18, deltaY)) / 100);
}
(function () {
  const pdfArea = $('#left');
  let pendingFactor = 1,
    wheelPoint: number[] | null = null,
    wheelFrame = 0,
    gestureStart: { k: number } | null = null,
    pinchStart: { d: number; k: number; a: ReturnType<typeof zoomAnchor> } | null = null;
  const flush = () => {
    wheelFrame = 0;
    if (pendingFactor === 1 || !wheelPoint) return;
    const factor = pendingFactor;
    pendingFactor = 1;
    zoomTo(PAGE_SCALE * factor, wheelPoint[0], wheelPoint[1]);
  };
  pdfArea.addEventListener(
    'wheel',
    (event: WheelEvent) => {
      if (!(event.ctrlKey || event.metaKey) || isMarkdownDoc()) return;
      event.preventDefault(); // a Markdown document's text zooms with the browser
      pendingFactor *= wheelFactor(event.deltaY, event.deltaMode);
      wheelPoint = [event.clientX, event.clientY];
      if (!wheelFrame) wheelFrame = requestAnimationFrame(flush);
    },
    { passive: false },
  );
  pdfArea.addEventListener(
    'gesturestart',
    (event: SafariGestureEvent) => {
      if (isMarkdownDoc()) return;
      event.preventDefault();
      if (!pinchStart) gestureStart = { k: PAGE_SCALE };
    },
    { passive: false },
  );
  pdfArea.addEventListener(
    'gesturechange',
    (event: SafariGestureEvent) => {
      if (isMarkdownDoc()) return;
      event.preventDefault();
      if (gestureStart && !pinchStart && event.scale > 0)
        zoomTo(gestureStart.k * event.scale, event.clientX, event.clientY);
    },
    { passive: false },
  );
  pdfArea.addEventListener(
    'gestureend',
    (event: SafariGestureEvent) => {
      gestureStart = null;
      if (isMarkdownDoc()) return;
      event.preventDefault();
    },
    { passive: false },
  );
  const midpointOf = (first: Touch, second: Touch) => [
    (first.clientX + second.clientX) / 2,
    (first.clientY + second.clientY) / 2,
  ];
  const fingerDistance = (first: Touch, second: Touch) =>
    Math.hypot(first.clientX - second.clientX, first.clientY - second.clientY) || 1;
  // Whether each finger down, by its identifier, landed on the PDF area. It is noted as a finger lands: the element under
  // a resting finger may leave the page meanwhile (the marks are drawn again under one on a pin's badge), and the finger
  // is on the PDF as before. One whose own landing was not reported is told by what is under it at the next landing.
  const landedOnPdf = new Map<number, boolean>();
  window.addEventListener(
    'touchstart',
    (event: TouchEvent) => {
      const before = new Map(landedOnPdf);
      for (const finger of event.changedTouches) before.delete(finger.identifier); // an identifier comes back
      landedOnPdf.clear();
      for (const finger of event.touches) {
        const onPdf = finger.target instanceof Node && pdfArea.contains(finger.target);
        landedOnPdf.set(finger.identifier, before.get(finger.identifier) ?? onPdf);
      }
    },
    { capture: true, passive: true },
  );
  // The fingers that landed on the PDF area and are still down.
  const pdfFingers = (event: TouchEvent) =>
    Array.from(event.touches).filter((finger) => landedOnPdf.get(finger.identifier));
  let pinchFrame = 0,
    last: { d: number; m: number[] } | null = null;
  // The one finger on the PDF area: where it landed or was last followed to, and whether the pages follow it from here.
  let lone: { id: number; x: number; y: number; followed: boolean } | null = null;
  const LONE_SLOP = 20;
  // Scrolls the pages with the one finger on them while another rests elsewhere, as the thumb that holds a tablet rests on
  // the panel. Chromium takes the two for one gesture of two fingers, and the touch-action here lets it scroll nothing by
  // that. A browser that scrolls each area by its own finger (Safari) has begun before the finger has moved LONE_SLOP px,
  // and its moves cannot be cancelled from then on: those are left to it. In [선택] mode the finger draws.
  const followLone = (event: TouchEvent, finger: Touch) => {
    if (!lone || lone.id !== finger.identifier || !event.cancelable || SELMODE || isMarkdownDoc()) return;
    const byX = finger.clientX - lone.x,
      byY = finger.clientY - lone.y;
    if (!lone.followed && (event.touches.length < 2 || Math.hypot(byX, byY) < LONE_SLOP)) return;
    event.preventDefault();
    if (lone.followed) {
      pdfArea.scrollLeft -= byX;
      pdfArea.scrollTop -= byY;
    }
    lone = { id: lone.id, x: finger.clientX, y: finger.clientY, followed: true };
  };
  // A pinch by these two fingers starts from the spread and the scale of now.
  const startPinch = (first: Touch, second: Touch) => {
    const midpoint = midpointOf(first, second);
    pinchStart = { d: fingerDistance(first, second), k: PAGE_SCALE, a: zoomAnchor(midpoint[0], midpoint[1]) };
    last = { d: pinchStart.d, m: midpoint };
  };
  const apply = () => {
    pinchFrame = 0;
    if (!pinchStart || !last) return;
    setScale((pinchStart.k * last.d) / pinchStart.d);
    markZoomed();
    zoomRestore(pinchStart.a, last.m[0], last.m[1]);
  };
  pdfArea.addEventListener(
    'touchstart',
    (event: TouchEvent) => {
      if (isMarkdownDoc()) {
        pinchStart = null;
        return;
      }
      const fingers = pdfFingers(event);
      const [first] = fingers;
      lone =
        fingers.length === 1 ? { id: first.identifier, x: first.clientX, y: first.clientY, followed: false } : null;
      if (fingers.length !== 2) {
        if (fingers.length > 2) pinchStart = null;
        return;
      }
      if (event.cancelable) event.preventDefault();
      cancelDrag();
      cancelLongPress();
      startPinch(fingers[0], fingers[1]);
    },
    { passive: false },
  );
  pdfArea.addEventListener(
    'touchmove',
    (event: TouchEvent) => {
      const fingers = pdfFingers(event);
      if (fingers.length === 1) followLone(event, fingers[0]);
      if (!pinchStart || fingers.length !== 2) return;
      if (event.cancelable) event.preventDefault();
      const [first, second] = fingers;
      last = { d: fingerDistance(first, second), m: midpointOf(first, second) };
      if (!pinchFrame) pinchFrame = requestAnimationFrame(apply);
    },
    { passive: false },
  );
  // A finger lifts: with one left the pinch is over, and a third one's lift leaves two that zoom on.
  const end = (event: TouchEvent) => {
    const fingers = pdfFingers(event);
    if (!pinchStart && fingers.length === 2 && !isMarkdownDoc()) startPinch(fingers[0], fingers[1]);
    if (pinchStart && fingers.length < 2) {
      if (pinchFrame) {
        cancelAnimationFrame(pinchFrame);
        apply();
      }
      pinchStart = null;
      last = null;
    }
  };
  pdfArea.addEventListener('touchend', end);
  pdfArea.addEventListener('touchcancel', end);
})();

export { wheelFactor, zoomKey };
