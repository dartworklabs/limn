// A reading aid only. Never write these pieces to the pin, its source anchor or the editor.
import { DOC, META } from '../app/state.ts';
import { pdoc } from '../documents/state.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { isFrac, isPiece } from './rules-geometry.ts';
import { SEARCH_BREAK, searchFold, searchPieceBox, type SearchPage } from './flow.ts';
import { dragPage, inSourceBox, isTextSelection } from './view-quote.ts';

interface QuoteHit {
  page: number;
  start: number;
  end: number;
}

// Remove spacing introduced by PDF text runs and soft wraps. Retain column and paragraph boundaries.
function compactFlow(text: string) {
  return text.replace(/[\s\u0002-\u0004]/g, '');
}

// Prefer the entire quotation. On an edit only mark an intact, distinctive run. Two occurrences,
// or surviving runs that point to different passages, are not evidence for a location.
function locateQuotation(pages: string[], text: string): QuoteHit | null {
  if (text.length < 12 || text.includes(SEARCH_BREAK.HARD) || new Set(text.match(/[\p{L}\p{N}]/gu)).size < 6)
    return null;
  const size = Math.max(16, Math.min(32, Math.ceil(text.length * 0.35)));
  const gap = text.length - size;
  const steps = Math.min(24, Math.ceil(gap / 4));
  const offsets = gap > 0 ? Array.from({ length: steps + 1 }, (_, step) => Math.round((step * gap) / steps)) : [];
  let best: QuoteHit | null = null;
  for (const offset of [-1, ...offsets]) {
    const seed = offset < 0 ? text : text.slice(offset, offset + size);
    if (offset >= 0 && new Set(seed.match(/[\p{L}\p{N}]/gu)).size < 8) continue;
    let hit: QuoteHit | null = null;
    for (const [index, page] of pages.entries()) {
      const at = page.indexOf(seed);
      if (at < 0) continue;
      if (hit || page.indexOf(seed, at + 1) >= 0) return null;
      let start = at,
        end = at + seed.length;
      if (offset >= 0) {
        while (start > 0 && offset > at - start && page[start - 1] === text[offset - (at - start) - 1]) start--;
        while (end < page.length && page[end] === text[offset + end - at]) end++;
      }
      hit = { page: index + 1, start, end };
    }
    if (!hit) continue;
    if (offset < 0) return hit;
    if (best && (hit.page !== best.page || hit.start < best.start || hit.end - best.start > text.length * 1.5))
      return null;
    if (!best || hit.end - hit.start > best.end - best.start) best = hit;
  }
  return best;
}

// An old source line can be much longer than the selection. This weaker fallback is
// requested explicitly and labelled as context, never drawn as a persistent pin.
function locateContext(pages: string[], text: string): QuoteHit | null {
  let first: QuoteHit | null = null;
  let best: QuoteHit | null = null;
  for (let offset = 0; offset + 14 <= text.length; offset += Math.max(6, Math.ceil(text.length / 96))) {
    const seed = text.slice(offset, offset + 14);
    if (new Set(seed.match(/[\p{L}\p{N}]/gu)).size < 8) continue;
    const hit = locateQuotation(pages, seed);
    if (!hit) continue;
    if (first && (hit.page !== first.page || hit.start < first.start || hit.start - first.start > text.length * 1.5))
      return null;
    first ??= hit;
    const page = pages[hit.page - 1];
    while (hit.end - hit.start < 48 && hit.end < page.length && page[hit.end] === text[offset + hit.end - hit.start])
      hit.end++;
    if (!best || hit.end - hit.start > best.end - best.start) best = hit;
  }
  return best && best.end - best.start >= 18 ? best : null;
}

function quotationPieces(page: SearchPage, hit: QuoteHit): MarkPiece[] | null {
  const positions: number[] = [];
  for (let i = 0; i < page.flow.t.length && positions.length < hit.end; i++) {
    if (compactFlow(page.flow.t[i])) positions.push(i);
  }
  const start = positions[hit.start],
    end = positions[hit.end - 1] + 1;
  const pieces: MarkPiece[] = [];
  for (const [i, row] of page.flow.rows.entries()) {
    const from = Math.max(start, row.at),
      to = Math.min(end, row.at + row.n);
    if (to <= from) continue;
    const frac = searchPieceBox(page, [i, row.cut + from - row.at, row.cut + to - row.at]);
    if (!isFrac(frac) || frac[2] <= 0 || frac[3] <= 0) return null;
    pieces.push({ page: hit.page, frac });
  }
  return pieces.length ? pieces : null;
}

interface ReadingIndex {
  pages: string[];
  results: Map<string, MarkPiece[] | null>;
  reading: Promise<boolean> | null;
  repaint: boolean;
}
const indexes = new WeakMap<PdfDocument, ReadingIndex>();

function readingDocument() {
  const doc = VECTOR_PDF.doc;
  return doc && doc.numPages <= 96 && META?.pages_build && VECTOR_PDF.build === META.pages_build ? doc : null;
}

// Reuse the page reads made for selection, never the text search field or its current hit.
async function readIndex(doc: PdfDocument, index: ReadingIndex) {
  while (index.pages.length < doc.numPages) {
    const page = await dragPage(index.pages.length + 1)?.ready;
    if (readingDocument() !== doc) {
      index.reading = null;
      return false;
    }
    if (!page) return false;
    index.pages.push(compactFlow(page.flow.t));
  }
  return true;
}

function getIndex(doc: PdfDocument) {
  let index = indexes.get(doc);
  if (!index) {
    index = { pages: [], results: new Map(), reading: null, repaint: false };
    indexes.set(doc, index);
  }
  return index;
}

// Current source boxes, when available, constrain the match instead of replacing a small
// selection with the paragraph. Only an unlocated pin can move to an entirely different page.
function constrained(pin: Pin, pieces: MarkPiece[] | null | undefined) {
  if (!pieces) return null;
  const boxes = Array.isArray(pin.boxes) ? pin.boxes.filter(isPiece) : [];
  if (!boxes.length) return pieces;
  return pieces.every((piece, index) =>
    inSourceBox(
      piece.frac,
      boxes.filter((box) => box.page === piece.page),
      pieces[index - 1]?.frac,
    ),
  )
    ? pieces
    : null;
}

function recoveredQuote(pin: Pin) {
  const doc = readingDocument();
  return doc && pin.quote && pdoc(pin) === DOC && isTextSelection(pin)
    ? constrained(pin, indexes.get(doc)?.results.get(pin.quote))
    : null;
}

function resolveText(index: ReadingIndex, quote: string) {
  const hit = locateQuotation(index.pages, compactFlow(searchFold(quote).t));
  const page = hit && dragPage(hit.page)?.page;
  return hit && page ? quotationPieces(page, hit) : null;
}

// No Git reads in the automatic pass. Polls and resizes share one lookup per quotation.
async function recoverQuotes(pins: Pin[], redraw: () => void) {
  const doc = readingDocument();
  if (!doc) return;
  const index = getIndex(doc);
  if (index.repaint) return;
  const pending = new Set<string>();
  for (const pin of pins) {
    if (
      pin.quote &&
      pin.quote.length >= 12 &&
      pin.quote.length <= 2048 &&
      isTextSelection(pin) &&
      !index.results.has(pin.quote)
    )
      pending.add(pin.quote);
  }
  if (!pending.size) return;
  index.repaint = true;
  try {
    if (!(await (index.reading ??= readIndex(doc, index))) || readingDocument() !== doc) return;
    for (const quote of pending) {
      index.results.set(quote, resolveText(index, quote));
    }
    requestAnimationFrame(() => {
      if (readingDocument() === doc) redraw();
    });
  } finally {
    index.repaint = false;
  }
}

async function locateReading(pin: Pin, text: string, context = false) {
  const doc = readingDocument();
  if (!doc || !text || text.length > 2048 || pdoc(pin) !== DOC) return null;
  const index = getIndex(doc);
  if (!(await (index.reading ??= readIndex(doc, index))) || readingDocument() !== doc) return null;
  if (context) {
    const hit = locateContext(index.pages, text);
    const page = hit && dragPage(hit.page)?.page;
    return hit && page ? constrained(pin, quotationPieces(page, hit)) : null;
  }
  return constrained(pin, index.results.get(text) ?? resolveText(index, text));
}
export { recoveredQuote, recoverQuotes, locateReading, locateQuotation };
