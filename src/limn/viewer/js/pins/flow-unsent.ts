// Says which replies an earlier page of this browser could not send, and gives them back (docs/handbook/viewer.md
// §스레드와 검토).
import { DROPPED, findAnyPin } from '../app/state.ts';
import { pdoc } from '../documents/state.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { copyText } from '../platform/api.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { lineNote } from '../platform/notices.ts';
import { NOTICE_DOT, NOTICE_KIND } from '../platform/tables.ts';
import { loadServerPins, serverPinsCurrent } from './flow-list.ts';
import { openPinFromLink } from './flow-notification.ts';
import { openReply, unsentSource } from './flow-reply.ts';
import { forgetReply, replyArrived, unsentReplies, writerLogin, type UnsentReply } from './state-unsent.ts';
const UNSENT_CHECK_MS = 5000;

/** Look at the replies `keys` names, those kept when the page opened unless given, until each is known to have arrived
 * (then it is forgotten) or not (then it is said, once). Nothing is judged from a list this browser had stored, nor
 * while the page that sent it may still get its answer. */
async function offerUnsentReplies(keys = [...unsentReplies().keys()]) {
  const kept = unsentReplies(),
    mine = keys.filter((key) => kept.get(key)?.by === writerLogin());
  if (!mine.length) return;
  const due = mine.filter((key) => (kept.get(key)?.free || 0) <= Date.now());
  const answered = !offlineNow() && (due.length ? await loadServerPins() : serverPinsCurrent());
  const later = mine.filter((key) => {
    const reply = kept.get(key);
    if (!reply || !unsentReplies().has(key)) return false;
    if (!answered) return true;
    if (replyArrived(reply)) {
      forgetReply(key);
      return false;
    }
    if (!due.includes(key)) return true;
    offerReply(key, reply);
    return false;
  });
  if (later.length) setTimeout(() => void offerUnsentReplies(later), UNSENT_CHECK_MS);
}
/** Say that a reply was not sent: [답글 열기] opens it in its pin's box, and a pin that is gone leaves [복사]. */
function offerReply(key: string, reply: UnsentReply) {
  const { id, text } = reply,
    pin = findAnyPin(id);
  const options = { dot: NOTICE_DOT.SIDE, literal: true, source: unsentSource(id), digest: false };
  if (!pin) {
    const words = DROPPED.some((dropped) => dropped.id === id)
      ? '보내지 못한 답글이 있습니다 — #{id} 핀은 휴지통에 있습니다'
      : '보내지 못한 답글이 있습니다 — #{id} 핀은 지워졌습니다';
    const copy = async () => {
      if (await copyText(text)) forgetReply(key);
    };
    lineNote(translateTemplate(words, { id }), NOTICE_KIND.ERR, { label: '글 복사', fn: () => void copy() }, options);
    return;
  }
  const open = async () => {
    await openPinFromLink(pdoc(pin), id);
    openReply(id);
  };
  lineNote(
    translateTemplate('보내지 못한 답글이 있습니다 — #{id}', { id }),
    NOTICE_KIND.ERR,
    { label: '답글 열기', fn: () => void open() },
    options,
  );
}
export { offerUnsentReplies };
