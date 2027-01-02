// ---------------------- The note popover by the selection box (docs/handbook/viewer.md §패널 정리 '선택 상자 곁 메모')
// With a mouse on the desktop and mid layouts, a drag that ends opens a small popover under the dashed box - under
// every piece of it in view when the chosen range prints as several (shownSpan): the location, a note field, [자세히] and [저장], so the note can be written where the eye already is. The field is the
// composer's note - one value, edited from either place - and [저장] and Ctrl/⌘+Enter take savePin(), the composer's
// own path, so the saved chip with its undo and every rule of §알림 자리 hold unchanged. '@' in the field offers the
// composer's @-list by the field; a pick's tag is kept on the composer's note (composer/input-mentions.ts mentionModel).
// [자세히] hands over to the composer in the panel, which keeps the kind, the range and the overlap. Esc and a short
// click off the box cancel the selection as they do without it; a press on the popover is a press inside the box
// (pressOutsideSelection). A closed phone or tablet sheet stays folded until Details.
import { DOC, KIND_NEW, LAYOUT, META, REPICK, COMPOSE, SIDE_OPEN, isFigureKind, paragraphWords } from '../app/state.ts';
import { translateTemplate, translate } from '../platform/i18n.ts';
import { applySide, setSide, showComposerPanel } from '../layout/flow.ts';
import { saveDraftSoon } from './flow-draft.ts';
import { MENTION, mentionClose, mentionEdited, mentionPlace, renderAssignNew } from './input-mentions.ts';
import { $, findElement } from '../platform/dom.ts';
import { NOTICES } from '../platform/notices.ts';
import { LAYOUT_MODE, REQUEST_KIND } from '../app/rules-tables.ts';
import { entryKey, lineRange, objectWord } from '../app/rules-pins.ts';
import { html, setHtml } from '../platform/markup.ts';
import type { Html } from '../platform/markup.ts';
import { kindFor, scopeLabel } from './view-levels.ts';
import { isMarkdownDoc, isRegion } from '../documents/state.ts';
import { LAST_POINTER } from '../platform/tooltip.ts';
import { popoverFreeArea } from '../pdf/view-area.ts';
import { revealBox, selectionParts, releasedDrag } from '../pdf/input-selection.ts';
import { chosenPassage } from '../markdown/view-passages.ts';
import { autoGrow } from './view-text.ts';
import { syncQuestionHint } from './view-note-hints.ts';
const SELECTION_POPOVER = $('#sel-pop'),
  SELECTION_POPOVER_FIELD = findElement(SELECTION_POPOVER, 'textarea', HTMLTextAreaElement),
  SELECTION_POPOVER_GAP = 8;
SELECTION_POPOVER_FIELD._mirrorOf = $('#note'); // its @-tags are the note's, which saves them
// The box the popover belongs to; null while it is closed. It is the selection's pending box, which stands on the first
// piece of the chosen range; the range's other pieces are boxes beside it (pdf/input-selection.ts selectionParts).
let SELECTION_POPOVER_BOX: HTMLElement | null = null;
// Where that box last stood: the popover's place while a redraw of a Markdown document has taken the box off the page and
// none of the new drawing's lines are the chosen ones (their text was edited).
let SELECTION_POPOVER_SPOT: DOMRect | null = null;
type Rect = { left: number; top: number; right: number; bottom: number };
/**
 * The part of a selection the popover stands by: the smallest rectangle holding every one of the selection's pieces
 * that lies in the free area, or null when none does (the selection is scrolled away). A piece lies in the area when it
 * shares some of it; a piece with no size shares none. The first piece of a range is the top of its first page, so a
 * range that began on the page before (a paragraph across the page break, a float placed earlier) has it above the
 * view while the person reads the rest: standing by the pieces in view keeps the popover by what is on screen, and
 * under all of them rather than inside the selection. Pure.
 */
function shownSpan(pieces: readonly Rect[], area: Rect): Rect | null {
  let span: Rect | null = null;
  for (const piece of pieces) {
    const inArea =
      piece.right > piece.left &&
      piece.bottom > piece.top &&
      piece.right > area.left &&
      piece.left < area.right &&
      piece.bottom > area.top &&
      piece.top < area.bottom;
    if (!inArea) continue;
    span = span
      ? {
          left: Math.min(span.left, piece.left),
          top: Math.min(span.top, piece.top),
          right: Math.max(span.right, piece.right),
          bottom: Math.max(span.bottom, piece.bottom),
        }
      : { left: piece.left, top: piece.top, right: piece.right, bottom: piece.bottom };
  }
  return span;
}
// Where a popover of width x height goes for a box in the free area (rectangles {left, top, right, bottom}), gap px
// from the box and from the area's edges: below the box with its left edge, above it when below has no room, at the
// area's foot when neither side has room; moved left to stay inside the area's right edge, never past its left. A box
// scrolled out of the area leaves the popover at the edge it went over; shown says whether the box is in the area, for
// a caller that hides then. Whole pixels, so its text is drawn crisp. Pure.
function popPlace(
  box: { left: number; top: number; right: number; bottom: number },
  area: { left: number; top: number; right: number; bottom: number },
  width: number,
  height: number,
  gap: number,
): { left: number; top: number; side: string; shown: boolean } {
  const below = box.bottom + gap + height <= area.bottom - gap,
    above = box.top - gap - height >= area.top + gap;
  const top =
    below || !above
      ? Math.max(area.top + gap, Math.min(box.bottom + gap, area.bottom - gap - height))
      : Math.min(box.top - gap - height, area.bottom - gap - height);
  const left = Math.max(area.left + gap, Math.min(box.left, area.right - gap - width));
  return {
    left: Math.round(left),
    top: Math.round(top),
    side: below || !above ? 'below' : 'above',
    shown: box.bottom > area.top && box.top < area.bottom,
  };
}
// Pick the surface once. A keyboard resize or a change of pointer must not take an active note away.
function wantsSelectionPopover() {
  return !REPICK && (LAYOUT === LAYOUT_MODE.NARROW ? !SIDE_OPEN : LAST_POINTER === 'mouse');
}
function openSelectionPopover(box: HTMLElement) {
  if (!wantsSelectionPopover()) return;
  SELECTION_POPOVER_BOX = box;
  SELECTION_POPOVER_FIELD.value = $('#note').value;
  drawSelectionPopover();
  if (!SELECTION_POPOVER.hidden && LAST_POINTER === 'mouse') SELECTION_POPOVER_FIELD.focus({ preventScroll: true });
}
/** A Markdown document was drawn again: an open popover stands by box, the chosen lines' first new element, and stays
 * where it is when the drawing has none of them (null). */
function moveSelectionPopover(box: HTMLElement | null) {
  if (!isSelectionPopoverOpen()) return;
  if (box) SELECTION_POPOVER_BOX = box;
  placeSelectionPopover();
}
/** Puts the caret back in the note after a press on one of the popover's own buttons; a touch keeps its keyboard as it was. */
function resumePopoverNote() {
  if (LAST_POINTER === 'mouse') SELECTION_POPOVER_FIELD.focus({ preventScroll: true });
}
/** While the popover holds the note, the panel keeps showing the pin list: one note field, not two (body.noting,
 * composer.css). The selection modes stand in the popover's head instead of over the text. */
function holdNote(on: boolean) {
  document.body.classList.toggle('noting', on);
  const tools = $('#pick-tools'),
    head = findElement(SELECTION_POPOVER, '.sp-head', HTMLElement);
  if (head.contains(tools) === on) return;
  tools.removeAttribute('style');
  tools.classList.toggle('docked', on);
  if (on) head.prepend(tools);
  else SELECTION_POPOVER.before(tools);
}
function closeSelectionPopover() {
  SELECTION_POPOVER_BOX = null;
  SELECTION_POPOVER_SPOT = null;
  SELECTION_POPOVER.hidden = true;
  holdNote(false);
  if (MENTION.ta === SELECTION_POPOVER_FIELD) mentionClose();
}
function isSelectionPopoverOpen() {
  return !SELECTION_POPOVER.hidden;
}
// Whether a selection whose box is off the page is one in the Markdown document on screen, drawn again since.
function isDrawnOver(selection: ComposerSelection | null) {
  return !!SELECTION_POPOVER_SPOT && !!selection && isMarkdownDoc() && selection.doc === DOC;
}
// The chosen place in a reader's words, then the source lines the agent opens: '2쪽 · 그림' and 'method.tex L9-L20'. An
// area says whether it holds any text, which is all the agent gets of it besides the box; a figure document's name and
// lines are its element's. A bibliography entry is its key, as it is cited, and its file.
function selectedPlace(selection: ComposerSelection): Html {
  const page =
      selection.page && !isMarkdownDoc() ? translateTemplate('{page}쪽', { page: selection.page }) + ' · ' : '',
    source = html`<span class="sp-src" translate="no">${selection.name + ' ' + lineRange(selection.lo, selection.hi)}</span>`;
  if (isRegion(selection))
    return html`${page}${translate('영역')} · ${translate(selection.quote || selection.n_chars ? '글자 포함' : '글자 없음')}`;
  if (isFigureKind(META ? META.kind : undefined)) return source;
  const key = entryKey(selection.via, selection.snippet);
  if (key)
    return html`<span class="sp-key">${translateTemplate('문헌 {key}', { key })}</span> <span class="sp-src" translate="no">${selection.name}</span>`;
  const object = objectWord(kindFor(selection.scope, selection.env)),
    what = object
      ? translate(object)
      : selection.scope === 'raw'
        ? translate(paragraphWords('줄'))
        : scopeLabel(selection);
  return html`${page}${what || translate(paragraphWords('줄'))} ${source}`;
}
// Draws the popover from the selection: the location (or '찾는 중' while the pick runs), the note's placeholder, its
// place. It closes when its box is not the selection's, the composer is closed, the pick failed or the document changed;
// a box that a redraw of the same Markdown document took off the page leaves it open where it stood
// (SELECTION_POPOVER_SPOT).
function drawSelectionPopover() {
  const selection = COMPOSE.current;
  if (
    !SELECTION_POPOVER_BOX ||
    (!isMarkdownDoc() && COMPOSE.box !== SELECTION_POPOVER_BOX) ||
    !(SELECTION_POPOVER_BOX.isConnected || isDrawnOver(selection)) ||
    $('#composer').hidden ||
    (!selection && !COMPOSE.picking) ||
    REPICK
  ) {
    closeSelectionPopover();
    return;
  }
  const loc = findElement(SELECTION_POPOVER, '.sp-loc', HTMLElement);
  if (selection) setHtml(loc, selectedPlace(selection));
  else loc.textContent = translate('찾는 중');
  // a narrow head cuts the lines off: they are whole in its description
  loc.dataset.tip = selection && !isRegion(selection) ? loc.textContent : '';
  SELECTION_POPOVER_FIELD.placeholder = $('#note').placeholder;
  findElement(SELECTION_POPOVER, '[data-act=pop-question]', HTMLElement).setAttribute(
    'aria-pressed',
    String(KIND_NEW === REQUEST_KIND.QUESTION),
  );
  SELECTION_POPOVER.hidden = false;
  holdNote(true);
  drawSaveFailure();
  placeSelectionPopover();
}
/**
 * Under the popover's note, why its save failed: what to do or what failed, then the reason. The newest failed save
 * still said (Notice.save) is shown, and nothing when there is none. The status line says the same and reads it out,
 * but it cuts a message to its title and is a dot alone on a phone, away from the note the person has just sent.
 */
function drawSaveFailure() {
  const line = findElement(SELECTION_POPOVER, '.sp-err', HTMLElement),
    failure = [...NOTICES.values()].filter((notice) => notice.save).pop();
  findElement(line, 'b', HTMLElement).textContent = failure ? failure.title : '';
  findElement(line, 'span', HTMLElement).textContent = failure ? failure.desc : '';
  line.hidden = !failure;
  if (!isSelectionPopoverOpen()) return;
  placeSelectionPopover();
  if (failure) line.scrollIntoView({ block: 'nearest' }); // a popover cut to a low screen scrolls inside itself
}
// Keep the mode switch at the release point across zoom, scroll and panel reflow, unless the note popover holds it.
function placePickTools() {
  const tools = $('#pick-tools');
  if (tools.hidden || tools.classList.contains('docked')) return;
  // The composer in the panel carries the same modes.
  if (LAST_POINTER === 'mouse' && SIDE_OPEN) {
    tools.style.visibility = 'hidden';
    return;
  }
  const drag = releasedDrag(COMPOSE.box);
  if (!drag || !drag.pg.isConnected || !COMPOSE.box?.isConnected) {
    tools.hidden = true;
    return;
  }
  const page = drag.pg.getBoundingClientRect(),
    area = popoverFreeArea();
  const x = page.left + drag.x * page.width,
    y = page.top + drag.y * page.height;
  const width = tools.offsetWidth,
    height = tools.offsetHeight,
    gap = SELECTION_POPOVER_GAP;
  const visible =
    x >= area.left &&
    x <= area.right &&
    y >= area.top &&
    y <= area.bottom &&
    area.right - area.left >= width &&
    area.bottom - area.top >= height;
  tools.style.visibility = visible ? '' : 'hidden';
  if (!visible) return;
  const pieces = [COMPOSE.box, ...selectionParts('compose')];
  const span = shownSpan(
    pieces.map((piece) => piece.getBoundingClientRect()),
    area,
  );
  const above = Math.min(span?.top ?? y, y) - height - gap;
  const below = Math.max(span?.bottom ?? y, y) + gap;
  const fitsAbove = above >= area.top,
    fitsBelow = below + height <= area.bottom;
  let left = x - width / 2,
    top = drag.y === drag.region.frac[1] ? y - height - gap : y + gap;
  if (fitsAbove && (!fitsBelow || drag.y === drag.region.frac[1])) top = above;
  else if (fitsBelow) top = below;
  else if (span && span.right + gap + width <= area.right) {
    left = span.right + gap;
    top = y - height / 2;
  } else if (span && span.left - gap - width >= area.left) {
    left = span.left - gap - width;
    top = y - height / 2;
  } else if (top + height > area.bottom) top = y - height - gap;
  const inset = Math.min(gap, (area.right - area.left - width) / 2);
  tools.style.left = Math.round(Math.max(area.left + inset, Math.min(area.right - inset - width, left))) + 'px';
  tools.style.top = Math.round(Math.max(area.top, Math.min(area.bottom - height, top))) + 'px';
}
/**
 * Keep the note by the visible selection pieces, and at the edge when the selection scrolls away: it is the only
 * field of the note. While the changes view hides the manuscript, the note waits undrawn with its selection. If a
 * translation cannot fit, show the actions first and let the reader scroll back to the location. An open mention list
 * follows the note.
 */
function placeSelectionPopover() {
  placePickTools();
  if (SELECTION_POPOVER.hidden || !SELECTION_POPOVER_BOX) return;
  if (LAYOUT === LAYOUT_MODE.NARROW && SIDE_OPEN) {
    closeSelectionPopover();
    return;
  }
  const anchor = (isMarkdownDoc() && chosenPassage()) || SELECTION_POPOVER_BOX;
  const away = document.body.classList.contains('revision-open');
  SELECTION_POPOVER.style.visibility = away ? 'hidden' : '';
  if (away) {
    if (MENTION.ta === SELECTION_POPOVER_FIELD) mentionClose();
    return;
  }
  const area = popoverFreeArea();
  const viewport = window.visualViewport;
  if (viewport && LAYOUT === LAYOUT_MODE.NARROW) {
    area.top = Math.max(area.top, viewport.offsetTop);
    area.bottom = Math.min(area.bottom, viewport.offsetTop + viewport.height);
  }
  // an element off the page measures 0,0, which would send the note to the corner
  const isDrawn = anchor !== SELECTION_POPOVER_BOX || SELECTION_POPOVER_BOX.isConnected;
  const box = (!isDrawn && SELECTION_POPOVER_SPOT) || anchor.getBoundingClientRect();
  SELECTION_POPOVER_SPOT = box;
  const parts = Array.from(selectionParts('compose'), (part) => part.getBoundingClientRect()),
    span = shownSpan([box, ...parts], area);
  const gap = SELECTION_POPOVER_GAP;
  const room = area.bottom - area.top - 2 * gap;
  const popover = SELECTION_POPOVER;
  const translation = $('#sp-translation');
  const content = translation.hidden ? 'note' : 'translation';
  // Measure the regular layout again on resize. Keep following the actions unless the reader scrolled up.
  const followActions =
    popover.dataset.compact !== content || popover.scrollTop + popover.clientHeight >= popover.scrollHeight - 1;
  delete popover.dataset.compact;
  popover.style.maxHeight = room + 'px';
  const place = popPlace(span || box, area, popover.offsetWidth, popover.offsetHeight, gap);
  if (
    popover.scrollHeight > popover.clientHeight &&
    popover.querySelector('[data-act=translate-selection]:not([hidden])')
  ) {
    popover.dataset.compact = content;
    // There may be room for just the result and note. Keep the result in view.
    if (followActions) popover.scrollTop = translation.hidden ? popover.scrollHeight : translation.offsetTop;
  }
  popover.style.left = place.left + 'px';
  popover.style.top = place.top + 'px';
  popover.dataset.side = place.side;
  if (MENTION.ta === SELECTION_POPOVER_FIELD) mentionPlace();
}
// One note: what is typed here is the composer's note (its @-tag preview, assignee row, question hint and draft
// follow), and what is typed in the composer shows here (a name picked there from the @-list too:
// composer/input-mentions.ts mentionMirror).
SELECTION_POPOVER_FIELD.addEventListener('input', () => {
  const noteField = $('#note');
  noteField.value = SELECTION_POPOVER_FIELD.value;
  mentionEdited(noteField, SELECTION_POPOVER_FIELD.selectionStart);
  autoGrow(noteField);
  renderAssignNew();
  syncQuestionHint($('#c-qhint'), noteField.value, KIND_NEW);
  saveDraftSoon();
});
$('#note').addEventListener('input', () => {
  const note = $('#note').value;
  if (isSelectionPopoverOpen() && SELECTION_POPOVER_FIELD.value !== note) SELECTION_POPOVER_FIELD.value = note;
});
SELECTION_POPOVER_FIELD.addEventListener('focus', () => {
  SELECTION_POPOVER_FIELD.value = $('#note').value;
});
// [자세히]: the composer in the panel takes over with the focus in its note; the popover does not come back for this
// selection.
function handPopoverToComposer() {
  const anchor = (isMarkdownDoc() && chosenPassage()) || SELECTION_POPOVER_BOX;
  closeSelectionPopover();
  if (LAYOUT === LAYOUT_MODE.NARROW) {
    showComposerPanel();
    revealBox(anchor);
    if (LAST_POINTER === 'mouse') $('#note').focus();
    return;
  }
  setSide(true);
  applySide();
  autoGrow($('#note'));
  $('#note').focus();
}
window.visualViewport?.addEventListener('resize', placeSelectionPopover);
window.visualViewport?.addEventListener('scroll', placeSelectionPopover);
const selectionSize = new ResizeObserver(placeSelectionPopover);
selectionSize.observe($('#doc'));
selectionSize.observe($('#right'));

export {
  resumePopoverNote,
  SELECTION_POPOVER,
  SELECTION_POPOVER_BOX,
  SELECTION_POPOVER_FIELD,
  closeSelectionPopover,
  drawSelectionPopover,
  moveSelectionPopover,
  openSelectionPopover,
  wantsSelectionPopover,
  placeSelectionPopover,
  popPlace,
  handPopoverToComposer,
  isSelectionPopoverOpen,
  drawSaveFailure,
};
