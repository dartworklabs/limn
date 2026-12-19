// ------------------------------------------------ Translation pair: its state
// What the viewer keeps of a translation pair between requests (docs/handbook/viewer.md §여러 문서 전환): the one
// pair-place answer it remembers, a count of the pair's touches, and the rows of the lag list it has read.

// The one remembered pair-place answer: the key it was asked by (rules-pair.ts pointKey), the document it was asked on
// and the answer.
interface PairMemo {
  key: string;
  doc: string;
  answer: PairPlaceAnswer;
}
let PAIR_MEMO: PairMemo | null = null;
// How many times the pair was touched - the link pressed, or a poll that moved the pair: an answer asked before a touch
// no longer moves the view (rules-pair.ts landingHolds).
let PAIR_TOUCHES = 0;
// The lag list read so far: the document it was read for, its rows, the offset of the next page (null: no more), why
// it cannot be computed (lag_error), the pair revision (pair_rev) the rows are of, and whether its section is open -
// open at first and kept in memory only.
interface LagList {
  doc: string;
  rows: LagRow[];
  next: number | null;
  error: string | null;
  revision: string;
  open: boolean;
}
const LAG: LagList = { doc: '', rows: [], next: null, error: null, revision: '', open: true };
// Whether the next light poll reads the pins again, as for a new pins revision: a link switch answered in this tab keeps
// its new pair_rev on both documents' entries, so that poll sees no pair_rev of its own move, while the pins' pair places
// (computed on read, only while the pair is linked) moved with the link.
let PAIR_PINS_STALE = false;

// Sets PAIR_MEMO, which this module declares, for another module that changes it (ADR-0042 D1): the answer to the
// request asked by key on document doc, in place of any other.
function rememberPlace(key: string, doc: string, answer: PairPlaceAnswer) {
  PAIR_MEMO = { key, doc, answer };
}
// Clears PAIR_MEMO, which this module declares, for another module that changes it (ADR-0042 D1).
function forgetPlace() {
  PAIR_MEMO = null;
}
// Adds one to PAIR_TOUCHES, which this module declares, for another module that changes it (ADR-0042 D1).
function touchPair() {
  PAIR_TOUCHES++;
}
// The lag list read for document doc: its rows, the next page's offset, its error and the pair revision the rows are
// of; whether the section is open stays.
function setLag(doc: string, rows: LagRow[], next: number | null, error: string | null, revision: string) {
  LAG.doc = doc;
  LAG.rows = rows;
  LAG.next = next;
  LAG.error = error;
  LAG.revision = revision;
}
// Opens or closes the lag section.
function setLagOpen(open: boolean) {
  LAG.open = open;
}
// Sets PAIR_PINS_STALE, which this module declares, for another module that changes it (ADR-0042 D1).
function markPairPins(stale: boolean) {
  PAIR_PINS_STALE = stale;
}

export {
  PAIR_MEMO,
  PAIR_TOUCHES,
  PAIR_PINS_STALE,
  LAG,
  rememberPlace,
  forgetPlace,
  touchPair,
  setLag,
  setLagOpen,
  markPairPins,
};
