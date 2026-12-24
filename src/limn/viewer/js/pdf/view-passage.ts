// Selection and search share the PDF text runs, character measurements and column boundaries.
// Keep the original spelling: a folded unit is only a way to look up its printed cluster.
import { SEARCH_BREAK, searchHeight, searchPieceBox, type SearchPage } from './flow.ts';

type Passage = { quote: string; pieces: number[][] };
interface PassageLine {
  index: number;
  raw: string;
  units: number[];
  bounds: number[];
  centre: number;
  fontSize: number;
  glyph: (index: number) => number[];
}
type PassageRun = { line: PassageLine; first: number; last: number };
// The widest first-line or list indent in em, as searchJoin's.
const PARAGRAPH_INDENT = 2.5;
// The widest line pitch that joins two lines, in em, on a page set closer than that; and the widest a page's own usual
// pitch may be. Word's double spacing is 2.3em in Times and 2.9em in a Hangul font.
const PITCH_JOIN = 2.25;
const PITCH_MAX = 3;
const widestPitches = new WeakMap<SearchPage, number>();
const passagePages = new WeakMap<SearchPage, (PassageLine | null)[]>();

// Stay bounded on diagrams, outlined lettering and malformed text layers. A page or line the
// pointer cannot measure cheaply remains selectable as an area.
function passageLines(page: SearchPage) {
  const cached = passagePages.get(page);
  if (cached) return cached;
  if (page.items.length > 8192 || page.lines.length > 512 || page.flow.t.length > 65536) return [];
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
    const fontSize = (line.box.size * Math.hypot(page.vt[0], page.vt[1])) / page.h;
    return { index, raw, units, bounds, centre: bounds[1] + bounds[3] / 2, fontSize, glyph };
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

// Nearest printed cluster, allowing word spacing within one run but not the gutter beyond it.
// Only bridge vertical whitespace between two nearby rows of text at this x.
function passagePoint(page: SearchPage, x: number, y: number) {
  const lines = passageLines(page),
    aspect = page.w / page.h;
  type Hit = { line: PassageLine; position: number; distance: number };
  let hit: Hit | null = null,
    above: Hit | null = null,
    below: Hit | null = null;
  for (const line of lines) {
    if (!line) continue;
    const [left, top, width, height] = line.bounds;
    const slack = height / 8;
    if (
      x < left - slack / aspect ||
      x > left + width + slack / aspect ||
      y < top - line.fontSize ||
      y > top + height + line.fontSize
    )
      continue;
    const next = clusterAt(line, x);
    for (const position of [next - 1, next]) {
      if (position < 0 || position >= line.units.length) continue;
      const [start, upper, span, depth] = line.glyph(position);
      const across = Math.abs(x - start - span / 2),
        down = Math.abs(y - upper - depth / 2);
      if (span <= 0 || depth <= 0 || (across - span / 2) * aspect > line.fontSize / 2) continue;
      // A letter owns its edges even if the centre of a narrow neighbour is closer.
      const distance = Math.hypot(across * aspect, down) + (across > span / 2 ? 1 : 0);
      const candidate = { line, position, distance };
      if (down <= depth / 2 + slack) {
        if (!hit || distance < hit.distance) hit = candidate;
      } else if (line.centre < y) {
        if (
          !above ||
          line.centre > above.line.centre ||
          (line.centre === above.line.centre && distance < above.distance)
        )
          above = candidate;
      } else if (
        !below ||
        line.centre < below.line.centre ||
        (line.centre === below.line.centre && distance < below.distance)
      )
        below = candidate;
    }
  }
  if (hit) return hit;
  // Beside a short line, keep the longer neighbour only in the whitespace between
  // the two lines. A blank margin has no text endpoint of its own.
  const upper = above?.line,
    lower = below?.line;
  if (upper && !lower && lines.some((line) => line && line.bounds[1] >= y && neighbouringRows(page, upper, line)))
    return above;
  if (
    lower &&
    !upper &&
    lines.some((line) => line && line.bounds[1] + line.bounds[3] <= y && neighbouringRows(page, line, lower))
  )
    return below;
  if (!above || !below || !neighbouringRows(page, above.line, below.line)) return null;
  return y - above.line.centre <= below.line.centre - y ? above : below;
}

// A fast first move can skip every intermediate letter. Seed the drag with the
// pressed glyph, using interior points so replay cannot select its neighbours.
function passageSeed(page: SearchPage, x: number, y: number) {
  const hit = passagePoint(page, x, y);
  if (!hit) return;
  const [left, top, width, height] = hit.line.glyph(hit.position);
  return [left + width / 4, top + height / 4, width / 2, height / 2];
}

function passageTextAt(page: SearchPage, x: number, y: number) {
  return !!passagePoint(page, x, y);
}

// Whether piece `index` is the number that the lineno package writes after a line's text, in the margin to its left.
// PDF.js puts it on a line of its own when the text ends in a superscript, and a text that starts with one stands a
// little higher.
function marginNumber(page: SearchPage, index: number) {
  const text = page.lines[index - 1]?.box,
    { box, t: digits } = page.lines[index] || {};
  return (
    !!text && !!box && Math.abs(box.y - text.y) < text.size * 0.5 && box.x1 < text.x0 && /^\d+$/.test(digits.trim())
  );
}

// Whether a line is one piece of text, its margin number aside. A line in more pieces is a table's row, whose cells
// need their own alignment, or a formula that PDF.js took apart.
function wholeLine(page: SearchPage, { index }: PassageLine) {
  const { box, plain } = page.lines[index],
    before = page.lines[index - 1]?.box;
  if (plain) return true;
  return !!box && marginNumber(page, index + 1) && !(before && Math.abs(before.y - box.y) < box.size * 0.65);
}

// Whether two whole lines stand at one column's left edge or a paragraph's indent from it. A paragraph's short last
// line and the next one's indented first line share no other edge or centre, and may not even overlap.
function sameMargin(page: SearchPage, one: PassageLine, other: PassageLine) {
  return (
    wholeLine(page, one) &&
    wholeLine(page, other) &&
    (Math.abs(one.bounds[0] - other.bounds[0]) * page.w) / page.h <=
      Math.max(one.fontSize, other.fontSize) * PARAGRAPH_INDENT
  );
}

// The type size that most of a line's letters are set in. A word of code in a font scaled to match is no new size.
function textSize(page: SearchPage, { index }: PassageLine) {
  const letters = new Map<number, number>();
  for (const part of page.lines[index].parts) {
    const item = page.items[part.i],
      size = searchHeight(item.transform);
    letters.set(size, (letters.get(size) ?? 0) + item.str.trim().length);
  }
  return [...letters].reduce((most, next) => (next[1] > most[1] ? next : most))[0];
}

// Whether two lines are set in one type size, to a rounding.
function sameSize(page: SearchPage, one: PassageLine, other: PassageLine) {
  return Math.abs(textSize(page, one) - textSize(page, other)) <= 0.1;
}

// The widest line pitch, in em, that still joins two lines of a page: a page whose usual pitch is wider, a double-spaced
// one, joins at its own. The usual pitch is the median of its consecutive lines', the lower of two.
function widestPitch(page: SearchPage) {
  const cached = widestPitches.get(page);
  if (cached) return cached;
  const lines = passageLines(page);
  const pitches = lines.flatMap((line, index) => {
    const next = lines[index + 1];
    if (!line || !next) return [];
    const pitch = (next.centre - line.centre) / Math.max(line.fontSize, next.fontSize);
    return pitch >= 0.65 && pitch <= PITCH_MAX ? [pitch] : [];
  });
  pitches.sort((one, other) => one - other);
  const widest = Math.max(PITCH_JOIN, (pitches[(pitches.length - 1) >> 1] ?? 0) * 1.1);
  widestPitches.set(page, widest);
  return widest;
}

// PDF.js may emit each row's neighbouring cells before returning to the same column. Search deliberately breaks there.
// For a directed drag require comparable type and a single line pitch.
function onePitch(page: SearchPage, previous: PassageLine, next: PassageLine) {
  const pitch = next.centre - previous.centre,
    fontSize = Math.max(previous.fontSize, next.fontSize);
  return (
    Math.min(previous.fontSize, next.fontSize) >= fontSize * 0.8 &&
    pitch >= fontSize * 0.65 &&
    pitch <= fontSize * widestPitch(page)
  );
}

// Whether the next row continues the flow of text, or is at one pitch and shares an edge or the centre. This also
// handles centred and right-aligned table entries.
function alignedRows(page: SearchPage, previous: PassageLine, next: PassageLine) {
  const [x, , span] = previous.bounds,
    [left, , width] = next.bounds;
  if (Math.min(x + span, left + width) <= Math.max(x, left)) return false;
  if (previous.index + 1 === next.index && page.flow.t[page.flow.rows[next.index].at - 1] !== SEARCH_BREAK.HARD)
    return true;
  return (
    onePitch(page, previous, next) &&
    [0, 0.5, 1].some(
      (alignment) =>
        (Math.abs(x + alignment * span - (left + alignment * width)) * page.w) / page.h <=
        Math.max(previous.fontSize, next.fontSize) * 0.5,
    )
  );
}

// Whether the next line starts a paragraph after the last line of another. An indent says nothing across a change of
// type size: a heading or a footnote starts there too.
function indentedRows(page: SearchPage, previous: PassageLine, next: PassageLine) {
  const following =
    previous.index + 1 === next.index || (previous.index + 2 === next.index && marginNumber(page, next.index - 1));
  return (
    following && onePitch(page, previous, next) && sameMargin(page, previous, next) && sameSize(page, previous, next)
  );
}

function neighbouringRows(page: SearchPage, previous: PassageLine, next: PassageLine) {
  return alignedRows(page, previous, next) || indentedRows(page, previous, next);
}

// Read only rows that intersect the two endpoints' common column. Reject a split or
// ambiguous row instead of walking sideways into another cell or skipping over it.
function passageRows(page: SearchPage, lines: (PassageLine | null)[], first: PassageLine, last: PassageLine) {
  if (first === last) return [first];
  if (first.centre >= last.centre) return [];
  const between = lines
    .filter((line): line is PassageLine => !!line && line.centre >= first.centre && line.centre <= last.centre)
    .sort((previous, next) => previous.centre - next.centre);
  const left = Math.max(first.bounds[0], last.bounds[0]),
    right = Math.min(first.bounds[0] + first.bounds[2], last.bounds[0] + last.bounds[2]);
  const shared = between.filter((line) => line.bounds[0] < right && line.bounds[0] + line.bounds[2] > left);
  // Paragraphs in one type size: a line that ends before the other end's indent shares its margin, not a stretch of
  // the column, and the two ends themselves may not share one. The margin numbers of this column, or of the next one,
  // are not in the text.
  const oneMargin = sameMargin(page, first, last);
  const rows = between.filter(
    (line) =>
      line === first ||
      line === last ||
      ((shared.includes(line) || (oneMargin && sameMargin(page, line, first))) && !marginNumber(page, line.index)),
  );
  if (
    (oneMargin || right > left) &&
    rows.every(
      (line, order) => sameSize(page, line, first) && (!order || neighbouringRows(page, rows[order - 1], line)),
    )
  )
    return rows;
  if (right <= left) return [];
  return shared.every((line, order) => !order || alignedRows(page, shared[order - 1], line)) ? shared : [];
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
  const [left, top, width, height] = frac,
    right = left + width,
    bottom = top + height;
  const lines = passageLines(page);
  const start = passagePoint(page, downhill ? left : right, top);
  const end = passagePoint(page, downhill ? right : left, bottom);
  const stream: PassageRun[] = [],
    inside: PassageRun[] = [];
  if (start && end) {
    for (const line of passageRows(page, lines, start.line, end.line)) {
      const from = line === start.line ? start.position : 0;
      const to = line === end.line ? end.position : line.units.length - 1;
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
export { passageChoices, passageSeed, passageTextAt };
export type { Passage };
