// One cursor for the visible card list and the manuscript. The section's DOM order already reflects
// the user's sort, document scope and mention filter. Keep the buttons mounted across card redraws.
import { findAll, findMaybe } from '../platform/dom.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { listScroller } from './view-list-scroll.ts';

let readingPin: number | null = null;

function syncReadingMark() {
  for (const mark of findAll(document, '#doc .reading-mark', HTMLElement)) mark.classList.remove('reading-mark');
  if (readingPin === null) return;
  for (const mark of findAll(
    document,
    '#doc .mark[data-pin="' + readingPin + '"],#md .md-badge[data-id="' + readingPin + '"]',
    HTMLElement,
  ))
    mark.classList.add('reading-mark');
}

function syncPinWalk(id = readingPin) {
  if (id === null) return;
  const row = findMaybe(document, '#list .pin.card[data-id="' + id + '"]', HTMLElement);
  const section = row?.closest('.lsec');
  const head = section?.querySelector('.sec-head');
  const prior = document.querySelector('#list .pin[aria-current]');
  if (prior !== row) prior?.removeAttribute('aria-current');
  readingPin = row ? id : null;
  syncReadingMark();
  let walk = findMaybe(document, '.pin-walk', HTMLElement);
  if (!row || !section || !head || section.hasAttribute('hidden') || row.closest('[hidden]')) {
    walk?.remove();
    return;
  }
  row.setAttribute('aria-current', 'true');
  const rows = findAll(section, '.pin.card[data-id]', HTMLElement);
  const index = rows.indexOf(row);
  if (rows.length < 2 || index < 0) {
    walk?.remove();
    return;
  }
  if (!walk) {
    walk = document.createElement('span');
    walk.className = 'pin-walk';
    setHtml(
      walk,
      html`<button class="btn-ghost hit" data-act="view" aria-label="이전 핀" data-tip="이전 핀">${lucideIcon('chevron-left')}</button><span role="status"></span><button class="btn-ghost hit" data-act="view" aria-label="다음 핀" data-tip="다음 핀">${lucideIcon('chevron-right')}</button>`,
    );
  }
  // The pressed [All documents] control beside the heading already states the scope.
  const name = head.querySelector('#list-h')?.firstChild;
  if (name && name.nodeType === Node.TEXT_NODE && name.textContent?.trim() === translate('모든 문서의 열린 핀'))
    name.textContent = translate('열린 핀') + ' ';
  if (walk.parentElement !== head) head.querySelector('.sp')?.before(walk);
  const count = walk.querySelector('span[role=status]');
  if (count) {
    const text = index + 1 + ' / ' + rows.length;
    if (count.textContent !== text) count.textContent = text;
    count.setAttribute(
      'aria-label',
      translateTemplate('핀 {id}, {n}개 중 {position}번째', { id, n: rows.length, position: index + 1 }),
    );
  }
  findAll(walk, 'button', HTMLButtonElement).forEach((button, direction) => {
    const next = rows[index + (direction ? 1 : -1)]?.dataset.id;
    if (next) button.dataset.id = next;
    else delete button.dataset.id;
    button.setAttribute('aria-disabled', String(!next));
  });
}

// Only scroll the list. A sticky toolbar and section heading obscure the top of its scrollport.
// If the thread is taller than the room, lead with its number and the first comment.
function revealListRow(row: HTMLElement) {
  const list = listScroller(),
    bounds = list.getBoundingClientRect(),
    rect = row.getBoundingClientRect();
  const head = row.closest('.lsec')?.querySelector('.sec-head');
  const top =
    bounds.top +
    (parseFloat(getComputedStyle(list).getPropertyValue('--stick-top')) || 0) +
    (head?.getBoundingClientRect().height || 0) +
    4;
  const bottom = bounds.top + list.clientHeight - 4;
  if (rect.top < top || rect.bottom > bottom)
    list.scrollTop += rect.top - top - Math.max(0, (bottom - top - rect.height) / 3);
}
export { syncPinWalk, syncReadingMark, revealListRow };
