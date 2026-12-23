// ------------------------------------------------ A pin record read as values
// Pure readers of a pin as the API sends it: its state, its verdict key, its line range, how a range overlaps it.
import { PIN_STATE, RANGE_REL } from './rules-tables.ts';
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
// Line-range notation: 'L159' for a single line, 'L155-L173' for multiple (the copy/pins.md format 'L159-L159' is left
// as-is).
function lineRange(first: number | undefined, last: number | undefined) {
  return 'L' + first + (last !== first ? '-L' + last : '');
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
// Lines of two versions of a file are never compared. A selection keeps the version it was made in (src_mtime) while the
// list's pins follow the source, so once the source changes under an open selection a pin counted in a later version
// (synced_at) is known only by the lines it was last found to overlap at, and is left out when it was not: the same
// numbers may be other text by then, and [메모에 덧붙이기] would write the note there.
function overlapsFor(selection: ComposerSelection, pins: Pin[] | null | undefined) {
  const out: PickOverlap[] = [];
  if (!selection || !selection.file || selection.lo == null || selection.hi == null) return out;
  const { file, lo: first, hi: last, src_mtime: version, overlaps: found } = selection;
  (pins || []).forEach((pin) => {
    if (pinState(pin) !== PIN_STATE.OPEN || pin.file !== file) return;
    const later = version !== undefined && pin.synced_at !== undefined && pin.synced_at > version;
    const lines = later ? found?.find((overlap) => overlap.id === pin.id) : pin;
    if (!lines || lines.lo == null || lines.hi == null) return;
    const rel = rangeRelation(first, last, lines.lo, lines.hi);
    if (rel) out.push({ id: pin.id, lo: lines.lo, hi: lines.hi, rel: rel });
  });
  return out;
}

export { pinState, reviewClose, sameReviewClose, confirmFields, verdictOf, markMovable, lineRange, overlapsFor };
export type { ReviewClose };
