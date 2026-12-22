// The manuscript has its own reading order even when the sidebar is closed or sorted by date.
import { DOC, REVIEW_ALL } from '../app/state.ts';
import { docInfo, pdoc } from '../documents/state.ts';
import { currentFigurePage, isElementLost, pinPlace } from '../pdf/view-figure.ts';
import { reviewFailure, reviewPending } from '../pdf/view-recovery.ts';
import { $, findAll, findElement, findMaybe } from '../platform/dom.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';

function missingReason(pin: Pin) {
  if (pdoc(pin) !== DOC) return docInfo(pdoc(pin)) ? '' : translate('이 문서가 현재 문서 목록에 없습니다.');
  if (isElementLost(pin))
    return currentFigurePage(pin)
      ? translate('그림을 찾았지만 선택한 요소가 현재 그림에 없습니다.')
      : translate('현재 그림 목록에서 원래 요소의 위치를 확인할 수 없습니다.');
  if (reviewPending(pin)) return translate('현재 PDF에서 구절을 찾고 있습니다.');
  if (!document.getElementById('p' + pin.page))
    return translateTemplate('이전 {page}쪽이 현재 PDF에 없습니다.', { page: pin.page });
  const failure = reviewFailure(pin);
  switch (failure) {
    case 'pages':
      return translate('96쪽을 넘는 PDF에서는 전체 구절을 자동 검색하지 않습니다.');
    case 'limit':
      return translate('문서가 길어 문맥 검색 한도를 넘었습니다.');
    case 'unreadable':
      return translate('PDF에서 검색할 텍스트를 읽지 못했습니다.');
    case 'ambiguous':
      return translate('비슷한 문장이 여러 곳에 있어 한 곳을 고를 수 없습니다.');
    case undefined:
    case 'weak':
      if (!pin.quote) return translate('저장된 인용문이 없고 주변 문장만으로는 위치를 찾지 못했습니다.');
      return failure === 'weak'
        ? translate('일부 표현만 일치해 같은 문장인지 확인할 수 없습니다.')
        : translate('현재 PDF에서 저장된 구절과 일치하는 위치를 찾지 못했습니다.');
  }
}

function routeChip(id: number) {
  return findMaybe(document, '.review-stops button[data-id="' + id + '"]', HTMLButtonElement);
}

function syncReviewHighlight() {
  const id = findMaybe(document, '.review-stops [aria-current]', HTMLElement)?.dataset.id;
  for (const mark of findAll($('#doc'), '.mark.rv', HTMLElement))
    mark.classList.toggle('review-current', mark.dataset.pin === id);
}

function selectReviewStop(id: number | null) {
  const route = findMaybe(document, '.review-route', HTMLElement);
  if (!route) return;
  const stops = findElement(route, '.review-stops', HTMLElement);
  const buttons = findAll(stops, 'button', HTMLButtonElement);
  const index = buttons.findIndex((button) => Number(button.dataset.id) === id);
  const current = buttons[index];
  stops.querySelector('[aria-current]')?.removeAttribute('aria-current');
  if (current) {
    current.setAttribute('aria-current', 'step');
    const edge = current.offsetLeft - stops.scrollLeft;
    if (edge < 0 || edge + current.offsetWidth > stops.clientWidth)
      stops.scrollLeft = current.offsetLeft - (stops.clientWidth - current.offsetWidth) / 2;
  }
  syncReviewHighlight();
  const count = findElement(route, '.review-count', HTMLElement);
  count.textContent = translate('검토') + ' ' + (current ? index + 1 + '/' : '') + buttons.length;
  const previous = findElement(route, '.review-prev', HTMLButtonElement);
  const next = findElement(route, '.review-next', HTMLButtonElement);
  // If confirmation removed this stop, keep the next unread pin under the same control.
  const resume = id === null ? -1 : buttons.findIndex((button) => button.dataset.id === next.dataset.id);
  const to = current ? index + 1 : Math.max(0, resume);
  for (const [control, target] of [
    [previous, buttons[current ? index - 1 : to - 1]],
    [next, buttons[to]],
  ] as const) {
    control.disabled = !target;
    if (target) control.dataset.id = target.dataset.id;
    else delete control.dataset.id;
  }
}

function syncReviewRoute(unplaced: Pin[] | null) {
  let route = findMaybe(document, '.review-route', HTMLElement);
  const pins = unplaced && REVIEW_ALL.filter((pin) => pdoc(pin) === DOC);
  if (!pins?.length || !unplaced) {
    route?.remove();
    return;
  }
  const missing = new Set(unplaced.map((pin) => pin.id));
  const marks = new Map(
    findAll($('#doc'), '.mark.rv:has(.mark-jump)', HTMLElement).map((mark) => [Number(mark.dataset.pin), mark]),
  );
  const stops = pins
    .map((pin) => {
      const mark = marks.get(pin.id);
      const page = Number(mark?.parentElement?.id.slice(1)) || currentFigurePage(pin) || pinPlace(pin).page;
      const order = document.getElementById('p' + page) ? page : Infinity;
      const y = mark ? parseFloat(mark.style.top) : Infinity;
      const x = mark ? parseFloat(mark.style.left) : Infinity;
      const reason = missing.has(pin.id) ? missingReason(pin) : '';
      const title =
        translateTemplate('검토 핀 #{id} 열기', { id: pin.id }) +
        ' · ' +
        translateTemplate('{page}쪽', { page }) +
        (reason ? ' · ' + reason : '');
      return { id: pin.id, order, y, x, reason, title };
    })
    .sort(
      (first, second) => first.order - second.order || first.y - second.y || first.x - second.x || first.id - second.id,
    );
  if (!route || route.dataset.doc !== DOC) {
    route?.remove();
    route = document.createElement('nav');
    route.className = 'review-route';
    route.dataset.doc = DOC || '';
    route.setAttribute('aria-label', translate('쪽 순서로 검토'));
    setHtml(
      route,
      html`<span class="review-count"></span><div class="review-stops"></div>
      <button class="btn-ghost btn-icon review-prev" data-act="review-step" aria-label="이전 검토 핀">${lucideIcon('chevron-left')}</button>
      <button class="btn-ghost btn-icon review-next" data-act="review-step" aria-label="다음 검토 핀">${lucideIcon('chevron-right')}</button>`,
    );
    $('#left').before(route);
  }
  const list = findElement(route, '.review-stops', HTMLElement);
  const key = JSON.stringify(stops.map((stop) => stop.title));
  if (list.dataset.key === key) {
    syncReviewHighlight();
    return;
  }
  const active = findMaybe(list, '[aria-current]', HTMLElement)?.dataset.id;
  const focus = list.contains(document.activeElement) && document.activeElement?.getAttribute('data-id');
  list.dataset.key = key;
  setHtml(
    list,
    html`${stops.map((stop) => html`<button class="btn-sm btn-ghost hit${stop.reason ? ' uncertain' : ''}" data-act="review-step" data-id="${stop.id}" aria-label="${stop.title}" data-tip="${stop.title}">#${stop.id}${stop.reason ? ' ?' : ''}</button>`)}`,
  );
  selectReviewStop(active ? Number(active) : null);
  if (focus)
    (routeChip(Number(focus)) || findElement(route, '.review-next', HTMLButtonElement)).focus({ preventScroll: true });
}

export { syncReviewRoute, selectReviewStop, routeChip, missingReason };
