// ------------------------------------------------ Reply input field (docs/handbook/viewer.md §스레드와 검토)
// Only one input field is ever open. Its DOM is held on REPLY.el, and when drawPins() redraws cards, it's re-inserted
// into .reply-slot - so the 5-second auto-sync redrawing the list never loses the draft text or cursor (focus is
// restored too). There is one [답글] for every state: on a closed pin (awaiting review or done) the server decides
// whether the reply reopens it (reopens_on_reply), and the line under the box (.r-outcome) previews that decision with
// the same rule (replyReopens) - [상태 유지] (REPLY.flip with REPLY.toggle 'keep') overrides it with reopen:false.
// Sending is deferred behind an undo in the card, where the box was (deferredNote). From [보내기] until the server has
// answered, this browser keeps the reply (state-unsent.ts): a page closed meanwhile loses nothing, and the next one
// says what was not sent (flow-unsent.ts).
import {
  OPEN_CARDS,
  REPLY,
  setReplyFlip,
  setReplyKept,
  REPLY_DRAFT,
  REPLY_VISITS,
  SIDE_OPEN,
  setReply,
  findAnyPin,
} from '../app/state.ts';
import {
  replyReopens,
  replyMentioned,
  createReplyBox,
  renderReplyOutcome,
  replyNote,
  parkReply,
} from './view-reply.ts';
import { findElement } from '../platform/dom.ts';
import { errText, translateTemplate, translate } from '../platform/i18n.ts';
import { API_OUT, API_WAIT, api, isApiError } from '../platform/api.ts';
import { bannerNote, deferred, deferredNote, lineNote, sourceOk } from '../platform/notices.ts';
import { setSide } from '../layout/flow.ts';
import { drawPins, loadPins, loadServerPins } from './flow-list.ts';
import { mentionHints, mentionPreview } from '../composer/input-mentions.ts';
import { NOTICE_DOT, NOTICE_HOST, NOTICE_KIND, NOTICE_LIFE, NOTICE_PLACE } from '../platform/tables.ts';
import { PIN_STATE } from '../app/rules-tables.ts';
import { pinState } from '../app/rules-pins.ts';
import { isHuman } from '../app/state-people.ts';
import { viewerBlocked } from '../documents/state.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { autoGrow } from '../composer/view-text.ts';
import { markMine } from './state.ts';
import { forgetReply, keepReply, releaseReply, replyArrived, strandedOn, unsentReplies } from './state-unsent.ts';
// The answer to a reply (POST /api/pins/{id}/reply): whether the pin was found, whether the reply reopened it, and its state.
interface ReplyAnswer {
  ok?: boolean;
  reopened?: boolean;
  state?: string | null;
}
// After the deferred send: a note only when the server's decision differs from the preview (the pin changed state while
// the undo was up, e.g. someone else's reply reopened it first). Worded from the response, not from the guess.
function replyServerNote(id: number, predicted: boolean, data: ReplyAnswer | null | undefined) {
  if (!data || !data.ok || !!data.reopened === !!predicted) return null;
  if (data.reopened) return translateTemplate('#{id} 은 그사이 닫혀서 이 답글이 다시 열었습니다', { id });
  return data.state === PIN_STATE.OPEN
    ? translateTemplate('#{id} 은 그사이 이미 열려 있어 답글로만 남았습니다', { id })
    : translateTemplate('#{id} 은 다시 열리지 않고 답글로만 남았습니다', { id });
}
const NOT_SENT = '보내지 못했습니다 — 글은 그대로 두었습니다. 연결을 확인하고 다시 보내세요';
// How long a send that got no answer waits for the pin's thread to say whether it arrived, before it is called unsent.
const ARRIVAL_WAIT_MS = 3000;
/** The notice source of a pin's unsent reply: opening its box answers the message (flow-unsent.ts). */
function unsentSource(id: number) {
  return 'unsent:' + id;
}
/**
 * Focus the existing box, or open one with copied draft hints and a reset override. Without a draft it opens with a
 * reply of this pin that an earlier page could not send, its override, and the line that says so.
 * A badge can host it on the manuscript without opening a folded sheet.
 */
function openReply(id: number, host?: HTMLElement) {
  if (REPLY && REPLY.id === id) {
    const field = replyNote(REPLY);
    if (field) field.focus();
    return;
  }
  if (REPLY) parkReply();
  const pin = findAnyPin(id);
  REPLY_VISITS.set(id, (REPLY_VISITS.get(id) || 0) + 1);
  sourceOk(unsentSource(id));
  const parked = REPLY_DRAFT.get('reply:' + id),
    stranded = parked ? null : strandedOn(id),
    draft = parked || stranded?.reply;
  const replyBox: ReplyBox = {
    id,
    flip: !!stranded?.reply.flip,
    toggle: null,
    el: createReplyBox(pin),
    kept: parked ? parked.kept : stranded?.key,
  };
  setReply(replyBox);
  host?.append(replyBox.el);
  OPEN_CARDS.add(id);
  if (!host) setSide(true);
  drawPins();
  const field = replyNote(replyBox);
  field.value = draft ? draft.text : '';
  field._mentions = new Set(draft ? draft.mentions : []);
  autoGrow(field);
  mentionPreview(field);
  renderReplyOutcome();
  if (stranded) replyError(replyBox, translate(NOT_SENT));
  field.focus();
  replyBox.el.scrollIntoView({ block: 'nearest' });
}
/** Show `message` on the box's error line, or clear the line; answers the line. */
function replyError(replyBox: ReplyBox, message: string | null) {
  const line = findElement(replyBox.el, '.r-err', HTMLElement);
  line.textContent = message || '';
  line.hidden = !message;
  return line;
}
// Close the reply field at the user's request and redraw the list with the draft parked.
function closeReply() {
  if (!REPLY) return;
  parkReply();
  drawPins();
}
/** Whether the kept reply `key` is in its pin's thread after all: then nothing of it is kept, a box or draft that still
 * has its text unchanged goes, and the status line says it arrived. */
function settleArrived(key: string | undefined): boolean {
  const reply = key ? unsentReplies().get(key) : undefined;
  if (!key || !reply || !replyArrived(reply)) return false;
  forgetReply(key);
  const id = reply.id,
    draft = REPLY_DRAFT.get('reply:' + id);
  if (REPLY?.kept === key) {
    if (replyNote(REPLY).value.trim() === reply.text) {
      REPLY_DRAFT.delete('reply:' + id);
      setReply(null);
      drawPins();
    } else setReplyKept(REPLY, undefined);
  } else if (draft?.kept === key) {
    if (draft.text.trim() === reply.text) REPLY_DRAFT.delete('reply:' + id);
    else REPLY_DRAFT.set('reply:' + id, { text: draft.text, mentions: draft.mentions });
  }
  sourceOk(unsentSource(id));
  lineNote(translateTemplate('#{id} 답글은 전해졌습니다', { id }), NOTICE_KIND.OK, null, {
    life: NOTICE_LIFE.TIMER,
    literal: true,
  });
  return true;
}
/** Defer a nonblank reply; recover its input only before a newer visit, reporting a late failure on the status line. */
function sendReply() {
  const replyBox = REPLY;
  if (!replyBox || viewerBlocked()) return;
  const field = replyNote(replyBox),
    text = field.value.trim();
  if (!text) {
    replyError(replyBox, translate('답글이 비어 있습니다'));
    field.focus();
    return;
  }
  // Sent once already, unanswered, and in the thread since: the same words are not said twice.
  const before = replyBox.kept;
  if (before && unsentReplies().get(before)?.text === text && settleArrived(before)) return;
  const id = replyBox.id,
    visit = REPLY_VISITS.get(id),
    pin = findAnyPin(id),
    body: { text: string; mentions?: ReturnType<typeof mentionHints>; reopen?: boolean } = { text },
    hints = mentionHints(field),
    flip = !!replyBox.flip;
  if (hints.length) body.mentions = hints;
  if (flip && pin && pinState(pin) !== PIN_STATE.OPEN && replyBox.toggle) body.reopen = replyBox.toggle === 'reopen';
  const reopens = !!pin && replyReopens(pin, isHuman(), replyMentioned(field), body.reopen);
  // Back into the box - after [되돌리기], or with an inline error when sending failed, so the draft is visibly kept.
  // That error line (an alert) is the one place a failed send is said; with the box off screen (the panel closed) the
  // status line says it instead (rule 1).
  const back = (err: string | null) => {
    if (err || before) releaseReply(kept);
    else forgetReply(kept);
    if (REPLY_VISITS.get(id) !== visit) {
      if (err)
        lineNote(translate('보내지 못했습니다') + ' — #' + id, NOTICE_KIND.ERR, null, {
          dot: NOTICE_DOT.SIDE,
          literal: true,
        });
      return;
    }
    REPLY_DRAFT.set('reply:' + id, { text, mentions: hints, kept: err || before ? kept : undefined });
    openReply(id);
    const boxErrorLine = REPLY && REPLY.id === id ? replyError(REPLY, err) : null;
    if (REPLY && REPLY.id === id) {
      const field = replyNote(REPLY);
      field._mentions = new Set(hints);
      setReplyFlip(REPLY, flip);
      mentionPreview(field);
      renderReplyOutcome();
    }
    if (err && !(SIDE_OPEN && boxErrorLine && boxErrorLine.getClientRects().length))
      lineNote(err, NOTICE_KIND.ERR, null, { dot: NOTICE_DOT.SIDE, literal: true });
  };
  const anchor = replyBox.el.closest('.mark-review')?.getBoundingClientRect();
  REPLY_DRAFT.delete('reply:' + id);
  setReply(null);
  const kept = keepReply({ id, text, mentions: hints, flip });
  forgetReply(before);
  drawPins(); // the box closes at once; the post waits for its undo
  const section = !pin
    ? 'open'
    : pinState(pin) === PIN_STATE.REVIEW
      ? 'review'
      : pinState(pin) === PIN_STATE.DONE
        ? 'done'
        : 'open';
  const pendingSend = deferred(
    async () => {
      markMine(id);
      try {
        const { data } = await api('POST /api/pins/{id}/reply', {
          id,
          body,
          what: '답글',
          silent: true,
          keepalive: true,
          wait: API_WAIT.SAVE,
        });
        forgetReply(kept);
        if (!data.ok) bannerNote(NOTICE_HOST.LIST, translateTemplate('핀 #{id} 이 없습니다', { id }), NOTICE_KIND.ERR);
        else {
          const note = replyServerNote(id, reopens, data);
          if (note) bannerNote(NOTICE_HOST.LIST, note, NOTICE_KIND.WARN);
        }
      } catch (error) {
        const err = isApiError(error) ? error : null; // silent above: the box's own line says it, once
        if (err && err.status)
          back(translate('보내지 못했습니다') + ' — ' + (errText(err.data) || 'HTTP ' + err.status));
        else {
          // No answer is no refusal: the pin's thread says whether the reply arrived, also when it says so late.
          const listed = loadServerPins();
          const soon = new Promise<boolean>((resolve) => setTimeout(() => resolve(false), ARRIVAL_WAIT_MS));
          if ((await Promise.race([listed, soon])) && settleArrived(kept)) return;
          back(translate(NOT_SENT));
          if (await listed) settleArrived(kept);
          return;
        }
      }
      await loadPins();
    },
    () => back(null),
  );
  const cutOff = API_OUT || offlineNow();
  const note = deferredNote(
    pendingSend,
    anchor ? NOTICE_PLACE.CHIP : NOTICE_PLACE.CARD,
    translateTemplate(
      cutOff
        ? '연결이 끊겨 있습니다 — #{id} 답글을 보내 봅니다'
        : reopens
          ? '핀 #{id} 다시 열어 에이전트에게 보냄'
          : '#{id} 에 답글을 남겼습니다',
      { id },
    ),
    { pin: id, sec: section, anchor, kind: cutOff ? NOTICE_KIND.WARN : NOTICE_KIND.OK },
  );
  // Keyboard users (Ctrl+Enter) land on [되돌리기], so Enter undoes; the reply still goes when its undo does.
  const undoButton = document.querySelector('[data-act="notice-act"][data-n="' + note.n + '"]');
  if (undoButton instanceof HTMLElement) undoButton.focus({ preventScroll: true });
}
export { closeReply, openReply, sendReply, unsentSource };
