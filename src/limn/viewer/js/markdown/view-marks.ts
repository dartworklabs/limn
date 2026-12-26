/** Highlight selected and pinned source lines and locate pins in the rendered column. */
import { paintPassages, quotedPassage } from './view-passages.ts';
import { carriedLines, locateSourceLines, sourceIndex, type ReadingLines } from './rules-location.ts';
import { drawChips, lineNote, noticeFocus } from '../platform/notices.ts';
import { NOTICE_KIND } from '../platform/tables.ts';
import { revealDiagramSource } from './view-diagrams.ts';
import { lineMarks } from './state-seams.ts';
import { pdoc, isMarkdownDoc, isRegion } from '../documents/state.ts';
import { REPICK, COMPOSE, DOC, PINS, REVIEW_ALL, SWITCHSEQ, findAnyPin } from '../app/state.ts';
import { levelOf } from '../documents/rules.ts';
import { $$, $, badgeFocus, badgeRefocus } from '../platform/dom.ts';
import { setSpotSelectionVisible, MARKDOWN_VIEW } from './state.ts';
import { lineLeafFinder, lineLeaves, isColumnShown, isChosenSeen, readSpot } from './view-reading.ts';
import { pinState, lineRange } from '../app/rules-pins.ts';
import { PIN_STATE } from '../app/rules-tables.ts';
import { translateTemplate, translate } from '../platform/i18n.ts';
import { passageIndex } from '../pdf/rules-passage.ts';
import { popoverFreeArea } from '../pdf/view-area.ts';
import { endJumpForScroll } from '../layout/flow-scroll.ts';

type ReadChange = (pin: Pin) => Promise<{ lo: number; hi: number; evidence?: string } | null>;
let PENDING_PIN_JUMP: { id: number; doc: string | null; seq: number; change?: ReadChange } | null = null;
let readingJump = 0;
// What the document marks as chosen: a re-place's candidate while there is one - the lines of the rung its banner names
// (bannerCompare), as the PDF surface draws its box - else the composer's selection (null: nothing).
function shownChoice(): ShownChoice | null {
  const candidate = REPICK && REPICK.cand;
  if (!candidate) return COMPOSE.current;
  const level = levelOf(candidate, candidate.default_level) || candidate;
  const { file, kind, src_mtime } = candidate;
  return { file, lo: level.lo, hi: level.hi, kind, src_mtime, of: candidate };
}
// Chosen lines, the version their numbers are counted in, and the pick they are a rung of when they are not the pick
// itself.
interface ShownChoice {
  file?: string;
  lo?: number | null;
  hi?: number | null;
  kind?: string;
  pdf?: string;
  src_mtime?: number;
  of?: object;
}
// The whole source of the version each pick was made in, for as long as the pick is held.
const chosenFrom = new WeakMap<object, string[]>();
// The lines of the drawing the chosen ones stand on. They keep the numbers of the version they were chosen in, so on a
// drawing of another version they are followed from that version's source (carriedLines). Null when that cannot tell -
// the text was edited, a newer source is being drawn, or the page was loaded again since, so that the version's source
// is gone - as the numbers alone would name other text.
function chosenPlace(chosen: ShownChoice, first: number, last: number) {
  if (chosen.src_mtime === undefined) return { lo: first, hi: last };
  const pick = chosen.of || chosen,
    isSettled = MARKDOWN_VIEW.drawn === MARKDOWN_VIEW.mtime; // else MARKDOWN_VIEW.lines are not the ones on screen
  if (chosen.src_mtime === MARKDOWN_VIEW.drawn) {
    if (isSettled) chosenFrom.set(pick, MARKDOWN_VIEW.lines);
    return { lo: first, hi: last };
  }
  const before = chosenFrom.get(pick);
  return before && isSettled ? carriedLines(before, MARKDOWN_VIEW.lines, first, last) : null;
}
// The lines of the drawing the chosen ones stand on (chosenPlace). Null when nothing is chosen in this document's text.
function chosenLines(chosen: ShownChoice | null) {
  if (!chosen || !isMarkdownDoc() || chosen.file !== MARKDOWN_VIEW.file || isRegion(chosen)) return null;
  return chosen.lo && chosen.hi ? chosenPlace(chosen, chosen.lo, chosen.hi) : null;
}
// A document about to be shown keeps the source of a diagram open where lines of its program are chosen: under the
// drawing they would not be seen.
function openChosenSource(node: HTMLElement) {
  const place = chosenLines(shownChoice());
  if (place) revealDiagramSource(node, place.lo, place.hi);
}
// Keep the source elements for reading-position tracking. A precise text range replaces their full-line tint.
function markChosenLines(chosen: ShownChoice | null) {
  $$('#md .md-sel').forEach((element) => element.classList.remove('md-sel', 'md-exact'));
  const place = chosenLines(chosen);
  let passage: Range | null = null;
  if (place) {
    const leaves = lineLeaves(place.lo, place.hi);
    const pick = COMPOSE.current;
    if (
      chosen === pick &&
      pick &&
      pick.page === undefined &&
      pick.scope === 'raw' &&
      pick.default_level === 'raw' &&
      !lineMarks().quoteOpen()
    )
      passage = quotedPassage(leaves, pick.quote, pick);
    for (const leaf of leaves) {
      leaf.classList.add('md-sel');
      if (passage) leaf.classList.add('md-exact');
    }
  }
  paintPassages('limn-md-choice', passage ? [passage] : [], 2);
  if (MARKDOWN_VIEW.spot && MARKDOWN_VIEW.spot.doc === DOC && isColumnShown()) setSpotSelectionVisible(isChosenSeen());
} // hidden, nothing is on screen: what was stays
// ---------------- Pins on the document
// Mark a unique passage or fall back to the source lines (.md-pin, .rv for review, .st when lost). Each pin has
// a gutter badge that jumps to the card (data-act mark-jump, as on a PDF page). The badges
// are drawn in line order, each layer just before the block of #md its line is in: Tab and a screen reader meet a badge
// where its line is - appended at the column's end they would come after the last link, in pin order (#1 L3, #2 L55, #4
// L9). The badge's name and description (its tip: '#1 · L3-L5 · <note>') are what marks the pinned lines for them,
// colour aside.
function pinPassage(pin: Pin, leaves: HTMLElement[]) {
  if (pin.scope !== 'raw' || lineMarks().quoteOpen(pdoc(pin) + ':' + pin.id)) return null;
  return quotedPassage(leaves, pin.quote);
}
function drawPinMarks() {
  const column = $('#md');
  if (!column) return;
  const focused = noticeFocus(), // on a save's undo: it leaves the page with its badge, and the focus with it
    focusedBadge = badgeFocus();
  column.querySelectorAll('.md-badges').forEach((element: Element) => element.remove());
  column.querySelectorAll('.md-pin').forEach((element: Element) => element.classList.remove('md-pin', 'rv', 'st'));
  const pins = PINS.concat(REVIEW_ALL.filter((pin) => pdoc(pin) === DOC))
    .filter(
      (pin): pin is Pin & { lo: number; hi: number } =>
        !isRegion(pin) && typeof pin.lo === 'number' && typeof pin.hi === 'number',
    )
    .sort((left, right) => left.lo - right.lo || left.id - right.id);
  const open: Range[] = [],
    review: Range[] = [];
  const rows: Map<number, HTMLElement> = new Map(),
    top = pins.length ? column.getBoundingClientRect().top : 0;
  const index = sourceIndex(MARKDOWN_VIEW.lines),
    leavesOf = pins.length ? lineLeafFinder() : () => []; // each diagram that is drawn comes here
  // Every pin's place is read before any is drawn: a badge put in between would have the browser lay the document out
  // again for the next pin's.
  const placed = pins.flatMap((pin) => {
    const found = locateSourceLines(pin, MARKDOWN_VIEW.lines, index);
    // Keep a live open pin's line tint while its server-side position catches up with a redraw.
    // A closed pin never relies on the old line number after its anchor has moved.
    const range = found && !found.context ? found : pinState(pin) !== PIN_STATE.REVIEW && !pin.stale ? pin : null;
    if (!range) return [];
    const leaves = leavesOf(range.lo, range.hi);
    if (!leaves.length) return [];
    const passage = found && !found.context ? pinPassage(pin, leaves) : null;
    // The badge stands in the column's left gutter at the height of the pin's first line (a layer of #md, never inside
    // a paragraph, list or table, so it moves no text).
    const y = Math.round((passage || leaves[0]).getBoundingClientRect().top - top);
    return [{ pin, range, leaves, passage, y }];
  });
  for (const { pin, range, leaves, passage, y } of placed) {
    const inReview = pinState(pin) === PIN_STATE.REVIEW,
      lost = !!pin.stale;
    if (passage) (inReview ? review : open).push(passage);
    else
      leaves.forEach((element) => {
        element.classList.add('md-pin');
        if (inReview) element.classList.add('rv');
        if (lost) element.classList.add('st');
      });
    // Pins whose first lines share a height stack down.
    let box = rows.get(y);
    if (!box) {
      box = document.createElement('span');
      box.className = 'md-badges';
      box.setAttribute('translate', 'no');
      box.style.top = y + 'px';
      const at = topBlockOf(column, leaves[0]);
      ((at && at.parentElement) || column).insertBefore(box, at);
      rows.set(y, box);
    }
    const badge = document.createElement('button');
    badge.type = 'button';
    badge.className = 'md-badge' + (inReview ? ' rv' : '') + (lost ? ' st' : '');
    badge.dataset.act = 'mark-jump';
    badge.dataset.id = String(pin.id);
    badge.dataset.pin = String(pin.id);
    badge.textContent = String(pin.id);
    badge.setAttribute('aria-label', translateTemplate('핀 #{id} 카드로 이동', { id: pin.id }));
    const note = String(pin.note || '')
        .replace(/\s+/g, ' ')
        .trim(),
      letters = [...note]; // cut in code points, never inside an emoji
    badge.dataset.tip =
      '#' +
      pin.id +
      ' · ' +
      lineRange(range.lo, range.hi) +
      ' · ' +
      (note ? (letters.length > 60 ? letters.slice(0, 60).join('') + '…' : note) : translate('(메모 없음)'));
    box.appendChild(badge);
  }
  paintPassages('limn-md-open', open);
  paintPassages('limn-md-review', review, 1);
  drawChips(focused); // the badges are new elements: a save's undo goes back on its own, whatever redrew them
  badgeRefocus(focusedBadge);
}
// The child of column (#md) that holds element (null: element is not inside it) - where a badge layer goes in the
// document's order, a child of #md still, so it stands in the gutter and no block's text (a quote, a tap's block) takes
// its number. A text document's lines are all one block (.tx-src, text/view.ts), so there the layer goes before
// element's line span itself, a
// sibling of the lines and in no line's text: before the whole text, every badge would be read before the first line.
function topBlockOf(column: HTMLElement, element: Element): Element | null {
  let child: Element | null = element;
  const isText = column.classList.contains('tx');
  while (
    child &&
    child.parentElement !== column &&
    !(isText && child.parentElement && child.parentElement.classList.contains('tx-src'))
  )
    child = child.parentElement;
  return child;
}
// Scrolls to the pin's passage or first line and flashes it (jumpPin's branch, showLines). A jump asked
// before this document is on screen - [보기] on a pin of another document: switchDoc settles before the source is read
// and drawn - waits for the draw (showDocumentNode) of this visit; another switch drops it.
function jumpToPinLines(id: number, change?: ReadChange) {
  const column = $('#md');
  const visit = ++readingJump;
  if (MARKDOWN_VIEW.shown !== DOC || !column) {
    PENDING_PIN_JUMP = { id, doc: DOC, seq: SWITCHSEQ, change };
    return;
  }
  const pin = findAnyPin(id);
  if (!pin || pdoc(pin) !== DOC || typeof pin.lo !== 'number' || typeof pin.hi !== 'number') return;
  const found = locateSourceLines(pin, MARKDOWN_VIEW.lines);
  if ((!found || found.context) && change) {
    void jumpAfterChange(column, visit, pin, change, found);
    return;
  }
  revealPinLines(column, pin, found);
}

/** A Git-derived location is a reading hint only. Ignore late replies after any navigation or edit. */
async function jumpAfterChange(
  column: HTMLElement,
  visit: number,
  pin: Pin,
  change: ReadChange,
  nearby: ReadingLines | null,
) {
  const pane = $('#left'),
    { scrollLeft, scrollTop } = pane,
    seq = SWITCHSEQ,
    source = MARKDOWN_VIEW.lines;
  const mapped = await change(pin).catch(() => null);
  const current = findAnyPin(pin.id);
  if (
    visit !== readingJump ||
    seq !== SWITCHSEQ ||
    !column.isConnected ||
    source !== MARKDOWN_VIEW.lines ||
    !current ||
    current.rev !== pin.rev ||
    current.close_ref !== pin.close_ref ||
    pdoc(current) !== DOC ||
    pane.scrollLeft !== scrollLeft ||
    pane.scrollTop !== scrollTop ||
    document.body.classList.contains('revision-open')
  )
    return;
  const valid =
    mapped &&
    mapped.lo >= 1 &&
    mapped.hi >= mapped.lo &&
    mapped.hi <= source.length &&
    (!mapped.evidence || source[mapped.lo - 1]?.trim() === mapped.evidence);
  revealPinLines(column, pin, valid ? { ...mapped, context: true } : nearby, !!valid);
}

// Whole-document evidence only. A snippet cannot rule out another occurrence.
const passages = new WeakMap<string[], ReturnType<typeof passageIndex>>();
function nearbySentence(pin: Pin): ReadingLines | null {
  const source = MARKDOWN_VIEW.lines;
  if (
    (pin.kind !== 'lines' && pin.kind !== 'md:paragraph') ||
    !pin.anchor?.head ||
    /^\s*(?:!\[|~~~|```|\$\$)/u.test(pin.anchor.head)
  )
    return null;
  let index = passages.get(source);
  if (!index) {
    index = passageIndex(source);
    passages.set(source, index);
  }
  const hit = index.find(pin.quote || '', pin.anchor.head);
  return hit ? { lo: hit.page, hi: hit.page, context: true } : null;
}

/** Only draw a selection on the verified lines. A nearby line must be identified as context. */
function revealPinLines(column: HTMLElement, pin: Pin, range: ReadingLines | null, historical = false) {
  const id = pin.id;
  range ??= nearbySentence(pin);
  if (range) {
    revealDiagramSource(column, range.lo, range.hi);
    const leaves = lineLeaves(range.lo, range.hi);
    if (leaves.length) {
      if (historical)
        lineNote(translateTemplate('핀 #{id}의 변경 이력을 바탕으로 추정한 위치입니다.', { id }), NOTICE_KIND.INFO);
      else if (range.context)
        lineNote(translateTemplate('핀 #{id}의 원문을 바탕으로 추정한 문맥입니다.', { id }), NOTICE_KIND.INFO);
      showLines(leaves, pinPassage(pin, leaves));
      return;
    }
  }
  lineNote(translateTemplate('핀 #{id}의 위치를 현재 문서에서 특정할 수 없습니다.', { id }), NOTICE_KIND.INFO);
}
// Scrolls the first of the line elements to the reading depth (30% down the document area) and flashes them - a pin's
// [보기] (jumpToPinLines) and [바뀐 곳] (goToNextChange, documents/flow-updates.ts) - and reads the reading spot where
// that put the pane: the page's own jump is over at once, so its place is the spot before the scroll's frame reads it
// (as a heading jump's once it lands, endLandedJump). A width that changes before that frame puts back the jump's place
// (keepReadingSpot), not the one read before it.
function showLines(elements: HTMLElement[], passage?: Range | null) {
  const pane = $('#left'),
    area = popoverFreeArea(),
    rect = (passage || elements[0]).getBoundingClientRect();
  endJumpForScroll();
  pane.scrollTop += rect.top - (area.top + (area.bottom - area.top) * 0.3);
  readSpot(true);
  if (passage) {
    paintPassages('limn-md-jump', [passage], 3);
    setTimeout(() => {
      if (CSS.highlights.get('limn-md-jump')?.has(passage)) CSS.highlights.delete('limn-md-jump');
    }, 1200);
    return;
  }
  elements.forEach((element) => {
    element.classList.remove('md-flash');
    void element.offsetWidth;
    element.classList.add('md-flash');
  });
  setTimeout(() => elements.forEach((element) => element.classList.remove('md-flash')), 1200);
}

/** Consume the requested pin jump when this draw belongs to the visit that requested it. */
function finishPendingPinJump() {
  const jump = PENDING_PIN_JUMP;
  PENDING_PIN_JUMP = null;
  // a jump asked before the draw (jumpToPinLines)
  if (jump && jump.doc === DOC && jump.seq === SWITCHSEQ) jumpToPinLines(jump.id, jump.change);
}

export {
  markChosenLines,
  openChosenSource,
  shownChoice,
  jumpToPinLines,
  drawPinMarks,
  showLines,
  finishPendingPinJump,
};
