// ------------------------------------------------ Translation pair: the link switch
// The pair's link switch (docs/handbook/viewer.md §여러 문서 전환): shown while the document on screen is in a pair, it
// says whether the link is on through its icon and words ('연결 켜짐'/'연결 꺼짐', aria-pressed) and in its tip who
// switched it and when (switchTip). It stands in one place at a time: in the nav bar's document row beside the source
// link (docFit, documents/view-tabs.ts, gives it room and calls placeRowSwitch), above the documents popover's rows
// while the source link is folded, and above the navigation sheet's documents. The viewer role and a tab that has lost
// the connection (offlineNow) see it but cannot press it (aria-disabled). A redraw writes only what changed, into the
// same element: one that has the focus keeps it.
import { DOC } from '../app/state.ts';
import { PAIR_ROLE } from '../app/rules-tables.ts';
import { timeAbs } from '../app/rules-time.ts';
import { LANG, translate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { $, findElement, findMaybe, focusedElement } from '../platform/dom.ts';
import { docInfo, isViewer } from './state.ts';
import { switchTip } from './rules-pair.ts';
import { offlineNow } from './flow-connection.ts';

// The pair facts of the document on screen, or null when it is in no pair.
function shownPair(): PairFacts | null {
  const entry = docInfo(DOC);
  return (entry && entry.pair) || null;
}
// The key of the shown pair's source document, or null when the document on screen is in no pair.
function pairSource() {
  const facts = shownPair();
  return facts ? (facts.role === PAIR_ROLE.SOURCE ? DOC : facts.doc) : null;
}
// Hides or shows an element, writing only a change.
function setHidden(element: HTMLElement, hidden: boolean) {
  if (element.hidden !== hidden) element.hidden = hidden;
}
// What a switch's inside was last drawn from, so a redraw that changes nothing writes nothing.
const SWITCH_DRAWN: WeakMap<Element, string> = new WeakMap();
// Draws switch `button` from the pair's facts: pressed or not, its icon and words, its name and tip, and whether it can
// be pressed.
function drawSwitch(button: HTMLElement, facts: PairFacts) {
  const setAttribute = (name: string, value: string) => {
    if (button.getAttribute(name) !== value) button.setAttribute(name, value);
  };
  const viewer = isViewer();
  setAttribute('aria-pressed', String(facts.linked));
  setAttribute('aria-label', translate('번역 짝 연결'));
  setAttribute('data-tip', switchTip(facts, viewer, timeAbs(facts.at)));
  if (viewer || offlineNow()) setAttribute('aria-disabled', 'true');
  else if (button.hasAttribute('aria-disabled')) button.removeAttribute('aria-disabled');
  const key = [facts.linked, LANG].join('\u0001');
  if (SWITCH_DRAWN.get(button) === key) return;
  setHtml(
    button,
    facts.linked
      ? html`${lucideIcon('link')}<span class="lbl">${translate('연결 켜짐')}</span>`
      : html`${lucideIcon('unlink')}<span class="lbl">${translate('연결 꺼짐')}</span>`,
  );
  SWITCH_DRAWN.set(button, key);
}
// The switch in host, drawn from the shown pair - made in front of `before` when host has none - or taken away when
// the document on screen is in no pair (null).
function switchIn(host: HTMLElement, before: Element | null) {
  const facts = shownPair();
  let button = findMaybe(host, ':scope>[data-act=pair-link]', HTMLElement);
  if (!facts) {
    if (button) button.remove();
    return null;
  }
  if (!button) {
    const holder = document.createElement('div');
    setHtml(holder, html`<button class="btn-sm tg hit pair-switch" data-act="pair-link"></button>`);
    button = findElement(holder, 'button', HTMLElement);
    host.insertBefore(button, before);
  }
  drawSwitch(button, facts);
  return button;
}
// The row's switch (#doc-links, made in front of [+N]), drawn, or null when the document on screen is in no pair.
function rowSwitch() {
  return switchIn($('#doc-links'), $('#doc-more'));
}
// Puts the row's switch where the row's links (tabs, in order, each hidden when folded) leave it: beside the source link
// - between it and its partner's link when the two are shown side by side, else right after it - or hidden while the
// source link is folded. It is moved only when it stands elsewhere, and keeps the focus it had.
function placeRowSwitch(button: HTMLElement, tabs: HTMLElement[]) {
  const facts = shownPair(),
    source = pairSource(),
    partner = facts && facts.role === PAIR_ROLE.SOURCE ? facts.doc : DOC,
    shown = tabs.filter((link) => !link.hidden),
    at = shown.findIndex((link) => link.dataset.doc === source);
  setHidden(button, at < 0);
  if (at < 0) return;
  const before = shown[at - 1],
    after = before && before.dataset.doc === partner ? before : shown[at];
  if (after.nextElementSibling === button) return;
  const had = focusedElement() === button;
  after.after(button);
  if (had) button.focus({ preventScroll: true });
}
// The documents popover's switch, above its rows (under the filter), shown while the row shows none: the source link is
// folded under [+N] or the row is down to its chooser. A switch hidden while it has the focus gives it to the current
// document's row.
function drawMenuSwitch() {
  const pop = $('#doc-pop'),
    button = switchIn(pop, $('#doc-pop-list'));
  if (!button) return;
  const row = findMaybe($('#doc-links'), ':scope>[data-act=pair-link]', HTMLElement),
    hide = !!row && !row.hidden;
  if (hide && focusedElement() === button)
    (findMaybe(pop, '#doc-pop-list [aria-selected=true]', HTMLElement) || pop).focus({ preventScroll: true });
  setHidden(button, hide);
}
// The navigation sheet's switch, above its documents.
function drawSheetSwitch() {
  switchIn($('#ns-docs'), $('#ns-docs-list'));
}

export { pairSource, rowSwitch, placeRowSwitch, drawMenuSwitch, drawSheetSwitch };
