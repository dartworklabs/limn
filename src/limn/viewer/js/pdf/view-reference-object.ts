/** Show the figure, table or equation a reference means: find it on its drawn page, mark its caption or number there, and
 * draw it alone in a card by the link. */
import { translate, translateTemplate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import type { SearchPage } from './flow.ts';
import { pageRows } from './flow-printed-references.ts';
import { targetsOn, type PageTarget } from './rules-caption.ts';
import { destinationTarget } from './rules-destination.ts';
import type { ObjectKind } from './rules-mention.ts';
import { objectExtent } from './rules-object-extent.ts';
import { areaAround } from './rules-page-ink.ts';
import type { Area, InkGrid } from './rules-page-ink.ts';
import { cardCrop, cardRoom, positionCard, referenceButton } from './view-reference-frame.ts';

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

const OBJECT_TEXT = 14, // px: the type size a card draws at, where the object fits
  OBJECT_LEAST = 11, // px: a table or an equation is not drawn smaller; its card scrolls instead
  OBJECT_WIDTH = 760, // px: the widest card
  OBJECT_PAD = 12, // px round the object, --space-3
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
 * page and `point` is the link's destination on it. */
function findObject(
  text: SearchPage,
  canvas: HTMLCanvasElement,
  meant: MeantObject,
  point: { x: number | null; y: number } | null,
): FoundObject | null {
  const { rows, places } = pageRows(text);
  const targets = targetsOn(rows, text.w);
  const target = destinationTarget(rows, targets, meant.kind, meant.labels, point, text.w);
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

/** Copy an object off its drawn page onto a paper of its own, with its caption or number marked. An equation's blank
 * stretch is cut out where `folded`. */
function cutObject(canvas: HTMLCanvasElement, object: FoundObject, area: Area, folded: boolean, pageWidth: number) {
  const { blank, size, marked } = object;
  const spans =
    blank && folded
      ? [
          { from: area.left, to: blank.left + size },
          { from: blank.right - size, to: area.right },
        ]
      : [{ from: area.left, to: area.right }];
  const width = spans.reduce((sum, { from, to }) => sum + to - from, 0),
    height = area.bottom - area.top,
    scale = canvas.width / pageWidth;
  const paper = document.createElement('div'),
    piece = document.createElement('canvas');
  paper.className = 'ref-page';
  piece.width = Math.max(1, Math.round(width * scale));
  piece.height = Math.max(1, Math.round(height * scale));
  const context = piece.getContext('2d', { alpha: false });
  if (!context) return null;
  context.fillStyle = 'white';
  context.fillRect(0, 0, piece.width, piece.height);
  paper.append(piece);
  let start = 0;
  for (const { from, to } of spans) {
    const span = to - from;
    context.drawImage(
      canvas,
      from * scale,
      area.top * scale,
      span * scale,
      height * scale,
      start * scale,
      0,
      span * scale,
      height * scale,
    );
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
    start += span;
  }
  return { paper, width, height };
}

/**
 * Draw an object alone in the card `panel` by its link. It is drawn whole where its type can still be read. A table or
 * an equation that would be too small is drawn at a size that can be read and scrolls from its start; a figure is shown
 * whole. A button turns between the two. False where it cannot be drawn.
 */
function drawObjectCard(
  panel: HTMLElement,
  source: HTMLElement,
  head: HTMLElement,
  caption: string,
  canvas: HTMLCanvasElement,
  object: FoundObject,
  page: { width: number; height: number },
) {
  if (!object.area) return false;
  const { size, kind } = object;
  // The margin round it is the card's own: a wider cut could take in a stroke of the line above.
  const area = {
    left: Math.max(0, object.area.left - OBJECT_EDGE),
    top: Math.max(0, object.area.top - OBJECT_EDGE),
    right: Math.min(page.width, object.area.right + OBJECT_EDGE),
    bottom: Math.min(page.height, object.area.bottom + OBJECT_EDGE),
  };
  const room = cardRoom(source);
  const most = Math.min(OBJECT_WIDTH, room.width) - 2 * OBJECT_PAD - 2;
  const large = OBJECT_TEXT / size;
  const cut = cutObject(canvas, object, area, (area.right - area.left) * large > most, page.width);
  if (!cut) return false;
  const { paper, width, height } = cut;
  const crop = cardCrop(caption);
  crop.append(paper);
  panel.classList.add('ref-card', 'ref-object');
  panel.removeAttribute('style');
  panel.setAttribute('aria-label', caption);
  panel.replaceChildren(head, crop);
  document.body.append(panel);
  const tall = Math.max(120, room.height - head.offsetHeight - 2 * OBJECT_PAD - 2);
  const whole = Math.min(large, most / width, tall / height),
    legible = whole * size >= OBJECT_LEAST;
  const near =
    kind === 'figure' ? Math.max(large, 1.5 * whole) : Math.max(Math.min(large, most / width), OBJECT_LEAST / size);
  /** Draw at a scale, in a window no larger than the card's room. */
  const show = (scale: number) => {
    paper.style.width = width * scale + 'px';
    Object.assign(crop.style, {
      width: Math.min(most, width * scale) + 'px',
      height: Math.min(tall, Math.ceil(height * scale) + 1) + 'px', // no scrolling over a rounded pixel
    });
    // A scroll bar that takes room would cover the end of each line.
    const bar = crop.offsetWidth - crop.clientWidth;
    if (bar) crop.style.width = Math.min(most, width * scale + bar) + 'px';
    positionCard(panel, source);
  };
  if (legible) {
    show(whole);
    return true;
  }
  let zoomed = kind !== 'figure';
  const zoom = referenceButton('', 'plus', () => {
    zoomed = !zoomed;
    update();
  });
  const update = () => {
    zoom.setAttribute('aria-label', zoomed ? translate('전체 보기') : translate('확대'));
    setHtml(zoom, html`${lucideIcon(zoomed ? 'move-horizontal' : 'plus')}`);
    show(zoomed ? near : whole);
  };
  head.querySelector('span')?.after(zoom);
  update();
  return true;
}

export { drawObjectCard, findObject, markObject, objectName };
export type { MeantObject };
