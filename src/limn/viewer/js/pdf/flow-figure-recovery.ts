// Resolve a lost map element only for a requested jump. The server keeps its original
// lost state. The result is a transient reading hint, never a replacement map record.
import { DOC, META, PINS, REVIEW_ALL, DONE_ALL, isFigureKind } from '../app/state.ts';
import { pdoc } from '../documents/state.ts';
import { api, isRefusal, API_OUT } from '../platform/api.ts';
import { searchFold } from '../platform/text-fold.ts';
import { readTextPage, searchFind, searchPattern, searchPieceBox } from './flow.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { hasMark, isElementLost } from './view-figure.ts';
import { figureBox, figureProbe, figureSelection } from './rules-figure-recovery.ts';

interface FigureReading {
  kind: 'element' | 'context' | 'page';
  page: number;
  pieces: MarkPiece[];
}

// A unique printed label can lead to a moved element. A repeated legend entry or a
// short tick value is not a usable identifier. No scan outside the verified figure.
async function printedLabel(page: number, build: string, label: string) {
  const doc = VECTOR_PDF.doc;
  if (
    !doc ||
    VECTOR_PDF.build !== build ||
    label.length > 200 ||
    !/\p{L}/u.test(label) ||
    new Set(label.match(/[\p{L}\p{N}]/gu)).size < 3
  )
    return [];
  const text = await readTextPage(doc, page, true);
  const hits = searchFind(text.flow, searchPattern(searchFold(label).t.trim()));
  if (hits.length !== 1) return [];
  const [first, start] = hits[0][0],
    [last, , end] = hits[0][hits[0].length - 1];
  const before = text.lines[first].t.slice(0, start),
    after = text.lines[last].t.slice(end);
  if (/[\p{L}\p{N}]$/u.test(before) || /^[\p{L}\p{N}]/u.test(after)) return [];
  const pieces = hits[0].map((run) => ({ page, frac: searchPieceBox(text, run) }));
  return pieces.every((piece) => figureBox(piece.frac)) ? pieces : [];
}

async function readFigureElement(pin: Pin, current: () => boolean): Promise<FigureReading | null> {
  const build = META?.pages_build;
  if (
    !META ||
    !build ||
    !isFigureKind(META.kind) ||
    !pin.el ||
    hasMark(pin) ||
    !(isElementLost(pin) || pin.est) ||
    pdoc(pin) !== DOC ||
    !current()
  )
    return null;
  const peers = PINS.concat(REVIEW_ALL, DONE_ALL).filter((other) => pdoc(other) === DOC && hasMark(other));
  const probe = figureProbe(pin, META.pages, peers);
  if (!probe) return null;
  const { page, box, parent } = probe;
  const { figure, pt_w: widthPoints, pt_h: heightPoints } = META.pages[page - 1];
  if (!figure) return null;
  if (pin.el.path.length === 1) return { kind: 'page', page, pieces: [] };
  const valid = () =>
    current() && META?.pages_build === build && META.pages[page - 1]?.figure === figure && DOC === pdoc(pin);
  const label = pin.el.label?.trim() || '';
  const pieces = await printedLabel(page, build, label).catch(() => []);
  if (!valid()) return null;
  const target = pieces[0]?.frac ?? box;
  if (target && !API_OUT && widthPoints > 0 && heightPoints > 0) {
    const [x, y, width, height] = target;
    try {
      // POST /api/pick is a viewer computation. Do not enter the composer or its offline queue.
      const { data } = await api('POST /api/pick', {
        body: {
          doc: DOC || undefined,
          pdf_build: build,
          page,
          frac: target,
          x0: x * widthPoints,
          y0: y * heightPoints,
          x1: (x + width) * widthPoints,
          y1: (y + height) * heightPoints,
        },
        silent: true,
        within: 2000,
      });
      if (!valid()) return null;
      if (!isRefusal(data) && data.pdf_build === build && data.page === page && (!data.doc || data.doc === DOC)) {
        const frac = figureSelection(pin, data, figure);
        if (frac) return { kind: 'element', page, pieces: [{ page, frac }] };
      }
    } catch {
      // Offline or no map: still show the verified figure or its printed label.
    }
  }
  if (!valid()) return null;
  if (pieces.length) return { kind: 'context', page, pieces };
  if (parent && (parent[2] < 1 || parent[3] < 1)) return { kind: 'context', page, pieces: [{ page, frac: parent }] };
  return { kind: 'page', page, pieces: [] };
}
export { readFigureElement };
