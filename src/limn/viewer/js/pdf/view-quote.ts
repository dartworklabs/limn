// A drag is the reader's selection. The source range remains the editor's context.
// An estimated selection needs evidence from the current PDF.
import { META, buildsFromSource, isFigureKind } from '../app/state.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { pageMarks } from './state-seams.ts';
import { isFrac, isPiece } from './rules-geometry.ts';
import { searchFold } from '../platform/text-fold.ts';
import { readTextPage, searchFind, searchPattern, searchPieceBox } from './flow.ts';
import { readGlyphPage } from './flow-glyphs.ts';
import { passageChoices, passageInside, passageText, type Passage } from './view-passage.ts';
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
  /** Answers with the page's text as soon as a drag can use it. */
  ready: Promise<SearchPage | null>;
  /** Answers once the drawn glyphs were read too, or could not be. */
  settled: Promise<SearchPage | null>;
  redraw: boolean;
}
// How long `ready` waits for the drawn glyphs once it has the text. They come as fast as the text does, except on a page
// with a large image, which PDF.js decodes again: that page answers with estimated positions until they arrive.
const GLYPH_WAIT_MS = 120;
const quotePages = new WeakMap<PdfDocument, Map<number, PageRead>>();

// A page's text, or null when it does not come within 300ms: a hand is waiting, and the text layer is optional.
function inTime(ready: Promise<SearchPage | null>): Promise<SearchPage | null> {
  return Promise.race([ready, new Promise<null>((resolve) => setTimeout(() => resolve(null), 300))]);
}

function dragPage(number: number): PageRead | null {
  const doc = VECTOR_PDF.doc,
    library = VECTOR_PDF.lib;
  if (!doc || !library || !META?.pages_build || VECTOR_PDF.build !== META.pages_build || isFigureKind(META.kind))
    return null;
  let cache = quotePages.get(doc);
  if (!cache) quotePages.set(doc, (cache = new Map<number, PageRead>()));
  const existing = cache.get(number);
  if (existing) return existing;
  const text = readTextPage(doc, number, true);
  // Marks drawn before a page was read, or from its estimate, are drawn again from what has arrived.
  const arrive = (page: SearchPage) => {
    if (read.page === page) return page;
    read.page = page;
    if (read.redraw && VECTOR_PDF.doc === doc && VECTOR_PDF.build === META?.pages_build) pageMarks().draw();
    return page;
  };
  const settled = text.then(
    async (page) => arrive((await readGlyphPage(library, doc, number, page).catch(() => null)) ?? page),
    () => null,
  );
  const ready = text.then(
    async (page) => {
      await Promise.race([settled, new Promise((resolve) => setTimeout(resolve, GLYPH_WAIT_MS))]);
      return read.page ?? arrive(page);
    },
    () => null,
  );
  const read: PageRead = { redraw: false, ready, settled };
  cache.set(number, read);
  return read;
}
// A tab draft can arrive before the PDF worker has opened the document. Restore on
// that page's first draw, without polling or holding onto a discarded page.
const waitingDrafts = new WeakMap<HTMLElement, () => void>();
// Whether a page has come up, drawn or as the server's picture (view-draw.ts pageIsUp).
function isPageUp(host: HTMLElement) {
  return host.classList.contains('drawn') || host.classList.contains('pictured');
}
function restoreDrag(host: HTMLElement, selection: PagePick, downhill: boolean, after: () => void) {
  const resume = () => {
    void prepareDrag(selection, downhill, true).then(() => {
      if (dragChoice(selection)) after();
    });
  };
  if (isPageUp(host)) resume();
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
/** The text a stroke follows, or the text it last followed (held) where it has left the text. */
function followedText(
  page: SearchPage,
  frac: number[],
  downhill: boolean,
  last?: Stroke,
): Pick<DragChoice, 'text' | 'held'> {
  const text = passageText(page, frac, downhill);
  if (text || !last) return { text };
  const held = passageText(page, last.frac, last.downhill);
  return held ? { text: held, held: { text: last, area: { frac, downhill } } } : { text };
}
function initialChoice(page: SearchPage, frac: number[], downhill: boolean, last?: Stroke): DragChoice {
  const followed = followedText(page, frac, downhill, last);
  return { ...followed, inside: passageInside(page, frac), mode: followed.text ? 'text' : 'area' };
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

/** The choice a drag was kept with, by its quote: an area without one, else the mode whose letters it is, or null. */
function savedChoice(page: SearchPage, frac: number[], downhill: boolean, quote: string | null | undefined) {
  const choice = initialChoice(page, frac, downhill);
  if (!quote) choice.mode = 'area';
  else if (choice.text && passageQuote(choice.text) === quote) choice.mode = 'text';
  else if (choice.inside && passageQuote(choice.inside) === quote) choice.mode = 'inside';
  else return null;
  return choice;
}

async function prepareDrag(selection: PagePick, downhill: boolean, restore = false, pending?: DragChoice) {
  if (selection.el || selection.offline || !isFrac(selection.frac) || selection.pdf_build !== META?.pages_build) return;
  const read = dragPage(selection.page);
  if (!read) return;
  // A PDF text layer is optional. An unresponsive worker must never hold up a note.
  const page = restore ? await read.settled : read.page || (await inTime(read.ready));
  if (!page || selection.pdf_build !== META?.pages_build || dragPage(selection.page) !== read) return;
  let choice: DragChoice | null;
  if (restore) {
    // A draft made before the page's glyphs were read has the letters their estimate gave.
    choice =
      savedChoice(page, selection.frac, downhill, selection.quote) ??
      (page.estimated ? savedChoice(page.estimated, selection.frac, downhill, selection.quote) : null);
    if (!choice) return;
  } else {
    choice = pending?.held ? { ...pending } : initialChoice(page, selection.frac, downhill);
    if (pending) selectMode(choice, pending.mode);
  }
  choices.set(selection, choice);
  selection.downhill = downhill;
  if (!restore) changeDragMode(selection, choice.mode);
}
function dragPieces(selection: ComposerSelection): MarkPiece[] | null {
  const choice = dragChoice(selection);
  if (!choice || !selection.page || !selection.frac) return null;
  const pieces = choice.mode === 'area' ? [selection.frac] : choice[choice.mode]?.pieces;
  return pieces?.map((frac) => ({ page: selection.page, frac })) || null;
}

/** The passage of a page that a saved rectangle and quote stand for. A rectangle has no direction, so its line boxes are
 * recovered only when every matching interpretation agrees, including when a long quote has been clipped. */
function matchingPassage(page: SearchPage, frac: number[], quote: string): Passage | null {
  const forward = passageChoices(page, frac, true);
  const backward = passageChoices(page, frac, false);
  let passage: Passage | null = null;
  for (const candidate of [forward.text, backward.text, forward.inside]) {
    if (!candidate || passageQuote(candidate) !== quote) continue;
    if (passage && JSON.stringify(passage.pieces) !== JSON.stringify(candidate.pieces)) return null;
    passage = candidate;
  }
  return passage;
}
const replayed = new WeakMap<Pin, { page: SearchPage; key: string; passage: Passage | null }>();
/** The passage of a pin's rectangle and quote on its page, kept until either of them or the page changes. */
function replayPassage(pin: Pin, page: SearchPage, frac: number[], quote: string) {
  const key = frac.join(',') + ':' + quote;
  const previous = replayed.get(pin);
  if (previous?.page === page && previous.key === key) return previous.passage;
  // A pin saved from estimated positions holds the letters they gave, so its page is read that way too.
  const passage =
    matchingPassage(page, frac, quote) ?? (page.estimated ? matchingPassage(page.estimated, frac, quote) : null);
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
  if (host && isPageUp(host)) readMarkedPage(number);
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
  inTime,
  prepareDrag,
  followedText,
  initialChoice,
  selectMode,
  dragChoice,
  dragPieces,
  changeDragMode,
};
