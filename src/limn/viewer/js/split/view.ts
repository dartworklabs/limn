// ------------------------------------------------ Side by side: the pane and its head
// The pane stands beside the main pane (#pdf-center) in the document area (#pdf-body): side by side when the area is
// wide enough (standsSideBySide), else under it, its share of the area set by the grip. Its head is the document
// chooser, the page indicator and [−][+] of a PDF document, [짝 자리로] beside the main document's linked translation
// partner and [×] the close. The divider holds the grip and [⇄] the swap.
import { DOC, DOCS, rendersInBrowser } from '../app/state.ts';
import { SPLIT_ORIENT } from '../app/rules-tables.ts';
import { $, findElement, findMaybe, focusedElement } from '../platform/dom.ts';
import { html, lucideIcon, setHtml } from '../platform/markup.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { docInfo } from '../documents/state.ts';
import { drawTabHints } from '../documents/view-tabs.ts';
import { linkedPartner } from '../documents/rules-pair.ts';
import { offlineNow } from '../documents/flow-connection.ts';
import { SPLIT, setSplitOrient } from './state.ts';
import { SPLIT_SHARE, standsSideBySide } from './rules.ts';

// Shows or hides the pane and its grip; the nav bar's button and [더보기]'s row say whether it is open.
function showSplit(open: boolean) {
  $('#split').hidden = !open;
  $('#split-grip').hidden = !open;
  document.body.classList.toggle('split-open', open);
  if (!open) document.body.classList.remove('split-row', 'split-stack');
  for (const button of [$('#split-open'), $('#btn-split'), $('#m-split')])
    button.setAttribute('aria-pressed', String(open));
}
// [나란히 보기] is offered with two documents or more.
function offerSplit(offered: boolean) {
  $('#split-open').hidden = !offered;
  $('#btn-split').hidden = !offered;
  $('#m-split').hidden = !offered;
}
// Whether document doc is drawn from its source (Markdown, text) rather than shown as pages.
function drawnFromSource(doc: string | null) {
  const entry = docInfo(doc);
  return !!entry && rendersInBrowser(entry.kind);
}
// Whether [짝 자리로] stands: the pane shows the main document's linked translation partner - a linked pair names each
// other, so either way round - and that document is pages, not drawn from its source.
function sidePairShown() {
  return !!SPLIT.doc && linkedPartner(docInfo(DOC)) === SPLIT.doc && !drawnFromSource(SPLIT.doc);
}
// [짝 자리로] (#split-pair, split/flow-pair.ts moveSideToPair) in the head, after the page indicator and [−][+]: made
// while it stands (sidePairShown), taken away otherwise - its focus going to the chooser -, and while the tab has lost
// the connection (offlineNow) it cannot be pressed (aria-disabled). Its words are its name too, kept in aria-label for
// the head that shows only its icon (fitSplitHead). Returns whether it came or went, so the head is fitted again.
function drawSplitPair() {
  const head = $('#split-head');
  let button = findMaybe(head, '#split-pair', HTMLElement);
  if (!sidePairShown()) {
    if (!button) return false;
    if (focusedElement() === button) $('#split-doc').focus({ preventScroll: true });
    button.remove();
    return true;
  }
  const made = !button;
  if (!button) {
    const holder = document.createElement('div'),
      name = translate('짝 자리로');
    setHtml(
      holder,
      html`<button id="split-pair" class="btn-ghost btn-sm hit" data-act="split-pair" aria-label="${name}" data-tip="${translate('주 칸에서 읽던 문단의 짝 자리로 옆 칸만 옮깁니다')}">${lucideIcon('link')}<span class="lbl">${name}</span></button>`,
    );
    button = findElement(holder, 'button', HTMLElement);
    head.insertBefore(button, findElement(head, ':scope>.sp', HTMLElement));
  }
  if (offlineNow()) {
    if (button.getAttribute('aria-disabled') !== 'true') button.setAttribute('aria-disabled', 'true');
  } else if (button.hasAttribute('aria-disabled')) button.removeAttribute('aria-disabled');
  return made;
}
// The head: the chooser lists the instance's documents with the pane's chosen; the page indicator and the zoom are a
// PDF document's, [짝 자리로] the main document's linked partner's.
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
  drawSplitPair();
  const entry = docInfo(SPLIT.doc);
  $('#split-body').setAttribute('aria-label', entry ? translateTemplate('옆 칸: {name}', { name: entry.name }) : '');
  fitSplitHead();
}
// [짝 자리로] as its icon alone (data-fit="icon", its words hidden; an icon button's square, .btn-icon) or with its words.
function pairIconOnly(pair: HTMLElement, iconOnly: boolean) {
  if (iconOnly) pair.dataset.fit = 'icon';
  else pair.removeAttribute('data-fit');
  pair.classList.toggle('btn-icon', iconOnly);
}
// The head gives way when the chooser cannot show its document's whole name beside the head's other controls, a step at
// a time and in this order: [짝 자리로] shows only its icon (pairIconOnly; its name stays in aria-label), then [−][+] go
// (class tight). Steps are taken until the name shows whole. When every step leaves it short, the last steps are given
// back as long as the chooser stays as wide without them: where giving way does not widen it (the chooser already
// stands at its widest, its max-width) the controls stay, and a longer name ends where the chooser does.
function fitSplitHead() {
  const head = $('#split-head'),
    chooser = $('#split-doc'),
    pair = findMaybe(head, '#split-pair', HTMLElement),
    steps: ((taken: boolean) => void)[] = [];
  if (pair) steps.push((taken) => pairIconOnly(pair, taken));
  steps.push((taken) => head.classList.toggle('tight', taken));
  for (const step of steps) step(false);
  if (!head.getClientRects().length) return;
  const need = nameWidth(chooser),
    width = () => chooser.getBoundingClientRect().width;
  if (width() >= need - 0.5) return;
  for (const step of steps) {
    step(true);
    if (width() >= need - 0.5) return;
  }
  const widest = width();
  for (let i = steps.length - 1; i >= 0; i--) {
    steps[i](false);
    if (width() < widest - 0.5) {
      steps[i](true);
      return;
    }
  }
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
  // On opening, the overlay will reserve space for the panel and its grip (responsive.css).
  const covered = document.body.matches('.mid-overlay.side-open:not(.split-open)')
    ? $('#right').offsetWidth + $('#grip').offsetWidth
    : 0;
  return area.right - left - covered;
}
// Stands the two panes as the area's width allows and gives each its share: side by side the widths, one under the
// other the heights (--split-main and --split-side as flex grows, --split-main-fr and --split-side-fr as grid rows,
// split.css). Returns the orientation.
/** Size the panes and refresh physical location labels only when the split changes direction. */
function applyOrientation() {
  const orient = standsSideBySide(areaWidth()) ? SPLIT_ORIENT.ROW : SPLIT_ORIENT.STACK,
    body = document.body,
    area = $('#pdf-body'),
    share = SPLIT.share;
  // The launch buttons show the separator's direction even before the pane opens.
  const grip = $('#split-grip');
  grip.setAttribute('aria-orientation', orient === SPLIT_ORIENT.ROW ? 'vertical' : 'horizontal');
  body.dataset.splitWay = orient;
  if (!SPLIT.open) return orient;
  const changed = orient !== SPLIT.orient;
  setSplitOrient(orient);
  body.classList.toggle('split-row', orient === SPLIT_ORIENT.ROW);
  body.classList.toggle('split-stack', orient === SPLIT_ORIENT.STACK);
  area.style.setProperty('--split-main', String(1 - share));
  area.style.setProperty('--split-side', String(share));
  // Keep each track above 1fr. If search clamps the side to its minimum height, a fraction below
  // 1fr would take only part of the remaining space and leave a gap in the divider row.
  area.style.setProperty('--split-main-fr', 100 * (1 - share) + 'fr');
  area.style.setProperty('--split-side-fr', 100 * share + 'fr');
  grip.setAttribute('aria-valuemin', String(Math.round(SPLIT_SHARE.min * 100)));
  grip.setAttribute('aria-valuemax', String(Math.round(SPLIT_SHARE.max * 100)));
  grip.setAttribute('aria-valuenow', String(Math.round(share * 100)));
  if (changed && SPLIT.doc) drawTabHints();
  return orient;
}

export { applyOrientation, drawSplitHead, drawSplitPair, drawnFromSource, fitSplitHead, offerSplit, showSplit };
