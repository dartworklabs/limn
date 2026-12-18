// ------------------------------------------------ Translation pair: the paragraphs whose source is ahead
// The list section of the source paragraphs that changed after their translation (docs/handbook/viewer.md §목록 구획,
// GET /api/pair): shown on both documents of a linked pair while its list is being computed, cannot be, or has rows
// read - never as an empty list. Its head is the name with the count, or the words that say why there is none; folded,
// it keeps the same head (no '새 N': the list is no news). Each row, in the server's order, is a press that goes to the
// source paragraph - its title (the source's first words, else where the source stands), its reason, the day of the
// translation side's commit and a group's or section's word - followed by [짝 자리 보기], which goes to the
// translation's. While the connection is lost the rows read before stay and nothing can be pressed: each press asks the
// server. A redraw writes only what changed: the focus and a press waiting for its answer keep their element.
import { DOC } from '../app/state.ts';
import { translate } from '../platform/i18n.ts';
import { type Html, html, lucideIcon, setHtml } from '../platform/markup.ts';
import { $, findAll, findMaybe, focusedElement } from '../platform/dom.ts';
import { docInfo } from './state.ts';
import { LAG } from './state-pair.ts';
import { lagDate, lagHead, lagLevelText, lagOfPair, lagTitle, lagWhyText, sectionShown } from './rules-pair.ts';
import { offlineNow } from './flow-connection.ts';

// What each part of the section was last drawn from, so a redraw that changes nothing writes nothing.
const LAG_DRAWN: WeakMap<Element, string> = new WeakMap();

// Writes markup into element unless it holds that markup already.
function drawOnce(element: Element, markup: Html) {
  if (LAG_DRAWN.get(element) === markup.text) return;
  setHtml(element, markup);
  LAG_DRAWN.set(element, markup.text);
}
// Hides or shows an element, writing only a change.
function writeHidden(element: HTMLElement, hidden: boolean) {
  if (element.hidden !== hidden) element.hidden = hidden;
}
// Sets or removes aria-disabled on a control, writing only a change.
function setDisabled(control: HTMLElement, disabled: boolean) {
  if (disabled && control.getAttribute('aria-disabled') !== 'true') control.setAttribute('aria-disabled', 'true');
  else if (!disabled && control.hasAttribute('aria-disabled')) control.removeAttribute('aria-disabled');
}
// One row: the press that goes to the source paragraph, holding its title, reason, day and level word, and
// [짝 자리 보기]. index is the row's place in LAG.rows; disabled while the connection is lost.
function lagRow(row: LagRow, index: number, disabled: boolean) {
  const title = lagTitle(row.source),
    level = lagLevelText(row.level),
    off = disabled ? html` aria-disabled="true"` : '';
  return html`<div class="lag-row"><button type="button" class="lag-go" data-act="lag-go" data-row="${index}" data-tip="${translate('원문의 그 자리로 갑니다')}"${off}>\
${title ? html`<span class="lag-title" translate="no">${title}</span>` : ''}\
<span class="lag-meta"><span class="badge lag-why">${lagWhyText(row.why)}</span><span class="dim lag-date">${lagDate(row.since)}</span>\
${level ? html`<span class="dim lag-level">${level}</span>` : ''}</span></button>\
<button type="button" class="btn-sm hit lag-pair" data-act="lag-pair" data-row="${index}" data-tip="${translate('번역문의 짝 자리로 갑니다')}"${off}>${translate('짝 자리 보기')}</button></div>`;
}
// Draws the section from the pair of the document on screen and the lag list read for it (LAG).
function drawLag() {
  const section = $('#sec-lag'),
    doc = DOC,
    entry = docInfo(doc),
    facts = entry && entry.pair ? entry.pair : null,
    listed = !!facts && !!doc && lagOfPair(LAG.doc, doc, facts),
    rows = listed ? LAG.rows : [],
    shown = !!facts && sectionShown(facts) && (facts.lag_state !== 'ready' || rows.length > 0);
  writeHidden(section, !shown);
  if (!facts || !shown) return;
  const head = lagHead(facts, listed ? LAG.error : null),
    toggle = $('#lag-toggle'),
    say = $('#lag-say'),
    disabled = offlineNow();
  drawOnce(
    toggle,
    html`${lucideIcon(LAG.open ? 'chevron-down' : 'chevron-right')}<span class="sec-name" id="lag-h">${translate('원문이 앞선 문단')}${head.count !== null ? html` <span class="badge badge-secondary sec-n">${head.count}</span>` : ''}</span>`,
  );
  if (toggle.getAttribute('aria-expanded') !== String(LAG.open)) toggle.setAttribute('aria-expanded', String(LAG.open));
  if (say.textContent !== (head.say || '')) say.textContent = head.say || '';
  writeHidden(say, !head.say);
  writeHidden($('#lag-body'), !LAG.open);
  const focused = focusedElement(),
    kept = focused && focused.closest('#lag-rows') ? [focused.dataset.act, focused.dataset.row] : null,
    rowsBefore = $('#lag-rows').children.length;
  drawOnce($('#lag-rows'), html`${rows.map((row, index) => lagRow(row, index, disabled))}`);
  if (kept && !focused?.isConnected) {
    const again = findMaybe($('#lag-rows'), `[data-act="${kept[0]}"][data-row="${kept[1]}"]`, HTMLElement);
    if (again) again.focus({ preventScroll: true });
  }
  const more = $('#lag-more'),
    hideMore = !listed || LAG.next === null;
  // [더 읽기] that goes with the last page while it has the focus gives it to the first row that page added (the last
  // row when it added none), so the focus stays in the list.
  if (hideMore && !more.hidden && focused === more) {
    const goes = findAll($('#lag-rows'), ':scope>.lag-row>[data-act="lag-go"]', HTMLElement),
      next = goes[rowsBefore] || goes[goes.length - 1];
    if (next) next.focus({ preventScroll: true });
  }
  writeHidden(more, hideMore);
  setDisabled(more, disabled);
}
// Marks [더 읽기] busy while the next page is being read, or not.
function markLagMore(busy: boolean) {
  const more = $('#lag-more');
  if (busy) more.setAttribute('aria-busy', 'true');
  else more.removeAttribute('aria-busy');
}

export { drawLag, markLagMore };
