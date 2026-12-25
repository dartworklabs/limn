import { $, $$, findClosest, findMaybe, focusedElement } from '../platform/dom.ts';
import { DIFF_FORMAT, SCOPE_MODE, SCOPE_SOURCE, PIN_STATE, LAYOUT_MODE } from '../app/rules-tables.ts';
import { REVISION_VIEW, revisionKey } from './state.ts';
import { pinFileIndex } from './rules-diff.ts';
import { canConfirmReview, confirmAccessText } from '../documents/view-meta.ts';
import { docInfo, isParagraphDoc } from '../documents/state.ts';
import { findAnyPin, LAYOUT, DOC, paragraphWords } from '../app/state.ts';
import { isMe } from '../app/state-people.ts';
import { lineRange, pinState } from '../app/rules-pins.ts';
import { setHtml, html } from '../platform/markup.ts';
import { markHiddenHtml } from '../platform/hidden-chars.ts';
import { tableEntry } from '../platform/tables.ts';
import { translateTemplate, translate, TIP_TEXT } from '../platform/i18n.ts';

/** Whether the source diff shows another file the reader chose, of a commit that changed the pin's file too. */
function isPinFileUnshown(target: { file: string }) {
  const choice = $('#revision-file').value,
    own = pinFileIndex(REVISION_VIEW.files, target.file);
  return own >= 0 && choice !== 'all' && Number(choice) !== own;
}
/** What the source diff on screen says of target's lines: nothing until the diff is read (or when it could not be), nor
 * under another file the reader chose, nor for a document of paragraphs that has no words to compare (the view itself says
 * why). With isScoped, the diff is the pin's own changes alone. */
function sourceGuideText(target: { file: string; hit?: boolean | null; near?: boolean }, isScoped: boolean) {
  if (REVISION_VIEW.sourceCommit !== revisionKey() || isPinFileUnshown(target)) return '';
  if (isParagraphDoc() && !REVISION_VIEW.files.length) return '';
  if (pinFileIndex(REVISION_VIEW.files, target.file) < 0)
    return translate(isScoped ? '이 핀의 변경은 다른 파일에 있습니다' : '이 커밋의 diff에 핀의 파일이 없습니다');
  if (target.hit === false)
    return translate(paragraphWords('이 커밋의 diff에서 핀 범위를 찾지 못했습니다 — 가장 가까운 줄을 보입니다'));
  if (target.near)
    return translate(
      paragraphWords('핀 범위 줄 자체는 바뀌지 않았고 바로 곁(±5줄)이 바뀌었습니다 — 가장 가까운 줄을 보입니다'),
    );
  return translate(paragraphWords('강조한 줄이 핀 범위입니다'));
}
// The guide line (#revision-pin) for the pin the view was opened for: which commit it shows and why, what the format
// shown can say of the pin's lines (message, when given, in their place), and the review access this person lacks.
function drawPinGuide(message?: string) {
  const target = REVISION_VIEW.target,
    box = $('#revision-pin'),
    held = heldGuideAction();
  if (!target) {
    box.hidden = true;
    return;
  }
  const via =
    tableEntry(
      {
        sha: translateTemplate('참조의 커밋 {tok}', { tok: target.tokOf || '' }),
        pr: translate('참조의 PR'),
        lines: translate(paragraphWords('이 줄을 바꾼 가장 최근 커밋')),
        latest: translate('참조로 커밋을 찾지 못해 가장 최근 커밋'),
      },
      target.via,
    ) || '';
  const where = target.region
    ? translateTemplate('쪽 {page} 영역', { page: target.page })
    : target.name + ' ' + lineRange(target.lo, target.hi);
  const pinScope =
    REVISION_VIEW.format === DIFF_FORMAT.SOURCE && REVISION_VIEW.scope && REVISION_VIEW.scope.mode === SCOPE_MODE.PIN
      ? REVISION_VIEW.scope
      : null;
  const scopeText = pinScope
    ? translateTemplate('이 핀의 변경 {n}곳만 보입니다', { n: pinScope.hunks }) +
      ' (' +
      translate(pinScope.source === SCOPE_SOURCE.CHANGES ? paragraphWords('에이전트가 기록한 줄') : '핀 자리로 추정') +
      ')'
    : '';
  let text = message
    ? translate(message)
    : REVISION_VIEW.format === DIFF_FORMAT.RENDERED
      ? target.mdcMsg || translate('두 버전을 그려 견주는 중입니다.')
      : REVISION_VIEW.format === DIFF_FORMAT.OVERLAY
        ? translateTemplate('직전 빌드와 지금 빌드의 {page}쪽을 겹쳐 보입니다 — [이전]·[지금]으로 바꿔 보세요', {
            page: target.page,
          }) + (REVISION_VIEW.history ? ' · ' + translate('고친 줄은 [소스 diff]') : '')
        : (scopeText ? scopeText + ' · ' : '') +
          (REVISION_VIEW.format === DIFF_FORMAT.PDF
            ? translateTemplate(
                '비교 PDF에는 줄 대응이 없어 원고 {page}쪽 근처로만 옮겼습니다(삭제 문장이 끼어 쪽이 밀릴 수 있음). 정확한 줄은 [소스 diff]',
                { page: target.page },
              )
            : sourceGuideText(target, !!pinScope));
  const pin = findAnyPin(target.id),
    access = pin && pinState(pin) === PIN_STATE.REVIEW && !canConfirmReview() ? confirmAccessText() : '';
  const source = REVISION_VIEW.format === DIFF_FORMAT.SOURCE;
  if (!message && source && target.past) {
    text = scopeText || translate('이전 핀 위치가 달라져 커밋의 변경 내용을 보여 줍니다.');
  }
  const request = source && pin && pinState(pin) === PIN_STATE.REVIEW ? String(pin.note || pin.quote || '').trim() : '';
  const label = translateTemplate('핀 #{id}', { id: target.id });
  const location = html`${where}${target.ref ? ' · ' + translateTemplate('참조 {ref}', { ref: target.ref }) : ''}${via ? ' · ' + via : ''}`;
  // Keep the reason for a fallback visible. For a known commit, its reference and location can sit inside the request.
  const compact = request && pinScope && (target.via === 'sha' || target.via === 'pr');
  const original = request
    ? html`<details class="rp-request"><summary><b>${compact ? label + ' · ' : ''}${translate('원래 요청')}</b><span translate="no">${markHiddenHtml(request)}</span></summary><div><span translate="no">${markHiddenHtml(request)}</span>${compact ? html`<div class="muted">${location}</div>` : ''}</div></details>`
    : '';
  setHtml(
    box,
    html`${original}${compact ? '' : html`<span><b>${label}</b> · ${location}</span>`}<span class="rp-msg">${text}${access ? html` <span class="review-access">${access}</span>` : ''}</span>`,
  );
  box.dataset.id = String(target.id);
  box.hidden = false;
  drawPinGuideActions(held);
}
/** The data-act of the guide button that has the focus, '' when none has. */
function heldGuideAction() {
  const focused = focusedElement();
  return (focused && findClosest(focused, '.rp-acts', HTMLElement) && focused.dataset.act) || '';
}
// The guide line's buttons (docs/handbook/viewer.md §변경 보기): [원고로] and, for a pin awaiting review that this
// person may confirm (a person with write access, not a view-only region pin), the card's [확인] - the same
// data-act="confirm" and confirmPin(), soft for the author as on the card. On the phone and tablet sheet they sit in
// the thumb row (#revision-acts) right above the status line and the tool bar; in the other bands at the guide line's
// right. Redrawn on a band change and whenever the pin lists change; held, the button that had the focus, has it again
// afterwards, and [원고로] once that button is gone.
function drawPinGuideActions(held = heldGuideAction()) {
  const target = REVISION_VIEW.target,
    row = $('#revision-acts'),
    narrow = LAYOUT === LAYOUT_MODE.NARROW;
  $$('.rp-acts').forEach((element) => element.remove());
  if (!target || $('#revision-pin').hidden) {
    row.hidden = true;
    document.body.classList.remove('rev-thumb');
    return;
  }
  const pin = findAnyPin(target.id),
    confirm = !!pin && pinState(pin) === PIN_STATE.REVIEW && !target.region && canConfirmReview();
  const backDoc = REVISION_VIEW.back && REVISION_VIEW.back !== DOC ? docInfo(REVISION_VIEW.back) : null,
    back = backDoc ? backDoc.name : null,
    actionBox = document.createElement('span');
  actionBox.className = 'rp-acts';
  const confirmButton = confirm
    ? html`<button class="btn-sm b-confirm ${isMe(pin.author) ? 'btn-soft' : 'btn-secondary'}" data-act="confirm" data-tip="${TIP_TEXT.confirm}">확인</button>`
    : '';
  setHtml(
    actionBox,
    html`<button class="btn-sm" data-act="rev-back" data-tip="${back ? translateTemplate('{name} 원고 보기로 돌아갑니다', { name: back }) : translate('원고 보기로 돌아갑니다')}">${back ? translateTemplate('{name}(으)로', { name: back }) : translate('원고로')}</button>${confirmButton}`,
  );
  (narrow ? row : $('#revision-pin')).appendChild(actionBox);
  row.dataset.id = String(target.id);
  row.hidden = !narrow;
  document.body.classList.toggle('rev-thumb', narrow);
  if (held)
    (
      findMaybe(actionBox, `[data-act="${held}"]`, HTMLButtonElement) ??
      findMaybe(actionBox, 'button', HTMLButtonElement)
    )?.focus({ preventScroll: true });
}

export { drawPinGuide, drawPinGuideActions, isPinFileUnshown };
