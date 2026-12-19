// ------------------------------------------------ Translation pair: reading the paragraphs whose source is ahead
// The lag section's list (GET /api/pair, docs/handbook/viewer.md §목록 구획) is read a page at a time for the document on
// screen while its section shows. One list serves both documents of a pair: a switch between them draws the rows read
// already and reads nothing, and a moved pair_rev (the light poll's refreshPair, documents/flow-pair.ts) reads it again
// from the start while the rows read before stay on screen until the new ones come. [더 읽기] adds the next page.
// Nothing is read while the connection is lost.
import { DOC } from '../app/state.ts';
import { docInfo } from './state.ts';
import { LAG, setLag, setLagOpen } from './state-pair.ts';
import { readPair } from './api-pair.ts';
import { lagCurrent, lagOfPair, sectionShown } from './rules-pair.ts';
import { offlineNow } from './flow-connection.ts';
import { drawLag, markLagMore } from './view-pair-lag.ts';

// How many reads of the list were started: an answer whose read is no longer the latest is dropped.
let LAG_READS = 0;
// The read out: its number, the document and pair revision it reads for, and whether it reads from the start.
let LAG_OUT: { read: number; doc: string; revision: string; reset: boolean } | null = null;

// Draws the lag section, then reads its list when it needs one. reset: the first page, read only when the list held is
// not the current one of the pair on screen (another pair, or an older pair_rev) and no such read is out. Otherwise the
// next page, read only when the list held is current, has one, and no read is out. A page whose list moved since the
// pages before it (its pair_rev is not theirs) is dropped and the list read again from the start.
async function loadLag(reset: boolean) {
  drawLag();
  const doc = DOC,
    entry = docInfo(doc),
    facts = entry && entry.pair ? entry.pair : null;
  if (!doc || !facts || !sectionShown(facts) || offlineNow()) return;
  const current = lagCurrent(LAG, doc, facts),
    out = LAG_OUT;
  if (reset && current) {
    // Back on the pair whose list is held: a read out for another pair would put that pair's list in its place.
    if (out && !lagOfPair(out.doc, doc, facts)) {
      LAG_READS += 1;
      LAG_OUT = null;
    }
    return;
  }
  if (reset) {
    if (out && out.reset && out.revision === facts.pair_rev && lagOfPair(out.doc, doc, facts)) return;
  } else if (!current || LAG.next === null || out) return;
  const read = ++LAG_READS,
    offset = reset ? 0 : LAG.next || 0;
  LAG_OUT = { read, doc, revision: facts.pair_rev, reset };
  if (!reset) markLagMore(true);
  let again = false;
  try {
    const answer = await readPair(doc, offset);
    if (read !== LAG_READS) return;
    const revision = answer.pair.pair_rev;
    if (reset) setLag(doc, answer.lag, answer.next_offset, answer.lag_error, revision);
    else if (revision === LAG.revision)
      setLag(LAG.doc, LAG.rows.concat(answer.lag), answer.next_offset, answer.lag_error, revision);
    else again = true;
  } catch (error) {
    // silent (readPair): the rows read before stay, and the next light poll reads again (retryLag)
  } finally {
    if (LAG_OUT && LAG_OUT.read === read) LAG_OUT = null;
    if (!reset) markLagMore(false);
  }
  if (again) {
    setLag(LAG.doc, LAG.rows, LAG.next, LAG.error, '');
    await loadLag(true);
  } else drawLag();
}
// Reads the list again from the start (loadLag) when the pair on screen shows its section and the list held is not its
// current one: a first read that failed is tried again by the next light poll, as no moved pair_rev would ask for it.
// Nothing is asked while the list is current, and loadLag asks nothing while a read for it is out.
function retryLag() {
  const doc = DOC,
    entry = docInfo(doc),
    facts = entry && entry.pair ? entry.pair : null;
  if (!doc || !facts || !sectionShown(facts) || offlineNow() || lagCurrent(LAG, doc, facts)) return;
  void loadLag(true);
}
// Folds or opens the lag section (kept in memory only).
function toggleLag() {
  setLagOpen(!LAG.open);
  drawLag();
}

export { loadLag, retryLag, toggleLag };
