// The review section's result rows and their selected revisions.
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { translateTemplate, translate, TIP_TEXT } from '../platform/i18n.ts';
import { markHiddenHtml } from '../platform/hidden-chars.ts';
import { reviewCandidateKey, type ReviewEdit } from './rules-review-groups.ts';
import { ORDER } from '../platform/prefs.ts';
import { canConfirmReview } from '../documents/view-meta.ts';
import { pastPlace, pinPlace } from '../pdf/view-figure.ts';
import { pinHasComparison, isMarkdownPin, pdoc } from '../documents/state.ts';
import { suggestBadge } from '../composer/flow-suggest.ts';
import { MESSAGE_OPEN, docChip, fmtText, isQuestion, locText, messageBody, messageShows } from './view-card-parts.ts';
import { foundLine, isFound } from './view-find.ts';
import type { Html } from '../platform/markup.ts';
import { $, findElement, focusedElement, findClosest } from '../platform/dom.ts';
import { verdictOf, lineRange, reviewClose, type ReviewClose } from '../app/rules-pins.ts';
import { pinVerdicts } from './state-seams.ts';
import { orderPins } from './view-list-sections.ts';

// A tick keeps the close the person saw. A later list cannot retarget it, even within the same second.
let REVIEW_PICK: Map<number, ReviewClose> | null = null;
const REVIEW_EDITS = new Map<string, ReviewEdit | null | undefined>();
/** Changing pick sessions invalidates the checks of grouped edits. */
function setReviewPick(value: Map<number, ReviewClose> | null) {
  REVIEW_EDITS.clear();
  REVIEW_PICK = value;
}

// Whether a pin's row shows a result a person can have read: the agent's explanation or the lines it changed. A row
// without one cannot be ticked - that pin is confirmed from its card (ADR-0035 D2). Pure.
function showsResult(pin: Pin): boolean {
  return !!String(pin.close_reply || '').trim() || (Array.isArray(pin.changes) && pin.changes.length > 0);
}

// The changed lines of a pin's close, short: '바뀐 줄 L33-L35', with the file's name first when the first range is in
// another file than the pin's, and '+N' for the ranges after it. '' when the close names none. Pure.
function changedLinesText(pin: Pin): string {
  const changes = Array.isArray(pin.changes) ? pin.changes : [];
  if (!changes.length) return '';
  const firstChange = changes[0],
    own = String(pin.file || ''),
    other =
      own && firstChange.file !== own
        ? String(firstChange.file || '')
            .split('/')
            .pop() + ' '
        : '';
  return (
    translateTemplate('바뀐 줄 {at}', { at: other + lineRange(firstChange.lo, firstChange.hi) }) +
    (changes.length > 1 ? ' +' + (changes.length - 1) : '')
  );
}

// Whether the review section may pick now: a person who may confirm, two or more listed pins and one row with a result.
/** @param list the review pins the section lists */
function canPickReviews(list: Pin[]): boolean {
  return canConfirmReview() && list.length >= 2 && list.some(showsResult);
}

/** A matching close reference alone is insufficient. Tie answers to the exact set of listed close
 * versions, so a replacement close, a document switch or a filter change can never inherit a check. */
function reviewCandidates(list: Pin[]) {
  const groups = new Map<string, Pin[]>();
  for (const pin of list) {
    const key = isFound(pin) && pinHasComparison(pin) && reviewCandidateKey(pin, pdoc(pin));
    if (!key) continue;
    const group = groups.get(key);
    if (group) group.push(pin);
    else groups.set(key, [pin]);
  }
  return [...groups]
    .filter(([, pins]) => pins.length > 1)
    .map(([key, pins]) => {
      const stamp = JSON.stringify([key, pins.map(reviewClose).sort((left, right) => left.id - right.id)]);
      return { pins, stamp, edit: REVIEW_EDITS.has(stamp) ? REVIEW_EDITS.get(stamp) : null };
    });
}

/** Keep pending checks, uncertain matches and sensitive edits out of bulk actions, and a pin the find did not find but
 * that was gone to: its own box is there to tick. */
function bulkReviews(list: Pin[]) {
  const separate = new Set(
    reviewCandidates(list).flatMap((group) => (!group.edit || group.edit.separate ? group.pins : [])),
  );
  return list.filter((pin) => isFound(pin) && showsResult(pin) && !separate.has(pin));
}

/** Paint one verified replacement and keep each original request and individual checkbox below it. */
function reviewRows(list: Pin[]) {
  const groups = reviewCandidates(list),
    members = new Set(groups.flatMap((group) => group.pins));
  const firsts = new Map(groups.map((group) => [group.pins[0], group]));
  return list.map((pin) => {
    if (!members.has(pin)) return resultRow(pin);
    const group = firsts.get(pin);
    if (!group) return null;
    const { pins, edit } = group,
      count = pins.filter((item) => REVIEW_PICK?.has(item.id)).length;
    const id = 'rv-edit-' + pin.id;
    const heading =
      edit && !edit.separate
        ? html`<label class="rv-all"><span class="ck"><input type="checkbox" data-review-group="${pin.id}" id="rv-group-${pin.id}" aria-describedby="${id}"${count === pins.length ? ' checked' : ''}${count && count < pins.length ? ' data-mixed="true"' : ''}>${lucideIcon('check')}${lucideIcon('minus')}</span><span class="lbl">${translateTemplate('같은 변경 {n}건 고르기', { n: pins.length })}</span></label>`
        : html`<span class="rv-separate">${edit === undefined ? translate('수정 내용 확인 중') : edit ? translate('수치·표현 검토 · 개별 선택') : translate('같은 변경인지 불확실 · 개별 선택')}</span>`;
    return html`<div class="rv-group"><div class="rv-shared">${heading}
    ${edit ? html`<div id="${id}" class="rv-patch" translate="no"><div class="rv-old">− ${markHiddenHtml(edit.before)}</div><div class="rv-new">+ ${markHiddenHtml(edit.after)}</div></div>` : ''}</div>
    ${pins.map((item) => resultRow(item, false, true))}</div>`;
  });
}

// One result row of a pin: the review section's while it picks, or (read) the done section's while it reads. A picking
// row's box is named by its first line (#N · place · page) and described by its explanation; a reading row has a check
// where the box stands and its whole request. The explanation folds at six lines as a thread post does (messageBody,
// [더 보기]); the reference and the changed lines are a line under it, each kept whole. A reading row shows them even when
// the close said nothing else. A picking row with no result has its box disabled and offers [카드에서 확인] on its first
// line, beside [변경 보기].
function resultRow(pin: Pin, read = false, grouped = false): Html {
  const ok = showsResult(pin),
    on = !!REVIEW_PICK && REVIEW_PICK.has(pin.id),
    first = String(pin.note || '')
      .split('\n')[0]
      .trim();
  const at = pastPlace(pin) ? null : pinPlace(pin).page,
    page = typeof at === 'number' && !isMarkdownPin(pin) ? translateTemplate('{page}쪽', { page: at }) : '';
  const tags = [
    pinVerdicts().badge(pin),
    pinVerdicts().oldMarker(pin),
    pinVerdicts().target(pin),
    isQuestion(pin)
      ? html`<span class="badge badge-question" data-tip="${TIP_TEXT.question}">${lucideIcon('circle-question-mark')}${translate('질문')}</span>`
      : null,
    suggestBadge(pin, true),
  ].filter((tag) => !!tag && String(tag) !== '');
  const ask = first
    ? fmtText(first, pin.mentions)
    : html`<span class="dim">${translate(pin.suggest ? '(제안 문안만)' : verdictOf(pin) ? '(판정만)' : '(메모 없음)')}</span>`;
  const facts = [pin.close_ref ? String(pin.close_ref) : '', changedLinesText(pin)].filter(Boolean),
    reply = String(pin.close_reply || '').trim();
  const card =
    ok || read
      ? ''
      : html`<button type="button" class="arc-orig-t rv-act hit" data-act="rv-card" data-tip="${translate('고르기를 끝내고 이 핀의 카드로 갑니다. 카드에서 결과를 보고 확인하세요')}">${translate('카드에서 확인')}</button>`;
  const said =
    !ok && !(read && facts.length)
      ? html`<span class="dim">${translate('설명 없이 닫힘')}</span>`
      : html`${reply ? messageBody({ text: reply, mentions: pin.mentions }, 'rv:' + pin.id) : html`<div class="dim">${translate('설명 없음')}</div>`}\
${facts.length ? html`<div class="rv-facts" translate="no">${facts.map((fact, index) => html`${index ? ' · ' : ''}<span>${fact}</span>`)}</div>` : ''}`;
  const head = html`<span class="rv-h">${read ? html`<span class="rv-no go" role="button" tabindex="0" data-act="view" data-tip="${TIP_TEXT.view}">#${pin.id}</span>` : html`<span class="rv-no">#${pin.id}</span>`} · ${locText(pin)}${page ? ' · ' + page : ''}</span>${docChip(pin)}`;
  const lead = read
    ? html`<span class="rv-ck"><span class="ck rv-done" aria-hidden="true">${lucideIcon('check')}</span>${head}</span>`
    : html`<label class="rv-ck hit"><span class="ck"><input type="checkbox" data-pick="${pin.id}"${on ? ' checked' : ''}${ok ? '' : ' disabled'} aria-describedby="rv-a-${pin.id}">\
${lucideIcon('check')}${lucideIcon('minus')}</span>${head}</label>`;
  const note = String(pin.note || '').trim(),
    request = (read || grouped) && note ? fmtText(note, pin.mentions) : ask;
  const found = foundLine(
    pin,
    (place, from) =>
      place.key === 'id' ||
      (place.key === 'note' && (read || grouped || (from < 60 && !place.text.slice(0, from).includes('\n')))) ||
      (place.text.trim() === reply && (messageShows(reply, from) || MESSAGE_OPEN.has('rv:' + pin.id))),
    (place) => place.text.trim() === reply,
  );
  return html`<div class="rv-row${read ? ' rv-read' : ''}${on ? ' on' : ''}${ok || read ? '' : ' off'}" data-id="${pin.id}" data-doc="${pdoc(pin)}">\
<div class="rv-l1">${lead}${card}${pinHasComparison(pin) ? html`<button type="button" class="arc-orig-t rv-act rv-chg hit" data-act="change" data-tip="${TIP_TEXT.change}">${translate('변경 보기')}</button>` : ''}</div>\
${found}<div class="rv-body">${tags.length ? html`<div class="rv-tags">${tags}</div>` : ''}\
<span class="rv-k">${translate('요청')}</span><span class="rv-ask${read || grouped ? ' rv-whole' : ''}" translate="no">${request}</span>\
<span class="rv-k">${translate('설명')}</span><div class="rv-ans"${read ? '' : html` id="rv-a-${pin.id}"`}>${said}</div></div></div>`;
}

// The head's second line while the section picks: [모두 고르기 (N)] (half-ticked while some are) and [N건 확인]. Hidden
// while it does not pick.
/** @param list the review pins the section lists */
function drawPickBar(list: Pin[]) {
  const bar = $('#rv-bar');
  bar.hidden = !REVIEW_PICK;
  if (!REVIEW_PICK) {
    bar.replaceChildren();
    return;
  }
  const can = bulkReviews(list),
    tickedCount = list.filter((pin) => !!REVIEW_PICK && REVIEW_PICK.has(pin.id)).length,
    picked = can.filter((pin) => REVIEW_PICK?.has(pin.id)).length,
    all = picked > 0 && picked === can.length;
  setHtml(
    bar,
    html`<label class="rv-all"><span class="ck"><input type="checkbox" id="rv-all"${all ? ' checked' : ''}${can.length ? '' : ' disabled'}>${lucideIcon('check')}${lucideIcon('minus')}</span>\
<span class="lbl">${can.length === list.filter(showsResult).length ? translateTemplate('모두 고르기 ({n})', { n: can.length }) : translateTemplate('일괄 선택 ({n})', { n: can.length })}</span></label><span class="sp"></span>\
<button type="button" class="btn-sm btn-soft rv-go" id="rv-go" data-act="rv-go"${tickedCount ? '' : ' disabled'} data-tip="${translate('고른 핀을 확인해 완료로 옮깁니다. 6초 안에 되돌릴 수 있습니다')}">${tickedCount ? translateTemplate('{n}건 확인', { n: tickedCount }) : translate('확인')}</button>`,
  );
  findElement(document, '#rv-all', HTMLInputElement).indeterminate = picked > 0 && !all;
}

// What has the focus in the section of result rows scope (#sec-review or #sec-done), as a redraw can find it again: a
// row's box, or a control of the row by its data-act and its place among the row's controls of that act (two #N in an
// explanation are both 'pin-ref'), or one of the bar's controls by its id. null when the focus is elsewhere - in the
// other section's rows too, so one section's redraw never takes the other's focus.
function findRowFocus(scope: HTMLElement): { sel: string; i: number } | null {
  const focused = focusedElement();
  if (!focused || !scope.contains(focused)) return null;
  if (focused.matches('input[data-review-group]')) return { sel: '#' + CSS.escape(focused.id), i: 0 };
  const row = findClosest(focused, '.rv-row[data-id]', HTMLElement),
    at = row ? '#' + CSS.escape(scope.id) + ' .rv-row[data-id="' + row.dataset.id + '"] ' : '';
  if (row && focused.matches('input[data-pick]')) return { sel: at + 'input[data-pick]', i: 0 };
  if (row && focused.dataset.act) {
    const selector = at + '[data-act="' + CSS.escape(focused.dataset.act) + '"]';
    return { sel: selector, i: [...document.querySelectorAll(selector)].indexOf(focused) };
  }
  return focused.closest('#rv-bar') && focused.id ? { sel: '#' + CSS.escape(focused.id), i: 0 } : null;
}
// Gives the focus back after a redraw to what findRowFocus found (the same place among its kind, else the first), or -
// that gone or disabled - to the first of the fallbacks that is shown. Only when the redraw dropped the focus to the
// page.
function restoreRowFocus(kept: { sel: string; i: number } | null, fallbacks: HTMLElement[]) {
  const focused = document.activeElement;
  if (!kept || (focused && focused !== document.body)) return;
  const all = document.querySelectorAll(kept.sel),
    found = all[Math.max(0, kept.i)] || all[0] || null,
    target = found instanceof HTMLElement ? found : null;
  const to =
    target && !('disabled' in target && target.disabled)
      ? target
      : fallbacks.find((fallback) => !fallback.hidden) || fallbacks[fallbacks.length - 1];
  to.focus({ preventScroll: true });
}

// Draws the review section's rows while it picks, and [골라서 확인] and the pick line either way; drawPins calls it with the
// pins the section lists. A pick that cannot go on (one pin left, no row with a result, no right to confirm) or whose
// rows are folded away (the section collapsed) ends here, and a tick on a pin that left the list or lost its result
// goes. Returns whether it drew rows (else drawPins draws the cards).
/** @param whole the pins the section lists without the find: a find that leaves one row does not end the pick */
function drawReviewPick(list: Pin[], open: boolean, whole = list): boolean {
  const can = canPickReviews(whole),
    keep = REVIEW_PICK ? findRowFocus($('#sec-review')) : null;
  if (REVIEW_PICK && (!can || !open)) {
    setReviewPick(null);
    if (keep) $('#review-toggle').focus({ preventScroll: true });
  } // the cards drawn next hold no focus
  if (REVIEW_PICK) {
    const listed = new Map(list.map((pin) => [pin.id, pin]));
    for (const id of [...REVIEW_PICK.keys()]) {
      const pin = listed.get(id);
      if (!pin || !showsResult(pin)) REVIEW_PICK.delete(id);
    }
  }
  // The head's toggle keeps its name, as [모든 문서] does: pressed, it is filled and leads with a check.
  const pickButton = $('#review-pick');
  pickButton.hidden = !can;
  pickButton.setAttribute('aria-pressed', String(!!REVIEW_PICK));
  setHtml(pickButton, html`${REVIEW_PICK ? lucideIcon('check') : ''}${translate('골라서 확인')}`);
  $('#sec-review').classList.toggle('rv-picking', !!REVIEW_PICK);
  drawPickBar(list);
  if (REVIEW_PICK) {
    setHtml($('#review-pins'), html`${reviewRows(orderPins(list, ORDER))}`);
    for (const box of $('#review-pins').querySelectorAll('input[data-mixed]'))
      if (box instanceof HTMLInputElement) box.indeterminate = true;
  }
  restoreRowFocus(keep, [$('#review-pick'), $('#review-toggle')]);
  return !!REVIEW_PICK;
}

export {
  REVIEW_EDITS,
  reviewCandidates,
  bulkReviews,
  REVIEW_PICK,
  drawReviewPick,
  findRowFocus,
  restoreRowFocus,
  resultRow,
  showsResult,
  setReviewPick,
};
