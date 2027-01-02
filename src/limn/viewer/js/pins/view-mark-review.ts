// The number and its card are two ways to review the same close. The number keeps its
// original close identity through list refreshes and borrows the card's one reply editor.
import { COMPOSE, DOC, EDITOR, findAnyPin, REPLY, REPICK, REVIEW_ALL, SIDE_OPEN, SWITCHSEQ } from '../app/state.ts';
import { isMe } from '../app/state-people.ts';
import { reviewClose, sameReviewClose, type ReviewClose } from '../app/rules-pins.ts';
import { popPlace } from '../composer/view-selection-popover.ts';
import { pdoc, pinHasComparison } from '../documents/state.ts';
import { canConfirmReview } from '../documents/view-meta.ts';
import { popoverFreeArea } from '../pdf/view-area.ts';
import { $, eventElement, findAll, findElement, findMaybe } from '../platform/dom.ts';
import { markHiddenHtml } from '../platform/hidden-chars.ts';
import { translate, translateTemplate, TIP_TEXT } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { missingReason, routeChip, selectReviewStop } from './view-review-route.ts';
import { parkReply } from './view-reply.ts';

interface MarkReview {
  panel: HTMLElement;
  shown: ReviewClose;
  preview: boolean;
  piece?: HTMLElement;
  visit: number;
  stop: AbortController;
}
let current: MarkReview | null = null;

function reviewable(id: number) {
  if (!canConfirmReview()) return;
  return REVIEW_ALL.find((pin) => pin.id === id && pdoc(pin) === DOC);
}

function badge(id: number) {
  return findMaybe($('#doc'), '[data-act="mark-jump"][data-id="' + id + '"]', HTMLElement) || routeChip(id);
}

// Marks must remain transparent to pointerdown so dragging still selects document text.
// Resolve only an unambiguous click, after the selection and link handlers have had first refusal.
function reviewAt(target: Element, event: MouseEvent) {
  const page = target.closest('#doc .pg');
  if (
    !page ||
    !event.detail ||
    target.closest('button,a,[role=button],input,textarea,select') ||
    REPICK ||
    COMPOSE.current ||
    COMPOSE.box ||
    COMPOSE.picking ||
    !canConfirmReview() ||
    document.body.classList.contains('marks-off')
  )
    return;
  let piece: HTMLElement | undefined;
  for (const mark of findAll(page, '.mark.rv', HTMLElement)) {
    const rect = mark.getBoundingClientRect();
    if (
      event.clientX < rect.left ||
      event.clientX > rect.right ||
      event.clientY < rect.top ||
      event.clientY > rect.bottom
    )
      continue;
    if (piece && piece.dataset.pin !== mark.dataset.pin) return;
    piece = mark;
  }
  if (!piece) return;
  const button = badge(Number(piece.dataset.pin));
  return button ? { button, piece } : undefined;
}

function dismissMarkReview(restore = false) {
  if (!current) return false;
  const { panel, shown, stop } = current;
  current = null;
  stop.abort();
  if (REPLY && panel.contains(REPLY.el)) parkReply();
  panel.remove();
  if (restore) badge(shown.id)?.focus({ preventScroll: true });
  return true;
}

// The mark can be replaced by each poll. Never keep a second copy of the editor,
// or carry the actions over to a different close, author or document.
function syncMarkReview() {
  if (!current) return;
  const { panel, shown, visit } = current;
  const pin = current.preview ? findAnyPin(shown.id) : reviewable(shown.id);
  const editor = panel.querySelector('.reply-box');
  if (
    !pin ||
    pdoc(pin) !== DOC ||
    (current.preview && SIDE_OPEN) ||
    visit !== SWITCHSEQ ||
    !sameReviewClose(shown, pin) ||
    (editor && editor !== REPLY?.el)
  )
    dismissMarkReview();
}

function placeMarkReview() {
  if (!current) return;
  const { panel, shown } = current;
  const button = badge(shown.id);
  if (!button?.getClientRects().length || document.body.classList.contains('revision-open')) {
    dismissMarkReview();
    return;
  }
  const reason = findMaybe(panel, '.review-reason', HTMLElement);
  if (reason) {
    const pin = findAnyPin(shown.id);
    reason.hidden = !routeChip(shown.id)?.classList.contains('uncertain');
    const quote = findMaybe(panel, '.review-quote', HTMLElement);
    if (quote) quote.hidden = reason.hidden;
    if (pin && !reason.hidden) {
      const text = findElement(reason, 'span', HTMLElement);
      const message = missingReason(pin);
      if (text.textContent !== message) text.textContent = message;
    }
  }
  const area = popoverFreeArea();
  const viewport = window.visualViewport;
  if (viewport) {
    area.top = Math.max(area.top, viewport.offsetTop);
    area.bottom = Math.min(area.bottom, viewport.offsetTop + viewport.height);
  }
  const gap = 8;
  panel.style.maxWidth = Math.max(0, area.right - area.left - gap * 2) + 'px';
  panel.style.maxHeight = Math.max(0, area.bottom - area.top - gap * 2) + 'px';
  const anchor = current.piece?.isConnected ? current.piece : button.closest('.mark');
  const number = button.getBoundingClientRect();
  const rect = button.closest('.review-route')
    ? { left: area.left, right: area.left, top: area.top, bottom: area.top + 1 }
    : anchor?.getBoundingClientRect() || number;
  const target = anchor?.contains(button)
    ? {
        left: rect.left,
        right: rect.right,
        top: Math.min(rect.top, number.top),
        bottom: Math.max(rect.bottom, number.bottom),
      }
    : rect;
  const place = popPlace(target, area, panel.offsetWidth, panel.offsetHeight, gap);
  panel.style.left = place.left + 'px';
  panel.style.top = place.top + 'px';
  panel.style.visibility = place.shown || panel.contains(document.activeElement) ? '' : 'hidden';
}

interface ReviewActions {
  showCard(id: number, keyboard: boolean): void;
  jumpPin(id: number): void;
  confirmPin(id: number, shown: ReviewClose, anchor: DOMRect): void;
  openReply(id: number, host: HTMLElement): void;
  showInlineChange(host: HTMLElement, pin: Pin): Promise<void>;
}

function openMarkReview(id: number, keyboard: boolean, actions: ReviewActions, piece?: HTMLElement) {
  dismissMarkReview();
  const review = reviewable(id);
  const pin = review || (!SIDE_OPEN && findAnyPin(id));
  if (!pin || pdoc(pin) !== DOC || REPICK || !badge(id)) return;
  if (!review && (COMPOSE.current || EDITOR.current || REPLY)) return;
  if (review && !routeChip(id)?.hasAttribute('aria-current')) selectReviewStop(id);
  const reason = routeChip(id)?.classList.contains('uncertain') ? missingReason(pin) : '';
  const message = (review && pin.close_reply) || pin.note || translate('(메모 없음)');
  const panel = document.createElement('div');
  panel.className = 'mark-review';
  panel.dataset.id = String(id);
  panel.setAttribute('role', 'dialog');
  panel.setAttribute(
    'aria-label',
    (review ? (isMe(pin.author) ? translate('내 확인 차례') : translate('검토 대기')) : translate('핀')) + ' · #' + id,
  );
  setHtml(
    panel,
    html`<div class="mark-review-bar"><button class="btn-sm btn-ghost mark-card" aria-label="${translateTemplate('핀 #{id} 카드로 이동', { id })}"><span class="lbl" translate="no">No. ${id}</span></button>
      ${review && pinHasComparison(pin) ? html`<button class="btn-sm mark-change" aria-expanded="false">변경 보기</button>` : ''}
      ${
        review
          ? html`<button class="btn-sm mark-reply" data-tip="${TIP_TEXT.reply}">답글</button>
      <button class="btn-sm btn-soft mark-confirm" data-tip="${TIP_TEXT.confirm}">확인</button>`
          : ''
      }
      <button class="btn-sm btn-icon btn-ghost mark-dismiss" aria-label="닫기">${lucideIcon('x')}</button></div>
      ${reason ? html`<div class="review-reason"><span>${reason}</span> <button class="btn-sm btn-ghost review-locate">${translate('위치 다시 찾기')}</button></div>` : ''}
      ${reason && pin.quote ? html`<div class="review-quote" translate="no">“${markHiddenHtml(pin.quote)}”</div>` : ''}
      ${message ? html`<div class="mark-result" translate="no">${markHiddenHtml(message)}</div>` : ''}
      <div class="mark-changes" hidden></div>`,
  );
  const stop = new AbortController();
  const { signal } = stop;
  const shown = reviewClose(pin);
  current = { panel, shown, piece, preview: !review, visit: SWITCHSEQ, stop };
  findMaybe(panel, '.review-locate', HTMLButtonElement)?.addEventListener('click', () => {
    dismissMarkReview();
    actions.jumpPin(id);
  });
  const change = findMaybe(panel, '.mark-change', HTMLButtonElement);
  const changes = findElement(panel, '.mark-changes', HTMLElement);
  change?.addEventListener('click', () => {
    changes.hidden = !changes.hidden;
    change.setAttribute('aria-expanded', String(!changes.hidden));
    if (!changes.hidden && !changes.hasChildNodes()) void actions.showInlineChange(changes, pin);
  });
  findMaybe(panel, '.mark-confirm', HTMLButtonElement)?.addEventListener('click', () => {
    const anchor = panel.getBoundingClientRect();
    dismissMarkReview();
    if (!reviewable(id)) return;
    actions.confirmPin(id, shown, anchor);
  });
  const reply = findMaybe(panel, '.mark-reply', HTMLButtonElement);
  reply?.addEventListener('click', () => {
    if (!reviewable(id)) return;
    if (REPLY?.id === id) panel.append(REPLY.el);
    actions.openReply(id, panel);
  });
  findElement(panel, '.mark-dismiss', HTMLButtonElement).addEventListener('click', () => dismissMarkReview(true));
  findElement(panel, '.mark-card', HTMLButtonElement).addEventListener('click', (event) => {
    dismissMarkReview();
    actions.showCard(id, event.detail === 0);
  });
  panel.addEventListener('click', (event) => {
    if (eventElement(event)?.closest('[data-act=change]')) dismissMarkReview();
  });
  document.addEventListener(
    'pointerdown',
    (event) => {
      const target = eventElement(event);
      if (!panel.contains(target) && !target?.closest('#mention-pop')) dismissMarkReview();
    },
    { capture: true, signal },
  );
  document.body.append(panel);
  const size = new ResizeObserver(placeMarkReview);
  // The document's own size changes with a zoom that scrolls nothing, which moves the mark all the same.
  for (const target of [panel, $('#left'), $('#doc'), $('#sel-mode')]) size.observe(target);
  signal.addEventListener('abort', () => size.disconnect());
  $('#left').addEventListener('scroll', placeMarkReview, { signal, passive: true });
  window.visualViewport?.addEventListener('resize', placeMarkReview, { signal });
  window.visualViewport?.addEventListener('scroll', placeMarkReview, { signal });
  placeMarkReview();
  if (keyboard) (change || reply || findElement(panel, '.mark-card', HTMLButtonElement)).focus({ preventScroll: true });
}

export { reviewAt, openMarkReview, dismissMarkReview, syncMarkReview };
