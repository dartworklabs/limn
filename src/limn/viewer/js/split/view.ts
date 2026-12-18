// ------------------------------------------------ Side by side: the pane and its head
// The pane stands beside the main pane (#pdf-center) in the document area (#pdf-body): side by side when the area is
// wide enough (standsSideBySide), else under it, its share of the area set by the grip. Its head is the document
// chooser, the page indicator and [−][+] of a PDF document, [⇄] the swap and [×] the close.
import { DOCS, rendersInBrowser } from '../app/state.ts';
import { SPLIT_ORIENT } from '../app/rules-tables.ts';
import { $, findAll, findMaybe } from '../platform/dom.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { docInfo } from '../documents/state.ts';
import { SPLIT, setSplitOrient } from './state.ts';
import { SPLIT_SHARE, standsSideBySide } from './rules.ts';

// Shows or hides the pane and its grip; the nav bar's button and [더보기]'s row say whether it is open.
function showSplit(open: boolean) {
  $('#split').hidden = !open;
  $('#split-grip').hidden = !open;
  document.body.classList.toggle('split-open', open);
  if (!open) document.body.classList.remove('split-row', 'split-stack');
  for (const button of [$('#split-open'), $('#m-split')]) button.setAttribute('aria-pressed', String(open));
}
// [나란히 보기] is offered with two documents or more.
function offerSplit(offered: boolean) {
  $('#split-open').hidden = !offered;
  $('#m-split').hidden = !offered;
}
// Whether document doc is drawn from its source (Markdown, text) rather than shown as pages.
function drawnFromSource(doc: string | null) {
  const entry = docInfo(doc);
  return !!entry && rendersInBrowser(entry.kind);
}
// The head: the chooser lists the instance's documents with the pane's chosen; the page indicator and the zoom are a
// PDF document's.
function drawSplitHead() {
  const chooser = $('#split-doc'),
    shown = SPLIT.doc || '';
  if (
    chooser.options.length !== DOCS.length ||
    DOCS.some((entry, index) => chooser.options[index].value !== entry.key)
  ) {
    chooser.replaceChildren(
      ...DOCS.map((entry) => {
        const option = document.createElement('option');
        option.value = entry.key;
        option.textContent = entry.name;
        option.translate = false; // a document's name is user text
        return option;
      }),
    );
  }
  chooser.value = shown;
  const pages = !drawnFromSource(SPLIT.doc);
  $('#split-page').hidden = !pages;
  $('#split-zoom-out').hidden = !pages;
  $('#split-zoom-in').hidden = !pages;
  const entry = docInfo(SPLIT.doc);
  $('#split-body').setAttribute('aria-label', entry ? translateTemplate('옆 칸: {name}', { name: entry.name }) : '');
  fitSplitHead();
}
// [−][+] give way first (class tight) when the chooser would show less than three em of its document's name beside
// the head's other controls - the least the nav bar's chooser shows too.
function fitSplitHead() {
  const head = $('#split-head'),
    chooser = $('#split-doc'),
    pixels = (value: string) => parseFloat(value) || 0;
  head.classList.remove('tight');
  if (!head.getClientRects().length) return;
  const style = getComputedStyle(head),
    shown = findAll(head, ':scope>*', HTMLElement).filter((child) => child.getClientRects().length);
  let used = pixels(style.paddingLeft) + pixels(style.paddingRight) + pixels(style.columnGap) * (shown.length - 1);
  for (const child of shown)
    if (child !== chooser && !child.matches('.sp')) used += child.getBoundingClientRect().width;
  const chooserStyle = getComputedStyle(chooser),
    least = pixels(chooserStyle.paddingLeft) + pixels(chooserStyle.paddingRight) + 3 * pixels(chooserStyle.fontSize);
  head.classList.toggle('tight', head.clientWidth - used < least);
}
// The width of the document area: the document area (#pdf-body) less the outline and its grip where they stand in it
// (an outline that floats over the pages, as on a tablet, takes no room).
function areaWidth() {
  const area = $('#pdf-body').getBoundingClientRect();
  let left = area.left;
  for (const id of ['#outline', '#outline-grip']) {
    const element = findMaybe(document, id, HTMLElement);
    if (!element || !element.getClientRects().length) continue;
    const position = getComputedStyle(element).position;
    if (position === 'absolute' || position === 'fixed') continue;
    left = Math.max(left, element.getBoundingClientRect().right);
  }
  return area.right - left;
}
// Stands the two panes as the area's width allows and gives each its share: side by side the widths, one under the
// other the heights (--split-main and --split-side as flex grows, --split-main-fr and --split-side-fr as grid rows,
// split.css). Returns the orientation.
function applyOrientation() {
  const orient = standsSideBySide(areaWidth()) ? SPLIT_ORIENT.ROW : SPLIT_ORIENT.STACK,
    body = document.body,
    area = $('#pdf-body'),
    share = SPLIT.share;
  setSplitOrient(orient);
  body.classList.toggle('split-row', orient === SPLIT_ORIENT.ROW);
  body.classList.toggle('split-stack', orient === SPLIT_ORIENT.STACK);
  area.style.setProperty('--split-main', String(1 - share));
  area.style.setProperty('--split-side', String(share));
  area.style.setProperty('--split-main-fr', 1 - share + 'fr');
  area.style.setProperty('--split-side-fr', share + 'fr');
  const grip = $('#split-grip');
  grip.setAttribute('aria-orientation', orient === SPLIT_ORIENT.ROW ? 'vertical' : 'horizontal');
  grip.setAttribute('aria-valuemin', String(Math.round(SPLIT_SHARE.min * 100)));
  grip.setAttribute('aria-valuemax', String(Math.round(SPLIT_SHARE.max * 100)));
  grip.setAttribute('aria-valuenow', String(Math.round(share * 100)));
  return orient;
}

export { applyOrientation, drawSplitHead, drawnFromSource, fitSplitHead, offerSplit, showSplit };
