// ------------------------------------------------ Side by side: a PDF document's pages
// A LaTeX, view-only or figure document in the side pane is its build's page images (GET /pages/<build>/<page>, the
// images the main pane shows before PDF.js draws), each page box the width it is drawn from (drawnWidths) times one
// scale, as the page surface sizes them (pdf/view-pages.ts): it opens at the scale the main pane would open it at for
// the pane's width (openScale), and [−]/[+] zoom it within the same bounds (widthBounds). Search draws boxes over the
// images without making them editable or adding a text layer (flow-search.ts).
import { isFigureKind } from '../app/state.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { $, findAll, findMaybe } from '../platform/dom.ts';
import { withDocQuery } from '../documents/state.ts';
import { ZOOM_STEP } from '../pdf/rules-zoom-step.ts';
import { drawnWidths } from '../pdf/rules-page-widths.ts';
import { POINT_PX, commonWidth, openScale, pageWidth, widthBounds } from '../pdf/view-pages.ts';
import { SPLIT, setSplitScale } from './state.ts';
import { sideTopSpot } from './rules.ts';

// The address of a page's image in meta's build of document doc, as pageSrc() writes the main pane's.
function sidePageSrc(meta: Meta, page: PageImage, doc: string) {
  const build = meta.pages_build;
  return withDocQuery(
    build
      ? '/pages/' + encodeURIComponent(build) + '/' + encodeURIComponent(page.name)
      : '/pages/' + encodeURIComponent(page.name) + '?v=' + encodeURIComponent(meta.built_at),
    doc,
  );
}
// The width in points each page of meta is drawn from, as the page surface draws them (drawnWidths).
function sideWidths(meta: Meta) {
  return drawnWidths(meta.pages, isFigureKind(meta.kind));
}
// The widest of them; 612 (a letter page) without pages, so that nothing divides by zero.
function sideWidest(meta: Meta) {
  const widest = sideWidths(meta).reduce((most, width) => Math.max(most, width || 0), 0);
  return widest > 0 ? widest : 612;
}
// The pane's room for a page: its inner width in whole px.
function sideRoom() {
  const body = $('#split-body'),
    style = getComputedStyle(body);
  return Math.max(0, Math.floor(body.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)));
}
// The scale meta's document opens at in the pane, as the main pane's wide layout opens one (openScale).
function sideOpenScale(meta: Meta) {
  const widest = sideWidest(meta),
    common = commonWidth(meta.pages.map((page) => page.pt_w));
  return openScale(isFigureKind(meta.kind), common > 0 ? common : widest, widest, sideRoom(), true);
}
// scale held within the bounds the page surface holds a zoom in (widthBounds) for the pane's width.
function sideBoundedScale(meta: Meta, scale: number) {
  const widest = sideWidest(meta),
    bounds = widthBounds(sideRoom(), widest * POINT_PX);
  return Math.min(bounds[1], Math.max(bounds[0], scale * widest)) / widest;
}
// Draws meta's pages of document doc in the pane, at its scale, and puts the pane's top at spot (or the top).
function drawSidePages(meta: Meta, doc: string, spot: { page: number; frac: number } | null) {
  const column = document.createElement('div');
  column.className = 'sp-pages';
  const widths = sideWidths(meta);
  meta.pages.forEach((page, index) => {
    const box = document.createElement('div'),
      img = document.createElement('img');
    box.className = 'sp-pg';
    box.dataset.page = String(index + 1);
    box.dataset.ptw = String(widths[index]);
    box.style.aspectRatio = page.pt_w + ' / ' + page.pt_h;
    img.loading = 'lazy';
    img.decoding = 'async';
    img.draggable = false;
    img.alt = translateTemplate('{page}쪽', { page: index + 1 });
    img.src = sidePageSrc(meta, page, doc);
    box.appendChild(img);
    column.appendChild(box);
  });
  $('#split-body').replaceChildren(column);
  standSidePages(meta, spot);
}
/** Fit the scale to the pane's width, or hold a chosen one within the new bounds, give the pages their widths and put the
 * pane's top at spot (or the top). Behind the changes view the pane has no width to fit to: its scale and pages wait for
 * the pane to show again (sideResized). */
function standSidePages(meta: Meta, spot: { page: number; frac: number } | null) {
  if (!sideRoom()) return;
  if (SPLIT.fit || !SPLIT.scale) setSplitScale(sideOpenScale(meta), true);
  else setSplitScale(sideBoundedScale(meta, SPLIT.scale), false);
  sizeSidePages();
  placePageSpot(spot);
  drawSidePage();
}
/** Ask again for the page pictures that did not come. The browser never does, and the pane draws the same build once. */
function retrySidePictures() {
  for (const img of findAll($('#split-body'), '.sp-pg img', HTMLImageElement))
    if (img.complete && !img.naturalWidth) img.setAttribute('src', img.src);
}
// Gives every page box its width at the pane's scale.
function sizeSidePages() {
  for (const box of findAll($('#split-body'), '.sp-pg', HTMLElement))
    box.style.width = pageWidth(Number(box.dataset.ptw) || 612, SPLIT.scale) + 'px';
}
// The pane's width changed, or the pane shows again: its pages, when any are drawn, stand at spot in the new width.
function refitSidePages(spot: { page: number; frac: number } | null) {
  if (SPLIT.meta && findMaybe($('#split-body'), '.sp-pg', HTMLElement)) standSidePages(SPLIT.meta, spot);
}
// Zooms the pane's pages by `steps` zoom steps (ZOOM_STEP each; negative zooms out), keeping the page and place at the
// top; the scale is a chosen one from then on.
function zoomSidePages(steps: number) {
  const meta = SPLIT.meta;
  if (!meta) return;
  const spot = readPageSpot();
  setSplitScale(sideBoundedScale(meta, SPLIT.scale * Math.pow(ZOOM_STEP, steps)), false);
  sizeSidePages();
  placePageSpot(spot);
}
// The page at the pane's top and how far into it the top is (sideTopSpot).
function readPageSpot() {
  const body = $('#split-body'),
    top = body.getBoundingClientRect().top - body.scrollTop,
    boxes = findAll(body, '.sp-pg', HTMLElement),
    rects = boxes.map((box) => box.getBoundingClientRect());
  return sideTopSpot(
    rects.map((rect) => rect.top - top),
    rects.map((rect) => rect.height),
    body.scrollTop,
  );
}
// Scrolls the pane so that its top is at spot's page and place (the top of the pages for none).
function placePageSpot(spot: { page: number; frac: number } | null) {
  const body = $('#split-body'),
    box = spot ? findMaybe(body, '.sp-pg[data-page="' + spot.page + '"]', HTMLElement) : null;
  if (!spot || !box) {
    body.scrollTop = 0;
    return;
  }
  const rect = box.getBoundingClientRect();
  body.scrollTop += rect.top - body.getBoundingClientRect().top + spot.frac * rect.height;
}
// The page indicator in the pane's head: the page at its top and the page count.
function drawSidePage() {
  const meta = SPLIT.meta;
  $('#split-page').textContent = meta && meta.pages.length ? readPageSpot().page + ' / ' + meta.pages.length : '';
}

export { drawSidePages, drawSidePage, readPageSpot, placePageSpot, refitSidePages, retrySidePictures, zoomSidePages };
