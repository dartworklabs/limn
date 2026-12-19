// Selection and search share the PDF text runs, character measurements and column boundaries.
// Keep the original spelling: a folded unit is only a way to look up its printed cluster.
import { SEARCH_BREAK, searchPieceBox, type SearchPage } from './flow.ts';

type Passage = { quote: string; pieces: number[][] };
interface PassageLine {
  index: number;
  raw: string;
  units: number[];
  bounds: number[];
  glyph: (index: number) => number[];
}
type PassageRun = { line: PassageLine; first: number; last: number };
const passagePages = new WeakMap<SearchPage, (PassageLine | null)[]>();

// Stay bounded on diagrams, outlined lettering and malformed text layers. A page or line the
// pointer cannot measure cheaply remains selectable as an area.
function passageLines(page: SearchPage) {
  const cached = passagePages.get(page);
  if (cached) return cached;
  const lines = page.lines.map((line, index): PassageLine | null => {
    if (!line.box || line.at[line.at.length - 1] > 2048 || line.t.length > 2048 || line.parts.length > 512) return null;
    // Binary search requires left-to-right advances on the displayed page.
    let previous = -Infinity;
    for (const part of line.parts) {
      const item = page.items[part.i];
      if (!item.str.trim()) continue;
      if ('dir' in item && item.dir !== 'ltr') return null;
      const matrix = item.transform;
      const along = page.vt[0] * matrix[0] + page.vt[2] * matrix[1];
      const across = page.vt[1] * matrix[0] + page.vt[3] * matrix[1];
      const start = page.vt[0] * matrix[4] + page.vt[2] * matrix[5];
      if (!(along > 0) || Math.abs(across) > along * 0.001 || start < previous) return null;
      previous = start;
    }
    const units: number[] = [];
    for (let i = 0; i < line.t.length; i++) {
      if (line.at[i] !== line.at[i - 1] && line.t[i] !== ' ') units.push(i);
    }
    if (!units.length) return null;
    const bounds = searchPieceBox(page, [index, units[0], units[units.length - 1] + 1]);
    if (!bounds.every(Number.isFinite) || bounds[2] <= 0 || bounds[3] <= 0) return null;
    const raw = line.parts.map((part) => page.items[part.i].str).join('');
    const measured = new Map<number, number[]>();
    function glyph(position: number) {
      let box = measured.get(position);
      if (!box) {
        box = searchPieceBox(page, [index, units[position], units[position] + 1]);
        measured.set(position, box);
      }
      return box;
    }
    return { index, raw, units, bounds, glyph };
  });
  passagePages.set(page, lines);
  return lines;
}

// The first printed cluster whose centre is at or beyond the requested horizontal position.
function clusterAt(line: PassageLine, x: number, after = false) {
  let low = 0,
    high = line.units.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    const box = line.glyph(middle);
    const centre = box[0] + box[2] / 2;
    if (after ? centre <= x : centre < x) low = middle + 1;
    else high = middle;
  }
  return low;
}

// Reject the gap between columns. A slight allowance at a letter's edge accounts for the
// difference between the PDF's advances and the canvas font used to measure partial text runs.
function passagePoint(lines: (PassageLine | null)[], x: number, y: number, aspect: number) {
  let best = Infinity,
    hit: { index: number; position: number } | null = null;
  for (const line of lines) {
    if (!line) continue;
    const [left, top, width, height] = line.bounds;
    const slack = height / 8;
    if (x < left - slack / aspect || x > left + width + slack / aspect || y < top - slack || y > top + height + slack)
      continue;
    const next = clusterAt(line, x);
    for (const position of [next - 1, next]) {
      if (position < 0 || position >= line.units.length) continue;
      const [start, upper, span, depth] = line.glyph(position);
      const across = Math.abs(x - start - span / 2),
        down = Math.abs(y - upper - depth / 2);
      if (span <= 0 || depth <= 0 || across > span / 2 + slack / aspect || down > depth / 2 + slack) continue;
      // A wide letter still owns its edges even if the centre of a narrow neighbour is closer.
      const distance = Math.hypot(across * aspect, down) + (across > span / 2 || down > depth / 2 ? 1 : 0);
      if (distance < best) {
        best = distance;
        hit = { index: line.index, position };
      }
    }
  }
  return hit;
}

function passageFrom(page: SearchPage, runs: PassageRun[]): Passage | null {
  if (!runs.length) return null;
  const pieces: number[][] = [],
    text: string[] = [];
  for (const { line, first, last } of runs) {
    const from = line.units[first],
      to = line.units[last] + 1;
    const offsets = page.lines[line.index].at;
    let end = to;
    while (end < offsets.length - 1 && offsets[end] === offsets[to - 1]) end++;
    text.push(line.raw.slice(offsets[from], offsets[end]));
    const piece =
      first === 0 && last === line.units.length - 1
        ? line.bounds.slice()
        : searchPieceBox(page, [line.index, from, to]);
    if (!piece.every(Number.isFinite) || piece[2] <= 0 || piece[3] <= 0) return null;
    pieces.push(piece);
  }
  return { quote: text.join(' ').replace(/\s+/g, ' ').trim(), pieces };
}

function passageChoices(page: SearchPage, frac: number[], downhill: boolean) {
  if (page.items.length > 8192 || page.lines.length > 512 || page.flow.t.length > 65536)
    return { text: null, inside: null };
  const [left, top, width, height] = frac,
    right = left + width,
    bottom = top + height;
  const lines = passageLines(page);
  const start = passagePoint(lines, downhill ? left : right, top, page.w / page.h);
  const end = passagePoint(lines, downhill ? right : left, bottom, page.w / page.h);
  const stream: PassageRun[] = [],
    inside: PassageRun[] = [];
  if (start && end && start.index <= end.index) {
    for (let i = start.index; i <= end.index; i++) {
      const line = lines[i];
      // Adjacent rows in the PDF stream can belong to non-overlapping columns.
      const previous = stream[stream.length - 1]?.line.bounds;
      if (
        !line ||
        (previous &&
          (page.flow.t[page.flow.rows[i].at - 1] === SEARCH_BREAK.HARD ||
            previous[0] + previous[2] <= line.bounds[0] ||
            line.bounds[0] + line.bounds[2] <= previous[0]))
      ) {
        stream.length = 0;
        break;
      }
      const from = i === start.index ? start.position : 0;
      const to = i === end.index ? end.position : line.units.length - 1;
      stream.push({ line, first: Math.min(from, to), last: Math.max(from, to) });
    }
  }
  for (const line of lines) {
    if (!line) continue;
    const [x, y, span, depth] = line.bounds;
    if (x > right || x + span < left || y > bottom || y + depth < top) continue;
    const first = clusterAt(line, left),
      last = clusterAt(line, right, true) - 1;
    if (first > last) continue;
    if (page.lines[line.index].parts.length === 1 && (y + depth / 2 < top || y + depth / 2 > bottom)) continue;
    if (page.lines[line.index].parts.length === 1 || (y >= top && y + depth <= bottom)) {
      inside.push({ line, first, last });
      continue;
    }
    // Only the edges of a rectangle can cut through a line. Mixed font sizes may put some
    // centres outside it even when their neighbours are inside.
    let begin = first;
    for (let i = first; i <= last; i++) {
      const box = line.glyph(i),
        centre = box[1] + box[3] / 2;
      if (centre >= top && centre <= bottom) continue;
      if (i > begin) inside.push({ line, first: begin, last: i - 1 });
      begin = i + 1;
    }
    if (begin <= last) inside.push({ line, first: begin, last });
  }
  return { text: passageFrom(page, stream), inside: passageFrom(page, inside) };
}
export { passageChoices };
export type { Passage };
