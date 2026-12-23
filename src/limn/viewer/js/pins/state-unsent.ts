// Replies on their way, kept in this browser until the server answers (docs/handbook/viewer.md §스레드와 검토). A reply
// goes out behind an undo, and the page that sent it may be closed, or may get no answer, before anyone learns whether
// it arrived. Its text stays in localStorage meanwhile, so that a page opened later can say what was not sent and give
// it back. Only the browser it was written in has it, and only the login that wrote it is shown it.
import { META, findAnyPin } from '../app/state.ts';
import { API_WAIT } from '../platform/api.ts';
import { NOTICE_HOLD_MAX, NOTICE_MS } from '../platform/notices.ts';
import { isRecord } from '../platform/tables.ts';
const UNSENT_KEY = 'limnUnsentReplies';
// Past this an unsent reply is no longer offered and goes.
const UNSENT_DAYS = 30;
/** One reply as it was sent: its pin, text, chosen recipients and pressed state toggle, the writer's login, the last
 * thread entry its page knew (a later one of the writer's with the same text is this reply), when it was sent, and from
 * when another page may take it up - until then the page that sends it still answers for it. */
interface UnsentReply {
  readonly id: number;
  readonly text: string;
  readonly mentions: readonly string[];
  readonly flip: boolean;
  readonly by: string;
  readonly seen: number;
  readonly at: number;
  readonly free: number;
}
// The replies this page sent and has not had answered, by key: leaving the page frees them.
const SENDING: Set<string> = new Set();

/** The stored value as an unsent reply, or null for anything else. */
function unsentReply(stored: unknown): UnsentReply | null {
  if (!isRecord(stored)) return null;
  const { id, text, mentions, flip, by, seen, at, free } = stored;
  if (typeof id !== 'number' || typeof text !== 'string' || !text || typeof by !== 'string') return null;
  if (typeof seen !== 'number' || typeof at !== 'number' || typeof free !== 'number') return null;
  const logins = Array.isArray(mentions) ? mentions.filter((login): login is string => typeof login === 'string') : [];
  return { id, text, mentions: logins, flip: flip === true, by, seen, at, free };
}
/** Every reply kept in this browser, by key. A browser that refuses storage keeps none. */
function unsentReplies(): Map<string, UnsentReply> {
  const replies = new Map<string, UnsentReply>();
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(UNSENT_KEY) || '{}');
    for (const [key, value] of Object.entries(isRecord(stored) ? stored : {})) {
      const reply = unsentReply(value);
      if (reply && Date.now() - reply.at < UNSENT_DAYS * 86400000) replies.set(key, reply);
    }
  } catch (error) {}
  return replies;
}
/** Read the store, change it and write it back; another tab's replies stay as they are. */
function changeUnsent(change: (replies: Map<string, UnsentReply>) => void) {
  const replies = unsentReplies();
  change(replies);
  try {
    if (replies.size) localStorage.setItem(UNSENT_KEY, JSON.stringify(Object.fromEntries(replies)));
    else localStorage.removeItem(UNSENT_KEY);
  } catch (error) {}
}
/** The login the server records this person's replies under, or '' before the first meta. */
function writerLogin() {
  return META?.me?.login || '';
}
/** Keep a reply that is about to be sent and answer its key. This page answers for it until it is answered, or until
 * its undo, its request and a margin are over whatever became of the page. */
function keepReply(reply: Pick<UnsentReply, 'id' | 'text' | 'mentions' | 'flip'>): string {
  const at = Date.now(),
    key = at.toString(36) + '-' + Math.random().toString(36).slice(2, 10),
    thread = findAnyPin(reply.id)?.thread || [];
  const seen = thread.reduce((last, entry) => Math.max(last, entry.id), 0);
  SENDING.add(key);
  changeUnsent((replies) =>
    replies.set(key, {
      ...reply,
      by: writerLogin(),
      seen,
      at,
      free: at + NOTICE_MS + NOTICE_HOLD_MAX + 2 * API_WAIT.SAVE,
    }),
  );
  return key;
}
/** The reply arrived, was taken back or was emptied by its writer: nothing of it is kept. */
function forgetReply(key: string | undefined) {
  if (!key) return;
  SENDING.delete(key);
  changeUnsent((replies) => replies.delete(key));
}
/** The reply was not sent and waits for its writer, with the text it has in the box now when that is given. */
function releaseReply(key: string | undefined, now?: Pick<UnsentReply, 'text' | 'mentions' | 'flip'>) {
  if (!key) return;
  SENDING.delete(key);
  changeUnsent((replies) => {
    const reply = replies.get(key);
    if (reply) replies.set(key, { ...reply, ...now, free: Math.min(reply.free, Date.now()) });
  });
}
/** This person's reply that no page is sending any more, by key, or null. */
function strandedReply(key: string): UnsentReply | null {
  const reply = unsentReplies().get(key);
  return reply && reply.by === writerLogin() && reply.free <= Date.now() ? reply : null;
}
/** The oldest stranded reply of a pin with its key, or null. */
function strandedOn(id: number): { key: string; reply: UnsentReply } | null {
  for (const key of unsentReplies().keys()) {
    const reply = strandedReply(key);
    if (reply?.id === id && !replyArrived(reply)) return { key, reply };
  }
  return null;
}
/** A text as the server stores it: trimmed, without control characters other than line breaks and tabs. */
function storedText(text: string) {
  return Array.from(text)
    .filter(
      (character) => character === '\n' || character === '\t' || !/\p{Cc}/u.test(character) || character >= '\u0080',
    )
    .join('')
    .trim();
}
/** Whether the pin's thread, as last read, has this reply: an entry of the writer's with its text, later than the last
 * one its page knew. */
function replyArrived(reply: UnsentReply): boolean {
  return (findAnyPin(reply.id)?.thread || []).some(
    (entry) =>
      entry.id > reply.seen && entry.by.login === reply.by && storedText(entry.text || '') === storedText(reply.text),
  );
}
// A page that is closed or left sends what waits (flushDeferred) and hears no answer: once its requests can only have
// ended, another page may ask whether they arrived.
window.addEventListener('pagehide', () => {
  if (!SENDING.size) return;
  const free = Date.now() + API_WAIT.SAVE;
  changeUnsent((replies) =>
    SENDING.forEach((key) => {
      const reply = replies.get(key);
      if (reply) replies.set(key, { ...reply, free: Math.min(reply.free, free) });
    }),
  );
});
export { forgetReply, keepReply, releaseReply, replyArrived, strandedOn, unsentReplies, writerLogin };
export type { UnsentReply };
