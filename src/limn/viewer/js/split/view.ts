// ------------------------------------------------ Side by side: the pane and its head
// The pane stands beside the main pane (#pdf-center) in the document area (#pdf-body): side by side when the area is
// wide enough (standsSideBySide), else under it, its share of the area set by the grip. Its head is the document
// chooser, the page indicator and [−][+] of a PDF document, [⇄] the swap and [×] the close.
import { DOCS, rendersInBrowser } from '../app/state.ts';
import { SPLIT_ORIENT } from '../app/rules-tables.ts';
import { $, findMaybe } from '../platform/dom.ts';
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
// [−][+] give way first (class tight) when the chooser cannot show its document's whole name beside the head's other
// controls and their room would widen it. Where giving way would not widen it (the chooser already stands at its widest,
// its max-width), [−][+] stay, and a longer name ends where the chooser does.
function fitSplitHead() {
  const head = $('#split-head'),
    chooser = $('#split-doc');
  head.classList.remove('tight');
  if (!head.getClientRects().length) return;
  const need = nameWidth(chooser),
    room = chooser.getBoundingClientRect().width;
  if (room >= need - 0.5) return;
  head.classList.add('tight');
  if (chooser.getBoundingClientRect().width <= room + 0.5) head.classList.remove('tight');
}
// The width the engine gives a chooser holding only the shown document's name, in the chooser's font, padding and
// border: the width that shows the whole name with the chooser's arrow. The arrow's room is the engine's own (a phone's
// Chromium keeps more than the padding for it), so a measure of the name's text alone fell short and the head clipped
// a name in the middle of a letter. The probe is out of sight and out of reach, and leaves the head once measured.
const PROBE_STYLE = [
  'fontFamily',
  'fontSize',
  'fontStyle',
  'fontWeight',
  'fontStretch',
  'letterSpacing',
  'textTransform',
  'paddingLeft',
  'paddingRight',
  'borderLeftStyle',
  'borderLeftWidth',
  'borderRightStyle',
  'borderRightWidth',
  'appearance',
] as const;
let NAME_PROBE: HTMLSelectElement | null = null;
function nameWidth(chooser: HTMLSelectElement) {
  const probe = NAME_PROBE || (NAME_PROBE = document.createElement('select')),
    style = getComputedStyle(chooser);
  probe.style.cssText = 'position:absolute;visibility:hidden;width:auto;min-width:0;max-width:none';
  for (const key of PROBE_STYLE) probe.style[key] = style[key];
  probe.setAttribute('aria-hidden', 'true');
  probe.tabIndex = -1;
  probe.inert = true;
  const option = document.createElement('option');
  option.textContent = chooser.selectedOptions[0]?.textContent || '';
  probe.replaceChildren(option);
  chooser.after(probe);
  const width = probe.getBoundingClientRect().width;
  probe.remove();
  return width;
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
