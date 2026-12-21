// Preview only the current PDF's internal destinations. The canvas and its scroll position
// belong to the preview, independently of navigation, search, zoom and the pin composer.
import { COMPOSE, REPICK, SELMODE } from '../app/state.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { $, eventElement } from '../platform/dom.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { bindReferenceFrame, positionReference } from './view-reference-frame.ts';

type Reference = { source: HTMLButtonElement; doc: PdfDocument; destination: string | PdfDestination };
interface Preview {
  link: Reference;
  fixed: boolean;
  panel: HTMLElement;
  task?: PdfRenderTask;
}
let preview: Preview | null = null;
let dwell = 0,
  leave = 0;

function dismissReference(restore = false) {
  clearTimeout(dwell);
  clearTimeout(leave);
  const old = preview;
  preview = null;
  if (!old) return false;
  old.link.source.setAttribute('aria-expanded', 'false');
  old.task?.cancel();
  old.panel.remove();
  const canvas = old.panel.querySelector('canvas');
  if (canvas) canvas.width = canvas.height = 0;
  if (restore) old.link.source.focus({ preventScroll: true });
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
    canvas = document.createElement('canvas');
  head.className = 'ref-head';
  body.className = 'ref-body';
  body.tabIndex = 0;
  body.setAttribute('aria-label', title);
  const label = document.createElement('span');
  label.textContent = translate('참조 미리보기') + ' · ' + title;
  let zoomed = false;
  function fit(apply?: () => void) {
    // Keep the first visible row and column under a resize, including after manual scrolling.
    const row = apply ? body.scrollTop / canvas.offsetHeight : top;
    const column = apply ? body.scrollLeft / canvas.offsetWidth : atX;
    apply?.();
    // A very wide preview can otherwise show just the title of a plot. Keep roughly half a
    // portrait page in view on first open. Manual width fitting and zoom remain available.
    const inset = Math.min(16, body.clientHeight / 8);
    const readable = ((body.clientHeight - inset) * canvas.width) / (canvas.height * 0.46);
    canvas.style.width = zoomed ? '200%' : apply ? '100%' : 'min(100%, ' + Math.max(480, readable) + 'px)';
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
  await current.task.promise;
  current.task = undefined;
  if (preview !== current || doc !== VECTOR_PDF.doc || !source.isConnected || !positionReference(panel, source)) return;
  body.append(canvas);
  document.body.append(panel);
  fit();
  if (current.fixed && source.matches(':focus-visible')) body.focus({ preventScroll: true });
}

function showReference(link: Reference, fixed: boolean) {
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
    else if (fixed) preview.fixed = true;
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
  const current = { link, panel, fixed };
  preview = current;
  link.source.setAttribute('aria-expanded', 'true');
  void drawReference(current)
    .catch(() => {})
    .finally(() => {
      if (preview === current && !panel.isConnected) dismissReference();
    });
}

function addReference(host: HTMLElement, doc: PdfDocument, view: PdfViewport, data: unknown) {
  if (!internalReference(data)) return;
  const [x, y, endX, endY] = data.rect,
    [startLeft, startTop] = referencePoint(view, x, y),
    [endLeft, endTop] = referencePoint(view, endX, endY);
  const left = Math.max(0, Math.min(startLeft, endLeft)),
    top = Math.max(0, Math.min(startTop, endTop));
  const width = Math.min(1, Math.max(startLeft, endLeft)) - left,
    height = Math.min(1, Math.max(startTop, endTop)) - top;
  if (!(width > 0 && height > 0)) return;
  const source = document.createElement('button'),
    link = { source, doc, destination: data.dest };
  source.type = 'button';
  source.className = 'pdf-ref';
  source.setAttribute('aria-label', translate('참조 미리보기'));
  source.setAttribute('aria-expanded', 'false');
  Object.assign(source.style, {
    left: left * 100 + '%',
    top: top * 100 + '%',
    width: width * 100 + '%',
    height: height * 100 + '%',
  });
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
