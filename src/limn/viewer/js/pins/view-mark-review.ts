// The number and its card are two ways to review the same close. The number keeps its
// original close identity through list refreshes and borrows the card's one reply editor.
import { COMPOSE, DOC, EDITOR, REPLY, REPICK, REVIEW_ALL, SIDE_OPEN, SWITCHSEQ } from '../app/state.ts';
import { isMe } from '../app/state-people.ts';
import { reviewClose, sameReviewClose, type ReviewClose } from '../app/rules-pins.ts';
import { popPlace } from '../composer/view-selection-popover.ts';
import { pdoc, pinHasComparison } from '../documents/state.ts';
import { canConfirmReview } from '../documents/view-meta.ts';
import { popoverFreeArea } from '../pdf/view-area.ts';
import { $, eventElement, findElement, findMaybe } from '../platform/dom.ts';
import { markHiddenHtml } from '../platform/hidden-chars.ts';
import { translate, translateTemplate, TIP_TEXT } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { parkReply } from './view-reply.ts';
import { REVIEW_PICK } from './view-review-pick.ts';

interface MarkReview {
  panel: HTMLElement;
  shown: ReviewClose;
  visit: number;
  stop: AbortController;
}
let current: MarkReview | null = null;

function reviewable(id: number) {
  if (REVIEW_PICK || !canConfirmReview()) return;
  return REVIEW_ALL.find((pin) => pin.id === id && pdoc(pin) === DOC && isMe(pin.author));
}

function badge(id: number) {
  return findMaybe($('#doc'), '[data-act="mark-jump"][data-id="' + id + '"]', HTMLElement);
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
  const pin = reviewable(shown.id);
  const editor = panel.querySelector('.reply-box');
  if (!pin || visit !== SWITCHSEQ || !sameReviewClose(shown, pin) || (editor && editor !== REPLY?.el))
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
  const area = popoverFreeArea();
  const viewport = window.visualViewport;
  if (viewport) {
    area.top = Math.max(area.top, viewport.offsetTop);
    area.bottom = Math.min(area.bottom, viewport.offsetTop + viewport.height);
  }
  const gap = 8;
  panel.style.maxWidth = Math.max(0, area.right - area.left - gap * 2) + 'px';
  panel.style.maxHeight = Math.max(0, area.bottom - area.top - gap * 2) + 'px';
  const rect = button.closest('.mark')?.getBoundingClientRect() || button.getBoundingClientRect();
  const place = popPlace(rect, area, panel.offsetWidth, panel.offsetHeight, gap);
  panel.style.left = place.left + 'px';
  panel.style.top = place.top + 'px';
  panel.style.visibility = place.shown || panel.contains(document.activeElement) ? '' : 'hidden';
}

interface ReviewActions {
  visitPin(id: number, fromMark: boolean): void;
  confirmPin(id: number, shown: ReviewClose): void;
  openReply(id: number, host: HTMLElement): void;
  showInlineChange(host: HTMLElement, pin: Pin): Promise<void>;
}

function openMarkReview(id: number, keyboard: boolean, actions: ReviewActions) {
  dismissMarkReview();
  const pin = reviewable(id);
  if (!pin || COMPOSE.current || REPICK || EDITOR.current || REPLY || !badge(id)) return false;
  const panel = document.createElement('div');
  panel.className = 'mark-review';
  panel.dataset.id = String(id);
  panel.setAttribute('role', 'dialog');
  panel.setAttribute('aria-label', translate('내 확인 차례') + ' · #' + id);
  setHtml(
    panel,
    html`<div class="mark-review-bar"><button class="btn-sm btn-ghost mark-card" data-act="pin-ref" data-ref="${id}" aria-label="${translateTemplate('핀 #{id} 카드로 이동', { id })}"><span class="lbl" translate="no">No. ${id}</span>${lucideIcon('chevron-right')}</button>
      ${pinHasComparison(pin) ? html`<button class="btn-sm mark-change" aria-expanded="false">변경 보기</button>` : ''}
      <button class="btn-sm mark-reply" data-tip="${TIP_TEXT.reply}">답글</button>
      <button class="btn-sm btn-soft mark-confirm" data-tip="${TIP_TEXT.confirm}">확인</button>
      <button class="btn-sm btn-icon btn-ghost mark-dismiss" aria-label="닫기">${lucideIcon('x')}</button></div>
      ${pin.close_reply ? html`<div class="mark-result" translate="no">${markHiddenHtml(pin.close_reply)}</div>` : ''}
      <div class="mark-changes" hidden></div>`,
  );
  const stop = new AbortController();
  const { signal } = stop;
  const shown = reviewClose(pin);
  current = { panel, shown, visit: SWITCHSEQ, stop };
  const change = findMaybe(panel, '.mark-change', HTMLButtonElement);
  const changes = findElement(panel, '.mark-changes', HTMLElement);
  change?.addEventListener('click', () => {
    changes.hidden = !changes.hidden;
    change.setAttribute('aria-expanded', String(!changes.hidden));
    if (!changes.hidden && !changes.hasChildNodes()) void actions.showInlineChange(changes, pin);
  });
  findElement(panel, '.mark-confirm', HTMLButtonElement).addEventListener('click', () => {
    dismissMarkReview();
    if (!reviewable(id)) return;
    if (!SIDE_OPEN) actions.visitPin(id, true); // Show the undo in its section.
    actions.confirmPin(id, shown);
  });
  const reply = findElement(panel, '.mark-reply', HTMLButtonElement);
  reply.addEventListener('click', () => {
    if (reviewable(id)) actions.openReply(id, panel);
  });
  findElement(panel, '.mark-dismiss', HTMLButtonElement).addEventListener('click', () => dismissMarkReview(true));
  panel.addEventListener('click', (event) => {
    if (eventElement(event)?.closest('[data-act=pin-ref],[data-act=change]')) dismissMarkReview();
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
  for (const target of [panel, $('#left'), $('#sel-mode')]) size.observe(target);
  signal.addEventListener('abort', () => size.disconnect());
  $('#left').addEventListener('scroll', placeMarkReview, { signal, passive: true });
  window.visualViewport?.addEventListener('resize', placeMarkReview, { signal });
  window.visualViewport?.addEventListener('scroll', placeMarkReview, { signal });
  placeMarkReview();
  if (keyboard) (change || reply).focus({ preventScroll: true });
  return true;
}

export { openMarkReview, dismissMarkReview, syncMarkReview };
