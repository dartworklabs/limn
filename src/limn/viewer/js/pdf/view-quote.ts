// A drag is the reader's selection. The source range remains the editor's context.
// A different build can only recover that selection inside a verified current range.
import { META, buildsFromSource } from '../app/state.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { pageMarks } from './state-seams.ts';
import { isFrac, isPiece } from './rules-geometry.ts';
import { readTextPage, searchFind, searchFold, searchPattern, searchPieceBox } from './flow.ts';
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
const quotePages = new WeakMap<PdfDocument, Map<number, SearchPage | null>>();
function readMarkedPage(number: number) {
  const doc = VECTOR_PDF.doc;
  if (!doc || VECTOR_PDF.build !== META?.pages_build) return;
  let cache = quotePages.get(doc);
  if (!cache) quotePages.set(doc, (cache = new Map<number, SearchPage | null>()));
  if (cache.has(number)) return;
  cache.set(number, null);
  void loadQuotePage(doc, number, cache);
}
async function loadQuotePage(doc: PdfDocument, number: number, cache: Map<number, SearchPage | null>) {
  try {
    cache.set(number, await readTextPage(doc, number));
  } catch {
    // Image-only or unreadable PDF. The source boxes are still usable.
    return;
  }
  if (VECTOR_PDF.doc === doc && VECTOR_PDF.build === META?.pages_build) pageMarks().draw();
}

// Require a single occurrence on the measured page. Never follow even a unique
// occurrence outside the pin's current line boxes or across unrelated columns.
function matchedQuote(page: SearchPage, quote: string, boxes: MarkPiece[]): MarkPiece[] | null {
  const text = searchFold(quote).t.trim();
  if (!text) return null;
  const matches = searchFind(page.flow, searchPattern(text));
  if (matches.length !== 1) return null;
  const pieces: MarkPiece[] = [];
  for (const run of matches[0]) {
    const frac = searchPieceBox(page, run);
    const [x, y, spanWidth, spanHeight] = frac;
    if (
      !isFrac(frac) ||
      spanWidth <= 0 ||
      spanHeight <= 0 ||
      !boxes.some(
        ({ frac: [left, top, width, height] }) =>
          x >= left && x + spanWidth <= left + width && y + spanHeight / 2 >= top && y + spanHeight / 2 <= top + height,
      )
    )
      return null;
    pieces.push({ page: boxes[0].page, frac });
  }
  return pieces.length ? pieces : null;
}

function pinQuotePieces(pin: Pin): MarkPiece[] | null {
  if (!META || !buildsFromSource(META.kind) || pin.stale || !isTextSelection(pin)) return null;
  const boxes = Array.isArray(pin.boxes) ? pin.boxes.filter(isPiece) : [];
  if (!pin.est) {
    const placement = quoteDrag(pin, boxes, META.pages_build || '');
    if (placement) return [placement];
  }
  const doc = VECTOR_PDF.doc,
    number = boxes[0]?.page;
  if (!number || !boxes.every((piece) => piece.page === number)) return null;
  const page = doc && VECTOR_PDF.build === META.pages_build && quotePages.get(doc)?.get(number);
  if (page) return matchedQuote(page, pin.quote || '', boxes);
  const host = document.getElementById('p' + number);
  if (host?.classList.contains('drawn')) readMarkedPage(number);
  else if (host) host.dataset.quotePending = '1';
  return null;
}
export { quoteDrag, pinQuotePieces, readMarkedPage };
