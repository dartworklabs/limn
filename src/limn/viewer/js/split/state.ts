// ------------------------------------------------ Side by side: its state
// The side pane (docs/handbook/viewer.md §나란히 보기) keeps its own document, its own scale and its own reading spots; it
// never writes the main pane's (DOC, META, PAGE_SCALE, VIEW_BY).
import { own } from '../platform/base.ts';
import { isRecord } from '../platform/tables.ts';
import { SPLIT_ORIENT } from '../app/rules-tables.ts';
import { SPLIT_SHARE } from './rules.ts';

// The way the two panes stand: SPLIT_ORIENT.ROW side by side, SPLIT_ORIENT.STACK one under the other.
type SplitOrient = (typeof SPLIT_ORIENT)[keyof typeof SPLIT_ORIENT];
// A reading spot in a side document: a PDF's page and how far into it (0 to 1) the pane's top is, or a source
// document's line at the top and the px of it above the top, with the source the line is counted in (lines) while this
// page holds the spot: the text is found again by it in a newer source (lineOfPlace).
type SideSpot =
  | { page: number; frac: number; line?: undefined; off?: undefined; lines?: undefined }
  | { line: number; off: number; lines?: readonly string[]; page?: undefined; frac?: undefined };
// SPLIT: whether the pane is open and how it stands (orient), the document it shows, its visit (each document opened
// or drawn again is a new one: an answer of an older visit is dropped), its turn (each document chosen, each opening
// and closing is a new one: a swap still waiting on the main pane's switch gives way to it), the meta of a PDF
// document (null for a document drawn from its source), the source lines of the drawing in the pane (lines), the pages'
// scale (CSS px per point), the width (CSS px) the person zoomed the pane's widest page to (chosen: one for every
// document the pane shows, as the main pane saves one for every manuscript; null until they zoom, and the pages then
// follow the pane's width), and the pane's share of the document area.
interface SplitState {
  open: boolean;
  orient: SplitOrient;
  doc: string | null;
  visit: number;
  turn: number;
  meta: Meta | null;
  lines: readonly string[];
  scale: number;
  chosen: number | null;
  share: number;
}
const SPLIT: SplitState = {
  open: false,
  orient: SPLIT_ORIENT.ROW,
  doc: null,
  visit: 0,
  turn: 0,
  meta: null,
  lines: [],
  scale: 0,
  chosen: null,
  share: SPLIT_SHARE.start,
};
function setSplitOpen(open: boolean) {
  SPLIT.open = open;
  SPLIT.turn++;
}
function setSplitOrient(orient: SplitOrient) {
  SPLIT.orient = orient;
}
// Shows document doc in the side pane: a new visit and turn, with nothing of the last document's drawn yet.
function setSplitDoc(doc: string | null) {
  SPLIT.doc = doc;
  SPLIT.visit++;
  SPLIT.turn++;
  SPLIT.meta = null;
}
// Starts a new visit of the same document (a draw again after a change); returns it.
function nextSplitVisit() {
  return ++SPLIT.visit;
}
function setSplitMeta(meta: Meta | null) {
  SPLIT.meta = meta;
}
function setSplitLines(lines: readonly string[]) {
  SPLIT.lines = lines;
}
function setSplitScale(scale: number) {
  SPLIT.scale = scale;
}
// Keeps the width (CSS px) the person zoomed the pane's widest page to, or null for the fitted one.
function setSplitChosen(width: number | null) {
  SPLIT.chosen = width;
}
function setSplitShare(share: number) {
  SPLIT.share = share;
}
// The reading spot the side pane last had in each document this tab showed there, kept in sessionStorage
// (splitDocView) so a reload opens it there again, a source document by its line's number alone. The main pane's own spots (VIEW_BY) are apart.
const SIDE_SPOTS: Map<string, SideSpot> = new Map();
function sideSpot(doc: string) {
  return SIDE_SPOTS.get(doc) || null;
}
function keepSideSpot(doc: string, spot: SideSpot) {
  SIDE_SPOTS.set(doc, spot);
  try {
    const numbersAlone = (field: string, value: unknown) => (field === 'lines' ? undefined : value);
    sessionStorage.setItem(own('splitDocView'), JSON.stringify(Array.from(SIDE_SPOTS.entries()), numbersAlone));
  } catch (error) {}
}
// Reads the spots kept by an earlier load of this tab: a spot of another shape is left out.
function loadSideSpots() {
  try {
    const kept: unknown = JSON.parse(sessionStorage.getItem(own('splitDocView')) || '[]');
    if (!Array.isArray(kept)) return;
    for (const entry of kept) {
      if (!Array.isArray(entry) || typeof entry[0] !== 'string') continue;
      const spot = asSideSpot(entry[1]);
      if (spot) SIDE_SPOTS.set(entry[0], spot);
    }
  } catch (error) {}
}
// A stored value as a reading spot, or null when it is not one. Pure.
function asSideSpot(value: unknown): SideSpot | null {
  if (!isRecord(value)) return null;
  const { page, frac, line, off } = value;
  if (typeof page === 'number' && typeof frac === 'number') return { page, frac };
  if (typeof line === 'number' && typeof off === 'number') return { line, off };
  return null;
}

export {
  SPLIT,
  asSideSpot,
  keepSideSpot,
  loadSideSpots,
  nextSplitVisit,
  setSplitChosen,
  setSplitDoc,
  setSplitLines,
  setSplitMeta,
  setSplitOpen,
  setSplitOrient,
  setSplitScale,
  setSplitShare,
  sideSpot,
};
export type { SideSpot };
