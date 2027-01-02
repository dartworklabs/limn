// ----------------------------------------------- The composer draft, kept per tab (docs/handbook/viewer.md §패널 정리)
// A draft - the composer's selection, box, note, kind, assignee and suggested edit, or a note waiting for the next pick
// - is written to sessionStorage on every edit (debounced 300ms, flushed when the page hides) under draftKey(label,
// document), so leaving the page - a reload, the back gesture past the sheet - never loses it, and this tab's next boot
// restores it (restoreDraft). Saving clears it; a discard clears it once its undo window is over (DRAFT.holds has that
// document's undo). Only this tab sees it. The tab owns the debounce timer and the active document's draft key; a
// discard's undo holds its own document's key. A draft the storage refuses (it is full, or the browser blocks it) is
// kept in this page instead (UNSTORED): another document and back never loses it, only leaving the page does, which asks
// first.
import { own } from '../platform/base.ts';
import { DOC, KIND_NEW, META, COMPOSE } from '../app/state.ts';
import { NOTICES, endTopic } from '../platform/notices.ts';
import { NOTICE_TOPIC, isRecord } from '../platform/tables.ts';
import { ASSIGN_NEW } from './state-assignee.ts';
import { $ } from '../platform/dom.ts';
import { SUGGEST_DRAFT, suggestCopy } from './state-suggest.ts';
// A discarded draft kept until its undo note leaves: the note, the stored draft's key and the bytes it held.
interface HeldDraft {
  note: Notice;
  key: string | null;
  value: string | null;
}
interface DraftState {
  timer: ReturnType<typeof setTimeout> | 0;
  ready: boolean;
  parked: boolean;
  holds: Map<string | null, HeldDraft>;
  key: string | null;
  origin: { key: string | null; value: string | null; current: ComposerSelection | null } | null;
}
const DRAFT: DraftState = {
  timer: 0,
  ready: false,
  parked: false,
  holds: new Map(),
  key: null,
  origin: null,
};
// The drafts sessionStorage refused, by key: newer than what it may still hold under that key.
const UNSTORED = new Map<string, string>();
// The draft kept under key as it was written, or null.
function readDraft(key: string): string | null {
  const unstored = UNSTORED.get(key);
  if (unstored !== undefined) return unstored;
  try {
    return sessionStorage.getItem(own(key));
  } catch (error) {
    return null;
  }
}
// Keeps value under key. An earlier version the storage took stays there when it refuses this one: a reload then
// brings back that much.
function writeDraft(key: string, value: string) {
  try {
    sessionStorage.setItem(own(key), value);
    UNSTORED.delete(key);
  } catch (error) {
    UNSTORED.set(key, value);
  }
}
// Drops the draft kept under key.
function removeDraft(key: string) {
  UNSTORED.delete(key);
  try {
    sessionStorage.removeItem(own(key));
  } catch (error) {}
}
/** What the composer last sent and has no answer to: the request as its save names it, and what tells whether the server
 * took it - a new pin's key and the newest pin before it, or the note and revision an append was written on. */
interface SentDraft {
  readonly request: string;
  readonly idem?: string;
  readonly top?: number;
  readonly note?: string;
  readonly rev?: number;
}
/** The key of what was sent, beside its draft's: this tab's and that document's, as the draft is. */
function sentKey() {
  return (META ? draftKey(META.label, DOC) : 'limnDraft:').replace('limnDraft:', 'limnDraftSent:');
}
/** Note what is about to be sent, so that a page loaded before the answer came does not send it as something new. The
 * draft that comes back with that page is only the words; this says that they may be on the server already. `key` is
 * the sentKey() of the document it was written in: the page may show another one by the time it is dropped. */
function keepSentDraft(key: string, sent: SentDraft) {
  writeDraft(key, JSON.stringify(sent));
}
/** What was sent last from this document's composer, if it is `request`, else null. */
function sentDraft(request: string): SentDraft | null {
  let stored: unknown = null;
  try {
    stored = JSON.parse(readDraft(sentKey()) || 'null');
  } catch (error) {}
  if (!isRecord(stored) || stored.request !== request) return null;
  const { idem, top, note, rev: revision } = stored;
  return {
    request,
    idem: typeof idem === 'string' ? idem : undefined,
    top: typeof top === 'number' ? top : undefined,
    note: typeof note === 'string' ? note : undefined,
    rev: typeof revision === 'number' ? revision : undefined,
  };
}
/** Whether the composer holds the selection a stored draft brought back, and no other. */
function isRestoredDraft() {
  return !!DRAFT.origin && !!COMPOSE.current && DRAFT.origin.current === COMPOSE.current;
}
// Keep a discarded draft until its undo (note, on the status line) leaves, unless a newer draft replaced it first.
function holdDraftUntil(note: Notice) {
  const held = { note, key: DRAFT.key, value: DRAFT.key ? readDraft(DRAFT.key) : null };
  if (held.key) DRAFT.holds.set(held.key, held);
  note.gone = () => {
    if (!held.key || DRAFT.holds.get(held.key) !== held) return;
    DRAFT.holds.delete(held.key);
    if (DRAFT.key === held.key && DRAFT.ready && draftRecord()) {
      syncDraft();
      return;
    } // a restored or newer active draft wins, even with identical bytes
    if (held.value && readDraft(held.key) === held.value) {
      removeDraft(held.key);
      if (DRAFT.key === held.key) DRAFT.key = null;
    }
  };
}
// The storage key of a draft: one per instance label and document.
function draftKey(label: string, doc: string | null) {
  return 'limnDraft:' + encodeURIComponent(label || '') + ':' + doc;
}
// The draft on screen now, or null: the open composer (with its pick, or a note while the pick is still running) or a
// note kept in the hidden composer for the next pick.
function draftRecord() {
  const noteField = $('#note'),
    open = !$('#composer').hidden,
    note = noteField.value,
    current = open ? COMPOSE.current : null;
  if (!current && !note.trim()) return null;
  return {
    v: 1,
    doc: (current && current.doc) || DOC,
    build: (current && current.pdf_build) || (META && META.pages_build) || '',
    cur: current,
    note,
    mentions: noteField._mentions ? Array.from(noteField._mentions) : [],
    kind: KIND_NEW,
    assign: { v: ASSIGN_NEW.v, touched: ASSIGN_NEW.touched },
    sg: suggestCopy(SUGGEST_DRAFT),
  };
}
// Whether a draft may be written now: not before the boot restore has run (booting never overwrites the stored draft),
// nor between a document's parked draft and the next document. That one may take its time to answer and the document
// left stays in use until then: a pick there now was made since (the switch ends the parked draft's own), and writing
// goes on for it.
function draftReady() {
  if (DRAFT.parked && (COMPOSE.current || COMPOSE.picking)) {
    DRAFT.parked = false;
    DRAFT.ready = true;
  }
  return DRAFT.ready;
}
// Every edit schedules a write.
function saveDraftSoon() {
  if (!draftReady()) return;
  clearTimeout(DRAFT.timer);
  DRAFT.timer = setTimeout(syncDraft, 300);
}
// Writes the draft now, or removes it when there is nothing to keep - unless a discard's undo still holds it.
function syncDraft() {
  clearTimeout(DRAFT.timer);
  DRAFT.timer = 0;
  if (!draftReady() || !META) return;
  const record = draftRecord();
  if (record) {
    const key = draftKey(META.label, record.doc);
    DRAFT.holds.delete(key); // a newer draft replaces a discarded one
    writeDraft(key, JSON.stringify(record));
    DRAFT.key = key;
    return;
  }
  endTopic(NOTICE_TOPIC.DRAFT); // saved, discarded or emptied: its [버리기] has nothing left to discard
  const held = DRAFT.holds.get(DRAFT.key);
  if (held && NOTICES.has(held.note.n)) return;
  if (DRAFT.key) removeDraft(DRAFT.key);
  DRAFT.key = null;
}
// Bind an in-flight pin save to the exact stored draft it sent; later documents and selections own their own records.
function savedDraftSnapshot() {
  syncDraft();
  return DRAFT.key ? { doc: DOC, key: DRAFT.key, value: readDraft(DRAFT.key) } : null;
}
// A returned visit may clear the original draft only while its restored selection and every unsaved field still match
// the submitted record.
function restoredDraftOwns(snapshot: ReturnType<typeof savedDraftSnapshot>) {
  const origin = DRAFT.origin;
  if (
    !snapshot ||
    !snapshot.value ||
    !origin ||
    DOC !== snapshot.doc ||
    DRAFT.key !== snapshot.key ||
    origin.key !== snapshot.key ||
    origin.value !== snapshot.value ||
    origin.current !== COMPOSE.current
  )
    return false;
  const record = draftRecord();
  return !!record && JSON.stringify(record) === snapshot.value && readDraft(snapshot.key) === snapshot.value;
}
// A successful save discards its stored draft, only while that record is unchanged. One that is the composer's own again
// (DRAFT.key) is left to it; one put away belongs to nobody, also while its document waits for the next one to open.
function clearSavedDraft(snapshot: ReturnType<typeof savedDraftSnapshot>) {
  if (!snapshot || !snapshot.value || DRAFT.key === snapshot.key) return;
  if (readDraft(snapshot.key) === snapshot.value) removeDraft(snapshot.key);
}
// Open the current document's stored record and track subsequent edits under its key.
function openStoredDraft() {
  let stored: unknown = null;
  const key = META ? draftKey(META.label, DOC) : null,
    raw = key ? readDraft(key) : null;
  try {
    stored = JSON.parse(raw || 'null');
  } catch (error) {
    stored = null;
  }
  DRAFT.origin = null;
  DRAFT.key = stored ? key : null;
  DRAFT.ready = true;
  DRAFT.parked = false;
  return { key, raw, stored };
}
// Keep the identity of a restored selection so a late save can recognize it.
function rememberRestoredDraft(key: string | null, value: string | null, current: ComposerSelection) {
  DRAFT.origin = { key, value, current };
}
// Finish one document's draft before a switch; later debounce and pagehide callbacks must not write it under the next
// document. Called again once the next document has answered, for what was picked and written meanwhile (draftReady).
function parkDraft() {
  syncDraft();
  endTopic(NOTICE_TOPIC.DRAFT); // about the document left; said again when it is back
  clearTimeout(DRAFT.timer);
  DRAFT.timer = 0;
  DRAFT.ready = false;
  DRAFT.parked = true;
  DRAFT.key = null;
  DRAFT.origin = null;
}
document.addEventListener('visibilitychange', () => {
  if (document.hidden) syncDraft();
});
// Leaving the page (a reload, another language, closing the tab) with a draft only this page has asks first, in the
// browser's own words, as a judgment's reason does (verdict/input-reason.ts). The storage is tried once more before:
// it may have room by now. A discarded draft, waiting for its undo to end, is not asked about.
window.addEventListener('beforeunload', (event) => {
  syncDraft();
  // What was sent is no draft of its own: losing it loses no words.
  const kept = [...UNSTORED].filter(([key]) => !DRAFT.holds.has(key) && !key.startsWith('limnDraftSent:'));
  for (const [key, value] of kept) writeDraft(key, value);
  if (!kept.some(([key]) => UNSTORED.has(key))) return;
  event.preventDefault();
  event.returnValue = '';
});
export {
  clearSavedDraft,
  holdDraftUntil,
  isRestoredDraft,
  keepSentDraft,
  parkDraft,
  removeDraft,
  restoredDraftOwns,
  saveDraftSoon,
  savedDraftSnapshot,
  sentDraft,
  sentKey,
  syncDraft,
  openStoredDraft,
  rememberRestoredDraft,
};
