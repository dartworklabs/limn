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
const numberedStart = /^\d{1,5}[.)]\s/;

/** Only a named citation or an explicit destination can point at a bibliography entry. */
function mayCite(name?: string) {
  return name === undefined || (name.startsWith('cite.') && name.length > 5);
}

/** How far right of its anchor an entry without a label starts, in em: natbib sets the anchor over the empty label. */
const UNLABELLED_INSET = 2.2;

/** One printed row that can take part in an entry: its place, words and bracket label. */
type Row = { box: LineBox; text: string; label: RegExpExecArray | null };

/**
 * The rows that continue the entry starting at first, whose first row ends at right: one below the other at the pitch
 * of wrapped lines, in the entry's hanging indent. Read by position even when two columns are interleaved in the PDF
 * content stream.
 */
function continuationRows(rows: readonly Row[], first: LineBox, right: number): Row[] {
  const { size, x0, y } = first;
  const below = rows
    .filter(
      (row) => row.box.y < y - size * 0.2 && row.box.x0 >= x0 - size && row.box.x0 < Math.min(right, x0 + 4 * size),
    )
    .sort((one, other) => other.box.y - one.box.y);
  const found: Row[] = [];
  for (const row of below) {
    const next = row.box;
    const pitch = ((found.at(-1)?.box.y ?? y) - next.y) / size;
    if (
      pitch < 0.9 ||
      pitch > 1.6 ||
      Math.abs(next.size - size) > size * 0.15 ||
      next.x0 < x0 + size * 0.65 ||
      row.label ||
      numberedStart.test(row.text) ||
      (found.length && Math.abs(next.x0 - found[0].box.x0) > size * 0.25)
    )
      break;
    found.push(row);
  }
  return found;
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
  const starts = rows.filter(({ box, text, label }) => {
    const inset = (box.x0 - point.x) / box.size;
    if (!name) {
      // Typst adds a fixed 10 PDF points above the top of the label, even in very small type.
      // Only the distance from the top of the type to its baseline scales with the font.
      const ascent = (point.y - 10 - box.y) / box.size;
      return label && Math.abs(inset) <= 0.3 && ascent >= 0.45 && ascent <= 0.9;
    }
    const drop = (point.y - box.y) / box.size;
    if (!(drop >= 0.6 && drop <= 1.95 && inset >= -0.3 && inset <= UNLABELLED_INSET)) return false;
    if (label) return inset <= 1.6;
    if (inset <= 0.3 && numberedStart.test(text)) return true;
    // An author-year entry has no label, and its year may stand on any of its lines: many styles end the entry with it.
    return (
      /^\p{L}/u.test(text) &&
      [text, ...continuationRows(rows, box, box.x1).map((row) => row.text)].some((words) => publicationYear.test(words))
    );
  });
  // A printed label is the start. Without one, a wrapped line of an entry starts none, however much it looks like one.
  const wrapped = new Set(
    starts.flatMap((row) => (row.label ? [] : continuationRows(rows, row.box, row.box.x1).map((next) => next.box))),
  );
  const labelled = starts.filter((row) => row.label);
  const candidates = labelled.length ? labelled : starts.filter((row) => !wrapped.has(row.box));
  if (candidates.length !== 1) return null;
  const { box, text, label } = candidates[0];
  const { size, x0, y } = box;
  const boxes = [box];
  const result = { boxes, number: label?.[1] ?? null };
  let dated = dateField.test(text);
  // A label separated from its text by more than one em is its own search piece.
  if (label && label[0] === text) {
    const title = rows.find(
      (row) =>
        Math.abs(row.box.y - y) < size * 0.2 && row.box.x0 >= box.x1 && row.box.x0 - box.x1 < size * 2 && !row.label,
    );
    if (!title) return name ? result : null;
    boxes[0] = { ...box, x1: title.box.x1 };
    dated = dateField.test(title.text);
  }
  for (const row of continuationRows(rows, box, boxes[0].x1)) {
    boxes.push(row.box);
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
