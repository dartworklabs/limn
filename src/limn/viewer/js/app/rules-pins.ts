// ------------------------------------------------ A pin record read as values
// Pure readers of a pin as the API sends it: its state, its verdict key, its line range, how a range overlaps it.
import { PIN_STATE, RANGE_REL, VIA } from './rules-tables.ts';
// A pin's state: its `state`, else what its done and review flags say.
function pinState(pin: Pin) {
  return (pin && pin.state) || (pin && pin.done ? (pin.review ? PIN_STATE.REVIEW : PIN_STATE.DONE) : PIN_STATE.OPEN);
}
/** The close a person saw, independent of later list replacements, replies or edits to the pin. */
interface ReviewClose {
  readonly id: number;
  readonly at: string;
  readonly event: number | undefined;
  readonly ref: string;
}
/** Close times have second precision. The last close entry distinguishes even repeated closes with the same ref. */
function reviewClose(pin: Pin): ReviewClose {
  const thread = Array.isArray(pin.thread) ? pin.thread : [];
  let event;
  for (let index = thread.length - 1; index >= 0; index--) {
    if (thread[index]?.ev === 'close') {
      const id = thread[index].id;
      if (Number.isSafeInteger(id) && id > 0) event = id;
      break;
    }
  }
  const at = typeof pin.done_at === 'string' && pin.done_at.trim() ? pin.done_at : '';
  return { id: pin.id, at, event, ref: pin.close_ref || '' };
}
/** Keep both available identifiers for the server's check under lock. Never send an unguarded confirmation. */
function confirmFields(shown: ReviewClose) {
  if (!shown.at && !shown.event) return null;
  return { done_at: shown.at || undefined, close_id: shown.event };
}
/** Compare only the close, so unrelated thread activity cannot invalidate a review. */
function sameReviewClose(shown: ReviewClose, pin: Pin): boolean {
  const current = reviewClose(pin);
  return (
    shown.id === current.id && shown.at === current.at && shown.event === current.event && shown.ref === current.ref
  );
}
// A pin's verdict key, or null: a stored value counts only when it is key-shaped, as the server reads it
// (pins/verdict.py verdict_of: 1-16 letters, digits, '-' or '_'). Pure.
function verdictOf(pin: Pin | null | undefined): string | null {
  const value = pin && pin.verdict;
  return typeof value === 'string' && /^[\p{L}\p{N}_-]{1,16}$/u.test(value) ? value : null;
}
// Whether a pin's place may be moved at all - the judgement the edit card makes of [위치 다시 잡기]: a verdict pin
// keeps the place it fixed (POST /api/pins/<id>/edit answers 400 verdict_fixed) and a closed or awaiting-review pin
// keeps where it points (an edit is 409). A number badge is only a handle for a pin that says yes here, so no drag of
// one ends in a refusal (docs/adr/0051-pin-badge-drag-reposition.md D2). Pure.
function markMovable(pin: Pin | null | undefined) {
  return !!pin && !verdictOf(pin) && pinState(pin) === PIN_STATE.OPEN;
}
// What a reader calls the environments a range can be: the key translate() gives in the screen's language.
const ENV_WORDS: readonly (readonly [RegExp, string])[] = [
  [/^(?:(?:wrap|sub|side(?:ways)?)?figure|tikzpicture)$/, '그림'],
  [/^(?:(?:wrap|sub|side(?:ways)?|long)?table|tabular[xy]?)$/, '표'],
  [/^(?:(?:display)?math|(?:sub)?equations?|eqnarray|align(?:at)?|flalign|gather|multline)$/, '식'],
];
// A figure, a table or an equation by a reader's word, from a pin's or a selection's kind ('env:figure*'); '' for any
// other kind. Pure.
function objectWord(kind: string | null | undefined) {
  const env = /^env:([A-Za-z]+)\*?$/.exec(kind || '')?.[1] ?? '';
  return ENV_WORDS.find(([names]) => names.test(env))?.[1] ?? '';
}
// Line-range notation: 'L159' for a single line, 'L155-L173' for multiple (the copy/pins.md format 'L159-L159' is left
// as-is).
function lineRange(first: number | undefined, last: number | undefined) {
  return 'L' + first + (last !== first ? '-L' + last : '');
}
// The key of the bibliography entry a pick found (via 'bib') when these lines are still exactly one entry, else ''. text
// begins with the lines' first one: a selection's excerpt, each line behind its number, or a pin's anchor head.
function entryKey(via: string | undefined, text: string | undefined) {
  const lines = String(text || '').split('\n'),
    opening = /^\s*(?:\d+\s+)?@\w+\s*[{(]\s*([^\s,{}]{1,200})/;
  return via === VIA.BIB && lines.filter((line) => opening.test(line)).length === 1
    ? opening.exec(lines[0])?.[1] || ''
    : '';
}
// A selection's place for a person: 'main.tex L12-L18', and a bibliography entry by its key, as it is cited:
// 'refs.bib · Kim2024'. What is copied is always the lines.
function placeName(selection: ComposerSelection) {
  const key = entryKey(selection.via, selection.snippet);
  return selection.name + (key ? ' · ' + key : ' ' + lineRange(selection.lo, selection.hi));
}
// docs/handbook/api.md §겹친 핀과 덧붙이기: if the pre-save selection (COMPOSE.current) overlaps an open pin, one
// representative is chosen and a "append" banner is drawn. Never auto-merged - the user picks between [메모에
// 덧붙이기]/[별도 핀으로 저장]. Overlap is recomputed against this tab's PINS every time the range changes (drag/level
// switch/up-down). Counted only once at pick time, a level switch to the exact range of an existing pin would show no
// banner and save a duplicate pin. The rule matches the server's selection_rel (a test compares them): equal (same
// range) - inside (selection is inside the pin) - contains (selection wraps the pin) - partial.
function rangeRelation(first: number, last: number, pinFirst: number, pinLast: number) {
  if (last < pinFirst || pinLast < first) return null;
  if (first === pinFirst && last === pinLast) return RANGE_REL.EQUAL;
  if (pinFirst <= first && last <= pinLast) return RANGE_REL.INSIDE;
  if (first <= pinFirst && pinLast <= last) return RANGE_REL.CONTAINS;
  return RANGE_REL.PARTIAL;
}
// Only lines overlap: a selection on a view-only PDF has none, and a pin record without its lines (a broken stored
// record that keeps its file) has none to compare.
// Lines of two versions of a file are never compared: the same numbers may be other text in the other one, and
// [메모에 덧붙이기] would write the note there. A selection keeps the version it was made in (src_mtime) while the list's
// pins follow the source, a few seconds behind it, so a pin is left out while the version it was last matched with
// (synced_at) is another one.
function overlapsFor(selection: ComposerSelection, pins: Pin[] | null | undefined) {
  const out: PickOverlap[] = [];
  if (!selection || !selection.file || selection.lo == null || selection.hi == null) return out;
  const { file, lo: first, hi: last, src_mtime: version } = selection;
  (pins || []).forEach((pin) => {
    if (pinState(pin) !== PIN_STATE.OPEN || pin.file !== file || pin.lo == null || pin.hi == null) return;
    if (version !== undefined && pin.synced_at != null && pin.synced_at !== version) return;
    const rel = rangeRelation(first, last, pin.lo, pin.hi);
    if (rel) out.push({ id: pin.id, lo: pin.lo, hi: pin.hi, rel: rel });
  });
  return out;
}

export {
  pinState,
  reviewClose,
  sameReviewClose,
  confirmFields,
  verdictOf,
  markMovable,
  lineRange,
  objectWord,
  entryKey,
  placeName,
  overlapsFor,
};
export type { ReviewClose };
