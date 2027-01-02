/** Lay buttons over a drawn page's references: the PDF's own internal links, and those only its text prints. */
import { translate, translateTemplate } from '../platform/i18n.ts';
import { indexReferences, printedLinks } from './flow-printed-references.ts';
import { viewportPoint } from './rules-geometry.ts';
import { isTaken, linksBefore } from './rules-reference-order.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { markHitSides } from './view-badges.ts';
import { readPageWords, wordsIn } from './view-page-text.ts';
import { objectName } from './view-reference-object.ts';
import {
  dismissReferenceOf,
  dwellOnReference,
  leaveReference,
  placeReferenceBox,
  showReference,
  type Reference,
} from './view-reference.ts';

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

/** Make a link's button: it opens the preview on a press, and on a mouse resting on it. */
function referenceLink(
  name: string,
  doc: PdfDocument,
  destination: Reference['destination'],
  target: Reference['target'],
) {
  const source = document.createElement('button'),
    link = { source, doc, destination, target };
  source.type = 'button';
  source.className = 'pdf-ref';
  source.setAttribute('aria-label', name);
  source.setAttribute('aria-expanded', 'false');
  source.addEventListener('pointerenter', (event) => {
    if (event.pointerType === 'mouse' && !event.buttons) dwellOnReference(link);
  });
  source.addEventListener('pointerleave', leaveReference);
  source.addEventListener('click', () => showReference(link, true));
  return source;
}

/** Create an interactive hit target only for a visible, internal link on this page. */
function addReference(host: HTMLElement, doc: PdfDocument, view: PdfViewport, data: unknown) {
  if (!internalReference(data)) return;
  const source = referenceLink(translate('참조 미리보기'), doc, data.dest, null);
  if (placeReferenceBox(source, view, data.rect)) host.append(source);
}

/** The place of a link annotation of any kind in page fractions, or null for any other annotation. */
function linkArea(view: PdfViewport, data: unknown): number[] | null {
  if (!data || typeof data !== 'object' || !('subtype' in data) || data.subtype !== 'Link' || !('rect' in data))
    return null;
  const rect: unknown[] = Array.isArray(data.rect) ? data.rect : [];
  const [startX, startY, endX, endY] = rect.map(Number);
  const [left, top] = viewportPoint(view, startX, startY),
    [right, bottom] = viewportPoint(view, endX, endY);
  if (![left, top, right, bottom].every(Number.isFinite)) return null;
  return [Math.min(left, right), Math.min(top, bottom), Math.abs(right - left), Math.abs(bottom - top)];
}

/** What a drawn page's links are made from: its layer, the PDF, and the places of the PDF's own links once read. */
interface ReferenceLayer {
  layer: HTMLElement;
  doc: PdfDocument;
  taken: number[][] | null;
}
const layers = new Map<HTMLElement, ReferenceLayer>();

/** Where a link's button stands, in page fractions. */
function buttonPlace(button: Element) {
  return button instanceof HTMLElement
    ? [button.style.left, button.style.top, button.style.width, button.style.height].map(
        (part) => parseFloat(part) / 100,
      )
    : [0, 0, 0, 0];
}

/** Name the PDF's own links by the words they stand on, and put the page's text up: a page can hold a dozen links, and one
 * name for all of them tells a listener nothing. A link on no words keeps the general name. */
async function describePage(host: HTMLElement, { layer, doc }: ReferenceLayer) {
  const own = [...layer.children],
    page = await readPageWords(host, doc);
  if (!page || !layer.isConnected) return;
  wordsIn(page, own.map(buttonPlace)).forEach((words, at) => {
    if (words) own[at].setAttribute('aria-label', translateTemplate('{words} 참조 미리보기', { words }));
  });
}

/** Add a button for each printed reference whose target is known, where the PDF has no link of its own. The buttons
 * stand in the layer in the order the page is read. */
function addPrintedReferences(host: HTMLElement, { layer, doc, taken }: ReferenceLayer) {
  if (!taken || layer.dataset.printed) return;
  const { links, lines } = printedLinks(doc, Number(host.dataset.page));
  if (!links.length) return;
  layer.dataset.printed = '1';
  const own = [...layer.children];
  const places = own.map(buttonPlace);
  for (const { box, target } of links) {
    if (isTaken(box, taken)) continue;
    const name = translateTemplate('{name} 미리보기', { name: objectName(target) });
    const source = referenceLink(name, doc, null, target);
    const [left, top, width, height] = box.map((part) => part * 100 + '%');
    Object.assign(source.style, { left, top, width, height });
    layer.insertBefore(source, own[linksBefore(box, places, lines)] ?? null);
  }
  markHitSides();
}

/** Put a drawn page's links up: the PDF's own at once, and the ones its text prints once the whole PDF is read. */
async function readReferences(host: HTMLElement, doc: PdfDocument, page: PdfPage, view: PdfViewport) {
  if (layers.has(host)) return;
  const layer = document.createElement('div');
  layer.className = 'ref-layer';
  const entry: ReferenceLayer = { layer, doc, taken: null };
  layers.set(host, entry);
  host.append(layer);
  try {
    const items = await page.getAnnotations();
    if (!layer.isConnected || doc !== VECTOR_PDF.doc) return;
    for (const item of items.slice(0, 512)) addReference(layer, doc, view, item);
    entry.taken = items.flatMap((item) => {
      const area = linkArea(view, item);
      return area ? [area] : [];
    });
    if (layer.childElementCount) markHitSides();
    void describePage(host, entry);
    addPrintedReferences(host, entry);
  } catch {
    layer.remove();
    return;
  }
  if (await indexReferences(doc)) for (const [shown, other] of layers) addPrintedReferences(shown, other);
}
function releaseReferences(host: HTMLElement) {
  const layer = layers.get(host)?.layer;
  if (!layer) return;
  dismissReferenceOf(layer);
  layer.remove();
  layers.delete(host);
}
/** Take the links of every page down, also of pages that are no longer in the document: their boxes were replaced. */
function releaseAllReferences() {
  for (const host of [...layers.keys()]) releaseReferences(host);
}

export { readReferences, releaseAllReferences, releaseReferences };
