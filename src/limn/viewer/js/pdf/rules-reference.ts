/** Locate the cited bibliography entry in the destination page's measured text, in PDF coordinates. */

/** One horizontal run's limits along its baseline, its em size and direction in degrees. */
interface LineBox {
  x0: number;
  x1: number;
  y: number;
  size: number;
  ang: number;
}

/** Search can split a line at a wide gap or omit geometry for mixed directions. */
type TextLine = { t: string; box: LineBox | null };
/** Only a printed bracket label supplies a number. A matched author-year entry has none. */
type Citation = { boxes: LineBox[]; number: string | null };
const publicationYear = /\b[12]\d{3}[a-z]?\b/;
// A volume can follow a semicolon or closing parenthesis. Only decimal separators need a digit check.
const dateField = /(?:^|[.,]\s+|\()(?:18|19|20)\d{2}[a-z]?(?:[.,](?!\d)|[;)]|$)/;
// 12. and (12) open an entry; 1989. at a line's start is the year of the one before.
const numberedStart = /^(?:\d{1,3}[.)]|\(\d{1,3}\))\s/;
// BibTeX's alpha style: [Knu84], [KL+20].
const authorLabel = /^\[[\p{L}\p{M}+*'’-]{1,12}\d{2}(?:\d{2})?[a-z]?\]/u;

/** Only a named citation or an explicit destination can point at a bibliography entry. */
function mayCite(name?: string) {
  return name === undefined || (name.startsWith('cite.') && name.length > 5);
}

/** How far right of its anchor an entry without a label starts, in em: natbib sets the anchor over the empty label. */
const UNLABELLED_INSET = 2.8;
/** How far right of its anchor a labelled entry starts, in em: a bibliography can be set in from the margin. */
const LABELLED_INSET = 3.5;
/** The widest line pitch in em: a manuscript for review is set with double spacing. */
const WIDE_PITCH = 2.4;

/** One printed row that can take part in an entry: its place, words and bracket label. */
type Row = { box: LineBox; text: string; label: RegExpExecArray | null };

/** Whether a row opens with a label in square brackets. */
function marked(row: Row) {
  return !!row.label || authorLabel.test(row.text);
}

/** The last line of an entry whose lines all start at one edge: some styles part the entries by a blank alone. Null
 * where the entry does not follow such a blank, or where its first two lines are two dated entries. */
function flushEnd(rows: readonly Row[], { x0, y, size }: LineBox) {
  const flush = rows
    .filter(({ box }) => Math.abs(box.x0 - x0) <= 0.65 * size && Math.abs(box.size - size) <= 0.15 * size)
    .sort((one, other) => other.box.y - one.box.y);
  const first = flush.findIndex(({ box }) => box.y <= y + 0.1 * size);
  const entry = flush.slice(first, first + 12);
  const pitches = entry.slice(1).map((row, index) => (entry[index].box.y - row.box.y) / size);
  const [pitch] = pitches;
  if (!(pitch >= 0.9 && pitch <= WIDE_PITCH) || pitches.some((other) => other >= 0.9 && pitch > 1.25 * other))
    return null;
  if (first > 0 && (flush[first - 1].box.y - y) / size < 1.25 * pitch) return null;
  if (entry.slice(0, 2).every((row) => publicationYear.test(row.text))) return null;
  if (entry.slice(1).some((row) => row.label || numberedStart.test(row.text))) return null;
  const wide = pitches.findIndex((other) => other > 1.25 * pitch);
  if (wide >= 0) return entry[wide].box.y;
  // The last entry of a list ends with the list.
  return first + entry.length === flush.length && entry.length <= 6 ? entry[entry.length - 1].box.y : null;
}

/**
 * The rows that continue the entry starting at first, whose first row ends at right: one below the other at the pitch
 * of wrapped lines, in the entry's hanging indent. Read by position even when two columns are interleaved in the PDF
 * content stream. `hang` is where the entry's text starts behind a label set apart.
 */
function continuationRows(rows: readonly Row[], first: LineBox, right: number, hang = first.x0): Row[] {
  const { size, x0, y } = first;
  // Behind a label, [Lam94], the text hangs as far as the widest label of the list needs.
  const furthest = Math.max(x0 + (rows.some((row) => row.box === first && marked(row)) ? 5.5 : 4) * size, hang + size);
  const flushTo = flushEnd(rows, first);
  const below = rows
    .filter((row) => row.box.y < y - size * 0.2 && row.box.x0 >= x0 - size && row.box.x0 < Math.min(right, furthest))
    .sort((one, other) => other.box.y - one.box.y);
  const found: Row[] = [];
  for (const row of below) {
    const next = row.box;
    const pitch = ((found.at(-1)?.box.y ?? y) - next.y) / size;
    const flush = flushTo !== null && next.y >= flushTo - 0.1 * size;
    if (found.length && pitch < 0.2) continue; // a further piece of the same line
    if (
      pitch < 0.9 ||
      pitch > (found.length ? Math.max(1.6, (y - found[0].box.y) / size + 0.1) : WIDE_PITCH) ||
      Math.abs(next.size - size) > size * 0.15 ||
      (next.x0 < x0 + size * 0.65 && !flush) ||
      row.label ||
      numberedStart.test(row.text) ||
      (found.length && Math.abs(next.x0 - found[0].box.x0) > size * 0.25)
    )
      break;
    found.push(row);
  }
  return found;
}

/** A row with the pieces that follow it on its line: a wide word space splits it in the search. */
function wholeLine(rows: readonly Row[], box: LineBox): LineBox {
  let { x1 } = box;
  const pieces = rows
    .filter((row) => Math.abs(row.box.y - box.y) < 0.2 * box.size && row.box.x0 >= x1 - 0.1 * box.size && !row.label)
    .sort((one, other) => one.box.x0 - other.box.x0);
  for (const piece of pieces) {
    if (piece.box.x0 - x1 > 1.2 * box.size) break;
    ({ x1 } = piece.box);
  }
  return x1 === box.x1 ? box : { ...box, x1 };
}

/**
 * TeX and Typst place the link above the label, sometimes on the previous line's baseline.
 * Require a single plausible start below it. A direct link lacks TeX's citation name, so
 * require consecutive labels and either a bibliography heading or a year. Return no guess
 * for other links, or just the first row when there is no clear hanging indent.
 */
function citationLines(lines: readonly TextLine[], point: { x: number; y: number }, name?: string): Citation | null {
  if (!mayCite(name)) return null;
  const rows: Row[] = lines.flatMap(({ t: folded, box }) => {
    if (
      !box ||
      box.ang !== 0 ||
      box.size <= 0 ||
      box.x1 <= box.x0 ||
      ![box.x0, box.x1, box.y, box.size].every(Number.isFinite)
    )
      return [];
    const text = folded.trim();
    const label = /^\[\s*(\d{1,6})\s*\]/.exec(text);
    return [{ box, text, label }];
  });
  // The start is the first line under the anchor. Only where the lines are set wide is that more than 1.95em below it.
  const stands = (box: LineBox, lowest: number) => {
    const inset = (box.x0 - point.x) / box.size,
      drop = (point.y - box.y) / box.size;
    return drop >= 0.6 && drop <= lowest && inset >= -0.3 && inset <= LABELLED_INSET;
  };
  const reach = rows.some(({ box }) => stands(box, 1.95)) ? 1.95 : WIDE_PITCH + 0.2;
  const starts = rows.filter(({ box, text, label }) => {
    const inset = (box.x0 - point.x) / box.size;
    if (!name) {
      // Typst adds a fixed 10 PDF points above the top of the label, even in very small type.
      // Only the distance from the top of the type to its baseline scales with the font.
      const ascent = (point.y - 10 - box.y) / box.size;
      return label && Math.abs(inset) <= 0.3 && ascent >= 0.45 && ascent <= 0.9;
    }
    if (!stands(box, reach)) return false;
    if (label || authorLabel.test(text)) return inset <= LABELLED_INSET;
    // The numbers of a list end at one edge: 9. starts further right than 10. does.
    if (inset <= 0.8 && numberedStart.test(text)) return true;
    // An author-year entry has no label, and its year may stand on any of its lines: many styles end the entry with it.
    return (
      inset <= UNLABELLED_INSET &&
      /^[\p{L}—–]/u.test(text) &&
      [text, ...continuationRows(rows, box, box.x1).map((row) => row.text)].some((words) => publicationYear.test(words))
    );
  });
  // A printed label is the start. Without one, a wrapped line of an entry starts none, however much it looks like one.
  const wrapped = new Set(
    starts.flatMap((row) => (marked(row) ? [] : continuationRows(rows, row.box, row.box.x1).map((next) => next.box))),
  );
  const labelled = starts.filter(marked);
  const candidates = labelled.length ? labelled : starts.filter((row) => !wrapped.has(row.box));
  if (candidates.length !== 1) return null;
  const { box, text, label } = candidates[0];
  const { size, x0, y } = box;
  const boxes = [box];
  const result = { boxes, number: label?.[1] ?? null };
  let dated = dateField.test(text);
  // A label separated from its text by more than one em is its own search piece. The labels of a named entry can be far
  // narrower than the room left for them.
  let hang = x0;
  if ((label ?? authorLabel.exec(text))?.[0] === text) {
    const [title] = rows
      .filter(
        (row) =>
          Math.abs(row.box.y - y) < size * 0.2 &&
          row.box.x0 >= box.x1 &&
          row.box.x0 - box.x1 < size * (name ? 5 : 2) &&
          !row.label,
      )
      .sort((one, other) => one.box.x0 - other.box.x0);
    if (!title) return name ? result : null;
    boxes[0] = { ...box, x1: title.box.x1 };
    hang = title.box.x0;
    dated = dateField.test(title.text);
  }
  boxes[0] = wholeLine(rows, boxes[0]);
  for (const row of continuationRows(rows, box, boxes[0].x1, hang)) {
    boxes.push(wholeLine(rows, row.box));
    dated ||= dateField.test(row.text);
  }
  if (!name) {
    // Look only at the nearest label in this column. Allow room for a wrapped entry, but
    // never skip an intervening number or accept a list counting in the wrong direction.
    const column = rows.filter((row) => Math.abs(row.box.x0 - x0) <= size * 0.5);
    const neighbour = column
      .filter((row) => row.box !== box && row.label)
      .sort((first, second) => Math.abs(first.box.y - y) - Math.abs(second.box.y - y))[0];
    if (!label || !neighbour?.label) return null;
    const gap = (y - neighbour.box.y) / size;
    if (Math.abs(gap) < 0.9 || Math.abs(gap) > 8 || Number(neighbour.label[1]) - Number(label[1]) !== Math.sign(gap))
      return null;
    const heading = column.some((row) => row.box.y > y && /^(references|bibliography)$/.test(row.text));
    if (!dated && !heading) return null;
  }
  return result;
}

export { citationLines, mayCite };
export type { LineBox };
