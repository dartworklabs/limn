/** Track the reading anchor through scrolling, heading jumps, redraws and reflow. */
import { $, findAll, findMaybe, findClosest } from '../platform/dom.ts';
import { setReadingSpot, MARKDOWN_VIEW } from './state.ts';
import { isMarkdownDoc } from '../documents/state.ts';
import type { ReadingPlace } from '../documents/state-seams.ts';
import { DOC, scrollMotion } from '../app/state.ts';
import { lineOfPlace } from './rules-location.ts';
import { chosenPassage } from './view-passages.ts';
import { revealBox, selectionRoom } from '../pdf/input-selection.ts';
import { setOutlineSelected, markOutline } from '../pdf/view-outline.ts';
import { endJumpForScroll } from '../layout/flow-scroll.ts';

let HEADING_JUMP: { el: HTMLElement; doc: string | null } | null = null;
// The elements that carry lines, in document order (line spans and blocks). Where a reader sees them (shownTop) their tops
// never decrease in that order - a block precedes what it holds and stands no lower - so the one at a height is found by
// halving (lineElementAt), never by measuring them all. Each frame of a scroll asks for them, and a long document has tens
// of thousands of elements to look through, so they are kept until something in the column is added, taken away or
// numbered anew: a change the observer has not been told of yet is asked for (takeRecords).
let LINE_COLUMN: HTMLElement | null = null,
  LINE_ELEMENTS: readonly HTMLElement[] | null = null;
const LINE_CHANGES = new MutationObserver(() => {
  LINE_ELEMENTS = null;
});
function lineElements(): readonly HTMLElement[] {
  const column = findMaybe(document, '#md', HTMLElement);
  if (LINE_CHANGES.takeRecords().length || column !== LINE_COLUMN) LINE_ELEMENTS = null;
  if (LINE_ELEMENTS) return LINE_ELEMENTS;
  if (column !== LINE_COLUMN) {
    LINE_CHANGES.disconnect();
    LINE_COLUMN = column;
    if (column)
      LINE_CHANGES.observe(column, { childList: true, subtree: true, attributeFilter: ['data-line', 'data-lo'] });
  }
  LINE_ELEMENTS = column ? findAll(column, '[data-line],[data-lo]', HTMLElement) : [];
  return LINE_ELEMENTS;
}
// The code block that a line element stands in when that block scrolls inside itself, else null.
function scrollingBlock(element: HTMLElement) {
  const pre = element.dataset.line ? findClosest(element, 'pre', HTMLElement) : null;
  return pre && pre.scrollHeight > pre.clientHeight ? pre : null;
}
// The element whose place in the column a line element has, for a place to come back to: for a line of a code block that
// scrolls inside itself that block, which a new drawing shows from its first line again, else the element.
function standing(element: HTMLElement) {
  const pre = scrollingBlock(element);
  return (pre && findClosest(pre, '[data-lo]', HTMLElement)) || element;
}
// Where a line element's top is seen (viewport px): a line that a scrolling code block does not show measures as if the
// lines ran on over what stands around it, and counts at the edge of the block behind which it is.
function shownTop(element: HTMLElement) {
  const top = element.getBoundingClientRect().top,
    box = scrollingBlock(element)?.getBoundingClientRect();
  return box ? Math.min(Math.max(top, box.top), box.bottom) : top;
}
// The last of elements whose top is seen at or above y (viewport px), or null before the first. O(log n) measures.
function lineElementAt(elements: readonly HTMLElement[], y: number) {
  let low = 0,
    high = elements.length - 1,
    at = -1;
  while (low <= high) {
    const middle = (low + high) >> 1;
    if (shownTop(elements[middle]) <= y) {
      at = middle;
      low = middle + 1;
    } else high = middle - 1;
  }
  return at < 0 ? null : elements[at];
}
// The element to come back to when y (viewport px) is at the document area's top: the one there (lineElementAt), for a
// line of a scrolling code block that block (standing).
function placeElementAt(elements: readonly HTMLElement[], y: number) {
  const element = lineElementAt(elements, y);
  return element && standing(element);
}
// The reading spot: the line span or block at the pane's top (placeElementAt), its first line and the px of it above
// that top; line 0 at the document's very top. While the column is hidden (under the changes view) or shows a notice,
// nothing can be measured: the line of the spot kept for the way back. null: there is none.
function readingAnchor(): ReadingPlace | null {
  const pane = $('#left');
  if (!$('#md')) return null;
  const elements = lineElements(),
    top = pane.getBoundingClientRect().top,
    element = pane.scrollTop > 0 ? placeElementAt(elements, top) : null;
  if (!elements.length || !isColumnShown()) {
    const spot = MARKDOWN_VIEW.spot;
    return spot && spot.doc === DOC ? { line: spot.line, off: 0, key: spot.key, lines: spot.lines } : null;
  }
  if (!element) return { line: 0, off: 0 };
  return {
    line: +(element.dataset.line || element.dataset.lo || 0),
    off: top - element.getBoundingClientRect().top,
    key: lineKey(element),
    lines: MARKDOWN_VIEW.drawnLines,
  };
}
// The line of the drawing on screen where a reading place stands (lineOfPlace).
function lineNow(place: { line: number; lines?: readonly string[] }) {
  return lineOfPlace(place, MARKDOWN_VIEW.drawnLines);
}
// Scrolls the pane so that the place's line (lineNow) stands at its top again, as far above it as it was
// (elementForLine). A line no element carries is at the top of the nearest one before it, and a place before every line
// at the document's top.
function restoreReadingAnchor(anchor: ReadingPlace | null) {
  if (!anchor) return;
  const pane = $('#left'),
    line = lineNow(anchor),
    element = elementForLine(line, anchor.key);
  if (!element) {
    pane.scrollTop = 0;
    return;
  }
  const into = carriesLine(element, line) ? anchor.off : 0;
  pane.scrollTop += element.getBoundingClientRect().top + into - pane.getBoundingClientRect().top;
}
// ---------------- The reading spot across a reflow (docs/handbook/viewer.md §그리기)
// The column reflows the moment its width changes - a rotation, the panel collapsing beside it, a window resized, the
// outline opening - and the scroll offset alone then stands on other lines (the top line moves by tens of lines). So
// the spot is read while the width stands - on each scroll's frame and after each draw (readSpot) - and put back once
// the width has moved (keepReadingSpot): from relayout, and from the column's ResizeObserver, which runs after the
// layout and before the paint. A scroll the reflow itself makes (an offset cut back to the new height) reads only after
// the spot is back. Reads the spot now: the line element at the document area's top (placeElementAt) and how far down it
// the top is (frac, 0-1, and past: the px below the element's end when the top falls in the room after it - the rest of
// a line's leading, a block's margin, which no reflow changes; el null at the very top), the column's width and the
// pane's scroll offset (top), and whether the chosen lines (.md-sel) are on screen. A read at a width that is not the
// spot's is left for keepReadingSpot - the reflow moved what it would read - unless force (a new draw: nothing to
// keep). While the column is not laid out (hidden under the changes view, or 0 wide) nothing is read: the spot read
// before stays - a redraw there too (showDocumentNode) - for keepReadingSpot to put back once the column is shown
// again. A spot a hidden redraw left to be put back (again) is not read over before that, even at its width: the scroll
// the column's showing makes is not the person's. Nor is anything read or put back under a notice, which draws no line.
function readSpot(force?: boolean) {
  const column = $('#md'),
    pane = $('#left');
  if (!isMarkdownDoc() || !column || MARKDOWN_VIEW.shown !== DOC) {
    setReadingSpot(null);
    return;
  }
  if (!MARKDOWN_VIEW.drawnLines.length) return;
  const spot = MARKDOWN_VIEW.spot,
    width = column.getBoundingClientRect().width;
  if (!isColumnLaidOut(width)) return;
  if (!force && spot && spot.doc === DOC && (spot.w !== width || spot.again)) return;
  if (!force && spot && spot.off !== null && Math.abs(pane.scrollTop - spot.top) < 1) return; // held (holdPlace)
  const top = pane.getBoundingClientRect().top,
    element = pane.scrollTop > 0 ? placeElementAt(lineElements(), top) : null,
    rect = element && element.getBoundingClientRect(),
    into = rect ? top - rect.top : 0;
  setReadingSpot({
    doc: DOC,
    w: width,
    top: pane.scrollTop,
    el: element,
    line: element ? +(element.dataset.line || element.dataset.lo || 0) : 0,
    lines: MARKDOWN_VIEW.drawnLines,
    key: element ? lineKey(element) : '',
    frac: rect && rect.height ? Math.min(1, Math.max(0, into / rect.height)) : 0,
    past: rect ? Math.max(0, into - rect.height) : 0,
    off: null,
    sel: isChosenSeen(),
    again: false,
  });
}
// Keeps a place that lies past what its element shows so far as the spot, by its px: the view of a reload, read inside a
// diagram or an image that is not drawn yet - its source or an empty box, shorter, stands there. Read off the screen
// now, the place would count as past the element's end, and go on by the element's whole growth. So too a place the
// document is too short to be scrolled to yet, near its end. It is held until the element has grown over it
// (keepReadingSpot) or the pane is scrolled (readSpot). Answers whether it is held: not when the element holds the place
// already, nor when the pane stands elsewhere without being at its end.
function holdPlace(place: ReadingPlace) {
  const column = $('#md'),
    line = lineNow(place),
    element = line ? elementForLine(line, place.key) : null;
  if (!column || !element || !isColumnShown() || !carriesLine(element, line)) return false;
  const pane = $('#left'),
    rect = element.getBoundingClientRect(),
    into = pane.getBoundingClientRect().top - rect.top;
  const isThere = Math.abs(into - place.off) < 1,
    isAtEnd = pane.scrollTop >= pane.scrollHeight - pane.clientHeight - 1;
  if (isThere ? place.off <= rect.height : place.off < into || !isAtEnd) return false;
  setReadingSpot({
    doc: DOC,
    w: column.getBoundingClientRect().width,
    top: pane.scrollTop,
    el: element,
    line,
    lines: MARKDOWN_VIEW.drawnLines,
    key: lineKey(element),
    frac: 1,
    past: place.off - rect.height,
    off: place.off,
    sel: isChosenSeen(),
    again: false,
  });
  return true;
}
// The element that stands for the spot's line now (lineNow): its element if still drawn, else the one a redraw drew for
// that line (elementForLine). null: the very top.
function spotElement(spot: NonNullable<typeof MARKDOWN_VIEW.spot>, line: number) {
  if (spot.el && spot.el.isConnected) return spot.el;
  return line ? elementForLine(line, spot.key) : null;
}
// The kind of line element a place was read on: a line span, or a block starting on the line.
function lineKey(element: HTMLElement) {
  return element.dataset.line ? 'line' : 'lo';
}
// The element drawn for line: of the kind it was read on (key), else the first that carries the line (lineLeaves), else
// - no text on screen is that line: a code block's fence, or a line that is gone - the nearest one that starts before it
// (nearestLineElement).
function elementForLine(line: number, key?: string) {
  const column = $('#md'),
    attribute = key === 'lo' ? 'data-lo' : 'data-line',
    element = column ? findMaybe(column, '[' + attribute + '="' + line + '"]', HTMLElement) : null;
  return element || lineLeaves(line, line)[0] || nearestLineElement(line);
}
// The last line element that starts at or before line (lineElements are in document order, their first lines never
// going back), or null when none does.
function nearestLineElement(line: number) {
  const elements = lineElements();
  let at = -1;
  for (let i = 0; i < elements.length; i++) {
    if (+(elements[i].dataset.line || elements[i].dataset.lo || 0) > line) break;
    at = i;
  }
  return at < 0 ? null : elements[at];
}
// Whether element carries line: a line span of it, or a block whose lines first..last hold it.
function carriesLine(element: HTMLElement, line: number) {
  if (element.dataset.line) return +element.dataset.line === line;
  const first = +(element.dataset.lo || 0),
    last = +(element.dataset.hi || element.dataset.lo || 0);
  return first <= line && line <= last;
}
// Puts the spot back after the column's width moved: the same point of the same line element at the area's top (as far
// into it, as far past its end; the very top stays the top), then - when the chosen lines were on screen - those lines
// back into view (revealBox, every layout), and reads the spot at the new width. Nothing moves while the width is the
// spot's - unless the document was drawn again while the column was hidden (again: the scroll offset then stands on
// other lines even at the same width) - nor while the column is not laid out (isColumnLaidOut): the spot waits for the
// column's next width. A write is held under half a pixel. During a jump to a heading (HEADING_JUMP) the spot is
// only a point the scroll passes: the jump is aimed again at its heading instead (goOnToHeading).
function keepReadingSpot() {
  const spot = MARKDOWN_VIEW.spot,
    column = $('#md'),
    pane = $('#left');
  if (!spot || spot.doc !== DOC || !column || !isMarkdownDoc() || MARKDOWN_VIEW.shown !== DOC) return;
  if (!MARKDOWN_VIEW.drawnLines.length) return;
  const width = column.getBoundingClientRect().width;
  if ((width === spot.w && !spot.again) || !isColumnLaidOut(width)) return;
  if (goOnToHeading()) {
    readSpot(true);
    return;
  } // a jump in flight goes on to its heading's new place: the spot is a point it passes
  const line = lineNow(spot),
    element = spotElement(spot, line);
  if (!element) {
    if (pane.scrollTop > 0) pane.scrollTop = 0;
  } else {
    const rect = element.getBoundingClientRect(),
      isPx = spot.off !== null && (!spot.w || spot.w === width), // px of another width say nothing
      into = !line || carriesLine(element, line) ? (isPx ? spot.off || 0 : spot.frac * rect.height + spot.past) : 0; // a nearer line kept: its top
    const drift = rect.top + into - pane.getBoundingClientRect().top;
    if (Math.abs(drift) >= 0.5) pane.scrollTop += drift;
  }
  if (spot.sel) revealBox(chosenPassage() || findMaybe(document, '#md .md-sel', HTMLElement), true);
  if (spot.off === null || !holdPlace({ line: spot.line, off: spot.off, key: spot.key, lines: spot.lines }))
    readSpot(true);
}
// Something above the reading spot changed its height while the width stood - an image that got its size or gave way to
// its alt text (onImageLoad, onImageError): the spot is put back as after a reflow (keepReadingSpot), one model for
// both. While the column is hidden (under the changes view) nothing can be measured: the spot waits, marked again, for
// the column to be shown. The spot put back is the one refreshMovedSpot made sure of just before the change.
function putSpotBack() {
  const spot = MARKDOWN_VIEW.spot;
  if (!spot || spot.doc !== DOC) return;
  spot.again = true;
  keepReadingSpot();
}
// Just before the page changes the column's layout (an image's new size, onImageLoad, onImageError): when the pane
// stands elsewhere than where the spot was read (top, to 1px), something has moved the pane since - a scroll whose
// frame has not come (the pane's scroll listener reads on the frame, and on a renderer too busy to paint an image's
// load comes first), the browser's find, a focus or another script, the browser's scroll anchoring after another change
// - and the spot is read where the pane stands, so putSpotBack does not undo that move. The image's own change comes
// after this check (an image's box changes nowhere but in those handlers, sizeImage), but a reflow at the same width
// may have come before it - a web font swapped in, a run of HTML blocks opened or closed - and one that shortened the
// document may have moved the offset itself: the browser cuts an offset the pane can no longer scroll to back to its
// new end. That one cut, and no other offset, is not taken for a move: the offset read before beyond what the pane can
// scroll now (its end, scrollHeight - clientHeight) and the pane standing at that end, to 1px. The spot read before is
// then kept for putSpotBack to put back across the reflow, as after a width's (keepReadingSpot); a move to the end made
// before the same frame - End, or a scroll the cut then ate - goes back with it. Any other offset is a move, the cut's
// too once a move took the pane from that end (Home after a font's reflow), whatever reflowed the column: told by the
// offset and the scroll range alone, the check asks nothing of the page's other changes - whether they read the spot
// again after them. An image's own change reads it after (putSpotBack, or afterImageChange during a heading jump), so
// the next image's check starts from the layout this one left, and an End after a failed image shortened the document
// is not taken for a cut. Not while the width moved (a reflow is keepReadingSpot's), nor while a redraw or a load under
// the hidden column waits (again), nor while the column is not laid out (a hidden pane's offset reads 0).
function refreshMovedSpot() {
  const spot = MARKDOWN_VIEW.spot,
    column = $('#md'),
    pane = $('#left');
  if (!spot || spot.doc !== DOC || spot.again || !column || !isMarkdownDoc() || MARKDOWN_VIEW.shown !== DOC) return;
  const width = column.getBoundingClientRect().width;
  if (width !== spot.w || !isColumnLaidOut(width)) return;
  const end = pane.scrollHeight - pane.clientHeight;
  if (spot.top > end && pane.scrollTop >= end - 1) return; // cut back to a shorter end
  if (Math.abs(pane.scrollTop - spot.top) >= 1) readSpot(true);
}
// Whether the document column is laid out at width (#md's): shown (#left has boxes - not under the changes view) and
// wider than 0.
function isColumnLaidOut(width: number) {
  return width > 0 && isColumnShown();
}
function isColumnShown() {
  return $('#left').getClientRects().length > 0;
}
// Whether any of the chosen lines (.md-sel) stands in the part of the document area they can be seen in
// (selectionRoom).
function isChosenSeen() {
  // the browser keeps this list; a selector would look through the whole document at each frame of a scroll
  const column = findMaybe(document, '#md', HTMLElement),
    chosen = chosenPassage() || column?.getElementsByClassName('md-sel')[0];
  if (!chosen) return false;
  const rect = chosen.getBoundingClientRect(),
    room = selectionRoom();
  return rect.bottom > room.top && rect.top < room.bottom - 8;
}
// The elements that stand for lines first..last: each line span in range, and each block in range that has no line
// spans of its own and no smaller block in range (a rule, an HTML block) - the smallest things on screen that carry
// those lines. A table cell's line stands for its row: the row is what is tinted, so a pinned row reads as one band.
function lineLeaves(first: number, last: number) {
  return lineLeafFinder()(first, last);
}
/** lineLeaves for many ranges of the column as it is now: its elements are read once, for all of them. */
function lineLeafFinder(): (first: number, last: number) => HTMLElement[] {
  const column = $('#md');
  if (!column) return () => [];
  const lines = findAll(column, '[data-line]', HTMLElement).map((element) => ({
      element,
      line: +(element.dataset.line || 0),
    })),
    blocks = findAll(column, '[data-lo]', HTMLElement).map((element) => ({
      element,
      start: +(element.dataset.lo || 0),
      end: +(element.dataset.hi || 0),
    }));
  return (first, last) => {
    const out = new Set<HTMLElement>();
    const add = (element: HTMLElement) => {
      const row = findClosest(element, 'tr[data-lo]', HTMLElement);
      out.add(row && column.contains(row) ? row : element);
    };
    for (const { element, line } of lines) if (line >= first && line <= last) add(element);
    for (const { element, start, end } of blocks)
      if (start <= last && end >= first && !element.querySelector('[data-line],[data-lo]')) add(element);
    return [...out];
  };
}
// Goes to heading index: the pane scrolls (smoothly unless reduced motion is asked for) until the heading stands 8px
// under its top. The jump is kept in flight (HEADING_JUMP) until it lands there (endLandedJump) or the person
// scrolls: an image that gets its size on the way - a lazy one the scroll passes - moves the heading, and the jump goes
// on to its new place (goOnToHeading).
function goToHeading(index: number) {
  const heading = MARKDOWN_VIEW.heads[index];
  if (!heading) return;
  setOutlineSelected(index);
  markOutline();
  HEADING_JUMP = { el: heading.el, doc: DOC };
  goOnToHeading();
  endLandedJump();
}
// The scroll top that puts element 8px under the pane's top, within what the pane can scroll.
function headingScrollTop(element: HTMLElement) {
  const pane = $('#left'),
    top = pane.scrollTop + element.getBoundingClientRect().top - pane.getBoundingClientRect().top - 8;
  return Math.max(0, Math.min(top, pane.scrollHeight - pane.clientHeight));
}
// Scrolls on to the destination of the jump in flight, measured again; false when there is none (or its heading is
// gone).
function goOnToHeading() {
  const jump = HEADING_JUMP;
  if (!jump) return false;
  if (jump.doc !== DOC || !jump.el.isConnected) {
    HEADING_JUMP = null;
    return false;
  }
  endJumpForScroll();
  $('#left').scrollTo({ top: headingScrollTop(jump.el), behavior: scrollMotion() });
  return true;
}
// The jump in flight has landed when the pane stands at its destination: it ends, and that is the reading spot.
function endLandedJump() {
  const jump = HEADING_JUMP;
  if (!jump) return;
  if (jump.doc !== DOC || !jump.el.isConnected) {
    HEADING_JUMP = null;
    return;
  }
  if (Math.abs($('#left').scrollTop - headingScrollTop(jump.el)) <= 1) {
    HEADING_JUMP = null;
    readSpot(true);
  }
}
// The person scrolls (a wheel, a touch, a press on the pane or its scroll bar, a key): a jump in flight ends where it
// is - its smooth scroll too, running or only asked for, so what the person's input does next starts from here. The
// pane's offset is written a pixel off and back, in one task (nothing is drawn between) - down at the very top, up
// elsewhere, so the first write moves at either end (Home's place, End's): a write of the offset it already has does
// not end the scroll in Firefox, whose compositor (APZ) runs it - once that scroll has moved the pane, such a write
// sends the compositor nothing, and the scroll would go on to the heading with the key's or the wheel's own step added.
// A write that moves the offset ends it there, in every engine.
function stopHeadingJump() {
  if (!HEADING_JUMP) return;
  HEADING_JUMP = null;
  const pane = $('#left'),
    top = pane.scrollTop;
  pane.scrollTo({ top: top > 0 ? top - 1 : top + 1, behavior: 'instant' });
  pane.scrollTo({ top: top, behavior: 'instant' });
}

export {
  lineLeafFinder,
  lineLeaves,
  isColumnShown,
  isChosenSeen,
  readSpot,
  readingAnchor,
  restoreReadingAnchor,
  keepReadingSpot,
  refreshMovedSpot,
  goOnToHeading,
  putSpotBack,
  holdPlace,
  goToHeading,
  lineElementAt,
  lineElements,
  endLandedJump,
  stopHeadingJump,
};
