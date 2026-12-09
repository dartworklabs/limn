// The done section's result rows (docs/handbook/viewer.md §보관함): [결과로 읽기] in its head shows every done pin it
// lists as a result row - what was asked, what the agent said, the reference and the changed lines - all at once, read
// only, instead of archive rows whose request and explanation open one by one.
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { translate } from '../platform/i18n.ts';
import { $ } from '../platform/dom.ts';
import { findRowFocus, restoreRowFocus, resultRow } from './view-review-pick.ts';

// Whether the done section shows its pins as result rows. Not remembered: a reload shows archive rows again, as a
// review pick ends with the page.
let DONE_READ = false;
function setDoneRead(value: boolean) {
  DONE_READ = value;
}

// Draws the done section's head button and, while it reads, its rows; drawPins calls it with the pins the section lists
// (in the order it draws them) and whether the section is expanded. Reading ends when the section is collapsed or lists
// no pin, so a row is never left reading out of sight. Returns whether it drew rows (else drawPins draws archive rows).
function drawDoneRead(list: Pin[], open: boolean): boolean {
  if (DONE_READ && (!open || !list.length)) DONE_READ = false;
  const keep = DONE_READ ? findRowFocus() : null,
    button = $('#done-read');
  // The head's toggle keeps its name, as [골라서 확인] does: pressed, it is filled and leads with a check.
  button.hidden = !list.length;
  button.setAttribute('aria-pressed', String(DONE_READ));
  setHtml(button, html`${DONE_READ ? lucideIcon('check') : ''}${translate('결과로 읽기')}`);
  $('#sec-done').classList.toggle('rv-reading', DONE_READ);
  if (DONE_READ) setHtml($('#done-list'), html`${list.map((pin) => resultRow(pin, true))}`);
  restoreRowFocus(keep, [$('#done-read'), $('#done-toggle')]);
  return DONE_READ;
}

export { DONE_READ, drawDoneRead, setDoneRead };
