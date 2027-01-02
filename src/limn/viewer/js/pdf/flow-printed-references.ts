/** Read in idle time which figures, tables and equations the PDF on screen has and where its text names them. */
import {
  SEARCH,
  readTextPage,
  searchLetters,
  searchPages,
  searchPieceBox,
  searchStretches,
  type SearchPage,
} from './flow.ts';
import { chooseTarget, nameTargets, targetsOn } from './rules-caption.ts';
import type { PageRow, PageTarget } from './rules-caption.ts';
import { readGlyphPage } from './flow-glyphs.ts';
import { bareLabels, mentionsIn } from './rules-mention.ts';
import type { Mention, ObjectKind } from './rules-mention.ts';
import type { Area } from './rules-page-ink.ts';
import { VECTOR_PDF, releasePageData } from './state-vector.ts';

/** A reference printed in a page's text: what it may name and its box in page fractions [x, y, width, height]. */
interface PrintedMention {
  kind: ObjectKind;
  labels: string[];
  box: number[];
}
/** A caption or an equation's number, and the page it stands on. */
interface PrintedTarget extends PageTarget {
  page: number;
}
/** A reference in a page's text whose target is known. */
interface PrintedLink {
  box: number[];
  target: PrintedTarget;
}
/** A page's references whose targets are known, and its lines in reading order. */
interface PrintedPage {
  links: PrintedLink[];
  lines: number[][];
}
/** What is kept of a page once read. Its text is not; the places of its lines in reading order, as mention boxes are
 * given, are kept only where it names something. */
interface PageReferences {
  mentions: PrintedMention[];
  targets: PrintedTarget[];
  lines: number[][];
}
/** A document's reading: the pages read so far, how much text and time they took, and the links once all are read. A
 * document past a limit is `over` and has none. */
interface ReferenceIndex {
  pages: PageReferences[];
  letters: number;
  spent: number;
  reading: boolean;
  over: boolean;
  named: ReadonlyMap<string, PrintedTarget | null>;
  links: PrintedPage[] | null;
}

// A label is sure only when every page was read, so a document past one of these gets no links at all.
const REFERENCE_LIMIT = Object.freeze({
  PAGES: 1000,
  LETTERS: 4_000_000,
  READING: 60_000, // ms spent on reading pages, waiting left out
});
const REST = 250, // ms without a press, a key or a scroll before the next page is read
  RECHECK = 120; // ms between two looks at whether the viewer is at rest
const INDEXES = new WeakMap<PdfDocument, ReferenceIndex>();
let touched = 0;

/** The upright and turned rows of a read page as the caption rules take them, with each row's line, where it starts in
 * the line's text and its rectangle on the page. The rules see a turned row in its own direction, and a line that was put
 * together from several (searchStacks) as those: an equation's denominator stands nearer to the number under it than its
 * baseline does, and a wide equation is no line of text that shows where its column ends. */
function pageRows(page: SearchPage) {
  const rows: PageRow[] = [],
    lines: number[] = [],
    starts: number[] = [],
    places: Area[] = [];
  const [scaleX, skewY, skewX, scaleY, offsetX, offsetY] = page.vt;
  const add = (index: number, box: NonNullable<SearchPage['lines'][number]['box']>, from: number, printed: string) => {
    if (!(box.x1 > box.x0)) return;
    const angle = (box.ang * Math.PI) / 180;
    const shown = (along: number, up: number) => {
      const x = along * Math.cos(angle) - up * Math.sin(angle),
        y = along * Math.sin(angle) + up * Math.cos(angle);
      return [scaleX * x + skewX * y + offsetX, skewY * x + scaleY * y + offsetY];
    };
    const [startX, startY] = shown(box.x0, box.y),
      [endX, endY] = shown(box.x1, box.y);
    const length = Math.hypot(endX - startX, endY - startY),
      size = (box.size * length) / (box.x1 - box.x0);
    const runX = (endX - startX) / length,
      runY = (endY - startY) / length;
    const [topX, topY] = shown(box.x1, box.y + box.size);
    rows.push({
      text: page.lines[index].t.slice(from, from + printed.length),
      printed,
      left: startX * runX + startY * runY,
      right: endX * runX + endY * runY,
      base: startY * runX - startX * runY,
      size,
      turn: Math.round((Math.atan2(-runY, runX) * 180) / Math.PI) || 0,
    });
    lines.push(index);
    starts.push(from);
    places.push({
      left: Math.min(startX, endX, topX),
      right: Math.max(startX, endX, topX),
      top: Math.min(startY, endY, topY),
      bottom: Math.max(startY, endY, topY),
    });
  };
  page.lines.forEach((line, index) => {
    if (!line.box) return;
    const letters = searchLetters(page, index),
      printed = line.at.slice(0, line.t.length).map((place) => letters[place] ?? ' ');
    let from = 0;
    (line.rows ?? [line.box]).forEach((box, row, { length }) => {
      const next = line.rows?.[row + 1]?.from ?? Infinity;
      let to = row + 1 < length ? from : printed.length;
      while (to < printed.length && line.at[to] < next) to++;
      add(index, box, from, printed.slice(from, to).join(''));
      from = to;
    });
  });
  return { rows, lines, starts, places };
}

/** The references that a page's text names, in order. `rows`, `lines` and `starts` are those of pageRows. */
function pageMentions(
  page: SearchPage,
  { rows, lines, starts }: Pick<ReturnType<typeof pageRows>, 'rows' | 'lines' | 'starts'>,
) {
  const printed = page.flow.t.split('');
  rows.forEach((row, index) => {
    const { at, cut, n: length } = page.flow.rows[lines[index]],
      from = starts[index] - cut;
    for (let i = Math.max(0, from); i < Math.min(length, from + row.printed.length); i++)
      printed[at + i] = row.printed[i - from];
  });
  return mentionsIn(page.flow.t, printed.join(''));
}

/** The captions, equation numbers and references of a read page. A caption's own label is no reference. */
function pageReferences(page: SearchPage, number: number): PageReferences {
  const { rows, lines, starts, places } = pageRows(page);
  const targets = targetsOn(rows, page.w).map((target) => ({ ...target, page: number }));
  // A line put together from several rows may name an equation in one and print the number of another in the next.
  const labelled = new Map(
    targets.map(({ row, end }) => [lines[row], { from: starts[row], to: starts[row] + end }] as const),
  );
  let line = 0;
  const mentions = pageMentions(page, { rows, lines, starts }).flatMap((mention) => {
    while (line + 1 < page.flow.rows.length && page.flow.rows[line + 1].at <= mention.number) line++;
    // A reference broken over a line end is linked where its number stands.
    const { at, cut, n: length } = page.flow.rows[line];
    const from = Math.max(mention.from, at) - at + cut,
      to = Math.min(mention.to, at + length) - at + cut,
      place = mention.number - at + cut,
      label = labelled.get(line);
    if (to <= from || (label && place >= label.from && place < label.to)) return [];
    const box = searchPieceBox(page, [line, from, to]);
    return box[2] > 0 && box[3] > 0 ? [{ kind: mention.kind, labels: mention.labels, box }] : [];
  });
  const shown = places.map(({ left, right, top, bottom }) => [
    left / page.w,
    top / page.h,
    (right - left) / page.w,
    (bottom - top) / page.h,
  ]);
  return { mentions, targets, lines: mentions.length ? shown : [] };
}

/** Wait until nothing is drawn, searched or touched, and the browser is idle. False once another document is on
 * screen. */
async function restOn(doc: PdfDocument) {
  for (;;) {
    if (doc !== VECTOR_PDF.doc) return false;
    if (isResting(doc)) {
      await new Promise<unknown>((resolve) =>
        'requestIdleCallback' in window ? requestIdleCallback(resolve, { timeout: 1000 }) : setTimeout(resolve, 30),
      );
      // A drawing or a search may have begun while the idle moment was awaited.
      if (doc === VECTOR_PDF.doc && isResting(doc)) return true;
    } else await new Promise((resolve) => setTimeout(resolve, RECHECK));
  }
}
function isResting(doc: PdfDocument) {
  return !VECTOR_PDF.pumping && !VECTOR_PDF.cur && SEARCH.reading !== doc && performance.now() - touched >= REST;
}

/** What a page holds, read now unless the search has its text. A page that cannot be read, or is too large to, holds
 * nothing. */
async function readPrinted(doc: PdfDocument, number: number) {
  const known = searchPages(doc)[number - 1];
  let text: SearchPage | null = known;
  if (!text) {
    text = await readTextPage(doc, number, true).catch(() => null);
    releasePageData(await doc.getPage(number));
  }
  return {
    found: text ? pageReferences(text, number) : { mentions: [], targets: [], lines: [] },
    letters: text?.flow.t.length ?? 0,
  };
}

/** Read the document's pages one by one while the viewer rests, and say whether its links are known. Left for another
 * document, the reading goes on from the same page when the document comes back. */
async function indexReferences(doc: PdfDocument): Promise<boolean> {
  let index = INDEXES.get(doc);
  if (!index) {
    const over = doc.numPages > REFERENCE_LIMIT.PAGES;
    index = { pages: [], letters: 0, spent: 0, reading: false, over, named: new Map(), links: null };
    INDEXES.set(doc, index);
  }
  if (index.reading || index.over || index.links) return false;
  index.reading = true;
  try {
    while (index.pages.length < doc.numPages) {
      if (!(await restOn(doc))) return false;
      const started = performance.now();
      const { found, letters } = await readPrinted(doc, index.pages.length + 1);
      index.pages.push(found);
      index.letters += letters;
      index.spent += performance.now() - started;
      if (index.letters > REFERENCE_LIMIT.LETTERS || index.spent > REFERENCE_LIMIT.READING) {
        index.over = true;
        index.pages = [];
        return false;
      }
    }
    const named = nameTargets(index.pages.flatMap((page) => page.targets));
    index.named = named;
    index.links = index.pages.map(({ mentions, lines }) => ({
      lines,
      links: mentions.flatMap(({ kind, labels, box }) => {
        const target = chooseTarget(named, kind, labels);
        return target ? [{ box, target }] : [];
      }),
    }));
  } catch {
    return false; // the document was closed while a page was read
  } finally {
    index.reading = false;
  }
  return doc === VECTOR_PDF.doc;
}

/** The references of a page whose targets are known. None before the whole document is read. */
function printedLinks(doc: PdfDocument, number: number): Readonly<PrintedPage> {
  return INDEXES.get(doc)?.links?.[number - 1] ?? { links: [], lines: [] };
}

/**
 * The caption or number in the document that a link's words name, where the PDF leads the link to another object: null
 * where page `number`, which it leads to, has that name itself, and where nothing in the document has it alone. A name
 * that a sentence could open with, too, is believed only against a page that shows another object of the kind.
 */
function printedElsewhere(doc: PdfDocument, kind: ObjectKind, labels: readonly string[], number: number) {
  const index = INDEXES.get(doc);
  if (!index?.links) return null;
  const alike = index.pages[number - 1].targets.filter((target) => target.kind === kind && !target.parts);
  if (alike.some(({ label }) => labels.includes(label))) return null;
  const target = chooseTarget(index.named, kind, labels);
  return target && (target.sure || alike.length) ? target : null;
}

/** The reference printed under a point of a page, given in page fractions, or null. */
async function mentionAt(doc: PdfDocument, number: number, x: number, y: number): Promise<PrintedMention | null> {
  const page = INDEXES.get(doc)?.pages[number - 1] ?? (await readPrinted(doc, number)).found;
  return (
    page.mentions.find(
      ({ box: [left, top, width, height] }) => x >= left && x <= left + width && y >= top && y <= top + height,
    ) ?? null
  );
}

/** The page of each document whose letters were measured last. */
const MEASURED = new WeakMap<PdfDocument, { number: number; page: Promise<SearchPage> }>();

/** A page's text with its letters where they are drawn, or where a generic font would set them if that cannot be read. */
function printedPage(doc: PdfDocument, number: number): Promise<SearchPage> {
  const known = MEASURED.get(doc);
  if (known?.number === number) return known.page;
  const library = VECTOR_PDF.lib;
  const page = readTextPage(doc, number, true).then(
    async (text) => (library && (await readGlyphPage(library, doc, number, text).catch(() => null))) || text,
  );
  MEASURED.set(doc, { number, page });
  return page;
}

/** The letters whose middle lies in a box of a page, as a range of its flow, or null. A box over a line end holds one of
 * the lines, and one over parts of a formula set over each other holds one of them. */
function flowUnder(page: SearchPage, [left, top, width, height]: readonly number[]) {
  const middle = top + height / 2;
  for (const [index, line] of page.lines.entries()) {
    const { at, cut, n: length } = page.flow.rows[index];
    if (!length) continue;
    const stretches = searchStretches(line);
    for (const [from, to] of stretches) {
      const [lineLeft, lineTop, lineWidth, lineHeight] = searchPieceBox(page, [index, from, to]);
      if (middle < lineTop || middle > lineTop + lineHeight || lineLeft > left + width || lineLeft + lineWidth < left)
        continue;
      const under: number[] = [];
      for (let place = Math.max(from, cut); place < Math.min(to, cut + length); place++) {
        const [x, y, letter, tall] = searchPieceBox(page, [index, place, place + 1]);
        if (stretches.length > 1 && (middle < y || middle > y + tall)) continue;
        if (letter > 0 && x + letter / 2 >= left && x + letter / 2 <= left + width) under.push(at + place - cut);
      }
      if (under.length) return { from: under[0], to: under[under.length - 1] + 1 };
    }
  }
  return null;
}

/** The labels that the words under a link name, or null where they name no object of its kind. The link may cover the
 * number alone, whose word stands before it, or is not printed at all: (6). `box` is in page fractions. */
async function labelsUnder(doc: PdfDocument, number: number, kind: ObjectKind, box: readonly number[]) {
  const page = await printedPage(doc, number);
  const under = flowUnder(page, box);
  if (!under) return null;
  const { from, to } = under;
  const near = pageMentions(page, pageRows(page)).filter((mention) => mention.from < to && mention.to > from);
  const numbered = (mention: Mention) => mention.number >= from && mention.number < to;
  const mention = near.find(numbered) ?? near[0];
  if (mention) return mention.kind === kind ? mention.labels : null;
  return bareLabels(page.flow.t.slice(from, to));
}

/** Note when the reader last did something, so that reading waits for a pause. */
function watchReaderActivity() {
  for (const type of ['scroll', 'wheel', 'pointerdown', 'touchmove', 'keydown'])
    window.addEventListener(type, () => (touched = performance.now()), { capture: true, passive: true });
}

export {
  indexReferences,
  labelsUnder,
  mentionAt,
  pageRows,
  printedElsewhere,
  printedLinks,
  restOn,
  watchReaderActivity,
};
export type { PrintedTarget };
