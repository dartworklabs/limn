/** Scroll keys pressed where nothing scrolls by them: the document on screen takes them (viewer.md §문서의 스크롤 키). */
import { $, SCROLL_KEYS, findMaybe, focusHold, searchToPage, typingNow } from '../platform/dom.ts';
import { imeKey } from '../app/state.ts';

/** The changes view's scrollers; one is on screen at a time, and on a narrow screen the body around them may scroll. */
const CHANGES_SCROLLERS = [
  '#revision-pdf',
  '#revision-overlay',
  '#revision-rendered',
  '#revision-diff',
  '#revision-source',
  '#revision-body',
];
/** The buttons of the bars around the document: its tabs, the views, the tools. */
const BAR_BUTTONS = '#doc-nav button,#section-strip button,#revision-controls button,.panel-reopen,.outline-close';
/** What the last press of the pointer landed on, or null before the first. */
let pressed: Element | null = null;
/** Told that the person's key scrolls the pages (listenToScrollKeys). */
let onPages: () => void = () => {};

/** Whether an element has more than it shows and scrolls it up and down. */
function scrollsDown(element: Element): boolean {
  return element.scrollHeight > element.clientHeight + 1 && /^(auto|scroll)$/.test(getComputedStyle(element).overflowY);
}
/** The scroller of the document on screen: the changes' while they are open, else the pages'; null when it has no more
 * than it shows. */
function documentScroller(): HTMLElement | null {
  if (!document.body.classList.contains('revision-open')) return scrollsDown($('#left')) ? $('#left') : null;
  return (
    CHANGES_SCROLLERS.map((selector) => findMaybe(document, selector, HTMLElement)).find(
      (scroller): scroller is HTMLElement =>
        !!scroller && scroller.getClientRects().length > 0 && scrollsDown(scroller),
    ) || null
  );
}
/** The nearest scroller around an element: the one a browser scrolls by a key that goes to that element. */
function scrollerAround(from: Element | null): Element | null {
  for (let at = from?.isConnected ? from : null; at && at !== document.body; at = at.parentElement)
    if (at.getClientRects().length > 0 && scrollsDown(at)) return at;
  return null;
}
/** Give the document's scroller the focus before the key's own default, so that the browser scrolls it by its own steps.
 * A browser gives a scroll key to what has the focus, else to the last press (not Firefox), else to the window, which
 * does not scroll here: no key moved a document that had just been opened, nor one chosen by its tab, whose button
 * keeps the focus. Space presses a button, a key in a field is the field's, and a dialog or a list laid over the
 * document keeps its keys. */
function scrollDocumentByKey(event: KeyboardEvent) {
  if (event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey || imeKey(event)) return;
  if (!SCROLL_KEYS.has(event.key) || (event.shiftKey && event.key !== ' ')) return;
  if (findMaybe(document, 'dialog[open]', HTMLElement) || typingNow()) return;
  const focused = document.activeElement === document.body ? null : document.activeElement;
  if (focused && (event.key === ' ' || !focused.matches(BAR_BUTTONS))) return;
  const scroller = documentScroller(),
    own = scrollerAround(focused || pressed);
  if (!scroller || (own && own !== scroller)) return;
  if (scroller === $('#left')) {
    searchToPage();
    onPages();
  } else focusHold(scroller);
}

/** Register the rule. After the other key listeners, so that a key one of them took is left alone. They read the key by
 * where it was pressed, so a bar's button is no scroll of the pages to them: handOnPages is called when this rule makes
 * it one, before the pages move. */
function listenToScrollKeys(handOnPages: () => void) {
  onPages = handOnPages;
  window.addEventListener(
    'pointerdown',
    (event) => {
      pressed = event.target instanceof Element ? event.target : null;
    },
    true,
  );
  window.addEventListener('keydown', scrollDocumentByKey);
}

export { listenToScrollKeys };
