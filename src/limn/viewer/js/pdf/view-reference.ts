/** Preview internal destinations without changing the reading position, search, zoom or pin selection. */
import { COMPOSE, REPICK, SELMODE } from '../app/state.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { $, eventElement, findMaybe } from '../platform/dom.ts';
import { readTextPage } from './flow.ts';
import { citationLines, mayCite, type LineBox } from './rules-reference.ts';
import { VECTOR_PDF, releasePageData } from './state-vector.ts';
import { bindReferenceFrame, cardRoom, positionCard, positionReference } from './view-reference-frame.ts';

type Reference = { source: HTMLButtonElement; doc: PdfDocument; destination: string | PdfDestination };
interface Preview {
  link: Reference;
  fixed: boolean;
  /** Show the whole page even for a citation: the reader asked for the entry's surroundings. */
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

function referencePoint(view: PdfViewport, x: number, y: number) {
  const [scaleX, skewY, skewX, scaleY, offsetX, offsetY] = view.transform;
  return [(scaleX * x + skewX * y + offsetX) / view.width, (skewY * x + scaleY * y + offsetY) / view.height];
}

/** Position a link or its highlight in page fractions. Skip invalid and fully clipped rectangles. */
function placeReferenceBox(element: HTMLElement, view: PdfViewport, [x, y, endX, endY]: number[]) {
  const [startLeft, startTop] = referencePoint(view, x, y),
    [endLeft, endTop] = referencePoint(view, endX, endY);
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

// PDF.js returns a heterogeneous annotation list. Discard actions, remote links and bad rectangles.
function internalReference(data: unknown): data is { rect: number[]; dest: string | PdfDestination } {
  if (
    !data ||
    typeof data !== 'object' ||
    !('subtype' in data) ||
    data.subtype !== 'Link' ||
    'url' in data ||
    'unsafeUrl' in data ||
    'action' in data ||
    !('dest' in data) ||
    !('rect' in data) ||
    !Array.isArray(data.rect) ||
    data.rect.length !== 4 ||
    !data.rect.every(Number.isFinite)
  )
    return false;
  const destination = data.dest;
  if (typeof destination === 'string') return destination.length > 0;
  if (!Array.isArray(destination) || destination.length < 2 || destination.length > 6) return false;
  const parts: unknown[] = destination;
  const [ref, kind, ...args] = parts;
  return (
    (Number.isInteger(ref) ||
      (!!ref &&
        typeof ref === 'object' &&
        'num' in ref &&
        'gen' in ref &&
        Number.isInteger(ref.num) &&
        Number.isInteger(ref.gen))) &&
    !!kind &&
    typeof kind === 'object' &&
    'name' in kind &&
    typeof kind.name === 'string' &&
    args.every((value) => value === null || Number.isFinite(value))
  );
}

function referenceButton(label: string, icon: string, action: () => void) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'btn-ghost btn-icon';
  button.setAttribute('aria-label', label);
  setHtml(button, html`${lucideIcon(icon)}`);
  button.addEventListener('click', action);
  return button;
}

const CARD_TEXT = 14, // px: the entry's type size in the card, the interface's own reading size
  CARD_PAD = 12, // px round the entry
  CARD_WIDTH = 560; // px: an entry set wider than this is drawn smaller, never cropped
/** A cited entry needs its own lines, not the page round them: crop the drawn page to the entry and stand the card by
 * the link. Hovering a number then leaves the paragraph being read in view. */
function drawCitationCard(
  current: Preview,
  view: PdfViewport,
  boxes: readonly LineBox[],
  paper: HTMLElement,
  caption: string,
) {
  const { panel, link } = current;
  const size = Math.max(...boxes.map((box) => box.size));
  const [left, top] = referencePoint(
      view,
      Math.min(...boxes.map((box) => box.x0)) - size * 0.1,
      Math.max(...boxes.map((box) => box.y)) + size * 0.92,
    ),
    [right, bottom] = referencePoint(
      view,
      Math.max(...boxes.map((box) => box.x1)) + size * 0.2,
      Math.min(...boxes.map((box) => box.y)) - size * 0.3,
    );
  const most = Math.min(CARD_WIDTH, cardRoom()) - 2 * CARD_PAD - 2;
  const pageWidth = Math.min((CARD_TEXT / size) * view.width, most / (right - left)),
    pageHeight = (pageWidth * view.height) / view.width;
  const crop = document.createElement('div');
  crop.className = 'ref-crop';
  crop.tabIndex = 0;
  crop.setAttribute('role', 'region');
  crop.setAttribute('aria-label', caption);
  Object.assign(crop.style, { width: (right - left) * pageWidth + 'px', height: (bottom - top) * pageHeight + 'px' });
  Object.assign(paper.style, {
    width: pageWidth + 'px',
    marginLeft: -left * pageWidth + 'px',
    marginTop: -top * pageHeight + 'px',
  });
  crop.append(paper);
  const head = document.createElement('div'),
    label = document.createElement('span');
  head.className = 'ref-head';
  label.textContent = caption;
  const whole = document.createElement('button');
  whole.type = 'button';
  whole.className = 'btn-ghost btn-sm';
  whole.textContent = translate('쪽 보기');
  whole.dataset.tip = translate('이 쪽을 큰 미리보기로 엽니다');
  whole.addEventListener('click', () => {
    dismissReference(true); // the link has the focus again, so the page takes it as from a press on the link
    showReference(link, true, true);
  });
  head.append(
    label,
    whole,
    referenceButton(translate('닫기'), 'x', () => dismissReference(true)),
  );
  panel.classList.add('ref-card');
  panel.removeAttribute('style');
  panel.setAttribute('aria-label', caption);
  panel.replaceChildren(head, crop);
  document.body.append(panel);
  positionCard(panel, link.source);
  focusReference(current);
}

/** Draw the single destination page and its optional citation highlights before showing the current preview. */
async function drawReference(current: Preview) {
  const {
    link: { source, doc, destination },
    panel,
  } = current;
  const target = typeof destination === 'string' ? await doc.getDestination(destination) : destination;
  if (!target || target[0] == null || preview !== current) return;
  const index = typeof target[0] === 'number' ? target[0] : await doc.getPageIndex(target[0]);
  if (!Number.isInteger(index) || index < 0 || index >= doc.numPages || preview !== current) return;
  const page = await doc.getPage(index + 1);
  if (preview !== current || !source.isConnected || doc !== VECTOR_PDF.doc || !positionReference(panel, source)) return;
  const view = page.getViewport({ scale: 1 });
  const kind = target[1]?.name;
  const x = target[2],
    y = kind === 'FitH' || kind === 'FitBH' ? target[2] : kind === 'FitR' ? target[5] : target[3];
  const [atX, atY] = referencePoint(
    view,
    typeof x === 'number' && kind === 'XYZ' ? x : 0,
    typeof y === 'number' ? y : 0,
  );
  const top = Number.isFinite(y) && Number.isFinite(atY) ? Math.min(1, Math.max(0, atY)) : 0;
  const title = translateTemplate('{page}쪽', { page: index + 1 });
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
    const row = apply ? body.scrollTop / canvas.offsetHeight : top;
    const column = apply ? body.scrollLeft / canvas.offsetWidth : atX;
    apply?.();
    // A very wide preview can otherwise show just the title of a plot. Keep roughly half a
    // portrait page in view on first open. Manual width fitting and zoom remain available.
    const inset = Math.min(16, body.clientHeight / 8);
    const readable = ((body.clientHeight - inset) * canvas.width) / (canvas.height * 0.46);
    paper.style.width = zoomed ? '200%' : apply ? '100%' : 'min(100%, ' + Math.max(480, readable) + 'px)';
    body.scrollTop = canvas.offsetHeight * row - (apply ? 0 : inset);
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
  const name = typeof destination === 'string' ? destination : undefined;
  const onPage = atX >= 0 && atX <= 1 && atY >= 0 && atY <= 1;
  const point = kind === 'XYZ' && typeof x === 'number' && typeof y === 'number' && onPage ? { x, y } : null;
  // Use the selection limits on just this page. Missing or oversized text leaves a plain preview.
  const text = point && mayCite(name) ? await readTextPage(doc, index + 1, true).catch(() => null) : null;
  if (preview !== current || doc !== VECTOR_PDF.doc || !source.isConnected || !positionReference(panel, source)) return;
  const citation = point && text ? citationLines(text.lines, point, name) : null;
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
    if (!current.whole) {
      drawCitationCard(current, view, citation.boxes, paper, label.textContent);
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
    if (preview) preview.fixed = true;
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

/** Create an interactive hit target only for a visible, internal link on this page. */
function addReference(host: HTMLElement, doc: PdfDocument, view: PdfViewport, data: unknown) {
  if (!internalReference(data)) return;
  const source = document.createElement('button'),
    link = { source, doc, destination: data.dest };
  if (!placeReferenceBox(source, view, data.rect)) return;
  source.type = 'button';
  source.className = 'pdf-ref';
  source.setAttribute('aria-label', translate('참조 미리보기'));
  source.setAttribute('aria-expanded', 'false');
  source.addEventListener('pointerenter', (event) => {
    if (event.pointerType !== 'mouse' || event.buttons || preview?.fixed) return;
    clearTimeout(dwell);
    dwell = window.setTimeout(() => showReference(link, false), 180);
  });
  source.addEventListener('pointerleave', leaveReference);
  source.addEventListener('click', () => showReference(link, true));
  host.append(source);
}

const layers = new WeakMap<HTMLElement, HTMLElement>();
async function readReferences(host: HTMLElement, doc: PdfDocument, page: PdfPage, view: PdfViewport) {
  if (layers.has(host)) return;
  const layer = document.createElement('div');
  layer.className = 'ref-layer';
  layers.set(host, layer);
  host.append(layer);
  try {
    const items = await page.getAnnotations();
    if (!layer.isConnected || doc !== VECTOR_PDF.doc) return;
    for (const item of items.slice(0, 512)) addReference(layer, doc, view, item);
  } catch {
    layer.remove();
  }
}
function releaseReferences(host: HTMLElement) {
  const layer = layers.get(host);
  if (!layer) return;
  if (preview && layer.contains(preview.link.source)) dismissReference();
  layer.remove();
  layers.delete(host);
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
export { readReferences, releaseReferences, dismissReference, watchReferences };
