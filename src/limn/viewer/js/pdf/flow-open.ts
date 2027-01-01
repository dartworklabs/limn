// ------------------------------------------------ Vector rendering (PDF.js) - docs/handbook/viewer.md §벡터 렌더링
// Each page draws the PDF directly onto a canvas. Backing size = page CSS size x devicePixelRatio (x the browser's
// pinch scale), and app zoom is already baked into each page's CSS width (pt_w x PAGE_SCALE). The page box, aspect
// ratio and % coordinates are the PNG page's, so drag frac, marks and pdf_build do not depend on the renderer.
// - Only pages near the visible area (VECTOR_KEEP_MARGIN) are drawn; canvases for pages that scroll away are released
//   (IntersectionObserver).
// - A single canvas never exceeds VECTOR_PIXEL_CAP pixels. At zoom beyond that, the page canvas is capped and a detail
//   canvas (.dt) rendered at native resolution for just the visible portion is overlaid on top.
// - When zoom changes, the existing canvas is stretched via CSS to stay visible while a debounced redraw happens (no
//   flicker).
// - If pdf.js or the PDF fails to load or render, the canvas is torn down, falling back to the PNG <img>, and the
//   status chip (#vec-chip) reports it.
// No text-selection layer is added: dragging selects a region, and a text layer would conflict with it.
import { at } from '../platform/base.ts';
import { DOC, META } from '../app/state.ts';
import { pageMarks, pageSelection } from './state-seams.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { loadOutline } from './flow-outline.ts';
import { outlineForget, outlineUnread } from './view-outline.ts';
import { cancelVectorDraw, closeVectorDocument, drawOpenedDocument, failVector } from './view-draw.ts';
import { searchClear, searchOffer } from './flow.ts';
import { $ } from '../platform/dom.ts';
import { isMarkdownDoc, withDocQuery } from '../documents/state.ts';
import {
  VECTOR_PDF,
  advanceVectorGeneration,
  setVectorDocument,
  setVectorBuild,
  setVectorFailed,
  setVectorOpenedAt,
  setVectorLibrary,
  isVectorCached,
  trackVectorOpening,
} from './state-vector.ts';
import { askAgain } from './flow-again.ts';
import { firstPicture } from './flow-pictures.ts';
import { api, API_WAIT, patience, readBody } from '../platform/api.ts';
const PDFJS_VERSION = '__PDFJS_VERSION__';
// Whether PDF.js may decode pictures with the browser's ImageDecoder, which is several times faster than its own decoder.
// Not in WebKit: in 26.6 the first picture of a page and of each worker comes back empty, without an error, and the page
// that shows the document's first JPEG stayed white. Trying it out costs the main thread 0.4 s there.
const HAS_SOUND_DECODER = !navigator.vendor.startsWith('Apple');
// Multiple documents: holds up to VECTOR_CACHE_MAX recently opened PDF document objects keyed by 'document|build', so
// switching tabs back draws immediately without re-fetching. Beyond that, the least recently used is closed first
// (worker memory). An old build of the same document is closed when a new build opens. An open document holds its whole
// PDF, so those beside the one just opened are kept only while they all come to VECTOR_CACHE_BYTES: three manuscripts
// full of photographs are more than a phone gives a tab.
const VECTOR_CACHE_MAX = 3,
  VECTOR_CACHE_BYTES = 128 << 20;
const PDF_BYTES = new WeakMap<PdfDocument, number>(); // the size of the PDF each document was opened from
function vectorCacheKey(docName: string | null, build: string) {
  return (docName || '') + '|' + (build || '');
}
function cacheVectorDocument(key: string, doc: PdfDocument) {
  const cache = VECTOR_PDF.cache;
  cache.delete(key);
  cache.set(key, doc);
  const docPrefix = key.split('|')[0] + '|';
  Array.from(cache).forEach(([cachedKey, cachedDoc]) => {
    if (cachedKey !== key && cachedKey.startsWith(docPrefix)) {
      cache.delete(cachedKey);
      if (cachedDoc !== VECTOR_PDF.doc) closeVectorDocument(cachedDoc);
    }
  });
  const held = () => Array.from(cache.values()).reduce((sum, cachedDoc) => sum + (PDF_BYTES.get(cachedDoc) || 0), 0);
  while (cache.size > VECTOR_CACHE_MAX || (cache.size > 1 && held() > VECTOR_CACHE_BYTES)) {
    const [cachedKey, cachedDoc] = Array.from(cache)[0];
    cache.delete(cachedKey);
    if (cachedDoc !== VECTOR_PDF.doc && cachedDoc !== doc) closeVectorDocument(cachedDoc);
  }
}
// Whether a value is the PDF.js module as the viewer uses it (types/pdfjs.d.ts PdfLibrary): a getDocument function and
// the worker options.
function isPdfLibrary(value: unknown): value is PdfLibrary {
  return (
    typeof value === 'object' &&
    value !== null &&
    'getDocument' in value &&
    typeof value.getDocument === 'function' &&
    'GlobalWorkerOptions' in value &&
    typeof value.GlobalWorkerOptions === 'function' &&
    'workerSrc' in value.GlobalWorkerOptions
  );
}
/** Import the vendored PDF.js module and configure its worker before any pane opens a document. */
async function importPdfLibrary(): Promise<PdfLibrary> {
  if (VECTOR_PDF.lib) return VECTOR_PDF.lib;
  const loaded: unknown = await import(at('/vendor/pdfjs/pdf.min.mjs?v=' + PDFJS_VERSION));
  if (!isPdfLibrary(loaded))
    throw new Error('pdf.js did not load as a module with getDocument and GlobalWorkerOptions');
  loaded.GlobalWorkerOptions.workerSrc = at('/vendor/pdfjs/pdf.worker.min.mjs?v=' + PDFJS_VERSION);
  return loaded;
}
/** The PDF did not arrive: the network, or a server that is starting or stands behind a proxy that says so. */
class PdfUnanswered extends Error {}
/** The bytes of a build's PDF. Rejects with PdfUnanswered where asking again can help: also once nothing of it has come
 * for API_WAIT.FILE. A connection that died without a word fails nothing by itself, and the PDF would be waited for as
 * long as the page is open. However long the whole takes, a PDF that keeps coming is waited for. */
async function fetchPdf(url: string, signal?: AbortSignal) {
  const silence = new AbortController(),
    end = () => silence.abort(),
    standing = patience(API_WAIT.FILE, end);
  if (signal?.aborted) end();
  else signal?.addEventListener('abort', end, { once: true });
  try {
    const response = await fetch(url, { signal: silence.signal });
    standing.came();
    if (response.status >= 500) throw new PdfUnanswered('PDF HTTP ' + response.status);
    if (!response.ok) throw new Error('PDF HTTP ' + response.status);
    const whole = response.body ? await readBody(response.body, standing.came) : response;
    return new Uint8Array(await whole.arrayBuffer());
  } catch (error) {
    if (silence.signal.aborted && !signal?.aborted) throw new PdfUnanswered('PDF');
    throw error instanceof TypeError ? new PdfUnanswered(error.message) : error;
  } finally {
    standing.over();
    signal?.removeEventListener('abort', end);
  }
}
/** Open the named build with the viewer's PDF.js restrictions. A superseded fetch never starts a worker.
 * A pane without a document cache can own both fetch and worker through one signal, even after opening. */
async function loadPdfBuild(
  library: PdfLibrary,
  documentKey: string | null,
  build: string,
  builtAt: string,
  current: () => boolean,
  signal?: AbortSignal,
) {
  const data = await fetchPdf(
      at(withDocQuery('/pdf?build=' + encodeURIComponent(build) + '&v=' + encodeURIComponent(builtAt), documentKey)),
      signal,
    ),
    bytes = data.length; // asked before PDF.js takes the array away to its worker
  if (!current() || signal?.aborted) return null;
  const task = library.getDocument({
    data,
    isEvalSupported: false,
    useWasm: false,
    enableXfa: false,
    isImageDecoderSupported: HAS_SOUND_DECODER,
  });
  const release = () => {
    void task.destroy().catch(() => {});
  };
  signal?.addEventListener('abort', release, { once: true });
  try {
    const opened = await task.promise;
    PDF_BYTES.set(opened, bytes);
    return opened;
  } catch (error) {
    signal?.removeEventListener('abort', release);
    if (!signal?.aborted) release();
    throw error;
  }
}
// The PDF being opened: its document and build, and what gives it up.
let onItsWay: { key: string; leave: AbortController } | null = null;
/** Note the PDF about to be opened, '' for none. The one of a document or build that was left is given up: it would keep
 * a thin line from the pages now on screen. The same one goes on, and a second request for it takes what that brings. */
function startOpening(key: string) {
  if (onItsWay?.key === key) return onItsWay;
  onItsWay?.leave.abort();
  onItsWay = key ? { key, leave: new AbortController() } : null;
  return onItsWay;
}
// Whether the document on screen has a PDF to open again. PDF.js itself is wanted with any document on screen, as at the
// page's boot: opening the next one does not ask for it.
const isPdfDue = () => !!VECTOR_PDF.failed && !(VECTOR_PDF.lib && isMarkdownDoc());
// Opens the document on screen again once the server answers, after its PDF or PDF.js itself did not arrive.
const reopening = askAgain(() => {
  if (!isPdfDue()) return;
  api('GET /api/version', { what: '버전 확인', silent: true, wait: API_WAIT.READ }).then(
    () => {
      if (!isPdfDue()) return;
      if (VECTOR_PDF.lib) openVectorDocument();
      else bootVector();
    },
    () => reopening.later(),
  );
});
/** Start the vector renderer if nearby pages can be observed, falling back to PNG on failure. PDF.js that did not arrive
 * (a browser says so with a TypeError) is asked for again: without it no page is sharp and nothing can be searched. The picture of a page on screen comes first:
 * on a thin line PDF.js and the PDF, 900 KB and more, would hold back the first thing there is to read. */
async function bootVector() {
  if (!window.IntersectionObserver) {
    failVector('이 브라우저는 IntersectionObserver 가 없습니다');
    return;
  }
  try {
    const library = await trackVectorOpening(firstPicture().then(importPdfLibrary));
    setVectorLibrary(library);
  } catch (error) {
    setVectorLibrary(null);
    failVector('pdf.js 를 불러오지 못했습니다', error);
    if (error instanceof TypeError) reopening.later();
    return;
  }
  await openVectorDocument();
}
/** Leave a document that has no PDF yet without one: its pages are not PNG in place of anything, there is no text to
 * search, and the outline says why it is empty. */
function showNoPdf() {
  setVectorFailed(null);
  $('#vec-chip').hidden = true;
  searchOffer();
  outlineUnread();
}
/** Open the displayed build and resume pending quote and translation lookups, including offscreen selections.
 * A PDF whose page count differs from the pages on screen is never used: its coordinates would be off. A document with
 * no PDF yet asks for none. */
async function openVectorDocument() {
  // A Markdown document has no PDF: the PDF work still pending for the document left (its fetch, outline, pages) is
  // stale from here, or its outline would land over the Markdown headings.
  if (isMarkdownDoc()) {
    advanceVectorGeneration();
    startOpening('');
    cancelVectorDraw();
    return;
  }
  if (!VECTOR_PDF.lib || !META) {
    if (VECTOR_PDF.failed) outlineUnread(); // PDF.js did not load: no document's outline is read in this page
    return;
  }
  const gen = advanceVectorGeneration(),
    current = () => gen === VECTOR_PDF.gen,
    build = META.pages_build || '',
    pageCount = META.pages.length,
    key = vectorCacheKey(DOC, build);
  let doc = VECTOR_PDF.cache.get(key);
  const opening = startOpening(doc ? '' : key);
  cancelVectorDraw();
  // Another document or build: its search starts empty (pdf/flow.ts), and the outline and page names of the document
  // left behind are not the new one's (pdf/view-outline.ts).
  searchClear();
  outlineForget();
  if (!doc) {
    // The old document (a different document or an old build) is never used for the new page DOM: the PNG pages show
    // while the PDF is fetched.
    const previousDoc = VECTOR_PDF.doc;
    setVectorDocument(null);
    setVectorBuild(null);
    if (previousDoc && !isVectorCached(previousDoc)) closeVectorDocument(previousDoc);
    if (!pageCount) {
      showNoPdf();
      return;
    }
    try {
      const library = VECTOR_PDF.lib,
        docKey = DOC,
        builtAt = META.built_at || '';
      // after a picture of the pages just put up, which would share a thin line with the whole PDF
      const opened = await trackVectorOpening(
        firstPicture().then(() =>
          current() ? loadPdfBuild(library, docKey, build, builtAt, current, opening?.leave.signal) : null,
        ),
      );
      if (!opened) return;
      doc = opened;
    } catch (error) {
      if (gen === VECTOR_PDF.gen) {
        failVector('PDF 를 벡터로 열지 못했습니다', error);
        if (error instanceof PdfUnanswered) reopening.later();
      }
      return;
    } finally {
      if (opening === onItsWay && current()) onItsWay = null; // open now, or failed: nothing is left to give up
    }
    if (gen !== VECTOR_PDF.gen) {
      closeVectorDocument(doc);
      return;
    }
    if (doc.numPages !== pageCount) {
      closeVectorDocument(doc);
      failVector(
        translateTemplate('PDF 쪽 수({pdf})가 화면({view})과 다릅니다', { pdf: doc.numPages, view: pageCount }),
      );
      return;
    }
    cacheVectorDocument(key, doc);
  } else {
    cacheVectorDocument(key, doc); // promoted as most recently used
    // Open already: whoever reads this document waits for no other one still on its way (vectorSettled).
    void trackVectorOpening(Promise.resolve());
  }
  if (gen !== VECTOR_PDF.gen) return;
  const old = VECTOR_PDF.doc;
  setVectorDocument(doc);
  setVectorBuild(build);
  setVectorFailed(null);
  reopening.came();
  setVectorOpenedAt(performance.now());
  $('#vec-chip').hidden = true;
  loadOutline(doc, gen);
  searchOffer(); // its text can be searched now
  VECTOR_PDF.st.forEach((pageState) => {
    pageState.stale = true;
  });
  if (old && old !== doc && !isVectorCached(old)) closeVectorDocument(old);
  drawOpenedDocument();
  pageMarks().draw(); // A pending quote lookup needs the newly opened PDF.
  pageSelection().syncSelectionTranslation();
}
export {
  HAS_SOUND_DECODER,
  PDFJS_VERSION,
  bootVector,
  importPdfLibrary,
  isPdfLibrary,
  loadPdfBuild,
  openVectorDocument,
};
