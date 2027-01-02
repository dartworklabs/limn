// Where each character of a page's text items stands, from the glyphs PDF.js draws. A text item gives only its whole
// width: the words of a justified line, the wider space after a sentence and tracked letters are not in it. The
// operator list has every glyph's advance and every adjustment between two, so the positions are read, not estimated.
import { placedLetters } from '../platform/text-fold.ts';

/** One drawn glyph in the page's PDF units: the text it stands for, where it starts and where its advance ends. */
interface GlyphSpot {
  text: string;
  x: number;
  y: number;
  endX: number;
  endY: number;
}
/** What the text operators change (PDF 32000-1, 9.3 and 9.4). `advance` is a glyph width unit in em. */
interface TextState {
  page: number[];
  text: number[];
  x: number;
  y: number;
  lineX: number;
  lineY: number;
  leading: number;
  size: number;
  advance: number;
  charSpacing: number;
  wordSpacing: number;
  stretch: number;
  rise: number;
}
const IDENTITY = [1, 0, 0, 1, 0, 0];
// How far, in PDF units, a glyph may stand from the start of the text item it opens.
const SAME_SPOT = 0.05;
// How far, in em, the glyphs' end may stand from the end of their text item before they are not its glyphs.
const SAME_END = 0.05;

/** The numbers of an operator's argument, or null when it is anything but `count` finite numbers. */
function numbers(value: unknown, count: number): number[] | null {
  const list: unknown[] | null = Array.isArray(value)
    ? value
    : value instanceof Float32Array || value instanceof Float64Array
      ? Array.from(value)
      : null;
  return list?.length === count &&
    list.every((entry): entry is number => typeof entry === 'number' && Number.isFinite(entry))
    ? list
    : null;
}

/** The matrix that applies `inner` first and `outer` after it. */
function combined(outer: number[], inner: number[]) {
  return [
    outer[0] * inner[0] + outer[2] * inner[1],
    outer[1] * inner[0] + outer[3] * inner[1],
    outer[0] * inner[2] + outer[2] * inner[3],
    outer[1] * inner[2] + outer[3] * inner[3],
    outer[0] * inner[4] + outer[2] * inner[5] + outer[4],
    outer[1] * inner[4] + outer[3] * inner[5] + outer[5],
  ];
}

/** Moves the text position along the line by a glyph or an adjustment, both in unstretched text units. */
function advance(state: TextState, distance: number) {
  state.x += distance * state.stretch;
}

/** The text position in the page's PDF units. */
function pen(state: TextState) {
  const matrix = combined(state.page, state.text);
  return [
    matrix[0] * state.x + matrix[2] * (state.y + state.rise) + matrix[4],
    matrix[1] * state.x + matrix[3] * (state.y + state.rise) + matrix[5],
  ];
}

/** Adds the glyphs of one showText argument to `spots` and moves the text position past them. */
function showGlyphs(state: TextState, shown: unknown, spots: GlyphSpot[]) {
  if (!Array.isArray(shown)) return;
  const run: unknown[] = shown;
  for (const entry of run) {
    if (typeof entry === 'number') {
      advance(state, (-entry * state.size) / 1000);
      continue;
    }
    if (typeof entry !== 'object' || entry === null || !('width' in entry) || typeof entry.width !== 'number') continue;
    const [x, y] = pen(state);
    advance(state, entry.width * state.size * state.advance);
    const [endX, endY] = pen(state);
    if ('unicode' in entry && typeof entry.unicode === 'string' && entry.unicode.trim())
      spots.push({ text: placedLetters(entry.unicode), x, y, endX, endY });
    advance(state, state.charSpacing + ('isSpace' in entry && entry.isSpace === true ? state.wordSpacing : 0));
  }
}

/** Every glyph a page draws, in drawing order, blank ones left out. `codes` are the running build's operator codes and
 * `glyphUnit` answers a font's width unit in em (0.001 unless the font says otherwise). An operator that is unknown or
 * malformed is passed over: textEdges takes only glyphs that end where their text item does. Pure. */
function drawnGlyphs(list: PdfOperatorList, codes: Record<string, number>, glyphUnit: (font: string) => number) {
  const spots: GlyphSpot[] = [],
    saved: TextState[] = [];
  let state: TextState = {
    page: IDENTITY,
    text: IDENTITY,
    x: 0,
    y: 0,
    lineX: 0,
    lineY: 0,
    leading: 0,
    size: 0,
    advance: 0.001,
    charSpacing: 0,
    wordSpacing: 0,
    stretch: 1,
    rise: 0,
  };
  const transform = (matrix: number[] | null) => {
    if (matrix) state.page = combined(state.page, matrix);
  };
  const place = (matrix: number[]) => {
    state.text = matrix;
    state.x = state.y = state.lineX = state.lineY = 0;
  };
  const move = (x: number, y: number) => {
    state.x = state.lineX += x;
    state.y = state.lineY += y;
  };
  const setFont = (name: unknown, size: unknown) => {
    if (typeof name !== 'string' || typeof size !== 'number') return;
    state.size = size;
    state.advance = glyphUnit(name);
  };
  const save = () => {
    saved.push({ ...state });
  };
  const restore = () => {
    state = saved.pop() ?? state;
  };
  // One number argument, or 0 for anything else.
  const scalar = (args: unknown[]) => numbers(args, 1)?.[0] ?? 0;
  const actions: Record<string, (args: unknown[]) => void> = {
    save,
    restore,
    transform: (args) => {
      transform(numbers(args, 6));
    },
    beginGroup: save,
    endGroup: restore,
    paintFormXObjectBegin: (args) => {
      save();
      transform(numbers(args[0], 6));
    },
    paintFormXObjectEnd: restore,
    beginText: () => {
      place(IDENTITY);
    },
    setTextMatrix: (args) => {
      place(numbers(args[0], 6) ?? IDENTITY);
    },
    moveText: (args) => {
      const offset = numbers(args, 2);
      if (offset) move(offset[0], offset[1]);
    },
    setLeadingMoveText: (args) => {
      const offset = numbers(args, 2);
      if (!offset) return;
      state.leading = offset[1];
      move(offset[0], offset[1]);
    },
    nextLine: () => {
      move(0, state.leading);
    },
    setLeading: (args) => {
      state.leading = -scalar(args);
    },
    setCharSpacing: (args) => {
      state.charSpacing = scalar(args);
    },
    setWordSpacing: (args) => {
      state.wordSpacing = scalar(args);
    },
    setHScale: (args) => {
      state.stretch = scalar(args) / 100;
    },
    setTextRise: (args) => {
      state.rise = scalar(args);
    },
    setFont: (args) => {
      setFont(args[0], args[1]);
    },
    setGState: (args) => {
      for (const entry of Array.isArray(args[0]) ? args[0] : [])
        if (Array.isArray(entry) && entry[0] === 'Font' && Array.isArray(entry[1])) setFont(entry[1][0], entry[1][1]);
    },
    showText: (args) => {
      showGlyphs(state, args[0], spots);
    },
  };
  const byCode = new Map(Object.entries(actions).map(([name, action]) => [codes[name], action]));
  list.fnArray.forEach((code, index) => {
    const args = list.argsArray[index];
    byCode.get(code)?.(Array.isArray(args) ? args : []);
  });
  return spots;
}

/** Where each character of `item` starts along the item, in PDF units from its own start, with the end of the last one
 * after them - `item.str.length + 1` numbers that never go back - read from the glyphs from `first` on, and the glyph
 * after them; or null when those are not the item's glyphs. A space, which PDF.js makes from a gap, reaches from one
 * glyph's end to the next one's start. The letters of a ligature share its width evenly. */
function itemEdges(item: PdfTextItem, glyphs: GlyphSpot[], first: number): { edges: number[]; next: number } | null {
  const [runX, runY, upX, upY, originX, originY] = item.transform;
  const run = Math.hypot(runX, runY);
  const along = (x: number, y: number) => ((x - originX) * runX + (y - originY) * runY) / run;
  const edges: number[] = [];
  let next = first,
    end = 0;
  while (edges.length < item.str.length) {
    const at = edges.length;
    if (!item.str[at].trim()) {
      edges.push(end);
      continue;
    }
    if (next >= glyphs.length) return null;
    const glyph = glyphs[next++];
    const text = item.str.startsWith(glyph.text, at) ? glyph.text : glyph.text.normalize('NFKC');
    if (!text || !item.str.startsWith(text, at)) return null;
    // An accent set over its letter goes back; the letters keep their reading order.
    const start = Math.max(along(glyph.x, glyph.y), edges[at - 1] ?? 0),
      stop = Math.max(along(glyph.endX, glyph.endY), start);
    for (let i = 0; i < text.length; i++) edges.push(start + ((stop - start) * i) / text.length);
    end = stop;
  }
  // A trailing space reaches to the end of the item: the glyph that closes it belongs to the next one.
  if (item.str !== item.str.trimEnd()) end = Math.max(end, item.width);
  edges.push(end);
  return Math.abs(end - item.width) <= SAME_END * Math.hypot(upX, upY) ? { edges, next } : null;
}

/** The character edges of each text item of a page (itemEdges), or null where the drawn glyphs do not match it: blank or
 * right-to-left text, vertical fonts, or text PDF.js reads and draws differently. Items and glyphs are both in drawing
 * order, so each item's glyphs are looked for after the ones before it. Pure. */
function textEdges(items: PdfTextItem[], glyphs: GlyphSpot[]): (number[] | null)[] {
  let cursor = 0,
    // Looking past glyphs that belong to no item stays proportional to the page.
    budget = 8 * (glyphs.length + items.length);
  return items.map((item) => {
    if (typeof item.str !== 'string' || !item.str.trim() || ('dir' in item && item.dir === 'rtl')) return null;
    if (!Array.isArray(item.transform) || !(Math.hypot(item.transform[0], item.transform[1]) > 0)) return null;
    for (let i = cursor; i < glyphs.length && budget > 0; i++, budget--) {
      if (
        Math.abs(glyphs[i].x - item.transform[4]) > SAME_SPOT ||
        Math.abs(glyphs[i].y - item.transform[5]) > SAME_SPOT
      )
        continue;
      const found = itemEdges(item, glyphs, i);
      if (!found) continue;
      cursor = found.next;
      return found.edges;
    }
    return null;
  });
}
export { drawnGlyphs, textEdges };
