// ------------------------------------------------ The bar's pin and review counts
// The panel toggles' and the sheet bar's counts of open pins and of pins awaiting review, and the bar's words fitted to
// its width (the select button's width held while the bar is measured).
import { $, findElement, findAll } from '../platform/dom.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { LAYOUT, PIN_LIST_COUNTS } from '../app/state.ts';
import { LAYOUT_MODE } from '../app/rules-tables.ts';
// [⬚ 선택] keeps the width of its pressed face [⬚ 선택 중] wherever it
// shows its label (docs/handbook/viewer.md §모바일 레이아웃 선택 모드), so pressing it moves neither it nor its
// neighbours - on the landscape phone's top row a wider face would move the button itself under the finger. Effect:
// --sel-w on the button, measured with the pressed face drawn for a moment (in the interface language), or removed
// where the label is hidden (the portrait phone's icon, a stepped-down sheet bar).
function holdSelectWidth() {
  const button = $('#btn-select'),
    label = findElement(button, '.lbl', Element);
  button.style.removeProperty('--sel-w');
  if (!button.getClientRects().length || getComputedStyle(label).display === 'none') return;
  const pressed = button.getAttribute('aria-pressed') || 'false',
    text = label.textContent;
  button.setAttribute('aria-pressed', 'true');
  label.textContent = translate('선택 중');
  const width = button.getBoundingClientRect().width;
  button.setAttribute('aria-pressed', pressed);
  label.textContent = text;
  button.style.setProperty('--sel-w', Math.ceil(width) + 'px');
}
// Leave the centre column clear for the grabber when a status action joins the tools.
function fitBarWords() {
  const bar = $('#bar1');
  bar.classList.remove('bar-sel-icon');
  holdSelectWidth();
  if (LAYOUT !== LAYOUT_MODE.NARROW) return;
  const pinCell = findElement(bar, '.bar-l', HTMLElement);
  const first = [...pinCell.children].find((child) => child.getClientRects().length);
  if (first && first.getBoundingClientRect().left < pinCell.getBoundingClientRect().left - 0.05) {
    bar.classList.add('bar-sel-icon');
    holdSelectWidth();
  }
}
// Pin toggles share the review count. The landscape phone also has a shortcut to the review list.
function updateReviewCount() {
  const count = PIN_LIST_COUNTS.awaiting;
  for (const badge of findAll(document, '#btn-side .rv-n,#nav-side .rv-n', HTMLElement)) {
    badge.hidden = !count;
    badge.textContent = count > 99 ? '99+' : String(count);
    badge.setAttribute('aria-label', translateTemplate('검토 대기 {n}', { n: count }));
  }
  const reviewButton = $('#btn-rv');
  reviewButton.hidden = !count;
  // the landscape phone's review button: its name starts with what it shows
  reviewButton.setAttribute('aria-label', translateTemplate('검토 {n} · 검토 대기 핀으로 가기', { n: count }));
  fitBarWords();
}
export { fitBarWords, updateReviewCount };
