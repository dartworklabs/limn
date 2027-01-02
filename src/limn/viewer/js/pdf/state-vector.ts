// The PDF document on screen, its drawing state and cached documents.
const VECTOR_PIXEL_CAP = 16777216,
  VECTOR_KEEP_MARGIN = '150% 0px',
  VECTOR_DETAIL_MARGIN = 0.25;
// What is drawn for one page (view-draw.ts pageDrawState): the PDF.js page its canvases are drawn from, its page canvas
// and the size it was drawn at, its detail canvas with the region of the page (fractions) it covers and the size and
// pixel ratio it was drawn at, whether the page must be drawn again, and whether the server's picture stands for it
// (showPicture). page is null once PDF.js has let go of the page's data (letHiddenDataGo).
interface PageDrawState {
  page: PdfPage | null;
  base: HTMLCanvasElement | null;
  bw: number;
  bh: number;
  dt: HTMLCanvasElement | null;
  reg: { x: number; y: number; w: number; h: number } | null;
  dtCw: number;
  dtK: number;
  stale: boolean;
  picture: boolean;
}
// The vector view's state (VECTOR_PDF): the PDF.js library once imported, the document on screen and its build, the
// generation each open and each failure bumps (a draw of an older one is dropped), why vector drawing gave up, the observer of the pages near the view and those pages,
// what is drawn for each page, the render running now, whether the draw queue is being worked, its timer, the draws'
// timings, when the first page and the document were drawn, and the opened documents cached by 'document|build'.
interface VectorPdfState {
  lib: PdfLibrary | null;
  doc: PdfDocument | null;
  build: string | null;
  gen: number;
  failed: string | null;
  io: IntersectionObserver | null;
  near: Set<number>;
  st: Map<number, PageDrawState>;
  cur: { n: number; task: PdfRenderTask } | null;
  pumping: boolean;
  timer: number;
  stats: { n: number; kind: string; ms: number; w: number; h: number }[];
  tFirst: number | null;
  tDoc: number | null;
  cache: Map<string, PdfDocument>;
}
// The PDF.js library (types/pdfjs.d.ts), the document on screen and the opened documents cached by 'document|build'.
const VECTOR_PDF: VectorPdfState = {
  lib: null,
  doc: null,
  build: null,
  gen: 0,
  failed: null,
  io: null,
  near: new Set(),
  st: new Map(),
  cur: null,
  pumping: false,
  timer: 0,
  stats: [],
  tFirst: null,
  tDoc: null,
  cache: new Map(),
};
// Each sets one field of VECTOR_PDF for another module that changes it (ADR-0042 D1): the assignment, nothing more.
function setVectorFailed(value: string | null) {
  VECTOR_PDF.failed = value;
}
function advanceVectorGeneration() {
  return ++VECTOR_PDF.gen;
}
function setVectorDocument(value: PdfDocument | null) {
  VECTOR_PDF.doc = value;
}
function setVectorObserver(value: IntersectionObserver | null) {
  VECTOR_PDF.io = value;
}
function setVectorTimer(value: number) {
  VECTOR_PDF.timer = value;
}
function setVectorPumping(value: boolean) {
  VECTOR_PDF.pumping = value;
}
function setVectorCurrent(value: typeof VECTOR_PDF.cur) {
  VECTOR_PDF.cur = value;
}
function setVectorFirstDrawn(value: number | null) {
  VECTOR_PDF.tFirst = value;
}
// The last step of opening a PDF that was started: the library's import at boot, or a build's fetch and parse.
let VECTOR_OPENING: Promise<unknown> = Promise.resolve();
/** Notes work as the step the open PDF now waits for (vectorSettled) and returns it: its caller must await it at once,
 * so that what the caller does with the result is done before anyone waiting for it goes on. */
function trackVectorOpening<Result>(work: Promise<Result>): Promise<Result> {
  VECTOR_OPENING = work;
  return work;
}
/** Resolves once no PDF is on its way: the newest one asked for is open (VECTOR_PDF.doc), or could not be opened and
 * the pages stay PNG (doc null). Until then a null doc says nothing about the document's text. Never rejects; a fetch
 * the server never answers keeps it waiting. */
async function vectorSettled(): Promise<void> {
  let step: Promise<unknown> | null = null;
  while (step !== VECTOR_OPENING) {
    step = VECTOR_OPENING;
    await step.catch(() => {}); // said by the opener (failVector)
  }
}
// Whether a PDF document object is one the cache still holds (and so must not be closed).
function isVectorCached(doc: PdfDocument | null) {
  for (const cachedDoc of VECTOR_PDF.cache.values()) if (cachedDoc === doc) return true;
  return false;
}
// Drops a PDF document object from the cache without closing it.
function forgetVectorDocument(doc: PdfDocument | null) {
  VECTOR_PDF.cache.forEach((cachedDoc, cachedKey) => {
    if (cachedDoc === doc) VECTOR_PDF.cache.delete(cachedKey);
  });
}
/** Frees what PDF.js keeps of a page it has drawn or read - its operators and decoded images, several MB for a page with
 * a picture, hundreds for a page of many strokes - unless the page is on screen: a zoom draws it again from that. PDF.js
 * never lets go by itself, so whoever has read a page away from the canvases calls this when done. */
function releasePageData(page: PdfPage) {
  for (const pageState of VECTOR_PDF.st.values()) if (pageState.page === page) return;
  page.cleanup();
}
// For measurement (Playwright): canvas count, render time.
window.__pinVec = VECTOR_PDF;

function setVectorLibrary(library: PdfLibrary | null) {
  VECTOR_PDF.lib = library;
}
function setVectorBuild(build: string | null) {
  VECTOR_PDF.build = build;
}
function setVectorOpenedAt(time: number) {
  VECTOR_PDF.tDoc = time;
}
export {
  VECTOR_PDF,
  VECTOR_PIXEL_CAP,
  VECTOR_KEEP_MARGIN,
  VECTOR_DETAIL_MARGIN,
  setVectorFailed,
  advanceVectorGeneration,
  setVectorDocument,
  setVectorObserver,
  setVectorTimer,
  setVectorPumping,
  setVectorCurrent,
  setVectorFirstDrawn,
  setVectorLibrary,
  setVectorBuild,
  setVectorOpenedAt,
  isVectorCached,
  forgetVectorDocument,
  releasePageData,
  trackVectorOpening,
  vectorSettled,
};
