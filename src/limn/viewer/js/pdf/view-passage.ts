// Selection and search share the PDF text runs, character measurements and column boundaries.
// Keep the original spelling: a folded unit is only a way to look up its printed cluster.
import {
  PASSAGE_LIMIT,
  SEARCH_BREAK,
  searchGutter,
  searchHeight,
  searchIsMended,
  searchLetters,
  searchPieceBox,
  type SearchPage,
} from './flow.ts';

type Passage = { quote: string; pieces: number[][] };
interface PassageLine {
  index: number;
  raw: string;
  units: number[];
  runs: PassageSpan[];
  bounds: number[];
  centre: number;
  fontSize: number;
  glyph: (index: number) => number[];
}
// A stretch of a line's units whose letters go rightwards. A line has one, unless it is put together from several rows
// (searchStacks): a subscript starts under the superscript written before it, and a denominator under its numerator.
type PassageSpan = { from: number; to: number };
type PassageRun = { line: PassageLine; first: number; last: number };
// The widest first-line or list indent in em, as searchJoin's.
const PARAGRAPH_INDENT = 2.5;
// The widest line pitch that joins two lines, in em, on a page set closer than that; and the widest a page's own usual
// pitch may be. Word's double spacing is 2.3em in Times and 2.9em in a Hangul font.
const PITCH_JOIN = 2.25;
const PITCH_MAX = 3;
const widestPitches = new WeakMap<SearchPage, number>();
const passagePages = new WeakMap<SearchPage, (PassageLine | null)[]>();

// Stay bounded on outlined lettering and malformed text layers. A page or line the pointer cannot measure cheaply
// remains selectable as an area. What a page costs, once and for each step of a drag, grows with its text items
// (PASSAGE_LIMIT), so the lines need no limit of their own.
function passageLines(page: SearchPage) {
  const cached = passagePages.get(page);
  if (cached) return cached;
  if (page.items.length > PASSAGE_LIMIT.ITEMS || page.flow.t.length > PASSAGE_LIMIT.LETTERS) return [];
  const lines = page.lines.map((line, index): PassageLine | null => {
    if (!line.box || line.at[line.at.length - 1] > 2048 || line.t.length > 2048 || line.parts.length > 512) return null;
    // Binary search requires left-to-right advances on the displayed page. In a line put together from several rows one
    // that steps back, as a letter does under its accent, starts another stretch and costs the other rows nothing.
    const stacked = searchIsMended(line),
      turns: number[] = [];
    let previous = -Infinity;
    for (const part of line.parts) {
      const item = page.items[part.i];
      if (!item.str.trim()) continue;
      if ('dir' in item && item.dir !== 'ltr') return null;
      const matrix = item.transform;
      const along = page.vt[0] * matrix[0] + page.vt[2] * matrix[1];
      const across = page.vt[1] * matrix[0] + page.vt[3] * matrix[1];
      const start = page.vt[0] * matrix[4] + page.vt[2] * matrix[5];
      if (!(along > 0) || Math.abs(across) > along * 0.001 || (start < previous && !stacked)) return null;
      if (part.joint || start < previous) turns.push(part.from);
      previous = start;
    }
    const units: number[] = [];
    for (let i = 0; i < line.t.length; i++) {
      if (line.at[i] !== line.at[i - 1] && line.t[i] !== ' ') units.push(i);
    }
    if (!units.length) return null;
    const bounds = searchPieceBox(page, [index, units[0], units[units.length - 1] + 1]);
    if (!bounds.every(Number.isFinite) || bounds[2] <= 0 || bounds[3] <= 0) return null;
    const runs: PassageSpan[] = [{ from: 0, to: units.length }];
    for (const turn of turns) {
      const from = units.findIndex((unit) => line.at[unit] >= turn),
        last = runs[runs.length - 1];
      if (from <= last.from) continue;
      last.to = from;
      runs.push({ from, to: units.length });
    }
    const raw = searchLetters(page, index);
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
    const [, top, , height] = stacked ? glyph(textUnit(page, line, units)) : bounds;
    return { index, raw, units, runs, bounds, centre: top + height / 2, fontSize, glyph };
  });
  passagePages.set(page, lines);
  return lines;
}

// The first unit of a line put together from several rows that stands on the baseline of the line's text, in its size: a
// formula reaches further over the text than under it or the other way, and the line's centre is its text's. The first of
// all where there is none.
function textUnit(page: SearchPage, { box, parts, at }: SearchPage['lines'][number], units: number[]) {
  const text = parts.find((part) => {
    const item = page.items[part.i],
      { transform: matrix } = item,
      baseline = (matrix[5] * matrix[0] - matrix[4] * matrix[1]) / Math.hypot(matrix[0], matrix[1]);
    return (
      item.str.trim() && box && Math.abs(baseline - box.y) < 0.01 && Math.abs(searchHeight(matrix) - box.size) < 0.01
    );
  });
  return text
    ? Math.max(
        0,
        units.findIndex((place) => at[place] >= text.from),
      )
    : 0;
}

// The first printed cluster of a stretch whose centre is at or beyond the requested horizontal position, or its end.
function clusterAt(line: PassageLine, { from, to }: PassageSpan, x: number, after = false) {
  let low = from,
    high = to;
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
    const near = line.runs.flatMap((run) => {
      const next = clusterAt(line, run, x);
      return [next - 1, next].filter((position) => position >= run.from && position < run.to);
    });
    for (const position of near) {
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

// Whether two lines stand at one column's left edge or a paragraph's indent from it. A paragraph's short last line and
// the next one's indented first line share no other edge or centre, and may not even overlap. Only a line in one piece
// has a margin: one in more pieces is a table's row, whose cells need their own alignment, or a formula that PDF.js took
// apart.
function sameMargin(page: SearchPage, one: PassageLine, other: PassageLine) {
  return (
    page.lines[one.index].plain &&
    page.lines[other.index].plain &&
    (Math.abs(one.bounds[0] - other.bounds[0]) * page.w) / page.h <=
      Math.max(one.fontSize, other.fontSize) * PARAGRAPH_INDENT
  );
}

// The left and right edge, in page fractions, of the column of text that holds a point on a page set in two columns
// (searchGutter); null on any other page, and at a line that runs across both, whose reader wants all of it.
function columnAt(page: SearchPage, x: number, y: number): [number, number] | null {
  const gutter = searchGutter(page.lines),
    [scale, skew, , , offset] = page.vt;
  if (!gutter || skew) return null;
  const rounding = 0.5 / page.w,
    [from, to] = gutter.map((edge) => (scale * edge + offset) / page.w),
    onLeft = x < (from + to) / 2;
  let left = Infinity,
    right = -Infinity;
  for (const line of passageLines(page)) {
    if (!line) continue;
    const [start, , width] = line.bounds,
      before = start + width <= to + rounding,
      after = start >= from - rounding;
    if (before && after) continue; // between the columns, as a page number is
    if (!before && !after && Math.abs(y - line.centre) <= line.fontSize) return null;
    if (!(onLeft ? before : after)) continue;
    left = Math.min(left, start);
    right = Math.max(right, start + width);
  }
  return left < right ? [left, right] : null;
}

// How far over or under a line, in em, a press still means that line: a little into anything, and further into the white
// space between two lines, such as a heading's. The shortest line, in em, that is a paragraph of its own rather than a
// label or a piece of a formula.
const PRESS_REACH = 1.5;
const PRESS_REACH_BETWEEN = 2.5;
const LONE_LINE_MIN = 4;

// The line of text a press at a point is meant for: the one under it, else the nearest over or under it.
function pressedLine(page: SearchPage, x: number, y: number): PassageLine | null {
  const hit = passagePoint(page, x, y);
  if (hit) return hit.line;
  const lines = passageLines(page).filter((line): line is PassageLine => !!line);
  // How far the point stands from a line, down the page: over it when negative, 0 level with it.
  const away = ({ bounds: [, top, , height] }: PassageLine) =>
    y < top ? y - top : y > top + height ? y - top - height : 0;
  const over = lines.filter(({ bounds: [left, , width] }) => x >= left && x <= left + width);
  if (!over.length) return null;
  const nearest = over.reduce((least, line) => (Math.abs(away(line)) < Math.abs(away(least)) ? line : least)),
    gap = away(nearest),
    [left, , width] = nearest.bounds;
  // Whether a line of the same column stands on the point's other side, or level with it.
  const between = lines.some(
    (line) =>
      line !== nearest &&
      line.bounds[0] < left + width &&
      line.bounds[0] + line.bounds[2] > left &&
      away(line) * gap <= 0 &&
      Math.abs(away(line)) <= nearest.fontSize * PRESS_REACH_BETWEEN,
  );
  return Math.abs(gap) <= nearest.fontSize * (between ? PRESS_REACH_BETWEEN : PRESS_REACH) ? nearest : null;
}

// The width of a line's first word, in page fractions.
function firstWord(page: SearchPage, line: PassageLine) {
  const space = page.lines[line.index].t.indexOf(' ', line.units[0]),
    end = space < 0 ? line.units.length : line.units.filter((unit) => unit < space).length,
    [left] = line.glyph(0),
    [start, , width] = line.glyph(end - 1);
  return start + width - left;
}

// Whether the text wraps from one line down to the next. The search knows it of lines set to one right edge. Lines set
// flush left end where the next word did not fit: the room left to the widest line at their margin is less than that
// word. The next line stands at the same margin, or further out than a paragraph's indented first line.
function wrapsTo(page: SearchPage, from: PassageLine, to: PassageLine) {
  if (from.centre >= to.centre || !nextInFlow(page, from, to)) return false;
  if (page.flow.t[page.flow.rows[to.index].at - 1] !== SEARCH_BREAK.HARD) return true;
  if (!onePitch(page, from, to) || !sameSize(page, from, to) || !sameMargin(page, from, to)) return false;
  const letterSize = (to.fontSize * page.h) / page.w,
    left = to.bounds[0];
  if (left - from.bounds[0] > letterSize / 2) return false;
  const right = passageLines(page).reduce(
    (most, line) =>
      line && Math.abs(line.bounds[0] - left) <= letterSize / 2 && sameSize(page, line, to)
        ? Math.max(most, line.bounds[0] + line.bounds[2])
        : most,
    from.bounds[0] + from.bounds[2],
  );
  return from.bounds[0] + from.bounds[2] + letterSize / 5 + firstWord(page, to) > right;
}

// The printed paragraph a press at a point is meant for, as the stroke of a drag from its first letter to its last: the
// lines before and after the pressed one that the text wraps over, as far as they go down one column. Null where there
// is no paragraph: away from the text, at a cell with others beside it, at a label or a piece of a formula.
function paragraphStroke(page: SearchPage, x: number, y: number): { frac: number[]; downhill: boolean } | null {
  const pressed = pressedLine(page, x, y);
  if (!pressed) return null;
  const lines = passageLines(page);
  let first = pressed,
    last = pressed;
  for (let line: PassageLine | null | undefined = pressed; line;) {
    first = line;
    line = lines.find((other) => other && wrapsTo(page, other, first));
  }
  for (let line: PassageLine | null | undefined = pressed; line;) {
    last = line;
    line = lines.find((other) => other && wrapsTo(page, last, other));
  }
  if (first === last) {
    const beside = (line: PassageLine | null) =>
      !!line && line !== first && Math.abs(line.centre - first.centre) < first.fontSize / 2;
    if ((first.bounds[2] * page.w) / page.h < first.fontSize * LONE_LINE_MIN || lines.some(beside)) return null;
  }
  const [startX, startY, startWidth, startHeight] = first.glyph(0),
    [endX, endY, endWidth, endHeight] = last.glyph(last.units.length - 1);
  const start = startX + startWidth / 2,
    end = endX + endWidth / 2,
    // A numerator reaches into the line over it, and a denominator into the one under it, as far as their own middle.
    inset = ({ runs }: PassageLine) => (runs.length > 1 ? 1 / 2 : 1 / 8),
    top = startY + startHeight * inset(first),
    bottom = endY + endHeight * (1 - inset(last));
  const stroke = {
    frac: [Math.min(start, end), top, Math.abs(end - start), bottom - top],
    downhill: end >= start,
  };
  return stroke.frac[2] > 0 && passageText(page, stroke.frac, stroke.downhill) ? stroke : null;
}

// The type size that most of a line's letters are set in. A word of code in a font scaled to match is no new size. That
// of a line put together from several rows is its text's, for the scripts of its formulas may be more letters.
function textSize(page: SearchPage, { index }: PassageLine) {
  const line = page.lines[index];
  if (line.box && searchIsMended(line)) return line.box.size;
  const letters = new Map<number, number>();
  for (const part of line.parts) {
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

// Whether one line comes right after another in the page's text, which holds no margin number (searchFlow).
function nextInFlow({ flow }: SearchPage, previous: PassageLine, next: PassageLine) {
  const row = flow.rows[previous.index];
  return flow.rows[next.index].at === row.at + row.n + 1;
}

// Whether the next row continues the flow of text, or is at one pitch and shares an edge or the centre. This also
// handles centred and right-aligned table entries.
function alignedRows(page: SearchPage, previous: PassageLine, next: PassageLine) {
  const [x, , span] = previous.bounds,
    [left, , width] = next.bounds;
  if (Math.min(x + span, left + width) <= Math.max(x, left)) return false;
  if (nextInFlow(page, previous, next) && page.flow.t[page.flow.rows[next.index].at - 1] !== SEARCH_BREAK.HARD)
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
  return (
    nextInFlow(page, previous, next) &&
    onePitch(page, previous, next) &&
    sameMargin(page, previous, next) &&
    sameSize(page, previous, next)
  );
}

function neighbouringRows(page: SearchPage, previous: PassageLine, next: PassageLine) {
  return alignedRows(page, previous, next) || indentedRows(page, previous, next);
}

// Read only rows that intersect the two endpoints' common column. Reject a split or
// ambiguous row instead of walking sideways into another cell or skipping over it. The numbers in a margin, this
// column's or the next one's, are no rows of the text, nor is the text a row of the numbers.
function passageRows(page: SearchPage, lines: (PassageLine | null)[], first: PassageLine, last: PassageLine) {
  if (first === last) return [first];
  if (first.centre >= last.centre) return [];
  const { margin } = page.lines[first.index];
  const left = Math.max(first.bounds[0], last.bounds[0]),
    right = Math.min(first.bounds[0] + first.bounds[2], last.bounds[0] + last.bounds[2]);
  const shares = (line: PassageLine) => line.bounds[0] < right && line.bounds[0] + line.bounds[2] > left;
  // Paragraphs in one type size: a line that ends before the other end's indent shares its margin, not a stretch of
  // the column, and the two ends themselves may not share one.
  const oneMargin = sameMargin(page, first, last);
  // Only the rows that count are put in order: a figure has thousands of letters beside them.
  const rows = lines
    .filter(
      (line): line is PassageLine =>
        !!line &&
        line.centre >= first.centre &&
        line.centre <= last.centre &&
        (line === first ||
          line === last ||
          (page.lines[line.index].margin === margin && (shares(line) || (oneMargin && sameMargin(page, line, first))))),
    )
    .sort((previous, next) => previous.centre - next.centre);
  if (
    (oneMargin || right > left) &&
    rows.every(
      (line, order) => sameSize(page, line, first) && (!order || neighbouringRows(page, rows[order - 1], line)),
    )
  )
    return rows;
  if (right <= left) return [];
  const shared = rows.filter(shares);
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

// The text from the letter under one end of a drag to the letter under the other, or null when no text joins them. It is
// all a moving drag needs, at every step.
function passageText(page: SearchPage, [left, top, width, height]: number[], downhill: boolean): Passage | null {
  const right = left + width;
  const start = passagePoint(page, downhill ? left : right, top);
  const end = start && passagePoint(page, downhill ? right : left, top + height);
  if (!start || !end) return null;
  const runs = passageRows(page, passageLines(page), start.line, end.line).map((line): PassageRun => {
    const from = line === start.line ? start.position : 0;
    const to = line === end.line ? end.position : line.units.length - 1;
    return { line, first: Math.min(from, to), last: Math.max(from, to) };
  });
  return passageFrom(page, runs);
}

// The letters whose centres are in a rectangle, or null when it holds none.
function passageInside(page: SearchPage, [left, top, width, height]: number[]): Passage | null {
  const right = left + width,
    bottom = top + height;
  const inside: PassageRun[] = [];
  for (const line of passageLines(page)) {
    if (!line) continue;
    const [x, y, span, depth] = line.bounds;
    if (x > right || x + span < left || y > bottom || y + depth < top) continue;
    const within: { first: number; last: number }[] = [];
    for (const run of line.runs) {
      const first = clusterAt(line, run, left),
        last = clusterAt(line, run, right, true) - 1,
        before = within.at(-1);
      if (first > last) continue;
      if (before && before.last === first - 1) before.last = last;
      else within.push({ first, last });
    }
    if (page.lines[line.index].parts.length === 1 && (y + depth / 2 < top || y + depth / 2 > bottom)) continue;
    for (const { first, last } of within) {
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
  }
  return passageFrom(page, inside);
}

// What a finished drag can stand for: the text it follows and the letters inside its rectangle.
function passageChoices(page: SearchPage, frac: number[], downhill: boolean) {
  return { text: passageText(page, frac, downhill), inside: passageInside(page, frac) };
}
export { columnAt, paragraphStroke, passageChoices, passageInside, passageSeed, passageText, passageTextAt };
export type { Passage };
