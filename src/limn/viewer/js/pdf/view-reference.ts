/** Preview internal destinations without changing the reading position, search, zoom or pin selection. */
import { COMPOSE, REPICK, SELMODE } from '../app/state.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { $, eventElement, findMaybe } from '../platform/dom.ts';
import { readTextPage } from './flow.ts';
import { viewportPoint } from './rules-geometry.ts';
import { citationLines, mayCite, type LineBox } from './rules-reference.ts';
import { VECTOR_PDF, releasePageData } from './state-vector.ts';
import { labelsUnder, mentionAt, printedElsewhere, type PrintedTarget } from './flow-printed-references.ts';
import { destinationKind, isOtherObject } from './rules-destination.ts';
import type { Area } from './rules-page-ink.ts';
import { drawCard } from './view-reference-card.ts';
import {
  cutPicture,
  drawObjectCard,
  findObject,
  markObject,
  type MeantObject,
  type PageDrawer,
  type PagePart,
} from './view-reference-object.ts';
import { bindReferenceFrame, cardHead, positionReference, referenceButton } from './view-reference-frame.ts';

/** A link and where it leads: a destination the PDF gives, or a target read from the pages' text. */
type Reference = {
  source: HTMLButtonElement;
  doc: PdfDocument;
  destination: string | PdfDestination | null;
  target: PrintedTarget | null;
};
interface Preview {
  link: Reference;
  fixed: boolean;
  /** Show the whole page even where a card would do: the reader asked for the surroundings. */
  whole: boolean;
  panel: HTMLElement;
  task?: PdfRenderTask;
}
let preview: Preview | null = null;
let dwell = 0,
  leave = 0;

/** Close the open preview and tell whether there was one. Its link takes the focus when restore asks for it, and when the
 * preview held the focus: the focus would go with it to the document's start. */
function dismissReference(restore = false) {
  clearTimeout(dwell);
  clearTimeout(leave);
  const old = preview;
  preview = null;
  if (!old) return false;
  const held = old.panel.contains(document.activeElement);
  old.link.source.setAttribute('aria-expanded', 'false');
  old.task?.cancel();
  old.panel.remove();
  const canvas = old.panel.querySelector('canvas');
  if (canvas) canvas.width = canvas.height = 0;
  if (restore || held) old.link.source.focus({ preventScroll: true });
  return true;
}

function leaveReference() {
  clearTimeout(dwell);
  clearTimeout(leave);
  if (!preview?.fixed) leave = window.setTimeout(() => dismissReference(), 300);
}

/** Position a link or its highlight in page fractions. Skip invalid and fully clipped rectangles. */
function placeReferenceBox(element: HTMLElement, view: PdfViewport, [x, y, endX, endY]: number[]) {
  const [startLeft, startTop] = viewportPoint(view, x, y),
    [endLeft, endTop] = viewportPoint(view, endX, endY);
  if (![startLeft, startTop, endLeft, endTop].every(Number.isFinite)) return false;
  const left = Math.max(0, Math.min(startLeft, endLeft)),
    top = Math.max(0, Math.min(startTop, endTop));
  const width = Math.min(1, Math.max(startLeft, endLeft)) - left,
    height = Math.min(1, Math.max(startTop, endTop)) - top;
  if (!(width > 0 && height > 0)) return false;
  Object.assign(element.style, {
    left: left * 100 + '%',
    top: top * 100 + '%',
    width: width * 100 + '%',
    height: height * 100 + '%',
  });
  return true;
}

/** The title bar of a preview's card. [쪽 보기] opens the whole page in its place. */
function cardTitle({ link }: Preview, caption: string) {
  const showPage = () => {
    dismissReference(true); // the link has the focus again, so the page takes it as from a press on the link
    showReference(link, true, true);
  };
  return cardHead(caption, showPage, () => dismissReference(true));
}

/** Keep a preview that the reader has taken in hand: the pointer's leaving closes it no more. */
function holdReference(current: Preview) {
  current.fixed = true;
}

const CITATION_WIDTH = 560; // px: an entry set wider than this opens smaller, never cropped
/** A cited entry needs its own lines, not the page round them: cut the drawn page to the entry and stand the card by the
 * link. Hovering a number then leaves the paragraph being read in view. False where the entry cannot be cut out. */
function drawCitationCard(
  current: Preview,
  view: PdfViewport,
  boxes: readonly LineBox[],
  part: PagePart,
  caption: string,
  draw: PageDrawer,
) {
  const { panel, link } = current;
  const size = Math.max(...boxes.map((box) => box.size));
  const [left, top] = viewportPoint(
      view,
      Math.min(...boxes.map((box) => box.x0)) - size * 0.1,
      Math.max(...boxes.map((box) => box.y)) + size * 0.92,
    ),
    [right, bottom] = viewportPoint(
      view,
      Math.max(...boxes.map((box) => box.x1)) + size * 0.2,
      Math.min(...boxes.map((box) => box.y)) - size * 0.3,
    );
  const area = {
    left: left * view.width,
    top: top * view.height,
    right: right * view.width,
    bottom: bottom * view.height,
  };
  if (!(area.right > area.left && area.bottom > area.top)) return false;
  const picture = cutPicture(part, { area, marked: [], blank: null, size }, draw);
  if (!picture) return false;
  const opening = { widest: CITATION_WIDTH, whole: true, held: () => holdReference(current) };
  drawCard(panel, link.source, cardTitle(current, caption), caption, picture, opening);
  return true;
}

/** The page a link leads to and the point there in PDF units, or null for a destination that names none. `row` is the
 * page's row that names the object, where the whole document tells it. LaTeX can give two objects one destination, an
 * appendix's equation (A.1) that of equation (1): the words under the link then name the page. */
async function referencePlace({ doc, destination, target }: Reference, meant: MeantObject | null) {
  const printed = ({ page, row }: PrintedTarget) => ({ number: page, x: null, y: null, exact: false, row });
  if (target) return printed(target);
  const found = typeof destination === 'string' ? await doc.getDestination(destination) : destination;
  if (!found || found[0] == null) return null;
  const index = typeof found[0] === 'number' ? found[0] : await doc.getPageIndex(found[0]);
  if (!Number.isInteger(index) || index < 0 || index >= doc.numPages) return null;
  const elsewhere = meant?.labels ? printedElsewhere(doc, meant.kind, meant.labels, index + 1) : null;
  if (elsewhere) return printed(elsewhere);
  const kind = found[1]?.name;
  const x = kind === 'XYZ' ? found[2] : null,
    y = kind === 'FitH' || kind === 'FitBH' ? found[2] : kind === 'FitR' ? found[5] : found[3];
  const number = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null);
  return { number: index + 1, x: number(x), y: number(y), exact: kind === 'XYZ', row: null };
}

/** The figure, table or equation a link means: by its target, by its destination's name or by the words printed under
 * it. Null for any other link. */
async function meantObject({ source, doc, destination, target }: Reference): Promise<MeantObject | null> {
  if (target) return { kind: target.kind, labels: [target.label] };
  const host = source.closest('.pg');
  if (!(host instanceof HTMLElement)) return null;
  const name = typeof destination === 'string' ? destination : undefined;
  if (isOtherObject(name)) return null;
  const kind = destinationKind(name);
  const page = host.getBoundingClientRect(),
    box = source.getBoundingClientRect();
  const number = Number(host.dataset.page),
    left = (box.left - page.left) / page.width,
    top = (box.top - page.top) / page.height,
    width = box.width / page.width,
    height = box.height / page.height;
  if (!kind) return mentionAt(doc, number, left + width / 2, top + height / 2);
  return { kind, labels: await labelsUnder(doc, number, kind, [left, top, width, height]).catch(() => null) };
}

/** Draw the page a link leads to, and show the cited entry or the object there, or the page itself. */
async function drawReference(current: Preview) {
  const {
    link,
    link: { source, doc, destination },
    panel,
  } = current;
  const meant = await meantObject(link).catch(() => null);
  const place = await referencePlace(link, meant);
  if (!place || preview !== current) return;
  const page = await doc.getPage(place.number);
  if (preview !== current || !source.isConnected || doc !== VECTOR_PDF.doc || !positionReference(panel, source)) return;
  const view = page.getViewport({ scale: 1 });
  const { x, y } = place;
  const [atX, atY] = viewportPoint(view, x ?? 0, y ?? 0);
  // Where the page opens, in page fractions; `lead` is the share of the window left over it.
  let start: { left: number; top: number; lead: number | null } = {
    left: atX,
    top: y !== null && Number.isFinite(atY) ? Math.min(1, Math.max(0, atY)) : 0,
    lead: null,
  };
  const title = translateTemplate('{page}쪽', { page: place.number });
  const head = document.createElement('div'),
    body = document.createElement('div'),
    paper = document.createElement('div'),
    canvas = document.createElement('canvas');
  head.className = 'ref-head';
  body.className = 'ref-body';
  paper.className = 'ref-page';
  paper.append(canvas);
  body.append(paper);
  body.tabIndex = 0;
  body.setAttribute('aria-label', title);
  const label = document.createElement('span');
  label.textContent = translate('참조 미리보기') + ' · ' + title;
  let zoomed = false;
  /** Keep the first visible row and column on resize, or return to the destination when zooming. */
  function fit(apply?: () => void) {
    const row = apply ? body.scrollTop / canvas.offsetHeight : start.top;
    const column = apply ? body.scrollLeft / canvas.offsetWidth : start.left;
    apply?.();
    // A very wide preview can otherwise show just the title of a plot. Keep roughly half a
    // portrait page in view on first open. Manual width fitting and zoom remain available.
    const inset = Math.min(16, body.clientHeight / 8);
    const readable = ((body.clientHeight - inset) * canvas.width) / (canvas.height * 0.46);
    paper.style.width = zoomed ? '200%' : apply ? '100%' : 'min(100%, ' + Math.max(480, readable) + 'px)';
    const lead = start.lead === null ? inset : start.lead * body.clientHeight;
    body.scrollTop = canvas.offsetHeight * row - (apply ? 0 : lead);
    body.scrollLeft = Number.isFinite(column) ? canvas.offsetWidth * column - (apply ? 0 : 24) : 0;
  }
  const zoom = referenceButton(translate('확대'), 'plus', () => {
    zoomed = !zoomed;
    zoom.setAttribute('aria-label', zoomed ? translate('폭 맞춤') : translate('확대'));
    setHtml(zoom, html`${lucideIcon(zoomed ? 'move-horizontal' : 'plus')}`);
    fit();
  });
  const expand = document.createElement('button');
  expand.type = 'button';
  expand.className = 'btn-ghost btn-icon ref-expand';
  expand.setAttribute('aria-label', translate('미리보기 최대화'));
  head.append(
    label,
    zoom,
    expand,
    referenceButton(translate('닫기'), 'x', () => dismissReference(true)),
  );
  panel.append(head, body);
  bindReferenceFrame(panel, head, expand, fit);
  const context = canvas.getContext('2d');
  if (!context) return;
  const scale = Math.min(1600 / view.width, 3000 / view.height, Math.sqrt(3000000 / (view.width * view.height)));
  if (!Number.isFinite(scale) || scale <= 0) return;
  const viewport = page.getViewport({ scale });
  canvas.width = Math.ceil(viewport.width);
  canvas.height = Math.ceil(viewport.height);
  current.task = page.render({ canvasContext: context, viewport, transform: [1, 0, 0, 1, 0, 0] });
  try {
    await current.task.promise;
  } finally {
    releasePageData(page); // drawn once: the preview zooms its canvas
  }
  current.task = undefined;
  if (preview !== current || doc !== VECTOR_PDF.doc || !source.isConnected) return;
  const part = { canvas, left: 0, top: 0, density: canvas.width / view.width };
  /** Draw an area of the page again for a card the reader has made larger. */
  async function drawAgain({ left, top, right, bottom }: Area, density: number) {
    const sharper = document.createElement('canvas');
    sharper.width = Math.max(1, Math.round((right - left) * density));
    sharper.height = Math.max(1, Math.round((bottom - top) * density));
    const canvasContext = sharper.getContext('2d');
    if (!canvasContext || preview !== current || doc !== VECTOR_PDF.doc) return null;
    current.task?.cancel();
    const task = page.render({
      canvasContext,
      viewport: page.getViewport({ scale: density, offsetX: -left * density, offsetY: -top * density }),
      transform: [1, 0, 0, 1, 0, 0],
    });
    current.task = task;
    try {
      await task.promise;
    } finally {
      if (current.task === task) current.task = undefined;
      releasePageData(page);
    }
    return preview === current ? { canvas: sharper, left, top, density } : null;
  }
  const name = typeof destination === 'string' ? destination : undefined;
  const onPage = atX >= 0 && atX <= 1 && atY >= 0 && atY <= 1;
  const point = destination && place.exact && x !== null && y !== null && onPage ? { x, y } : null;
  // Use the selection limits on just this page. Missing or oversized text leaves a plain preview.
  const text = meant || (point && mayCite(name)) ? await readTextPage(doc, place.number, true).catch(() => null) : null;
  if (preview !== current || doc !== VECTOR_PDF.doc || !source.isConnected || !positionReference(panel, source)) return;
  const spot = y === null ? null : { x: x === null ? null : atX * view.width, y: atY * view.height };
  const object = meant && text ? findObject(text, canvas, meant, spot, place.row) : null;
  if (object) {
    const caption = object.name + ' · ' + title;
    label.textContent = caption;
    panel.setAttribute('aria-label', caption);
    body.setAttribute('role', 'region');
    body.setAttribute('aria-label', caption);
    if (
      !current.whole &&
      drawObjectCard(panel, source, cardTitle(current, caption), caption, part, object, view, drawAgain, () =>
        holdReference(current),
      )
    ) {
      canvas.width = canvas.height = 0;
      focusReference(current);
      return;
    }
    start = markObject(paper, object, view.width, view.height);
  }
  const citation = !object && point && text ? citationLines(text.lines, point, name) : null;
  if (citation) {
    for (const { x0, x1, y: baseline, size } of citation.boxes) {
      const mark = document.createElement('div');
      mark.className = 'ref-highlight';
      // Leave space for ascenders, descenders and the outer brackets within a single line pitch.
      const rect = [x0 - size * 0.1, baseline - size * 0.22, x1 + size * 0.1, baseline + size * 0.84];
      if (!placeReferenceBox(mark, view, rect)) break;
      paper.append(mark);
    }
    if (citation.number && paper.querySelector('.ref-highlight')) {
      const caption = translateTemplate('참고문헌 [{number}]', { number: citation.number }) + ' · ' + title;
      label.textContent = caption;
      panel.setAttribute('aria-label', caption);
      body.setAttribute('role', 'region');
      body.setAttribute('aria-label', caption);
    }
    if (!current.whole && drawCitationCard(current, view, citation.boxes, part, label.textContent, drawAgain)) {
      canvas.width = canvas.height = 0;
      focusReference(current);
      return;
    }
  }
  document.body.append(panel);
  fit();
  focusReference(current);
}

/** Move the focus from a link used with the keyboard into the shown preview it opened or kept. A pointer's press and a
 * preview still being drawn leave the focus where it is. */
function focusReference({ link, panel, fixed }: Preview) {
  if (!fixed || !panel.isConnected || !link.source.matches(':focus-visible')) return;
  findMaybe(panel, '.ref-crop, .ref-body', HTMLElement)?.focus({ preventScroll: true });
}

function showReference(link: Reference, fixed: boolean, whole = false) {
  clearTimeout(dwell);
  clearTimeout(leave);
  if (
    !link.source.isConnected ||
    link.doc !== VECTOR_PDF.doc ||
    SELMODE ||
    REPICK ||
    COMPOSE.picking ||
    COMPOSE.current
  )
    return;
  if (preview?.link === link) {
    if (fixed && preview.fixed) dismissReference();
    else if (fixed) {
      preview.fixed = true;
      focusReference(preview);
    }
    return;
  }
  dismissReference();
  const panel = document.createElement('aside');
  panel.className = 'ref-preview';
  panel.setAttribute('aria-label', translate('참조 미리보기'));
  panel.addEventListener('pointerenter', () => clearTimeout(leave));
  panel.addEventListener('pointerleave', leaveReference);
  panel.addEventListener('pointerdown', () => {
    if (preview) holdReference(preview);
  });
  const current = { link, panel, fixed, whole };
  preview = current;
  link.source.setAttribute('aria-expanded', 'true');
  void drawReference(current)
    .catch(() => {})
    .finally(() => {
      if (preview === current && !panel.isConnected) dismissReference();
    });
}

function watchReferences() {
  window.addEventListener(
    'pointerdown',
    (event) => {
      clearTimeout(dwell);
      const element = eventElement(event);
      if (preview && !preview.panel.contains(element) && !preview.link.source.contains(element)) dismissReference();
    },
    true,
  );
  $('#left').addEventListener('scroll', () => dismissReference(), { passive: true });
  window.addEventListener('resize', () => dismissReference());
}
/** Close the preview a page's link opened, when the page's links are taken down. */
function dismissReferenceOf(layer: HTMLElement) {
  if (preview && layer.contains(preview.link.source)) dismissReference();
}
/** Open the preview once the mouse has rested on a link, unless one is held open. */
function dwellOnReference(link: Reference) {
  if (preview?.fixed) return;
  clearTimeout(dwell);
  dwell = window.setTimeout(() => showReference(link, false), 180);
}

export {
  dismissReference,
  dismissReferenceOf,
  dwellOnReference,
  leaveReference,
  placeReferenceBox,
  showReference,
  watchReferences,
};
export type { Reference };
