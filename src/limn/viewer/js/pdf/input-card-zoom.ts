/** Zoom gestures over a reference's card: two fingers, Ctrl+wheel and a trackpad's pinch. */
import { wheelFactor } from './rules-zoom-step.ts';

/** What a zoom to so many times the scale it began at does, with the gesture's middle at a point of the screen. */
type ZoomTo = (factor: number, x: number, y: number) => void;

/** Hear zoom gestures: two fingers on the picture's window `area`, the wheel and a trackpad anywhere on the card
 * `panel`. `grab` is called as one begins at a point of the screen. The browser's own zoom, which would enlarge the whole
 * viewer, does not take part. */
function watchCardZoom(panel: HTMLElement, area: HTMLElement, grab: (x: number, y: number) => ZoomTo) {
  let pinch: { spread: number; zoom: ZoomTo } | null = null,
    gesture: ZoomTo | null = null;
  const fingersOn = (event: TouchEvent) =>
    [...event.touches].filter(({ target }) => target instanceof Node && area.contains(target));
  const pair = ([first, second]: Touch[]) => ({
    spread: Math.hypot(first.clientX - second.clientX, first.clientY - second.clientY) || 1,
    x: (first.clientX + second.clientX) / 2,
    y: (first.clientY + second.clientY) / 2,
  });
  const begin = (event: TouchEvent) => {
    const fingers = fingersOn(event);
    if (fingers.length !== 2) {
      pinch = null;
      return;
    }
    if (event.cancelable) event.preventDefault();
    const { spread, x, y } = pair(fingers);
    pinch = { spread, zoom: grab(x, y) };
  };
  area.addEventListener('touchstart', begin, { passive: false });
  area.addEventListener(
    'touchmove',
    (event) => {
      const fingers = fingersOn(event);
      if (!pinch || fingers.length !== 2) return;
      if (event.cancelable) event.preventDefault();
      const { spread, x, y } = pair(fingers);
      pinch.zoom(spread / pinch.spread, x, y);
    },
    { passive: false },
  );
  // A third finger's lift leaves two that zoom on from here; any other lift ends the pinch.
  area.addEventListener('touchend', begin, { passive: false });
  area.addEventListener('touchcancel', () => {
    pinch = null;
  });
  panel.addEventListener(
    'wheel',
    (event) => {
      if (!event.ctrlKey && !event.metaKey) return;
      event.preventDefault();
      const { clientX, clientY } = event;
      grab(clientX, clientY)(wheelFactor(event.deltaY, event.deltaMode), clientX, clientY);
    },
    { passive: false },
  );
  panel.addEventListener(
    'gesturestart',
    (event: SafariGestureEvent) => {
      event.preventDefault();
      gesture = pinch ? null : grab(event.clientX, event.clientY);
    },
    { passive: false },
  );
  panel.addEventListener(
    'gesturechange',
    (event: SafariGestureEvent) => {
      event.preventDefault();
      if (event.scale > 0) gesture?.(event.scale, event.clientX, event.clientY);
    },
    { passive: false },
  );
}

export { watchCardZoom };
