// ------------------------------------------------ The column a person reads on the main pane's pages
// Where across a page of the main pane the person last pointed: the mouse's last move over a page, the last tap of a
// finger or pen on one, or the element on one that last took the focus. The reading point a translation-pair switch
// asks the pair place of stands at that x (pdf/view-pair-place.ts pairReadingPoint), so on a page set in two columns
// it stands in the column being read rather than always in the left one. Kept as a fraction of the page's width, so it
// holds across zoom, pages and documents; the side pane's pages do not count.
import { eventElement, findClosest } from '../platform/dom.ts';

// How far a finger or pen may travel between its press and its lift for the press to count as a tap (px): a longer
// travel is a drag, which says nothing about where the person reads.
const TAP_TRAVEL = 10;

// The last x pointed at across a main-pane page, as a fraction of that page's width; null until one is.
let POINTED_X: number | null = null;
// The finger or pen pressed on a main-pane page and not yet lifted: its pointer and where it went down.
let PRESSED: { pointer: number; x: number; y: number } | null = null;
// The fingers and pens down anywhere now, each with its pointer type. A second one joining is a pinch (pdf/input-zoom.ts
// zooms it itself, so the browser cancels nothing) or a hand resting while a pen writes: no pointer of that gesture is
// a tap.
const DOWN = new Map<number, string>();

// The main pane's page an element stands in, or null for one elsewhere (the side pane, the panels, the bars).
function mainPage(element: Element | null) {
  return element ? findClosest(element, '#doc .pg', HTMLElement) : null;
}
// Keeps clientX across page as the pointed x, when the page has a width and the x lies within it.
function keepPointed(page: HTMLElement, clientX: number) {
  const rect = page.getBoundingClientRect();
  if (rect.width <= 0 || clientX < rect.left || clientX > rect.right) return;
  POINTED_X = (clientX - rect.left) / rect.width;
}
// The pointed x (a fraction of a page's width), or null while nothing on the main pane's pages was pointed at.
function pointedX() {
  return POINTED_X;
}
// Listens for the mouse's moves, the taps and the focus on the main pane's pages (once, at boot).
function watchPairPointer() {
  document.addEventListener(
    'pointermove',
    (event) => {
      if (event.pointerType !== 'mouse') return;
      const page = mainPage(eventElement(event));
      if (page) keepPointed(page, event.clientX);
    },
    { passive: true },
  );
  document.addEventListener(
    'pointerdown',
    (event) => {
      if (event.pointerType === 'mouse') return;
      // The first pointer of a type down is that type's primary one, so no other of its type is down: a lift the page
      // never heard of leaves none of that type behind. Pointers of other types stay (a finger held while a pen taps).
      if (event.isPrimary) {
        for (const [pointer, type] of DOWN) if (type === event.pointerType) DOWN.delete(pointer);
      }
      DOWN.set(event.pointerId, event.pointerType);
      PRESSED =
        DOWN.size === 1 && mainPage(eventElement(event))
          ? { pointer: event.pointerId, x: event.clientX, y: event.clientY }
          : null;
    },
    { capture: true, passive: true },
  );
  document.addEventListener(
    'pointerup',
    (event) => {
      DOWN.delete(event.pointerId);
      const pressed = PRESSED;
      if (!pressed || pressed.pointer !== event.pointerId) return;
      PRESSED = null;
      if (Math.hypot(event.clientX - pressed.x, event.clientY - pressed.y) > TAP_TRAVEL) return;
      const page = mainPage(eventElement(event));
      if (page) keepPointed(page, event.clientX);
    },
    { capture: true, passive: true },
  );
  // The browser taking the gesture over (a scroll or a pinch) cancels the press: it was no tap.
  document.addEventListener(
    'pointercancel',
    (event) => {
      DOWN.delete(event.pointerId);
      if (PRESSED && PRESSED.pointer === event.pointerId) PRESSED = null;
    },
    { capture: true, passive: true },
  );
  document.addEventListener('focusin', (event) => {
    const target = eventElement(event),
      page = mainPage(target);
    if (!target || !page) return;
    const rect = target.getBoundingClientRect();
    if (rect.width > 0 || rect.height > 0) keepPointed(page, (rect.left + rect.right) / 2);
  });
}
export { pointedX, watchPairPointer };
