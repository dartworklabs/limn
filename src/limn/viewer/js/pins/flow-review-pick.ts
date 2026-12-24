// ------------------------------------------- Confirming several pins awaiting review from their result rows (ADR-0035)
// [골라서 확인] (#review-pick, in the list's row of tools) turns the review section's cards into result rows: a box with #N and the place, the
// badges, what was asked, what the agent said (its explanation, reference and changed lines) and [변경 보기]. A person
// ticks the rows whose result they have read and confirms them together with [N건 확인] in the section's pick line
// (#rv-bar). Each confirm is the one-pin route with the close the row showed when it was ticked, so a pin closed
// again since is refused (409 conflict) instead of confirmed (ADR-0013). docs/handbook/viewer.md §스레드와 검토 has the
// rules.
import { DONE_ALL, MENTION_ONLY, OPEN_ALL, OPEN_CARDS, REVIEW_ALL, setReviewAll } from '../app/state.ts';
import {
  setReviewPick,
  REVIEW_PICK,
  REVIEW_EDITS,
  reviewCandidates,
  bulkReviews,
  showsResult,
} from './view-review-pick.ts';
import { errText, translateTemplate, translate, TIP_TEXT } from '../platform/i18n.ts';
import { selectSection } from '../platform/prefs.ts';
import { api, isApiError, isRefusal } from '../platform/api.ts';
import { bannerNote, deferred, deferredNote, lineNote, quietNote } from '../platform/notices.ts';
import { recordedReviewEdit } from './rules-review-groups.ts';
import { pdoc, withDocQuery } from '../documents/state.ts';
import { matchRevision, REVISION_RECENT, showChange } from '../revisions/flow.ts';
import { mentionsMe } from './view-card-parts.ts';
import { drawPins, jumpToCard, loadPins, marks } from './flow-list.ts';
import { NOTICE_HOST, NOTICE_KIND, NOTICE_PLACE } from '../platform/tables.ts';
import { $, findMaybe } from '../platform/dom.ts';
import { PIN_STATE } from '../app/rules-tables.ts';
import { confirmFields, pinState, reviewClose, sameReviewClose, type ReviewClose } from '../app/rules-pins.ts';
import { CONFIRMING, CONFIRMING_PIN, markMine } from './state.ts';
import { sendWaitingReplies } from './state-unsent.ts';
import { listReview } from './view-list-sections.ts';
import { foundIn } from './view-find.ts';

// A pick checks the visible candidates once, serially. Opening a large inbox must not fan out into
// one request per pin. Beyond the recent window or this read budget, keep the individual actions.
const REVIEW_CHECK_LIMIT = 12;
/** Check shared patches only for this active picking session and the exact closes in it. */
async function checkReviewGroups(pick: Map<number, ReviewClose>, list: Pin[]) {
  const history = new Map<string, RevisionRow[]>();
  const candidates = reviewCandidates(list).slice(0, REVIEW_CHECK_LIMIT);
  for (const { stamp } of candidates) REVIEW_EDITS.set(stamp, undefined);
  let reads = 0;
  for (const { stamp, pins } of candidates) {
    const pin = pins[0],
      doc = pdoc(pin);
    let edit = null;
    try {
      if (!history.has(doc) && reads < REVIEW_CHECK_LIMIT) {
        history.set(doc, []);
        reads++;
        const result = await api('GET /api/revisions', {
          query: withDocQuery('?limit=50', doc),
          silent: true,
          wait: 5000,
        });
        if (pick !== REVIEW_PICK) return;
        history.set(doc, result.data.revisions || []);
      }
      const rows = history.get(doc) || [];
      const match = matchRevision(pin.close_ref, rows, REVISION_RECENT);
      if (
        match?.via === 'sha' &&
        reads < REVIEW_CHECK_LIMIT &&
        rows.filter((row) => matchRevision(pin.close_ref, [row], 1)).length === 1
      ) {
        reads++;
        const answer = await api('GET /api/revision-diff', {
          query: withDocQuery('?commit=' + encodeURIComponent(match.id) + '&pin=' + pin.id, doc),
          silent: true,
          wait: 5000,
        });
        edit = recordedReviewEdit(answer.data, match.id, pin);
      }
    } catch {
      // History may be unavailable. The user can still read each response and open its full changes.
    }
    if (pick !== REVIEW_PICK) return;
    REVIEW_EDITS.set(stamp, edit);
    drawPins();
  }
}

// Starts (on) or ends picking. Starting opens a collapsed section (and keeps it open, as [검토 M] does), brings the
// section to the top of the list and gives the focus to [모두 고르기]; ending gives it back to [골라서 확인].
function setReviewPicking(on: boolean) {
  setReviewPick(on ? new Map() : null);
  if (on) selectSection('review');
  if (on && REVIEW_PICK) checkReviewGroups(REVIEW_PICK, listReviewShown());
  drawPins();
  // the section, not its head: a stuck head is where it is shown already and would not scroll
  if (on) $('#sec-review').scrollIntoView({ block: 'start' });
  const target = on && !$('#rv-all')?.disabled ? $('#rv-all') : $('#review-pick');
  if (target && target.getClientRects().length) target.focus({ preventScroll: true });
}

// [카드에서 확인] on a row with no result: the pick ends and the list goes to that pin's card, unfolded, the focus on
// its [확인].
function goToReviewCard(id: number) {
  setReviewPicking(false);
  OPEN_CARDS.add(id);
  drawPins();
  jumpToCard(id);
  const confirmButton = findMaybe(document, '#review-pins .pin[data-id="' + id + '"] [data-act=confirm]', HTMLElement);
  if (confirmButton) confirmButton.focus({ preventScroll: true });
}

/** Tick the close currently shown for each new choice, keeping any earlier choices (ADR-0035 D3). */
function tickResultBox(box: HTMLInputElement) {
  if (!REVIEW_PICK) return;
  const list = listReviewShown();
  let rows: Pin[];
  if (box.id === 'rv-all') rows = bulkReviews(list);
  else if (box.dataset.reviewGroup) {
    const group = reviewCandidates(list).find(({ pins }) =>
      pins.some((pin) => pin.id === Number(box.dataset.reviewGroup)),
    );
    if (!group?.edit || group.edit.separate) return;
    rows = group.pins;
  } else rows = list.filter((pin) => pin.id === Number(box.dataset.pick) && showsResult(pin));
  for (const pin of rows) {
    if (!box.checked) REVIEW_PICK.delete(pin.id);
    else if (!REVIEW_PICK.has(pin.id)) REVIEW_PICK.set(pin.id, reviewClose(pin));
  }
  drawPins();
}

// The review pins the section lists now - the same filter drawPins uses ([나를 부른 핀], else the document or [모든
// 문서]).
function listReviewShown(): Pin[] {
  return foundIn(MENTION_ONLY ? REVIEW_ALL.filter(mentionsMe) : listReview());
}

// [N건 확인]: the ticked pins leave the section at once and the rest stay picking; one undo row stands at the section's
// top for NOTICE_MS - the section is brought to the top of the list so it shows - and gets the focus. When it goes (or
// the page is hidden) every confirm is sent at once (sendConfirms); its [되돌리기] sends nothing and puts the pins back
// (undoConfirms).
/** Submit the original choices together after one undo window, keeping the latest list for undo. */
function confirmTicked() {
  if (!REVIEW_PICK) return;
  const items = [...REVIEW_PICK]
    .map(([id, shown]) => {
      const pin = REVIEW_ALL.find((reviewed) => reviewed.id === id);
      return pin && !CONFIRMING.has(id) ? { pin, shown } : null;
    })
    .filter((item) => !!item);
  if (!items.length) return;
  const where = new Map(items.map((item) => [item.pin.id, REVIEW_ALL.indexOf(item.pin)]));
  for (const { pin } of items) {
    CONFIRMING.add(pin.id);
    CONFIRMING_PIN.set(pin.id, pin);
    REVIEW_PICK.delete(pin.id);
  }
  setReviewAll(REVIEW_ALL.filter((pin) => !where.has(pin.id)));
  drawPins();
  marks();
  const pendingConfirm = deferred(
    (leaving) => {
      sendConfirms(items, leaving);
    },
    () => undoConfirms(items, where),
  );
  const note = deferredNote(
    pendingConfirm,
    NOTICE_PLACE.ROW,
    translateTemplate('핀 {n}건 확인 · 완료로 옮겼습니다', { n: items.length }),
    {
      sec: 'review',
      prev: null,
      rec: null,
    },
  );
  const section = $('#sec-review');
  if (!section.hidden) section.scrollIntoView({ block: 'start' }); // the undo row is the section's first
  const undoButton = note.el ? findMaybe(note.el, '.nt-act', HTMLElement) : null;
  if (undoButton && document.contains(undoButton)) undoButton.focus({ preventScroll: true });
  else $('#review-toggle').focus({ preventScroll: true });
}

// The undo of [N건 확인]: each pin comes back as the latest list has it (CONFIRMING_PIN) at the place it had. While the
// section picks - also a new pick started meanwhile - their ticks join the ticks it has, and the focus goes to [N건
// 확인]; otherwise they come back as cards and the focus goes to [골라서 확인]. A pin gone from that list meanwhile is
// not brought back; one deleted elsewhere is said so.
/** Restore the current rows in list order but keep the exact close each tick was made against. */
function undoConfirms(items: ReviewChoice[], where: Map<number, number>) {
  const back: Pin[] = [],
    lost: number[] = [];
  for (const { pin, shown } of items) {
    const now = CONFIRMING_PIN.get(pin.id);
    CONFIRMING.delete(pin.id);
    CONFIRMING_PIN.delete(pin.id);
    if (now && !REVIEW_ALL.some((listed) => listed.id === pin.id)) {
      back.push(now);
      REVIEW_PICK?.set(pin.id, shown);
    } else if (!now && ![OPEN_ALL, REVIEW_ALL, DONE_ALL].some((list) => list.some((listed) => listed.id === pin.id)))
      lost.push(pin.id);
  }
  back.sort((left, right) => (where.get(left.id) || 0) - (where.get(right.id) || 0));
  for (const pin of back) {
    const index = Math.min(where.get(pin.id) || 0, REVIEW_ALL.length);
    setReviewAll([...REVIEW_ALL.slice(0, index), pin, ...REVIEW_ALL.slice(index)]);
  }
  drawPins();
  marks();
  // the undo row that had the focus is gone
  const to = REVIEW_PICK ? $('#rv-go') : $('#review-pick');
  if (to && to.getClientRects().length && !to.disabled) to.focus({ preventScroll: true });
  if (lost.length)
    lineNote(
      translateTemplate('핀 {ids} 은 그사이 다른 곳에서 지워졌습니다', { ids: lost.map((id) => '#' + id).join(', ') }),
      NOTICE_KIND.WARN,
    );
}

// What the server did with one confirm. CLOSED_AGAIN: closed again since the row was ticked (409 conflict, still
// awaiting review); DONE_BY_PERSON: closed straight to done meanwhile (409 conflict, done); REOPENED: reopened (409
// open); GONE: no such pin (200 ok:false); REFUSED: any other refusal (its text); UNREACHED: no answer, or one that
// cannot be read - the only one [다시 시도] sends again.
const CONFIRM_OUTCOME = Object.freeze({
  OK: 'ok',
  CLOSED_AGAIN: 'closed-again',
  DONE_BY_PERSON: 'done',
  REOPENED: 'reopened',
  GONE: 'gone',
  REFUSED: 'refused',
  UNREACHED: 'unreached',
});
// The outcome of one confirm from its answer: status and body of an answered request (409 expected), or the refusal
// api() threw (an ApiError, isApiError); with neither, the server was not reached. Pure.
function confirmOutcome(
  answer: { status: number; data: PinStateAnswer | PinConflict | null } | null,
  err?: ApiError | null,
): { out: string; why?: string } {
  if (err)
    return err.status
      ? { out: CONFIRM_OUTCOME.REFUSED, why: errText(err.data) || 'HTTP ' + err.status }
      : { out: CONFIRM_OUTCOME.UNREACHED };
  const body = answer && answer.data;
  if (isRefusal(body)) {
    if (body.error === PIN_STATE.OPEN) return { out: CONFIRM_OUTCOME.REOPENED };
    if (body.error === 'conflict')
      return {
        out:
          body.pin && pinState(body.pin) !== PIN_STATE.REVIEW
            ? CONFIRM_OUTCOME.DONE_BY_PERSON
            : CONFIRM_OUTCOME.CLOSED_AGAIN,
      };
    return { out: CONFIRM_OUTCOME.UNREACHED };
  }
  return body && body.ok
    ? { out: CONFIRM_OUTCOME.OK }
    : body && body.ok === false
      ? { out: CONFIRM_OUTCOME.GONE }
      : { out: CONFIRM_OUTCOME.UNREACHED };
}

// How long one confirm may go unanswered before it is said as not sent (and offered to [다시 시도]); a confirm takes
// some milliseconds. Without it one request the network holds would keep every pin of the send out of the list and the
// banner unsaid.
const CONFIRM_SEND_MS = 15000;
/** A row can change after selection. Undo needs its latest contents, while sending needs the original close. */
interface ReviewChoice {
  readonly pin: Pin;
  readonly shown: ReviewClose;
}
// Sends the confirm of one pin with the close its row showed when ticked (keepalive, so a page being closed sends it)
// and lets the pin go back to the lists as soon as it is answered, whatever the others do: off CONFIRMING, the next
// list read shows it where the server has it. No answer within CONFIRM_SEND_MS ends the request as unreached - a retry
// of one that did reach the server answers as already done, for the same close. Resolves with its outcome
// (confirmOutcome).
/** Reject a known replacement locally and send the original identifiers to guard against a later race. */
function sendOneConfirm({ pin, shown }: ReviewChoice): Promise<{ out: string; why?: string }> {
  const fresh = CONFIRMING_PIN.get(pin.id),
    body = confirmFields(shown);
  if (!body || (fresh && !sameReviewClose(shown, fresh))) {
    CONFIRMING.delete(pin.id);
    CONFIRMING_PIN.delete(pin.id);
    return Promise.resolve(
      body
        ? { out: CONFIRM_OUTCOME.CLOSED_AGAIN }
        : { out: CONFIRM_OUTCOME.REFUSED, why: translate('닫기 기록을 식별할 수 없습니다') },
    );
  }
  const stop = new AbortController(),
    bound = setTimeout(() => stop.abort(), CONFIRM_SEND_MS);
  return api('POST /api/pins/{id}/confirm', {
    id: pin.id,
    silent: true,
    expect: [409],
    keepalive: true,
    signal: stop.signal,
    body,
  })
    .then(
      (answer) => confirmOutcome(answer),
      (error) => confirmOutcome(null, isApiError(error) ? error : null),
    )
    .then((outcome) => {
      clearTimeout(bound);
      CONFIRMING.delete(pin.id);
      CONFIRMING_PIN.delete(pin.id);
      if (outcome.out === CONFIRM_OUTCOME.OK) markMine(pin.id);
      return outcome;
    });
}
// Sends the confirms of items all at once (sendOneConfirm: none waits for another's answer) and, once each is answered or given up, says what came of them: all done is said quietly; anything
// refused is one banner on top of the review section that names each pin with why (confirmsBanner). The list is read
// again alongside, not before: a read the network holds would keep the banner and its [다시 시도] unsaid.
/** Send each confirm after the replies this person wrote to its pin before it, whatever the others wait for, and offer
 * retry only for choices without an answer. A page that is being left has sent those replies already and cannot wait:
 * every request starts before this yields. */
async function sendConfirms(items: ReviewChoice[], leaving = false) {
  const outs = await Promise.all(
    items.map(async (item) => {
      if (!leaving) await sendWaitingReplies(item.pin.id, 0);
      return sendOneConfirm(item);
    }),
  );
  loadPins();
  const said = confirmsBanner(items.map((item, index) => ({ id: item.pin.id, ...outs[index] })));
  if (!said) {
    quietNote(translateTemplate('핀 {n}건 확인했습니다', { n: items.length }));
    return;
  }
  const again = items.filter((item, index) => outs[index].out === CONFIRM_OUTCOME.UNREACHED),
    first = items.find((item, index) => outs[index].out === CONFIRM_OUTCOME.CLOSED_AGAIN);
  const act = again.length
    ? {
        label: '다시 시도',
        tip: translate('서버에 닿지 않은 핀만 같은 결과로 다시 보냅니다'),
        wait: true,
        fn: () => retryConfirms(again),
      } // the banner stays, busy, until they are answered
    : first
      ? { label: '변경 보기', tip: TIP_TEXT.change, fn: () => showChange(first.pin.id) }
      : null;
  bannerNote(NOTICE_HOST.REVIEW, said.msg, said.kind, act, { literal: true });
}

// The banner for a send whose confirms did not all go through, or null when they did: 'N건 중 K건 확인 — ' and, per
// kind, the pins and why, joined by ' · ' (one dash: the banner shows what is before it as its title and the rest as
// its description). ERR when a pin did not reach the server, WARN when one was closed again, reopened, gone or refused,
// INFO when the rest were only done by a person meanwhile. Pure.
function confirmsBanner(outcomes: { id: number; out: string; why?: string }[]): { msg: string; kind: string } | null {
  const of = (outcome: string) => outcomes.filter((result) => result.out === outcome),
    ids = (list: { id: number }[]) => list.map((result) => '#' + result.id).join(', ');
  const ok = of(CONFIRM_OUTCOME.OK).length;
  if (ok === outcomes.length) return null;
  const refused = of(CONFIRM_OUTCOME.REFUSED),
    why = [
      [CONFIRM_OUTCOME.CLOSED_AGAIN, '{ids} 다시 닫힘(새 결과를 보고 확인)'],
      [CONFIRM_OUTCOME.REOPENED, '{ids} 그사이 다시 열림'],
      [CONFIRM_OUTCOME.DONE_BY_PERSON, '{ids} 이미 완료로 닫힘'],
      [CONFIRM_OUTCOME.GONE, '{ids} 지워짐'],
      [CONFIRM_OUTCOME.UNREACHED, '{ids} 서버에 닿지 않아 보내지 못함'],
    ]
      .map(([outcome, template]) => {
        const list = of(outcome);
        return list.length ? translateTemplate(template, { ids: ids(list) }) : '';
      })
      .filter(Boolean);
  for (const refusal of refused)
    why.push(translateTemplate('#{id} 거절됨: {why}', { id: refusal.id, why: refusal.why || '' }));
  const kind = of(CONFIRM_OUTCOME.UNREACHED).length
    ? NOTICE_KIND.ERR
    : outcomes.every((result) => result.out === CONFIRM_OUTCOME.OK || result.out === CONFIRM_OUTCOME.DONE_BY_PERSON)
      ? NOTICE_KIND.INFO
      : NOTICE_KIND.WARN;
  return {
    msg: translateTemplate('{n}건 중 {k}건 확인', { n: outcomes.length, k: ok }) + ' — ' + why.join(' · '),
    kind,
  };
}

// [다시 시도]: the pins that did not reach the server, sent again at once for the same close - no second undo. A pin
// being sent again, or one the lists read since show done or open, is left out; one the lists have not shown again yet
// (their read still out) is sent, and the server checks the original close identifiers. Resolves once they are
// answered and said, so the banner's button stays busy until then (noticeAct).
/** Retry the same closes, taking current list entries only to detect replacements. */
function retryConfirms(items: ReviewChoice[]): Promise<void> {
  const moved = (id: number) => [DONE_ALL, OPEN_ALL].some((list) => list.some((pin) => pin.id === id));
  const still = items.filter((item) => !CONFIRMING.has(item.pin.id) && !moved(item.pin.id));
  if (!still.length) return Promise.resolve();
  for (const { pin } of still) {
    CONFIRMING.add(pin.id);
    CONFIRMING_PIN.set(pin.id, REVIEW_ALL.find((listed) => listed.id === pin.id) || pin);
    if (REVIEW_PICK) REVIEW_PICK.delete(pin.id);
  }
  setReviewAll(REVIEW_ALL.filter((pin) => !CONFIRMING.has(pin.id)));
  drawPins();
  marks();
  return sendConfirms(still);
}

// A box's change (a click on it or its label, Space on it) ticks or clears it.
function tickChangedBox(event: Event) {
  const box = event.target;
  if (box instanceof HTMLInputElement && box.type === 'checkbox' && box.closest('#sec-review')) tickResultBox(box);
}
document.addEventListener('change', tickChangedBox);
export { confirmTicked, setReviewPicking, goToReviewCard };
