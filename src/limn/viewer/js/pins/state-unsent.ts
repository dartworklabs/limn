// Replies on their way, kept in this browser until the server answers (docs/handbook/viewer.md §스레드와 검토). A reply
// goes out behind an undo, and the page that sent it may be closed, or may get no answer, before anyone learns whether
// it arrived. Its text stays in localStorage meanwhile, so that a page opened later can say what was not sent and give
// it back. Only the browser it was written in has it, and only the login that wrote it is shown it.
import { own } from '../platform/base.ts';
import { DROPPED, META, findAnyPin } from '../app/state.ts';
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
// The replies this page sent or gave back, by key and as they were sent. A later list is held against these, so that a
// reply is recognised whatever became of its stored copy: another tab sent or dropped it, or the browser refuses storage.
const KNOWN: Map<string, UnsentReply> = new Map();

/** A reply to pin `id` between [보내기] and the end of its sending. `send` ends its undo and sends it at once. `sent`
 * gives the pin's revision after the reply, or null where the server did not say that it took it. */
interface WaitingReply {
  readonly id: number;
  readonly send: () => void;
  readonly sent: Promise<number | null>;
}
// In the order in which they were written.
const WAITING_REPLIES: Set<WaitingReply> = new Set();
/**
 * Send the replies to pin `id` that wait behind their undo, and wait for each one that is on its way: what this person
 * does to the pin next comes after what they wrote. Answers the revision that `seen` has become by these replies. A
 * change by someone else is not counted, so that a write based on the answer is still refused for it.
 */
async function sendWaitingReplies(id: number, seen: number): Promise<number> {
  let revision = seen;
  for (const reply of Array.from(WAITING_REPLIES).filter((waiting) => waiting.id === id)) {
    reply.send();
    if ((await reply.sent) === revision + 1) revision++;
  }
  return revision;
}
/** The stored value as an unsent reply, or null for anything else. */
function unsentReply(stored: unknown): UnsentReply | null {
  if (!isRecord(stored)) return null;
  const { id, text, mentions, flip, by, seen, at, free } = stored;
  if (typeof id !== 'number' || typeof text !== 'string' || !text || typeof by !== 'string') return null;
  if (typeof seen !== 'number' || typeof at !== 'number' || typeof free !== 'number') return null;
  const logins = Array.isArray(mentions) ? mentions.filter((login): login is string => typeof login === 'string') : [];
  return { id, text, mentions: logins, flip: flip === true, by, seen, at, free };
}
// The replies in place of the stored ones, once this browser refused to store them: they last as long as the page.
let UNSTORED: ReadonlyMap<string, UnsentReply> | null = null;
/** Every reply kept in this browser, by key; one that refuses storage keeps those of this page. */
function unsentReplies(): Map<string, UnsentReply> {
  if (UNSTORED) return new Map(UNSTORED);
  const replies = new Map<string, UnsentReply>();
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(own(UNSENT_KEY)) || '{}');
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
    if (replies.size) localStorage.setItem(own(UNSENT_KEY), JSON.stringify(Object.fromEntries(replies)));
    else localStorage.removeItem(own(UNSENT_KEY));
    UNSTORED = null;
  } catch (error) {
    UNSTORED = replies;
  }
}
/** The login the server records this person's replies under, or '' before the first meta. */
function writerLogin() {
  return META?.me?.login || '';
}
/** Keep a reply that is about to be sent and answer its key. This page answers for it until it is answered, or until
 * its undo, its request and a margin are over whatever became of the page. `before` is the key of the reply it is sent
 * again for: with the same words, an entry later than what that one's page knew is this reply too. */
function keepReply(reply: Pick<UnsentReply, 'id' | 'text' | 'mentions' | 'flip'>, before?: string): string {
  const at = Date.now(),
    key = at.toString(36) + '-' + Math.random().toString(36).slice(2, 10),
    thread = findAnyPin(reply.id)?.thread || [],
    earlier = sentBefore(before, reply.text) ? keptReply(before) : null;
  const kept: UnsentReply = {
    ...reply,
    by: writerLogin(),
    seen: earlier ? earlier.seen : thread.reduce((last, entry) => Math.max(last, entry.id), 0),
    at,
    free: at + NOTICE_MS + NOTICE_HOLD_MAX + 2 * API_WAIT.SAVE,
  };
  SENDING.add(key);
  KNOWN.set(key, kept);
  changeUnsent((replies) => replies.set(key, kept));
  return key;
}
/** The reply arrived, was taken back or was emptied by its writer: nothing of it is kept. */
function forgetReply(key: string | undefined) {
  if (!key) return;
  SENDING.delete(key);
  KNOWN.delete(key);
  changeUnsent((replies) => replies.delete(key));
}
/** The reply `key` as this page knows it was sent, else as it is stored, or null. */
function keptReply(key: string | undefined): UnsentReply | null {
  return (key && (KNOWN.get(key) || unsentReplies().get(key))) || null;
}
/** Take up a stored reply: this page now watches for it in the pin's thread (settledReplies). */
function holdReply(key: string, reply: UnsentReply) {
  KNOWN.set(key, reply);
}
/** Whether `text` says what the reply `key` said when it was sent. */
function sentBefore(key: string | undefined, text: string): boolean {
  const reply = keptReply(key);
  return !!reply && storedText(reply.text) === storedText(text);
}
/** This person's replies that this page called unsent and that are in their pins' threads after all, by key. */
function settledReplies(): string[] {
  return [...KNOWN]
    .filter(([key, reply]) => !SENDING.has(key) && reply.by === writerLogin() && replyArrived(reply))
    .map(([key]) => key);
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
/** The stranded reply `asked` of a pin, else its oldest one, with its key, or null. */
function strandedOn(id: number, asked?: string): { key: string; reply: UnsentReply } | null {
  const keys = [...unsentReplies().keys()];
  for (const key of asked ? [asked, ...keys] : keys) {
    const reply = strandedReply(key);
    if (reply?.id === id && !replyArrived(reply)) return { key, reply };
  }
  return null;
}
/** A text as the server stores it (parse_thread_text): trimmed, without control characters other than line breaks and
 * tabs. */
function storedText(text: string) {
  return Array.from(text)
    .filter((character) => character === '\n' || character === '\t' || !/\p{Cc}/u.test(character))
    .join('')
    .trim();
}
/** Whether the pin's thread, as last read, has this reply: an entry of the writer's with its text, later than the last
 * one its page knew. A pin in the Trash still has its thread. */
function replyArrived(reply: UnsentReply): boolean {
  const pin = findAnyPin(reply.id) || DROPPED.find((dropped) => dropped.id === reply.id);
  return (pin?.thread || []).some(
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
export {
  WAITING_REPLIES,
  forgetReply,
  holdReply,
  keepReply,
  keptReply,
  releaseReply,
  replyArrived,
  sendWaitingReplies,
  sentBefore,
  settledReplies,
  storedText,
  strandedOn,
  unsentReplies,
  writerLogin,
};
export type { UnsentReply, WaitingReply };
