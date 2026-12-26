/** Show what a reference means: find the figure, table or equation on its drawn page, mark its caption or number there, and
 * cut it or a cited entry off the page for a card by the link. */
import { translateTemplate } from '../platform/i18n.ts';
import type { SearchPage } from './flow.ts';
import { pageRows } from './flow-printed-references.ts';
import { targetsOn, type PageTarget } from './rules-caption.ts';
import { destinationTarget } from './rules-destination.ts';
import type { ObjectKind } from './rules-mention.ts';
import { objectExtent } from './rules-object-extent.ts';
import { areaAround } from './rules-page-ink.ts';
import type { Area, InkGrid } from './rules-page-ink.ts';
import { drawCard, openingRoom, readingScale } from './view-reference-card.ts';

/** What a link means: a kind of object, and the labels its text gives, if any. */
interface MeantObject {
  kind: ObjectKind;
  labels: readonly string[] | null;
}
/** An object found on its page, in points from the page's top left. `area` is null where its extent is not told, and
 * `size` is the type size of its caption or number. */
interface FoundObject {
  kind: ObjectKind;
  name: string;
  area: Area | null;
  marked: Area[];
  blank: { left: number; right: number } | null;
  size: number;
}

/** A part of a page drawn on a canvas: the page's point at its top left, and its canvas pixels to a point. */
interface PagePart {
  canvas: HTMLCanvasElement;
  left: number;
  top: number;
  density: number;
}
/** Draws an area of the page again at a density, or gives null once the preview is gone. */
type PageDrawer = (area: Area, density: number) => Promise<PagePart | null>;
/** An area to cut off a page: the lines marked in it, a stretch of paper left out of it, and its type size. */
interface Cutting {
  area: Area;
  marked: readonly Area[];
  blank: { left: number; right: number } | null;
  size: number;
}

const OBJECT_WIDTH = 760, // px: the widest a card of an object opens
  OBJECT_EDGE = 1.5, // points cut round the object, for the soft edge of its outermost strokes
  INK_CELLS = 1_000_000,
  INK_LIGHT = 248; // of 255: the paper; a screen shot's pale ground is ink

/** An object's name as the interface says it: 그림 3, Table A1. */
function objectName({ kind, printed }: Pick<PageTarget, 'kind' | 'printed'>) {
  const values = { number: printed };
  if (kind === 'figure') return translateTemplate('그림 {number}', values);
  return kind === 'table' ? translateTemplate('표 {number}', values) : translateTemplate('식 ({number})', values);
}

/** The ink of a drawn page, one cell to a point; coarser on a page larger than INK_CELLS points. */
function inkOf(canvas: HTMLCanvasElement, width: number, height: number): InkGrid | null {
  const cell = Math.max(1, Math.sqrt((width * height) / INK_CELLS));
  const small = document.createElement('canvas');
  small.width = Math.max(1, Math.round(width / cell));
  small.height = Math.max(1, Math.round(height / cell));
  const context = small.getContext('2d', { alpha: false, willReadFrequently: true });
  if (!context) return null;
  context.imageSmoothingQuality = 'high';
  context.drawImage(canvas, 0, 0, small.width, small.height);
  const { data } = context.getImageData(0, 0, small.width, small.height);
  const dark = new Uint8Array(small.width * small.height);
  for (let i = 0; i < dark.length; i++)
    dark[i] = Number((data[i * 4] * 3 + data[i * 4 + 1] * 6 + data[i * 4 + 2]) / 10 < INK_LIGHT);
  const grid = { width: small.width, height: small.height, cell, dark };
  small.width = small.height = 0;
  return grid;
}

/** Find what a link means on its page, or null where the page has no such caption or number. `canvas` shows the whole
 * page, `point` is the link's destination on it, and `row` the row that names the object where that is known. */
function findObject(
  text: SearchPage,
  canvas: HTMLCanvasElement,
  meant: MeantObject,
  point: { x: number | null; y: number } | null,
  row: number | null,
): FoundObject | null {
  const { rows, places } = pageRows(text);
  const targets = targetsOn(rows, text.w);
  const target =
    targets.find((known) => known.row === row && (meant.labels?.includes(known.label) ?? true)) ??
    destinationTarget(rows, targets, meant.kind, meant.labels, point, text.w);
  if (!target) return null;
  const { size, turn } = rows[target.row];
  const found = { kind: target.kind, name: objectName(target), size };
  const grid = turn === 0 ? inkOf(canvas, text.w, text.h) : null;
  // A caption set sideways is marked where it stands; what belongs to it is not looked for.
  if (!grid) return { ...found, area: null, marked: [places[target.row]], blank: null };
  return { ...found, ...objectExtent(rows, grid, targets, target, text.w, text.h) };
}

/** Lay a mark over part of a paper that is `width` x `height` points large. */
function addMark(paper: HTMLElement, { left, top, right, bottom }: Area, width: number, height: number) {
  const mark = document.createElement('div');
  mark.className = 'ref-highlight';
  Object.assign(mark.style, {
    left: (left / width) * 100 + '%',
    top: (top / height) * 100 + '%',
    width: ((right - left) / width) * 100 + '%',
    height: ((bottom - top) / height) * 100 + '%',
  });
  paper.append(mark);
}

/** Mark an object's caption or number on its whole page, and say where the page should open: at the object's top, or
 * with the caption in view and room for what should stand over or under it. */
function markObject(paper: HTMLElement, { kind, area, marked }: FoundObject, width: number, height: number) {
  for (const line of marked) addMark(paper, line, width, height);
  const shown = area ?? areaAround(marked);
  const lead = area ? null : kind === 'figure' ? 0.7 : kind === 'equation' ? 0.4 : 0.1;
  return { left: shown.left / width, top: shown.top / height, lead };
}

const PIECE_PIXELS = 4_000_000, // the largest canvas a card is drawn on
  SHARPER = 1.2; // times the density it has: a smaller gain is not worth another drawing

/** Cut an area off its drawn page onto a paper of its own. The paper is drawn anew from the page when its card is
 * larger than what `part` holds. */
function cutPicture(part: PagePart, { area, marked, blank, size }: Cutting, draw: PageDrawer) {
  const spans = blank
    ? [
        { from: area.left, to: blank.left + size },
        { from: blank.right - size, to: area.right },
      ]
    : [{ from: area.left, to: area.right }];
  const width = spans.reduce((sum, { from, to }) => sum + to - from, 0),
    height = area.bottom - area.top;
  const paper = document.createElement('div'),
    piece = document.createElement('canvas');
  paper.className = 'ref-page';
  paper.append(piece);
  const paint = ({ canvas, left, top, density }: PagePart) => {
    piece.width = Math.max(1, Math.round(width * density));
    piece.height = Math.max(1, Math.round(height * density));
    const context = piece.getContext('2d', { alpha: false });
    if (!context) return false;
    context.fillStyle = 'white';
    context.fillRect(0, 0, piece.width, piece.height);
    let start = 0;
    for (const { from, to } of spans) {
      const wide = (to - from) * density,
        tall = height * density;
      context.drawImage(canvas, (from - left) * density, (area.top - top) * density, wide, tall, start, 0, wide, tall);
      start += wide;
    }
    return true;
  };
  if (!paint(part)) return null;
  let start = 0;
  for (const { from, to } of spans) {
    for (const line of marked) {
      const left = Math.max(from, line.left),
        right = Math.min(to, line.right);
      if (right <= left) continue;
      const shift = start - from;
      addMark(
        paper,
        { left: left + shift, right: right + shift, top: line.top - area.top, bottom: line.bottom - area.top },
        width,
        height,
      );
    }
    start += to - from;
  }
  let drawn = part.density,
    turn = 0;
  const sharpen = (wanted: number) => {
    const density = Math.min(wanted, Math.sqrt(PIECE_PIXELS / ((area.right - area.left) * height)));
    if (density < drawn * SHARPER) return;
    const own = ++turn;
    draw(area, density)
      .then((sharper) => {
        if (!sharper) return;
        if (own === turn && paint(sharper)) drawn = density;
        sharper.canvas.width = sharper.canvas.height = 0;
      })
      .catch(() => {}); // the drawing it has stays
  };
  return { paper, width, height, type: size, sharpen };
}

/** The part of the page that holds an area with some room round it, within the page. */
function widened({ left, top, right, bottom }: Area, by: number, page: { width: number; height: number }): Area {
  return {
    left: Math.max(0, left - by),
    top: Math.max(0, top - by),
    right: Math.min(page.width, right + by),
    bottom: Math.min(page.height, bottom + by),
  };
}

/** Show an object alone in the card `panel` by its link. A figure opens whole; a table or an equation that would be too
 * small to read opens at a size that can be read. An equation's blank stretch is cut out where the card is narrow. `held`
 * is told that the reader took the card in hand. False where the object cannot be cut out. */
function drawObjectCard(
  panel: HTMLElement,
  source: HTMLElement,
  head: HTMLElement,
  caption: string,
  part: PagePart,
  object: FoundObject,
  page: { width: number; height: number },
  draw: PageDrawer,
  held: () => void,
) {
  if (!object.area) return false;
  const { size, kind, marked } = object;
  // The margin round it is the card's own: a wider cut could take in a stroke of the line above.
  const area = widened(object.area, OBJECT_EDGE, page);
  const isNarrow = (area.right - area.left) * readingScale(size) > openingRoom(source, OBJECT_WIDTH).width;
  const picture = cutPicture(part, { area, marked, blank: isNarrow ? object.blank : null, size }, draw);
  if (!picture) return false;
  panel.classList.add('ref-object');
  drawCard(panel, source, head, caption, picture, { widest: OBJECT_WIDTH, whole: kind === 'figure', held });
  return true;
}

export { cutPicture, drawObjectCard, findObject, markObject, objectName };
export type { MeantObject, PageDrawer, PagePart };
