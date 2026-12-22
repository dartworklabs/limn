// A drag is the reader's selection. The source range remains the editor's context.
// An estimated selection needs evidence from the current PDF.
import { META, buildsFromSource, isFigureKind } from '../app/state.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { pageMarks } from './state-seams.ts';
import { isFrac, isPiece } from './rules-geometry.ts';
import { searchFold } from '../platform/text-fold.ts';
import { readTextPage, searchFind, searchPattern, searchPieceBox } from './flow.ts';
import { passageChoices, type Passage } from './view-passage.ts';
import type { SearchPage } from './flow.ts';

type TextSelection = Pick<Pin, 'lo' | 'hi' | 'kind' | 'via' | 'quote' | 'frac' | 'pdf_build' | 'el'> & {
  page?: number;
  scope?: string | null;
};

function isTextSelection(selection: TextSelection) {
  return (
    !!selection.via &&
    typeof selection.quote === 'string' &&
    !!selection.quote.trim() &&
    !selection.el &&
    typeof selection.lo === 'number' &&
    typeof selection.hi === 'number' &&
    (selection.scope === 'para' || selection.scope === 'raw' || (!selection.scope && selection.kind === 'paragraph'))
  );
}

// A pick can resolve to a neighbouring line. A drag outside every current box
// must not replace that evidence with a confident-looking underline.
function quoteDrag(selection: TextSelection, boxes: MarkPiece[], build: string): MarkPiece | null {
  const { page, frac } = selection;
  if (
    !isTextSelection(selection) ||
    !build ||
    selection.pdf_build !== build ||
    !page ||
    !isFrac(frac) ||
    frac[2] <= 0 ||
    frac[3] <= 0
  )
    return null;
  const [x, y, spanWidth, spanHeight] = frac;
  if (
    boxes.length &&
    !boxes.some((piece) => {
      const [left, top, width, height] = piece.frac;
      return (
        piece.page === page && x < left + width && x + spanWidth > left && y < top + height && y + spanHeight > top
      );
    })
  )
    return null;
  return { page, frac };
}

// Keep successful reads, failures and work already in flight scoped to their
// PDF.js document. The search field and its current hit are never changed.
interface PageRead {
  page?: SearchPage;
  ready: Promise<SearchPage | null>;
  redraw: boolean;
}
const quotePages = new WeakMap<PdfDocument, Map<number, PageRead>>();

function dragPage(number: number): PageRead | null {
  const doc = VECTOR_PDF.doc;
  if (!doc || !META?.pages_build || VECTOR_PDF.build !== META.pages_build || isFigureKind(META.kind)) return null;
  let cache = quotePages.get(doc);
  if (!cache) quotePages.set(doc, (cache = new Map<number, PageRead>()));
  const existing = cache.get(number);
  if (existing) return existing;
  const read: PageRead = {
    redraw: false,
    ready: readTextPage(doc, number, true).then(
      (page) => {
        read.page = page;
        if (read.redraw && VECTOR_PDF.doc === doc && VECTOR_PDF.build === META?.pages_build) pageMarks().draw();
        return page;
      },
      () => null,
    ),
  };
  cache.set(number, read);
  return read;
}
// A tab draft can arrive before the PDF worker has opened the document. Restore on
// that page's first draw, without polling or holding onto a discarded page.
const waitingDrafts = new WeakMap<HTMLElement, () => void>();
function restoreDrag(host: HTMLElement, selection: PagePick, downhill: boolean, after: () => void) {
  const resume = () => {
    void prepareDrag(selection, downhill, true).then(() => {
      if (dragChoice(selection)) after();
    });
  };
  if (host.classList.contains('drawn')) resume();
  else {
    waitingDrafts.set(host, resume);
    host.dataset.quotePending = '1';
  }
}
function readMarkedPage(number: number) {
  const host = document.getElementById('p' + number);
  if (host) {
    waitingDrafts.get(host)?.();
    waitingDrafts.delete(host);
  }
  const read = dragPage(number);
  if (read) read.redraw = true;
}

export type Stroke = { frac: number[]; downhill: boolean };
type DragMode = 'text' | 'area' | 'inside';
export interface DragChoice {
  mode: DragMode;
  text: Passage | null;
  inside: Passage | null;
  held?: { text: Stroke; area: Stroke };
}
const choices = new WeakMap<ComposerSelection, DragChoice>();

// Match the server's PDF_QUOTE_MAX, counting Unicode code points.
function passageQuote(passage: Passage) {
  const points = Array.from(passage.quote);
  return points.length > 160 ? points.slice(0, 159).join('') + '…' : passage.quote;
}
function dragChoice(selection: ComposerSelection) {
  return selection.pdf_build && selection.pdf_build === META?.pages_build ? choices.get(selection) : undefined;
}
function initialChoice(page: SearchPage, frac: number[], downhill: boolean, last?: Stroke): DragChoice {
  const { text, inside } = passageChoices(page, frac, downhill);
  if (!text && last) {
    const held = passageChoices(page, last.frac, last.downhill).text;
    if (held) return { text: held, inside, mode: 'text', held: { text: last, area: { frac, downhill } } };
  }
  return { text, inside, mode: text ? 'text' : 'area' };
}
function selectMode(choice: DragChoice, mode: string | undefined) {
  if (mode !== 'area' && mode !== 'text' && mode !== 'inside') return false;
  const passage = mode === 'area' ? null : choice[mode];
  if (mode !== 'area' && !passage) return false;
  choice.mode = mode;
  return true;
}
function changeDragMode(selection: ComposerSelection, mode: string | undefined) {
  const choice = dragChoice(selection);
  if (!choice || !selectMode(choice, mode)) return false;
  const passage = choice.mode === 'area' ? null : choice[choice.mode];
  if (choice.held && selection.page) {
    const stroke = choice.mode === 'text' ? choice.held.text : choice.held.area;
    selection.frac = stroke.frac;
    selection.downhill = stroke.downhill;
  }
  selection.quote = passage ? passageQuote(passage) : '';
  if (selection.kind === 'region') selection.n_chars = passage ? Array.from(passage.quote).length : 0;
  return true;
}

async function prepareDrag(selection: PagePick, downhill: boolean, restore = false, pending?: DragChoice) {
  if (selection.el || selection.offline || !isFrac(selection.frac) || selection.pdf_build !== META?.pages_build) return;
  const read = dragPage(selection.page);
  if (!read) return;
  // A PDF text layer is optional. An unresponsive worker must never hold up a note.
  const page =
    read.page ||
    (await (restore
      ? read.ready
      : Promise.race([read.ready, new Promise<null>((resolve) => setTimeout(() => resolve(null), 300))])));
  if (!page || selection.pdf_build !== META?.pages_build || dragPage(selection.page) !== read) return;
  const choice = pending?.held ? { ...pending } : initialChoice(page, selection.frac, downhill);
  const { text, inside } = choice;
  if (pending) selectMode(choice, pending.mode);
  let mode = choice.mode;
  if (restore) {
    if (!selection.quote) mode = 'area';
    else if (text && passageQuote(text) === selection.quote) mode = 'text';
    else if (inside && passageQuote(inside) === selection.quote) mode = 'inside';
    else return;
  }
  choices.set(selection, { ...choice, mode });
  selection.downhill = downhill;
  if (!restore) changeDragMode(selection, mode);
}
function dragPieces(selection: ComposerSelection): MarkPiece[] | null {
  const choice = dragChoice(selection);
  if (!choice || !selection.page || !selection.frac) return null;
  const pieces = choice.mode === 'area' ? [selection.frac] : choice[choice.mode]?.pieces;
  return pieces?.map((frac) => ({ page: selection.page, frac })) || null;
}

// A saved rectangle has no direction. Recover its line boxes only when every
// matching interpretation agrees, including when a long quote has been clipped.
const replayed = new WeakMap<Pin, { page: SearchPage; key: string; passage: Passage | null }>();
function replayPassage(pin: Pin, page: SearchPage, frac: number[], quote: string) {
  const key = frac.join(',') + ':' + quote;
  const previous = replayed.get(pin);
  if (previous?.page === page && previous.key === key) return previous.passage;
  const forward = passageChoices(page, frac, true);
  const backward = passageChoices(page, frac, false);
  let passage: Passage | null = null;
  for (const candidate of [forward.text, backward.text, forward.inside]) {
    if (!candidate || passageQuote(candidate) !== quote) continue;
    if (passage && JSON.stringify(passage.pieces) !== JSON.stringify(candidate.pieces)) {
      passage = null;
      break;
    }
    passage = candidate;
  }
  replayed.set(pin, { page, key, passage });
  return passage;
}
// Reuse the same PDF.js rows as the highlight. Cache in page fractions so zoom
// changes only rescale geometry, and never load an offscreen page for a badge.
const inkByPage = new WeakMap<SearchPage, number[][]>();
function pageInk(number: number) {
  const page = measuredPage(number);
  if (!page) return [];
  const existing = inkByPage.get(page);
  if (existing) return existing;
  const lines = page.flow.rows.flatMap((row, index) => {
    if (!row.n) return [];
    const box = searchPieceBox(page, [index, row.cut, row.cut + row.n]);
    return box[2] > 0 && box[3] > 0 ? [box] : [];
  });
  inkByPage.set(page, lines);
  return lines;
}

function measuredPage(number: number) {
  const doc = VECTOR_PDF.doc;
  const page = doc && VECTOR_PDF.build === META?.pages_build && quotePages.get(doc)?.get(number)?.page;
  if (page) return page;
  const host = document.getElementById('p' + number);
  if (host?.classList.contains('drawn')) readMarkedPage(number);
  else if (host) host.dataset.quotePending = '1';
  return null;
}

// A source box can end just above the last line of a wrapped sentence. Only
// extend the bottom edge for a unique wrap whose preceding line is inside
// the same box. The search flow already checks line spacing and column breaks.
function inSourceBox(frac: number[], boxes: MarkPiece[], previous?: number[]) {
  const [x, y, width, height] = frac;
  if (!isFrac(frac) || width <= 0 || height <= 0) return false;
  const middle = y + height / 2;
  return boxes.some(({ frac: [left, top, span, depth] }) => {
    const bottom = top + depth;
    if (x < left || x + width > left + span || middle < top) return false;
    if (middle <= bottom) return true;
    if (!previous || middle > bottom + height) return false;
    const anchor = previous[1] + previous[3] / 2;
    return previous[0] >= left && previous[0] + previous[2] <= left + span && anchor >= top && anchor <= bottom;
  });
}

// Count complete matches within the current source range. A repeated phrase
// elsewhere on the page says nothing about the passage in this paragraph.
function matchedQuote(page: SearchPage, text: string, boxes: MarkPiece[]): MarkPiece[] | null | false {
  if (!text) return null;
  const matches = searchFind(page.flow, searchPattern(text));
  let result: MarkPiece[] | null = null;
  for (const match of matches) {
    const pieces: MarkPiece[] = [];
    for (const run of match) {
      const frac = searchPieceBox(page, run);
      const last = matches.length === 1 && pieces.length === match.length - 1;
      if (!inSourceBox(frac, boxes, last ? pieces.at(-1)?.frac : undefined)) break;
      pieces.push({ page: boxes[0].page, frac });
    }
    if (!pieces.length || pieces.length !== match.length) continue;
    if (result) return false; // A shorter phrase cannot disambiguate a repeated quotation.
    result = pieces;
  }
  // If the intact quote still exists outside the box, a substring inside is too weak.
  return result || (matches.length ? false : null);
}

// Short edits often replace the first or last words of a selection. Only trust a surviving
// majority of whole words within a verified source box. Never search the document for these fragments.
function localQuote(page: SearchPage, quote: string, boxes: MarkPiece[], estimated: boolean) {
  const text = searchFold(quote).t.trim();
  const exact = matchedQuote(page, text, boxes);
  if (exact !== null || !estimated || text.length > 48) return exact || null;
  const words = text.split(' ');
  const length = text.replaceAll(' ', '').length;
  const fragments = new Set<string>();
  for (let i = 1; i < words.length; i++) {
    for (const part of [words.slice(i).join(' '), words.slice(0, i).join(' ')]) {
      const letters = part.match(/\p{L}/gu) || [];
      const size = part.replaceAll(' ', '').length;
      if (size < length * 0.55 || new Set(letters).size < 2) continue;
      if (size >= 7 || (size >= 4 && /[\p{Script=Hangul}\p{Script=Han}]/u.test(part))) fragments.add(part);
    }
  }
  let best: MarkPiece[] | null = null;
  for (const part of [...fragments].sort((left, right) => right.length - left.length)) {
    const found = matchedQuote(page, part, boxes);
    if (found === false) return null;
    if (!found) continue;
    const prior: MarkPiece[] | null = best;
    if (prior && !found.every(({ frac }) => inSourceBox(frac, prior))) return null;
    best = prior || found;
  }
  return best;
}

// SyncTeX can return just an ancestor's heading for an entire minipage or table.
// A text pick is independent evidence. Do not paint that single distant line or
// let navigation use it as an object frame before checking the printed words.
function disputedRow(pin: Pin) {
  if (
    !pin.est ||
    pin.el ||
    pin.stale ||
    pin.via !== 'text' ||
    !pin.quote ||
    !isFrac(pin.frac) ||
    !pin.kind?.startsWith('env:') ||
    !pin.lo ||
    !pin.hi ||
    pin.hi <= pin.lo ||
    !Array.isArray(pin.boxes) ||
    pin.boxes.length !== 1 ||
    !isPiece(pin.boxes[0])
  )
    return null;
  const box = pin.boxes[0];
  if (box.frac[3] > 0.03) return null;
  const [x, y, spanWidth, spanHeight] = pin.frac;
  const [left, top, width, height] = box.frac;
  if (box.page === pin.page && x < left + width && x + spanWidth > left && y < top + height && y + spanHeight > top)
    return null;
  return box;
}

function rowQuote(pin: Pin, box: MarkPiece) {
  const mapped = dragPage(box.page);
  const saved = dragPage(pin.page);
  if (mapped && !mapped.page) mapped.redraw = true;
  if (saved && !saved.page) saved.redraw = true;
  if (!mapped?.page || !pin.quote || !isFrac(pin.frac)) return null;
  const moved = localQuote(mapped.page, pin.quote, [box], false);
  if (moved || !saved?.page) return moved;
  // Require a unique match on the saved page, then check the column and allow
  // two lines of reflow (e.g. one table row split into two). Never reuse the old rectangle.
  const hit = localQuote(saved.page, pin.quote, [{ page: pin.page, frac: [0, 0, 1, 1] }], true);
  const [x, y, spanWidth, spanHeight] = pin.frac;
  return hit?.every(
    ({ frac: [left, top, width, height] }) =>
      left < x + spanWidth && left + width > x && top <= y + spanHeight + 2 * height && top + height >= y - 2 * height,
  )
    ? hit
    : null;
}

function pinQuotePieces(pin: Pin): MarkPiece[] | null {
  if (!META || isFigureKind(META.kind) || pin.stale || pin.el) return null;
  const boxes = Array.isArray(pin.boxes) ? pin.boxes.filter(isPiece) : [];
  const region = pin.kind === 'region';
  if (!pin.est && pin.pdf_build && pin.pdf_build === META.pages_build && pin.page && isFrac(pin.frac)) {
    const placement = { page: pin.page, frac: pin.frac };
    if (pin.quote === '' && (region || pin.scope === 'para' || pin.scope === 'raw' || pin.scope?.startsWith('env')))
      return [placement];
    if (pin.quote && (region || isTextSelection(pin) || pin.scope?.startsWith('env'))) {
      const page = measuredPage(pin.page);
      const passage = page && replayPassage(pin, page, pin.frac, pin.quote);
      if (passage) return passage.pieces.map((frac) => ({ page: pin.page, frac }));
    }
    const drag = quoteDrag(pin, boxes, META.pages_build);
    if (drag) return [drag];
  }
  if (!buildsFromSource(META.kind) || !isTextSelection(pin)) return null;
  const number = boxes[0]?.page;
  if (!number || !boxes.every((piece) => piece.page === number)) return null;
  const page = measuredPage(number);
  return page ? localQuote(page, pin.quote || '', boxes, !!pin.est) : null;
}
export {
  pageInk,
  disputedRow,
  rowQuote,
  inSourceBox,
  isTextSelection,
  restoreDrag,
  quoteDrag,
  pinQuotePieces,
  readMarkedPage,
  dragPage,
  prepareDrag,
  initialChoice,
  selectMode,
  dragChoice,
  dragPieces,
  changeDragMode,
};
