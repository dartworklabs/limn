/** Search the page images of one side visit, fetching the matching PDF only when the field has a query.
 * The side owns its PDF.js task even if both panes show the same build. Neither closing a pane nor
 * evicting a document from the main renderer can then interrupt the other search. */
import { LAYOUT_MODE } from '../app/rules-tables.ts';
import { IS_MAC, LAYOUT, SIDE_OPEN } from '../app/state.ts';
import { setSide } from '../layout/flow.ts';
import { $ } from '../platform/dom.ts';
import { translate } from '../platform/i18n.ts';
import { createPageSearch, listenToPageSearch, runPageSearch, searchGo, searchKey } from '../pdf/flow.ts';
import { importPdfLibrary, loadPdfBuild } from '../pdf/flow-open.ts';
import { SPLIT } from './state.ts';
import { readPageSpot } from './view-pages.ts';

const SIDE_SEARCH = createPageSearch({
  root: $('#split-search'),
  field: $('#split-search-q'),
  count: $('#split-search-count'),
  previous: $('#split-search-prev'),
  next: $('#split-search-next'),
  status: $('#split-search-sr'),
  scroller: $('#split-body'),
  pages: '.sp-pg',
  topPage: () => readPageSpot().page,
});
let SIDE_LOAD: AbortController | null = null;

/** Coalesce edits during loading. Once the page count agrees, read the latest field value, never the
 * query at request time. A failed request leaves the images intact and the next edit can retry. */
async function openSearchPdf(doc: string, meta: Meta, visit: number) {
  const owner = new AbortController(),
    current = () =>
      SIDE_LOAD === owner && SPLIT.open && SPLIT.visit === visit && SPLIT.doc === doc && SPLIT.meta === meta;
  SIDE_LOAD = owner;
  try {
    const library = await importPdfLibrary();
    if (!current()) return;
    const pdf = await loadPdfBuild(library, doc, meta.pages_build || '', meta.built_at || '', current, owner.signal);
    if (!pdf || !current()) return;
    if (pdf.numPages !== meta.pages.length) throw new Error('Side PDF page count mismatch');
    runPageSearch(SIDE_SEARCH, pdf);
  } catch {
    if (!current()) return;
    owner.abort();
    SIDE_LOAD = null;
    if (SIDE_SEARCH.q) {
      const message = translate('PDF 열기 실패');
      $('#split-search-count').textContent = message;
      $('#split-search-sr').textContent = message;
    }
  }
}

/** Ask for text only after search normalization, including the composition rule for Hangul. */
function runSideSearch() {
  const { doc, meta, visit } = SPLIT;
  if (!doc || !meta || $('#split-search').hidden) return;
  runPageSearch(SIDE_SEARCH, SIDE_SEARCH.doc);
  if (SIDE_SEARCH.q && !SIDE_LOAD) void openSearchPdf(doc, meta, visit);
}

/** Clear the field, including unfinished composition. Esc and the close button keep an already
 * opened PDF for this visit, cancel an unfinished download and return focus to the magnifier. */
function closeSideSearch(back: boolean) {
  const keep = back ? SIDE_SEARCH.doc : null;
  SIDE_SEARCH.composing = false;
  $('#split-search-q').value = '';
  $('#split-search').hidden = true;
  $('#split-search-open').setAttribute('aria-expanded', 'false');
  if (!keep) {
    SIDE_LOAD?.abort();
    SIDE_LOAD = null;
  }
  runPageSearch(SIDE_SEARCH, keep);
  if (back) $('#split-search-open').focus({ preventScroll: true });
}

/** A new document, another build, the Changes view or closing the pane retires the entire side search. The focus in it,
 * or on the magnifier that goes with it, stays in the pane: a hidden control hands it to the page, whose keys are the
 * main pane's. */
function releaseSideSearch() {
  const focused = document.activeElement,
    focusInside = focused === $('#split-search-open') || $('#split-search').contains(focused);
  closeSideSearch(false);
  if (focusInside) $('#split-body').focus({ preventScroll: true });
}

/** Fold a sheet that can cover the field or its hits. A panel beside the documents can stay open. */
function foldSearchSheet() {
  if (LAYOUT === LAYOUT_MODE.NARROW && SIDE_OPEN) setSide(false);
}

/** Focus the side field without moving either page list or starting a PDF request. */
function openSideSearch() {
  const opener = $('#split-search-open'),
    field = $('#split-search-q');
  if (opener.hidden || !opener.getClientRects().length) return false;
  foldSearchSheet();
  $('#split-search').hidden = false;
  opener.setAttribute('aria-expanded', 'true');
  field.focus({ preventScroll: true });
  field.select();
  return document.activeElement === field;
}

/** Route Find within this pane before the page-wide shortcut. Repeating it in the field or using it
 * on source text keeps the browser's own Find. Tapping a page also sets the keyboard target. */
function listenToSideSearch() {
  listenToPageSearch(SIDE_SEARCH, runSideSearch, () => closeSideSearch(true));
  $('#split-search-open').addEventListener('click', openSideSearch);
  // Pins may have reopened. Wait for the click before moving a navigation button being pressed.
  $('#split-search-q').addEventListener('focus', foldSearchSheet);
  $('#split-search-prev').addEventListener('click', foldSearchSheet);
  $('#split-search-next').addEventListener('click', foldSearchSheet);
  $('#split-search-close').addEventListener('click', () => closeSideSearch(true));
  $('#split-search-prev').addEventListener('click', () => searchGo(-1, SIDE_SEARCH));
  $('#split-search-next').addEventListener('click', () => searchGo(1, SIDE_SEARCH));
  $('#split-body').addEventListener('click', () => {
    if (!$('#split-search-open').hidden) $('#split-body').focus({ preventScroll: true });
  });
  $('#split').addEventListener('keydown', (event) => {
    if (!searchKey(event, IS_MAC)) return;
    event.stopPropagation();
    if (event.target === $('#split-search-q') || document.querySelector('dialog[open]')) return;
    if (openSideSearch()) event.preventDefault();
  });
}

export { listenToSideSearch, releaseSideSearch };
