// Says which replies an earlier page of this browser could not send, and gives them back (docs/handbook/viewer.md
// §스레드와 검토).
import { REPLY, REPLY_DRAFT } from '../app/state.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { loadServerPins, serverPinsCurrent } from './flow-list.ts';
import { offerReply } from './flow-reply.ts';
import { forgetReply, replyArrived, unsentReplies, writerLogin } from './state-unsent.ts';
const UNSENT_CHECK_MS = 5000;

/** Whether a reply box or draft of this page already has the reply. */
function inHand(key: string) {
  return REPLY?.kept === key || [...REPLY_DRAFT.values()].some((draft) => draft.kept === key);
}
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
    const reply = unsentReplies().get(key);
    if (!reply || inHand(key)) return false;
    if (!answered) return true;
    if (replyArrived(reply)) {
      forgetReply(key);
      return false;
    }
    if (!due.includes(key)) return true;
    offerReply(key);
    return false;
  });
  if (later.length) setTimeout(() => void offerUnsentReplies(later), UNSENT_CHECK_MS);
}
export { offerUnsentReplies };
