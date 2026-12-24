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
  DOC,
  DROPPED,
  EDITOR,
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
import { API_OUT, API_WAIT, api, copyText, isApiError } from '../platform/api.ts';
import { bannerNote, deferred, deferredNote, lineNote, sourceOk } from '../platform/notices.ts';
import { setSide } from '../layout/flow.ts';
import { afterPins, drawPins, loadPins, loadServerPins, serverPinsCurrent } from './flow-list.ts';
import { openPinFromLink } from './flow-notification.ts';
import { mentionHints, mentionPreview } from '../composer/input-mentions.ts';
import { NOTICE_DOT, NOTICE_HOST, NOTICE_KIND, NOTICE_LIFE, NOTICE_PLACE } from '../platform/tables.ts';
import { PIN_STATE } from '../app/rules-tables.ts';
import { pinState } from '../app/rules-pins.ts';
import { isHuman } from '../app/state-people.ts';
import { isViewer, pdoc, viewerBlocked } from '../documents/state.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { autoGrow } from '../composer/view-text.ts';
import { markMine } from './state.ts';
import {
  WAITING_REPLIES,
  forgetReply,
  holdReply,
  keepReply,
  keptReply,
  releaseReply,
  replyArrived,
  sentBefore,
  settledReplies,
  storedText,
  strandedOn,
  unsentReplies,
  type UnsentReply,
  type WaitingReply,
} from './state-unsent.ts';
// The answer to a reply (POST /api/pins/{id}/reply): whether the pin was found, the pin with the reply, whether the reply
// reopened it, and its state.
interface ReplyAnswer {
  ok?: boolean;
  pin?: Pin | null;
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
/** The notice source of the unsent reply `key`: the box that has the reply, or its arrival, answers the message. */
function unsentSource(key: string) {
  return 'unsent:' + key;
}
/** Put a reply that an earlier page could not send in its pin's open box, with its override. The line says it was not
 * sent only where the server's own list shows it: a stored list cannot tell. */
function giveBack(replyBox: ReplyBox, stranded: { key: string; reply: UnsentReply }) {
  const field = replyNote(replyBox),
    { key, reply } = stranded;
  holdReply(key, reply);
  setReplyKept(replyBox, key);
  setReplyFlip(replyBox, reply.flip);
  field.value = reply.text;
  field._mentions = new Set(reply.mentions);
  autoGrow(field);
  mentionPreview(field);
  renderReplyOutcome();
  if (serverPinsCurrent() && !offlineNow()) replyError(replyBox, translate(NOT_SENT));
  sourceOk(unsentSource(key));
}
/**
 * Focus the existing box, or open one with copied draft hints and a reset override. One without a draft or words of its
 * own takes a reply of this pin that an earlier page could not send (giveBack): the one `asked` for, else the oldest.
 * A badge can host it on the manuscript without opening a folded sheet.
 */
function openReply(id: number, host?: HTMLElement, asked?: string) {
  if (REPLY && REPLY.id === id) {
    const field = replyNote(REPLY),
      stranded = REPLY.kept || field.value.trim() ? null : strandedOn(id, asked);
    if (stranded) giveBack(REPLY, stranded);
    field.focus();
    return;
  }
  if (REPLY) parkReply();
  const pin = findAnyPin(id);
  REPLY_VISITS.set(id, (REPLY_VISITS.get(id) || 0) + 1);
  const draft = REPLY_DRAFT.get('reply:' + id),
    stranded = draft ? null : strandedOn(id, asked);
  const replyBox: ReplyBox = { id, flip: false, toggle: null, el: createReplyBox(pin), kept: draft?.kept };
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
  if (stranded) giveBack(replyBox, stranded);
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
/** Whether the reply `key` is in its pin's thread after all: then nothing of it is kept, a box or draft that still says
 * the same goes, one with other words is a draft like any other, and the status line says that the reply arrived. */
function settleArrived(key: string | undefined): boolean {
  const reply = keptReply(key);
  if (!key || !reply || !replyArrived(reply)) return false;
  forgetReply(key);
  const id = reply.id,
    sent = storedText(reply.text),
    draft = REPLY_DRAFT.get('reply:' + id);
  if (REPLY?.kept === key) {
    if (storedText(replyNote(REPLY).value) === sent) {
      REPLY_DRAFT.delete('reply:' + id);
      setReply(null);
      drawPins();
    } else {
      setReplyKept(REPLY, undefined);
      replyError(REPLY, null);
    }
  } else if (draft?.kept === key) {
    if (storedText(draft.text) === sent) REPLY_DRAFT.delete('reply:' + id);
    else REPLY_DRAFT.set('reply:' + id, { text: draft.text, mentions: draft.mentions });
  }
  sourceOk(unsentSource(key));
  lineNote(translateTemplate('#{id} 답글은 전해졌습니다', { id }), NOTICE_KIND.OK, null, {
    life: NOTICE_LIFE.TIMER,
    literal: true,
  });
  return true;
}
// A reply called unsent may still be handled, or be in a list that comes late: every list is asked about it.
afterPins(() => settledReplies().forEach(settleArrived));
/** Read the server's list, but wait for it no longer than ARRIVAL_WAIT_MS. */
async function listSoon() {
  const soon = new Promise<boolean>((resolve) => setTimeout(() => resolve(false), ARRIVAL_WAIT_MS));
  await Promise.race([loadServerPins(), soon]);
}
/** Say that the kept reply `key` was not sent: [답글 열기] opens it in its pin's box. Where no reply can be sent - the pin
 * is gone, or this account may only look - [글 복사] copies the text and lets the reply go. */
function offerReply(key: string) {
  const reply = unsentReplies().get(key) || keptReply(key);
  if (!reply) return;
  const { id, text } = reply,
    pin = findAnyPin(id);
  holdReply(key, reply);
  const copy = async () => {
    if (await copyText(text)) forgetReply(key);
    else offerReply(key);
  };
  const open = async () => {
    if (pin) await openPinFromLink(pdoc(pin), id);
    if (!keptReply(key)) return; // it arrived meanwhile, and the line said so
    if (pin && DOC === pdoc(pin) && findAnyPin(id)) openReply(id, undefined, key);
    // The box has words of its own, or could not be opened: the message stays until the reply is given back.
    if (REPLY?.kept !== key && unsentReplies().has(key)) offerReply(key);
  };
  const words = pin
    ? '보내지 못한 답글이 있습니다 — #{id}'
    : DROPPED.some((dropped) => dropped.id === id)
      ? '보내지 못한 답글이 있습니다 — #{id} 핀은 휴지통에 있습니다'
      : '보내지 못한 답글이 있습니다 — #{id} 핀은 지워졌습니다';
  lineNote(
    translateTemplate(words, { id }),
    NOTICE_KIND.ERR,
    pin && !isViewer() ? { label: '답글 열기', fn: () => void open() } : { label: '글 복사', fn: () => void copy() },
    { dot: NOTICE_DOT.SIDE, literal: true, source: unsentSource(key), digest: false },
  );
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
  const before = replyBox.kept,
    again = sentBefore(before, text); // the same words were sent once already, unanswered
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
  // A pin that is gone has no box to go back to: the text is offered to copy.
  const back = (err: string | null) => {
    const gone = !findAnyPin(id);
    if (err || before || gone) releaseReply(kept);
    else forgetReply(kept);
    if (gone) return offerReply(kept);
    if (REPLY_VISITS.get(id) !== visit) {
      if (err)
        lineNote(translate('보내지 못했습니다') + ' — #' + id, NOTICE_KIND.ERR, null, {
          dot: NOTICE_DOT.SIDE,
          literal: true,
          source: unsentSource(kept),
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
      lineNote(err, NOTICE_KIND.ERR, null, { dot: NOTICE_DOT.SIDE, literal: true, source: unsentSource(kept) });
  };
  const anchor = replyBox.el.closest('.mark-review')?.getBoundingClientRect();
  REPLY_DRAFT.delete('reply:' + id);
  setReply(null);
  const kept = keepReply({ id, text, mentions: hints, flip }, before);
  forgetReply(before);
  if (before) sourceOk(unsentSource(before));
  drawPins(); // the box closes at once; the post waits for its undo
  const section = !pin
    ? 'open'
    : pinState(pin) === PIN_STATE.REVIEW
      ? 'review'
      : pinState(pin) === PIN_STATE.DONE
        ? 'done'
        : 'open';
  // What this person does next to the pin waits for the reply (sendWaitingReplies): until its answer, or its end.
  let answered: (revision: number | null) => void = () => undefined;
  const waitingReply: WaitingReply = {
    id,
    send: () => pendingSend.run(),
    sent: new Promise((resolve) => (answered = resolve)),
  };
  const ended = () => {
    answered(null);
    WAITING_REPLIES.delete(waitingReply);
  };
  const deliver = async () => {
    markMine(id);
    let answer: ReplyAnswer | null = null;
    try {
      answer = (
        await api('POST /api/pins/{id}/reply', {
          id,
          body,
          what: '답글',
          silent: true,
          keepalive: true,
          wait: API_WAIT.SAVE,
        })
      ).data; // null where the answer was cut off
    } catch (error) {
      const err = isApiError(error) ? error : null; // silent above: the box's own line says it, once
      if (err && err.status) {
        back(translate('보내지 못했습니다') + ' — ' + (errText(err.data) || 'HTTP ' + err.status));
        await loadPins();
        return;
      }
    }
    if (!answer) {
      // No answer is no refusal: the pin's thread says whether the reply arrived, also when it says so late.
      await listSoon();
      if (!settleArrived(kept)) back(translate(NOT_SENT));
      return;
    }
    if (answer.ok) forgetReply(kept);
    else releaseReply(kept);
    const revision = answer.pin?.rev ?? null,
      editing = EDITOR.current;
    answered(revision);
    // The reply alone raised the revision: an edit card that is open on the pin is not out of date by it.
    if (editing?.id === id && editing.base_rev === (revision ?? 0) - 1) editing.base_rev++;
    const note = replyServerNote(id, reopens, answer);
    if (note) bannerNote(NOTICE_HOST.LIST, note, NOTICE_KIND.WARN);
    await loadPins();
    if (!answer.ok) offerReply(kept); // the pin is gone: its reply is not
  };
  const post = () => deliver().finally(ended);
  const pendingSend = deferred(
    (leaving) => {
      if (!again || leaving) return void post();
      // The same words are not said twice: the server's list says first whether they arrived, and without it they are not
      // sent. Only a page that is left meanwhile sends the reply without it, at once.
      let sent = false;
      const waiting = deferred(
        (left) => {
          if (!left) return;
          sent = true;
          void post();
        },
        () => undefined,
      );
      void loadServerPins().then((listed) => {
        if (sent) return; // the post answers for the reply
        waiting.cancel();
        const arrived = settleArrived(kept);
        if (!arrived && listed) return void post();
        ended();
        if (!arrived) back(translate(NOT_SENT));
      });
    },
    () => {
      ended();
      back(null);
    },
  );
  WAITING_REPLIES.add(waitingReply);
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
export { closeReply, offerReply, openReply, sendReply };
