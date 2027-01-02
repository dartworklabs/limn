// ------------------------------------------------ In-document text search (docs/handbook/viewer.md §본문 검색)
// Searches run independently over the main canvases and the side pane's page images. Neither surface
// exposes selectable text to the browser's own find. The text comes from PDF.js (a page's getTextContent), read page by
// page only once a query asks for it, after any page that pane is drawing, and kept for as long as that document object
// is open. A hit lies within one page and may run over its line ends; its boxes - one for each line it
// lies on - are drawn over the page from the text items' geometry, in page fractions like a mark. No text layer is
// laid over the glyphs; the words a screen reader reads are a block off screen (pdf/view-page-text.ts). Drag selection uses the same line and glyph measurements (pdf/view-passage.ts).
// - The side field and its PDF belong to a single side visit (split/flow-search.ts).
// - Matching: searchFold() on both sides (case, Unicode composition and width, runs of spaces, curly quotes and
//   dashes), then searchPattern(): a line break is a space or nothing, and a hyphen that ends a line may be left out.
// - Main field: in the nav bar when there is room (inline), folded to a magnifier when there is not (icon), and
//   on the phone - which has no nav bar - a row in place of the sheet's bar, opened from the navigation sheet (dock).
//   searchFit(). While the opened field lies over its neighbours in the bar they are taken off it whole (searchCover).
// - Main search ends with: Esc or [검색 닫기] (cleared, focus back), another document or a new build (searchClear, from
//   openVectorDocument), the changes view and a PDF that cannot be read (searchOffer hides it).
import { BAND, IS_MAC, MID_OVERLAY, SIDE_OPEN, imeKey } from '../app/state.ts';
import { translateTemplate, translate } from '../platform/i18n.ts';
import { placedLetters, searchFold } from '../platform/text-fold.ts';
import { onFontsIn } from '../platform/fonts.ts';
import { VECTOR_PDF } from './state-vector.ts';
import { relayout, setSide, showComposerPanel, topAnchor } from '../layout/flow.ts';
import { $, searchToPage, eventElement, findElement, findAll, focusedElement } from '../platform/dom.ts';
import { LAYOUT_BAND } from '../app/rules-tables.ts';
import { isMarkdownDoc } from '../documents/state.ts';
import { endJumpForScroll } from '../layout/flow-scroll.ts';
import { popoverFreeArea } from './view-area.ts';
import { pageSelection } from './state-seams.ts';

// A page's lines from PDF.js text items: the items up to one marked hasEOL are one line, whatever their fonts, so a
// query may span them. Text turned sharply from the text before it (TURN_MIN) starts a line, too. Where PDF.js ends one
// inside a printed line, between the parts of a formula set over each other, the line is put together again
// (searchStacks), with a space between what stood apart; one that may be a table's row is left as it is, and its lines
// are marked torn. A line that jumps across a gap wider than its font's size - a table's cells, a centred row, an
// \hfill, a line TeX had to stretch - is cut there into pieces that are never joined to each other or to the lines
// around them (searchJoin: only a line in one piece is plain). So is a line that jumps
// back to an item ending before its piece began, for without the cut the piece would hold text that does not run left
// to right (passageLines). In a line that holds an item PDF.js calls right to left, a jump back is a cut only when it
// is wider than the font's size, as a jump ahead is: LuaLaTeX writes such text from right to left, and a word may be
// several items; a line LibreOffice wrote from its left end is taken from its right one first (searchReading). A line's
// number in the margin (searchNumbers) is always a piece of its own, marked margin, and does not count as a piece of
// its line. Each piece is {t, at, parts, end, plain, margin, hang, torn, rows, box}: its text folded (searchFold: at maps
// into the piece's unfolded text), per item with text the item's index i, where its text starts in the unfolded piece
// (from) and whether PDF.js had ended the line before it (joint), the last character of its own text (end: a line-final hyphen is
// told from a dash by it), whether its line is in one piece, whether it is the line's number, whether it is the text
// after a list's mark that stands clear of it (hang: the next line may run on from it, though the line is not in one
// piece), for a piece put together from several rows each row's box and where its text starts (rows), and where it
// stands in PDF units measured in its own direction - {x0, x1 along the line, y: across it, up
// being +, size: font size, ang: the line's angle in whole degrees}, so a page set sideways reads as an upright one and
// an italic made by slanting an upright font as its upright line (SLANT_MAX) - or null for text that is skewed further,
// mirrored or of mixed directions. A piece of a line put together again stands on its text's baseline and has its text's
// size, whatever it starts with. Blank pieces are left out. Pure.
function searchLines(items: PdfTextItem[]): SearchLine[] {
  const rows: SearchRowItem[][] = [];
  let row: SearchRowItem[] = [],
    direction = 0; // of the last text
  items.forEach((item, index) => {
    if (typeof item.str !== 'string') return;
    const matrix = Array.isArray(item.transform) && item.transform.length === 6 ? item.transform : [0, 0, 0, 0, 0, 0];
    const runScale = Math.hypot(matrix[0], matrix[1]),
      size = searchHeight(matrix),
      ok = size > 0 && Math.abs(matrix[0] * matrix[2] + matrix[1] * matrix[3]) <= SLANT_MAX * runScale * size;
    // The line's direction; its up is a quarter turn from it.
    const runX = ok ? matrix[0] / runScale : 1,
      runY = ok ? matrix[1] / runScale : 0;
    const angle = Math.round((Math.atan2(runY, runX) * 180) / Math.PI);
    if (ok && item.str.trim()) {
      // PDF.js marks no line end between a plot's upright axis title and the caption written after it.
      const turned = Math.abs(angle - direction) % 360;
      if (row.length && Math.min(turned, 360 - turned) >= TURN_MIN) {
        rows.push(row);
        row = [];
      }
      direction = angle;
    }
    row.push({
      i: index,
      it: item,
      ok,
      x: matrix[4] * runX + matrix[5] * runY,
      w: Number(item.width) || 0,
      y: matrix[5] * runX - matrix[4] * runY,
      size,
      ang: angle,
    });
    if (item.hasEOL) {
      rows.push(row);
      row = [];
    }
  });
  if (row.length) rows.push(row);
  const printed = searchStacks(rows),
    numbers = searchNumbers(printed),
    lines: SearchLine[] = [];
  // Whether a word ends before an item of a line that holds right-to-left text, the ink before it in `box`: LuaLaTeX sets
  // every letter of such text by itself, each to the left of the last, and PDF.js tells a space only where a line goes on
  // to the right. The letters of a word touch, and TeX shrinks a word space to a fifth of the font's size at the least.
  const isNewWord = (box: SearchPieceBox & { ok: boolean }, next: SearchRowItem) =>
    box.ok && next.ok && Math.max(next.x - box.x1, box.x0 - next.x - next.w) > 0.15 * Math.max(box.size, next.size);
  printed.forEach(({ items: written, text: standing, torn }) => {
    const rowItems = searchReading(written);
    const mine: SearchLine[] = [];
    const rightToLeft = rowItems.some((rowItem) => 'dir' in rowItem.it && rowItem.it.dir === 'rtl');
    // In a line that holds right-to-left text, where the unread ink to the left of a place ends: an item after a number
    // or a name of several items stands next to that, not to the text the piece has.
    const inkBefore = (place: number, index: number) =>
      rowItems
        .slice(index)
        .reduce(
          (nearest, { it: item, x, w: width }) =>
            item.str.trim() && x + width <= place ? Math.max(nearest, x + width) : nearest,
          rowItems[index].x + rowItems[index].w,
        );
    let raw = '',
      parts: SearchLine['parts'] = [],
      isOpen = false, // whether its text so far ends in a letter
      pieceBox: (SearchPieceBox & { ok: boolean }) | null = null,
      rows: NonNullable<SearchLine['rows']> = [], // and the rows it is put together from
      unspaced = { size: 0, wide: 0 }, // the piece's Chinese or Japanese letters
      spacedWide = 0; // and how wide its others are together
    const end = (margin = false) => {
      if (raw.trim()) {
        const folded = searchFold(raw),
          text = margin ? undefined : standing;
        mine.push({
          t: folded.t,
          at: folded.at,
          parts,
          end: raw.trimEnd().slice(-1),
          plain: !margin,
          margin,
          ...(torn && { torn }),
          ...(rows.length > 1 && { rows }),
          box:
            pieceBox && pieceBox.ok
              ? {
                  x0: pieceBox.x0,
                  x1: pieceBox.x1,
                  y: text?.y ?? pieceBox.y,
                  // Theirs where they fill most of the line; a name or two of them in Latin or Korean text have no say.
                  size: unspaced.size && unspaced.wide >= spacedWide ? unspaced.size : (text?.size ?? pieceBox.size),
                  ang: pieceBox.ang,
                }
              : null,
        });
      }
      raw = '';
      parts = [];
      isOpen = false;
      pieceBox = null;
      rows = [];
      unspaced = { size: 0, wide: 0 };
      spacedWide = 0;
    };
    rowItems.forEach((rowItem, index) => {
      if (rowItem.it.str.trim()) {
        // The line's number, a gap wider than the font, or a jump back to before the piece - in a line that holds a
        // right-to-left item, one wider than the font: another piece. A numerator set over something wider starts where
        // that does.
        const start = rowItem.start ?? rowItem.x;
        if (
          numbers.has(rowItem) ||
          (pieceBox &&
            pieceBox.ok &&
            rowItem.ok &&
            rowItem.ang === pieceBox.ang &&
            (start - pieceBox.x1 > pieceBox.size ||
              pieceBox.x0 - (rightToLeft ? inkBefore(pieceBox.x0, index) : rowItem.x + rowItem.w) >
                (rightToLeft ? pieceBox.size : 0)))
        )
          end();
        // PDF.js writes no space where it ends a line, and a superscript and a subscript are no word together.
        if (
          isOpen &&
          /^\S/.test(rowItem.it.str) &&
          (rowItem.joint || (rightToLeft && pieceBox && isNewWord(pieceBox, rowItem)))
        )
          raw += ' ';
        if (SEARCH_UNSPACED.test(rowItem.it.str))
          unspaced = { size: Math.max(unspaced.size, rowItem.size), wide: unspaced.wide + rowItem.w };
        else spacedWide += rowItem.w;
        if (!pieceBox)
          pieceBox = {
            ok: rowItem.ok,
            x0: start,
            x1: rowItem.x + rowItem.w,
            y: rowItem.y,
            size: rowItem.start === undefined ? rowItem.size : (standing?.size ?? rowItem.size),
            ang: rowItem.ang,
          };
        else {
          pieceBox.ok = pieceBox.ok && rowItem.ok && rowItem.ang === pieceBox.ang;
          if (pieceBox.ok) {
            pieceBox.x0 = Math.min(pieceBox.x0, rowItem.x);
            pieceBox.x1 = Math.max(pieceBox.x1, rowItem.x + rowItem.w);
            pieceBox.size = Math.max(pieceBox.size, rowItem.size);
          }
        }
        const { x: x0, y, size, ang } = rowItem,
          x1 = x0 + rowItem.w,
          last = rows.at(-1);
        // Behind a short script the gap to the text may be wider than the script is high, as it is not behind the line's.
        if (!last || rowItem.joint || x0 - last.x1 > last.size) rows.push({ x0, x1, y, size, ang, from: raw.length });
        else
          Object.assign(last, {
            x0: Math.min(last.x0, x0),
            x1: Math.max(last.x1, x1),
            size: Math.max(last.size, size),
          });
      }
      if (rowItem.it.str) {
        parts.push({ i: rowItem.i, from: raw.length, ...(rowItem.joint && rows.length > 1 && { joint: true }) });
        raw += rowItem.it.str;
        isOpen = /\S$/.test(rowItem.it.str);
      }
    });
    // A number is the last text of its row.
    end(rowItems.some((rowItem) => numbers.has(rowItem)));
    const text = mine.filter((linePiece) => !linePiece.margin);
    if (text.length > 1)
      mine.forEach((linePiece) => {
        linePiece.plain = false;
      });
    if (text.length === 2 && SEARCH_MARK.test(text[0].t.trim())) text[1].hang = true;
    lines.push(...mine);
  });
  return lines;
}
/** A line's stretches, from each joint (searchStacks) to the next, as ranges of its folded text: what was a row of its own
 * before the line was put together again. The space before a joint is the earlier one's. Pure. */
function searchStretches({ t: text, at, parts }: SearchLine): [number, number][] {
  const starts = [0];
  let place = 0;
  for (const part of parts) {
    if (!part.joint) continue;
    while (place < text.length && at[place] < part.from) place++;
    starts.push(place);
  }
  return starts.map((start, index) => [start, starts[index + 1] ?? text.length]);
}
// What tells words and numbers from a formula's letters, which part of a formula holds none of or, in small type, one:
// a table's cells stand one over the other beside a taller one as a fraction does, and so do two lines beside a large
// number or a drop cap. Two Chinese, Japanese or Hangul letters are a word, and three digits a number, with a decimal
// point between them or none.
const SEARCH_WORDS = /[\p{Script=Hangul}\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]{2}|\p{L}{3,}/gu;
const SEARCH_DIGITS = /\p{N}(?:[.,]?\p{N}){2}/u;
// What puts the rows of one printed line back together (searchStacks), in the font size of its text. UP and DOWN: how
// far above and below the text's baseline the parts of a formula stand - a superscript, a fraction's numerator and
// its denominator - and TOP: how far up a numerator's own superscript does. LEAST: how small a part is at the least,
// for the text beside a drop cap is smaller yet. NEAR: what part of another's size text has at the least, for a
// symbol font's letters may be larger than the text's; small capitals, four fifths of their text, never set a line's
// size. LEVEL: how far from one baseline text may stand. BACK: how far a row may reach back over the text before it,
// as a kern does. SPACE: how wide the space between two texts on one baseline is at the most, and WORD: that beside a
// part of a formula, which TeX stretches with the line's other spaces; the columns of a table set 3pt close are 0.65
// apart. CLOSE and PITCH: how near to each other the rows of a table or a matrix stand, from one baseline to the next; a
// fraction as large as the text has a bar between its two parts, which are some 1.36 apart, and a line under a letter stands
// nearer. ROW: how wide the rows of so narrow a table are at the most where one of them holds such a gap, while a
// paragraph's lines are wider.
const SEARCH_STACK = Object.freeze({
  UP: 0.8,
  TOP: 0.88,
  DOWN: 0.75,
  LEAST: 0.49,
  NEAR: 0.82,
  LEVEL: 0.1,
  BACK: 0.25,
  SPACE: 0.25,
  WORD: 0.64,
  CLOSE: 0.95,
  PITCH: 1.33,
  ROW: 20,
});
/** How many columns a stretch of a formula's letters shows: the words white space parts it into, but for what stands
 * behind a function's name or a sign, and a sign with something behind it. Pure. */
function searchColumns(text: string): number {
  const words = text.trim().split(/\s+/);
  return words.filter((word, index) => {
    const isSign = index + 1 < words.length && /^[^\p{L}\p{N}]+$/u.test(word);
    return !index || !(isSign || /(?:\p{L}{2}|[^\p{L}\p{N}])$/u.test(words[index - 1]));
  }).length;
}
/** Where a row's ink stands: its text, and the parts of a formula set off from the text's baseline or smaller than it. The
 * text's size is the one most of the row is set in, of those near its largest (SEARCH_STACK.NEAR), and its baseline the
 * one most of its text stands on, for a sum's sign is as large as the text and hangs off it. The row has ink. Null for
 * one with right-to-left text or not upright in one direction. Pure. */
function searchStand(row: SearchRowItem[]): SearchStand | null {
  const inked = row.filter((rowItem) => rowItem.it.str.trim()),
    // A sum's sign is a letter to PDF.js, and its limits are more: none of them is a word with the other.
    written = row
      .map(({ y, size, it: item }, index) =>
        index && (y !== row[index - 1].y || size !== row[index - 1].size) ? '\n' + item.str : item.str,
      )
      .join(''),
    stretches = written.split('\n').filter((stretch) => stretch.trim()),
    widths = new Map<number, number>(),
    levels: { low: number; y: number; widest: number; wide: number }[] = [];
  const [first] = inked;
  let largest = 0;
  for (const { ok, ang, size: itemSize, w: width, it: item } of inked) {
    if (!ok || ang !== first.ang || ('dir' in item && item.dir === 'rtl')) return null;
    largest = Math.max(largest, itemSize);
    widths.set(itemSize, (widths.get(itemSize) ?? 0) + width);
  }
  const [size] = [...widths].reduce(
      (most, other) => (other[0] >= SEARCH_STACK.NEAR * largest && other[1] > most[1] ? other : most),
      [largest, -1],
    ),
    step = SEARCH_STACK.LEVEL * size;
  const text = inked
    .filter((rowItem) => rowItem.size >= SEARCH_STACK.NEAR * size)
    .sort((one, other) => one.y - other.y);
  for (const { y: itemY, w: width } of text) {
    const level = levels.at(-1);
    if (!level || itemY - level.low > step) levels.push({ low: itemY, y: itemY, widest: width, wide: width });
    else {
      if (width > level.widest) Object.assign(level, { y: itemY, widest: width });
      level.wide += width;
    }
  }
  const { y } = levels.reduce((most, other) => (other.wide > most.wide ? other : most)),
    stand: SearchStand = {
      ang: first.ang,
      size,
      y,
      first,
      last: first,
      head: Infinity,
      from: Infinity,
      to: -Infinity,
      end: -Infinity,
      low: Infinity,
      high: -Infinity,
      least: Infinity,
      lead: null,
      behind: null,
      gaps: [],
      tail: null,
      words: written.match(SEARCH_WORDS)?.length ?? 0,
      hasDigits: SEARCH_DIGITS.test(written),
      opens: searchColumns(stretches[0]),
      closes: searchColumns(stretches[stretches.length - 1]),
    };
  const final = inked[inked.length - 1], // the line's number in the margin, on its baseline, may stand as far off as it will
    number =
      /^\s*\d+\s*$/.test(final.it.str) && final.size < size - 0.1 && Math.abs(final.y - y) <= step ? final : null;
  let font = 0; // the largest size so far
  for (const rowItem of inked) {
    const isText = rowItem.size >= SEARCH_STACK.NEAR * size && Math.abs(rowItem.y - y) <= step,
      gap = rowItem.x - stand.end;
    if (isText && stand.behind) {
      stand.gaps.push({ gap: stand.behind.item.x - stand.behind.end, size: stand.behind.size });
      stand.behind = null;
    }
    if (font && isText && stand.to === -Infinity) stand.lead = stand.end;
    else if (!isText && stand.to > -Infinity && !stand.tail && rowItem !== number)
      stand.behind = { item: rowItem, end: stand.end, size: font };
    else if (font && gap > 0 && rowItem !== number) {
      const widest = stand.gaps.at(-1);
      if (widest?.size === font) widest.gap = Math.max(widest.gap, gap);
      else stand.gaps.push({ gap, size: font });
    }
    font = Math.max(font, rowItem.size);
    if (stand.to === -Infinity) stand.head = Math.min(stand.head, rowItem.x);
    stand.end = Math.max(stand.end, rowItem.x + rowItem.w);
    stand.last = rowItem;
    stand.low = Math.min(stand.low, rowItem.y);
    stand.high = Math.max(stand.high, rowItem.y);
    stand.least = Math.min(stand.least, rowItem.size);
    if (isText) {
      stand.from = Math.min(stand.from, rowItem.x);
      stand.to = stand.end;
      stand.tail = null;
    } else stand.tail ??= rowItem;
  }
  return stand;
}
/** Whether two texts, or a text and an item, have one baseline and nearly one size. Pure. */
function searchIsLevel(one: { y: number; size: number }, other: { y: number; size: number }): boolean {
  const larger = Math.max(one.size, other.size);
  return (
    Math.min(one.size, other.size) >= SEARCH_STACK.NEAR * larger &&
    Math.abs(one.y - other.y) <= SEARCH_STACK.LEVEL * larger
  );
}
/** Whether all of `part` stands where a part of a formula in `line`'s text does (SEARCH_STACK) and holds no more words than
 * one does. One as large as the text is a part only where it is stacked with another and has neither a word nor a number
 * of three digits: a short line with a display beside it, half a line lower, is none, nor are two cells beside one that
 * is two rows high. Pure. */
function searchIsPart(part: SearchStand, line: SearchStand, isStacked: boolean): boolean {
  const isSmall = part.size < SEARCH_STACK.NEAR * line.size;
  return (
    part.size <= line.size + 0.1 &&
    part.least >= SEARCH_STACK.LEAST * line.size &&
    part.low >= line.y - SEARCH_STACK.DOWN * line.size &&
    part.y <= line.y + SEARCH_STACK.UP * line.size &&
    part.high <= line.y + SEARCH_STACK.TOP * line.size &&
    (isSmall ? part.words < 2 : isStacked && !part.words && !part.hasDigits)
  );
}
/** The printed lines of a page's rows. PDF.js ends a row where the pen goes back and far enough up or down, which it does
 * inside a line, too: from a superscript to the subscript under it, from a numerator to its denominator and from there to
 * the text. Such rows are one line here, with the size and the baseline of its text. A row goes on with the line before
 * it where it starts behind that line's text, no further off than a word space, and is either text on the same baseline
 * or nothing but parts of a formula; and a row of text takes up the rows of parts written before it, for a line may start
 * with a fraction. Rows that stand one under the other as lines do are none of these, whatever they hold.
 *
 * Only what becomes one whole line is put together. Where a row holds a gap that text has not, or stands that far off,
 * the line is a table's row as easily: its rows are left as PDF.js gives them and marked as torn, for the search to join
 * none as short as a narrow table's to a line put together (searchJoin).
 *
 * The first ink of a row that goes on is marked as a joint, and the first ink of a stack with where the stack starts, for
 * a numerator is centred over a wider denominator. Pure but for these marks. */
function searchStacks(written: SearchRowItem[][]): SearchPrinted[] {
  const rows = written.filter((row) => row.some((rowItem) => rowItem.it.str.trim())),
    stands = rows.map(searchStand),
    printed: { from: number; stand: SearchStand | null }[] = []; // a line is its rows from one to the next line's first
  // A numerator stands off the text before it by as much as its denominator is wider, which is in the next row and then
  // reaches under it. So does the second line of a table's cell, whose first one holds a word or a number in the text's
  // size.
  stands.forEach((stand, index) => {
    if (!stand?.behind) return;
    const { item, end, size } = stand.behind,
      below = stands[index + 1],
      raised = searchStand(rows[index].slice(rows[index].indexOf(item))),
      isNumerator = item.size < SEARCH_STACK.NEAR * stand.size || !(raised?.words || raised?.hasDigits);
    stand.gaps.push({
      gap: (isNumerator && below && below.head < item.x && below.end > item.x ? below.head : item.x) - end,
      size,
    });
  });
  // Whether a row of a text of this size has a gap that text has not: one wider than the text's letters, or, behind the
  // small letters of a formula, than a word space.
  const isTorn = ({ gaps, lead, from }: SearchStand, size: number, end = -Infinity) =>
    gaps.some((one) => one.gap > (one.size < SEARCH_STACK.NEAR * size ? SEARCH_STACK.WORD : 1) * size) ||
    (lead !== null && from - Math.max(end, lead) > SEARCH_STACK.WORD * size);
  const extend = (line: SearchStand, part: SearchStand) => {
    line.end = Math.max(line.end, part.end);
    line.low = Math.min(line.low, part.low);
    line.high = Math.max(line.high, part.high);
    line.least = Math.min(line.least, part.least);
    line.words += part.words;
    line.hasDigits ||= part.hasDigits;
  };
  // Two texts on one baseline that stand clear of each other are two labels of a figure or two columns: no formula stands
  // between them. The letters of a formula Word set may be a row each, a word space apart or less.
  const isApart = (one: SearchRowItem, other: SearchRowItem) => {
    const size = Math.max(one.size, other.size);
    return (
      Math.abs(one.y - other.y) <= SEARCH_STACK.LEVEL * size && other.x - one.x - one.w > SEARCH_STACK.SPACE * size
    );
  };
  // Whether a row stands over or under the ink before it, and does not just touch it, as the numbers over two bars do.
  const isStacked = (next: SearchStand, before: SearchStand, size: number) =>
    next.head < before.end - SEARCH_STACK.BACK * size;
  // Whether two rows in the text's size stand as near as the lines of a text or a table do. The parts of a fraction that
  // large stand further off, for its bar is between them. In small type the rows of a matrix stand as a superscript and a
  // subscript or the parts of a fraction do, and only their columns tell them.
  const isNextRow = ({ last, closes }: SearchStand, { first, opens }: SearchStand, size: number) =>
    Math.max(last.size, first.size) < SEARCH_STACK.NEAR * size
      ? closes > 1 && opens > 1
      : Math.min(last.size, first.size) >= SEARCH_STACK.NEAR * size &&
        last.y - first.y > SEARCH_STACK.CLOSE * size &&
        last.y - first.y < SEARCH_STACK.PITCH * size;
  // Whether the next row is more of the line, which then holds it. Both are torn where nothing but a gap keeps them apart.
  const goesOn = (line: SearchStand | null | undefined, next: SearchStand) => {
    if (!line || line.ang !== next.ang || next.head < line.to - SEARCH_STACK.BACK * line.size) return false;
    const isText = searchIsLevel(line, next),
      size = Math.max(line.size, next.size);
    if (!isText && !searchIsPart(next, line, isStacked(next, line, size))) return false;
    if (isStacked(next, line, size) && isNextRow(line, next, size)) return false;
    if (
      next.head - line.end > SEARCH_STACK.WORD * size ||
      isTorn(line, size) ||
      isTorn(next, size, line.end) ||
      isApart(line.last, next.first)
    ) {
      line.torn = next.torn = true;
      return false;
    }
    const stack = line.tail ?? next.first;
    next.first.joint = true;
    stack.start = Math.min(stack.start ?? stack.x, next.head);
    extend(line, next);
    line.last = next.last;
    line.closes = next.closes;
    if (isText) line.to = Math.max(line.to, next.to);
    line.tail = next.tail;
    return true;
  };
  // Whether the line before a row is a part of it, as the numerator its text starts with is. Torn as in goesOn.
  const takesUp = (next: SearchStand, part: SearchStand) => {
    if (
      part.ang !== next.ang ||
      part.end > next.from + SEARCH_STACK.BACK * next.size ||
      part.head >= (next.lead ?? next.from) + SEARCH_STACK.BACK * next.size ||
      !searchIsPart(part, next, isStacked(next, part, next.size)) ||
      isNextRow(part, next, next.size)
    )
      return false;
    if (
      next.head - part.end <= SEARCH_STACK.WORD * next.size &&
      !isTorn(next, next.size, part.end) &&
      !isTorn(part, next.size) &&
      !isApart(part.last, next.first)
    )
      return true;
    part.torn = next.torn = true;
    return false;
  };
  stands.forEach((next, index) => {
    if (!next) {
      printed.push({ from: index, stand: null });
      return;
    }
    if (goesOn(printed.at(-1)?.stand, next)) return;
    let from = index;
    for (let part = printed.at(-1)?.stand; part && takesUp(next, part); part = printed.at(-1)?.stand) {
      from = printed.pop()?.from ?? from;
      next.first.joint = true;
      next.first = part.first;
      next.opens = part.opens;
      next.lead = Math.max(next.lead ?? -Infinity, part.end);
      next.head = Math.min(next.head, part.head);
      extend(next, part);
    }
    if (from < index) {
      next.first.start = next.head;
      const line = printed.at(-1)?.stand;
      if (line && searchIsLevel(line, next) && goesOn(line, next)) return;
    }
    printed.push({ from, stand: next });
  });
  return printed.map(({ from, stand }, index) => {
    const mine = rows.slice(from, printed[index + 1]?.from);
    if (mine.length === 1) return { items: mine[0], torn: stand?.torn };
    const items = mine.flat();
    return { items, text: searchStand(items) ?? undefined, torn: stand?.torn };
  });
}
/** A row's items in the order they are read. LibreOffice writes a line of Arabic or Hebrew from its left end to its right,
 * so its words come last to first, while LuaLaTeX writes one as it is read. Where most of a row's letters are right to
 * left and its right-to-left items go rightwards, the row is taken from its right end, with what is read left to right in
 * it - a number, a Latin name - kept in its own order. Any other row is as written. Pure. */
function searchReading(row: SearchRowItem[]): SearchRowItem[] {
  const isRight = (rowItem: SearchRowItem) => 'dir' in rowItem.it && rowItem.it.dir === 'rtl',
    inked = row.filter((rowItem) => rowItem.it.str.trim()),
    right = inked.filter(isRight),
    letters = (of: SearchRowItem[]) => of.reduce((sum, rowItem) => sum + rowItem.it.str.trim().length, 0);
  if (right.length < 2 || !row.every((rowItem) => rowItem.ok && rowItem.ang === row[0].ang)) return row;
  if (letters(right) * 2 <= letters(inked)) return row;
  const onwards = right.filter((rowItem, index) => index > 0 && rowItem.x > right[index - 1].x).length;
  if (onwards * 2 <= right.length - 1) return row;
  const read: SearchRowItem[] = [];
  let run: SearchRowItem[] = []; // the left-to-right items read last, the first of them on the right
  for (const rowItem of row.filter((one) => one.it.str).sort((one, other) => other.x - one.x)) {
    if (rowItem.it.str.trim() && !isRight(rowItem)) {
      run.push(rowItem);
      continue;
    }
    if (!isRight(rowItem) && run.length) {
      run.push(rowItem);
      continue;
    }
    read.push(...searchTurned(run), rowItem);
    run = [];
  }
  return [...read, ...searchTurned(run)];
}
/** A left-to-right run taken from its right end, in its own order; the blanks after it stay after it. Pure. */
function searchTurned(run: SearchRowItem[]): SearchRowItem[] {
  let end = run.length;
  while (end > 0 && !run[end - 1].it.str.trim()) end--;
  return [...run.slice(0, end).reverse(), ...run.slice(end)];
}
// The mark of a list's item or an entry of a bibliography, on its own in front of the text: a sign, or a number, a letter
// or two or a Roman numeral, in brackets or with a stop or not.
const SEARCH_MARK = /^(?:[^\p{L}\p{N}]|[[(]?(?:\d+(?:\.\d+)*|\p{L}{1,3})[\])]?[.:]?)$/u;
// How far along its line, in heights, the top of a slanted letter may stand from its foot. A font without an italic is
// slanted by a fifth to a third (Word and LibreOffice do it to every Hangul font); text skewed by more than half is a
// drawing.
const SLANT_MAX = 0.5;
// How far, in degrees, a text turned from the one before it starts a line of its own. Letters set along a curve turn by
// less from one to the next and stay one line.
const TURN_MIN = 60;
/** The font size of a text item's matrix: its height square to its line, however far its letters are slanted. 0 for a
 * matrix without a direction, negative for mirrored text. Pure. */
function searchHeight(matrix: number[]) {
  const runScale = Math.hypot(matrix[0], matrix[1]);
  return runScale > 0 ? (matrix[0] * matrix[3] - matrix[1] * matrix[2]) / runScale : 0;
}
// What tells a line's number in the margin (searchNumbers), in PDF points: how far the right ends of one vertical row of
// numbers may differ and text may reach past them; and in the text's font sizes: how far a number stands clear of text it
// could be a part of, and how near the numbers stand to the longest of their lines.
const SEARCH_NUMBER = Object.freeze({ EDGE: 1, CLEAR: 0.5, NEAR: 4 });
// The items of a page's rows that are line numbers in its margin, as the lineno package prints them: the number of a line
// is written after the line's text, on its baseline, in the margin to its left or right, and the numbers of a column
// stand under each other. Digits alone say little - a table's column, a contents page's numbers, an axis - so a number
// has to look like one by all of these:
// - It is all digits and the last text of its row, wholly to the left or the right of the row's other text. PDF.js ends a
//   row at a raised last letter: a number alone in its row is held against the row before, on the same baseline.
// - Left-to-right text is never followed by text on its left. Anywhere else more is asked, for a table's last column, a
//   page number after its entry and the last word of a right-to-left line follow their text too: the number is set
//   smaller than the text and stands clear of it, which a footnote's mark does not.
// - The numbers whose right ends agree count up the page's lines: more than half of the steps from one to the next are
//   the same, and up (the lines of a page may be numbered one by one or, say, by fives). Three show that. Fewer are
//   believed only behind their text, and one alone only if it is set smaller than the text.
// - They stand in the margin of their text, beside its longest line, and outside its column: the rows of the page that
//   run over the strip they stand in and on into that column are fewer than the lines they count. A page-wide title or
//   figure over a two-column page's gutter is such a row; a column's own lines are too many. The other column's lines may
//   end in the strip, for LaTeX's default gutter is no wider than the numbers' distance from their text.
// A number this misses only stays in the flow, between two lines that then do not join. Pure.
function searchNumbers(lines: SearchPrinted[]): Set<SearchRowItem> {
  const numbers = new Set<SearchRowItem>(),
    candidates: { item: SearchRowItem; end: number; left: boolean; behind: boolean; small: boolean; gap: number }[] =
      [],
    spans: { x0: number; x1: number; ang: number }[] = [];
  let above: { inked: SearchRowItem[]; y: number } = { inked: [], y: 0 };
  for (const { items, text: standing } of lines) {
    const inked = items.filter((rowItem) => rowItem.it.str.trim());
    if (!inked.length) continue;
    const item = inked[inked.length - 1],
      digits = /^\s*\d+\s*$/.test(item.it.str),
      alone = digits && inked.length === 1,
      text = alone ? above.inked : digits ? inked.slice(0, -1) : inked,
      baseline = alone ? above.y : (standing?.y ?? inked[0].y);
    above = { inked, y: baseline };
    if (!text.length || !item.ok || text.some((other) => !other.ok || other.ang !== item.ang)) continue;
    let x0 = Infinity,
      x1 = -Infinity,
      size = 0;
    for (const other of text) {
      x0 = Math.min(x0, other.x);
      x1 = Math.max(x1, other.x + other.w);
      size = Math.max(size, other.size);
    }
    if (!alone) spans.push({ x0, x1, ang: item.ang });
    const end = item.x + item.w,
      left = end < x0,
      small = item.size < size - 0.1;
    if (!digits || (!left && item.x <= x1) || Math.abs(baseline - item.y) >= size * 0.5) continue;
    const behind = left && !text.some((other) => 'dir' in other.it && other.it.dir === 'rtl'),
      gap = (left ? x0 - end : item.x - x1) / size;
    if (behind || (small && gap > SEARCH_NUMBER.CLEAR)) candidates.push({ item, end, left, behind, small, gap });
  }
  candidates.sort(
    (one, other) => one.item.ang - other.item.ang || Number(one.left) - Number(other.left) || one.end - other.end,
  );
  for (let first = 0, next = 1; first < candidates.length; first = next++) {
    const { left, item } = candidates[first];
    while (
      next < candidates.length &&
      candidates[next].left === left &&
      candidates[next].item.ang === item.ang &&
      candidates[next].end - candidates[next - 1].end <= SEARCH_NUMBER.EDGE
    )
      next++;
    const column = candidates.slice(first, next).sort((one, other) => other.item.y - one.item.y),
      steps = new Map<number, number>();
    for (let k = 1; k < column.length; k++) {
      const step = Number(column[k].item.it.str) - Number(column[k - 1].item.it.str);
      steps.set(step, (steps.get(step) ?? 0) + 1);
    }
    const [step, times] = [...steps].reduce((most, other) => (other[1] > most[1] ? other : most), [1, 0]);
    if (step <= 0 || (column.length > 1 && times * 2 < column.length)) continue;
    if (column.length < 3 && !column.every(({ behind, small }) => behind && (small || column.length > 1))) continue;
    if (!column.some(({ gap }) => gap <= SEARCH_NUMBER.NEAR)) continue;
    // The strip they stand in, and the rows that run over it.
    const x0 = column.reduce((least, number) => Math.min(least, number.item.x), Infinity),
      x1 = candidates[next - 1].end,
      edge = SEARCH_NUMBER.EDGE,
      over = spans.filter(
        (span) =>
          span.ang === item.ang &&
          (left ? span.x0 <= x0 + edge && span.x1 > x1 + edge : span.x0 < x0 - edge && span.x1 >= x1 - edge),
      );
    if (over.length < column.length * step) column.forEach((number) => numbers.add(number.item));
  }
  return numbers;
}
// How a line meets the next one in a page's flow (searchFlow), as the mark put between them. A query crosses a line's
// end only between two consecutive lines of one wrapped paragraph, as TeX breaks a paragraph into lines; a false hit -
// a highlight on text that does not hold the query - is worse than a missed one, so everything else is HARD and never
// crossed (headings, centred and short lines, table rows, \hfill lines, equations, captions, another column). Two lines
// are consecutive lines of a paragraph when both are plain (searchLines), run the same way at the same font size, the
// first reaches its column's right edge and starts at the column's left edge or an indent, and the second starts at the
// left edge or an indent directly below - one line pitch of that font lower (1 to 1.5 font sizes, or the wider pitch
// the page sets that column at: searchWide). The column's edges are the line's (searchEdges), within
// SEARCH_EDGE_POINTS; two lines are held to a column's measure only when both are given the same one (col), and
// otherwise both to their blocks' edges (blk) - so the last line of one column does not run into a page-wide line under
// it that starts in the other, and a page-wide caption still runs on into its short last line; an indent is 0.9 to 2.5
// font sizes in from the left edge - a paragraph's indented first line, or the margin a list's lines stand at:
// \leftmargini is 2.5em in LaTeX's standard classes, and an itemize list on its own has its bullets for a left edge,
// with its wrapped lines a bullet and a \labelsep in - 0.98em at 12pt. Between two such lines: a line that ends in a
// hyphen (-, U+2010 or a soft hyphen) is hyphenated - HYPH, the hyphen may be typed or left out; one that ends in a
// dash (an en or em dash, folded to -) runs on with no space - DASH, the dash must be typed; a Hangul or CJK character
// on either side - CJK, the break is a space or nothing, as such text breaks inside a word; else - SPACE, a word space
// that a query must type, as TeX never breaks a Latin word without a hyphen.
const SEARCH_BREAK = Object.freeze({ SPACE: '\n', CJK: '\u0002', HYPH: '\u0003', DASH: '\u0004', HARD: '\u0005' });
// The letters of a writing that has no space between its words, and those that it sets a space of its own beside.
const SEARCH_UNSPACED = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\u30FC]/u;
const SEARCH_LATIN = /[\p{Script=Latin}\p{N}]/u;
const SEARCH_CJK = /[\p{Script=Hangul}\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u;
// How near a column's edge a line ends or starts to count as reaching it, in PDF points.
const SEARCH_EDGE_POINTS = 3;
// The line pitches, in font sizes: up to JOIN is a line pitch on every page - TeX sets a line 1.2 apart, and 1.5 with a
// Hangul font. A wider one, up to MOST, is a line pitch only in a column that shows it (searchWide), in pairs of lines
// at least WIDTH long; pitches within SAME are one.
const SEARCH_PITCH = Object.freeze({ JOIN: 1.5, MOST: 3, SAME: 0.02, WIDTH: 10 });
/** A column whose lines stand further apart than SEARCH_PITCH.JOIN: their pitch in font sizes, and its right edge. It has
 * no one left edge: a Hangul report sets each level of its list further in, at the same pitch and right edge. */
interface SearchWide {
  pitch: number;
  right: number;
}
/** The columns a page sets at a pitch wider than SEARCH_PITCH.JOIN: a review copy at double spacing, a Word or Hangul
 * document at its usual 160%. The gap alone does not tell a widely set paragraph from a heading over its text, a list
 * or a table's rows, so the page has to show it: two lines that follow each other and start and end together, twice
 * over at one pitch and one right edge. A paragraph shows that wherever three of its lines are full; one such pair says
 * nothing. Pure. */
function searchWide(lines: SearchLine[]): SearchWide[] {
  const once: SearchWide[] = [],
    columns: SearchWide[] = [],
    near = (one: number, other: number) => Math.abs(one - other) <= SEARCH_EDGE_POINTS,
    isIn = (seen: SearchWide[], { pitch, right }: SearchWide) =>
      seen.some((pair) => Math.abs(pair.pitch - pitch) <= SEARCH_PITCH.SAME && near(pair.right, right));
  lines.forEach((line, index) => {
    const above = lines[index - 1]?.box,
      { box } = line;
    if (!above || !box || !lines[index - 1].plain || !line.plain || above.ang !== box.ang) return;
    const pair = { pitch: (above.y - box.y) / above.size, right: box.x1 };
    if (
      pair.pitch <= SEARCH_PITCH.JOIN ||
      pair.pitch > SEARCH_PITCH.MOST ||
      Math.abs(above.size - box.size) > 0.1 ||
      box.x1 - box.x0 < SEARCH_PITCH.WIDTH * box.size ||
      !near(above.x0, box.x0) ||
      !near(above.x1, pair.right) ||
      isIn(columns, pair)
    )
      return;
    (isIn(once, pair) ? columns : once).push(pair);
  });
  return columns;
}
// A page's blocks. Two lines are neighbours when they run the same way, overlap each other sideways and stand within
// one line pitch of each other (1.5 font sizes of the larger - the pitch searchJoin allows, so every pair it could ever
// join are neighbours); a block is a line with every line reachable from it through neighbours. A block is one column's
// run of lines - a paragraph and the paragraphs touching it - or one column of a table; a title, a figure, a caption or
// a table wider than the column, and a page number below the text, stand in blocks of their own, a line pitch away from
// the body. Returns each line's block, numbered from 0 in the order the lines come, and -1 for a line without geometry.
// Pure.
function searchBlocks(lines: SearchLine[]): number[] {
  // Each line's way to the line that stands for its block, the block's line of the least number.
  const leader = lines.map((_, index) => index),
    leaderOf = (index: number) => {
      while (leader[index] !== index) index = leader[index] = leader[leader[index]];
      return index;
    },
    // A line has only to look as far up and down as its own size reaches: a larger neighbour finds it from there. So a
    // figure of thousands of letters costs the few beside each, not all of them for every one.
    placed = lines.flatMap(({ box }, index) => (box ? [{ box, index }] : []));
  placed.sort((one, other) => one.box.ang - other.box.ang || one.box.y - other.box.y);
  placed.forEach(({ box, index }, place) => {
    const reach = 1.5 * box.size + 0.01;
    for (const direction of [-1, 1])
      for (let at = place + direction; at >= 0 && at < placed.length; at += direction) {
        const other = placed[at];
        if (other.box.ang !== box.ang || Math.abs(other.box.y - box.y) > reach) break;
        if (other.box.x0 >= box.x1 || other.box.x1 <= box.x0) continue;
        const one = leaderOf(index),
          two = leaderOf(other.index);
        leader[Math.max(one, two)] = Math.min(one, two);
      }
  });
  const numbers = new Map<number, number>();
  return lines.map((line, index) => {
    if (!line.box) return -1;
    const first = leaderOf(index),
      block = numbers.get(first) ?? numbers.size;
    numbers.set(first, block);
    return block;
  });
}
// searchGutter's thresholds, in PDF points and fractions.
const SEARCH_GUTTER = Object.freeze({ MIN: 8, MIDDLE: 0.2, SIDE: 0.25, BAR: 0.1 });
// The white band between a page's two columns, as [x0, x1] in PDF units, or null for a page not set in two columns.
// Read from the page's own upright lines alone - no other page, so what a page finds never depends on which pages were
// read before it: count how many lines cover each stretch across the page, and take the widest stretch where that count
// stays at or under a tenth of its peak (SEARCH_GUTTER.BAR), inside the text, its middle within a fifth of the text
// width of the text's middle, at least 8pt wide, and with a quarter or more of the page's line length on each side; a
// page of fewer than 8 upright lines is not read. The band need not be empty: a title, a page-wide caption and a
// running head cross it. The count changes only where a line starts or ends, so it is read there and a column gap is
// measured as wide as it is (LaTeX's default \columnsep is 10pt). Pure.
function searchGutter(lines: SearchLine[]): number[] | null {
  const boxes = lines.map((line) => line.box).filter((box): box is SearchPieceBox => !!box && box.ang === 0);
  if (boxes.length < 8) return null;
  const at = [...new Set(boxes.flatMap((box) => [box.x0, box.x1]))].sort((first, second) => first - second),
    low = at[0],
    high = at[at.length - 1],
    coverChange = new Map<number, number>();
  boxes.forEach((box) => {
    coverChange.set(box.x0, (coverChange.get(box.x0) ?? 0) + 1);
    coverChange.set(box.x1, (coverChange.get(box.x1) ?? 0) - 1);
  });
  // coverCounts[k]: the lines covering the stretch from at[k] to at[k+1] - started at or before at[k] and not yet ended
  // there.
  let running = 0;
  const coverCounts = at.slice(0, -1).map((x) => (running += coverChange.get(x) ?? 0)),
    peak = coverCounts.reduce((most, count) => Math.max(most, count), 0),
    bar = Math.max(1, Math.floor(SEARCH_GUTTER.BAR * peak));
  let best: number[] | null = null;
  for (let k = 0; k < coverCounts.length;) {
    if (coverCounts[k] > bar) {
      k++;
      continue;
    }
    let stretchEnd = k;
    while (stretchEnd < coverCounts.length && coverCounts[stretchEnd] <= bar) stretchEnd++;
    if (
      k > 0 &&
      stretchEnd < coverCounts.length &&
      Math.abs((at[k] + at[stretchEnd]) / 2 - (low + high) / 2) <= SEARCH_GUTTER.MIDDLE * (high - low) &&
      (!best || at[stretchEnd] - at[k] > best[1] - best[0])
    )
      best = [at[k], at[stretchEnd]];
    k = stretchEnd;
  }
  if (!best || best[1] - best[0] < SEARCH_GUTTER.MIN) return null;
  const gutter = best,
    middle = (gutter[0] + gutter[1]) / 2;
  const lengthOf = (test: (box: SearchPieceBox) => boolean) =>
      boxes.filter(test).reduce((sum, box) => sum + box.x1 - box.x0, 0),
    all = lengthOf(() => true);
  return lengthOf((box) => box.x1 <= middle) < SEARCH_GUTTER.SIDE * all ||
    lengthOf((box) => box.x0 >= middle) < SEARCH_GUTTER.SIDE * all
    ? null
    : gutter;
}
// The column edges of each line, or null for a line without geometry. The measure a line is held to is its own block's
// (searchBlocks), not the whole page's: the least x0 and the greatest x1 over that block. So one line reaching into a
// column - a full-width title or caption, a table or figure wider than the text, a page number - does not widen the
// column's edges, which would leave no line in it reaching the right edge and break every join in it.
// A line wider than a column that stands within one pitch of body text is a neighbour of it, though: then its block
// holds the body, and on a two-column page often both columns. On a page with a gutter (searchGutter), a block that
// holds a line crossing the gutter gives each of its lines that stands on one side the edges of that side instead: the
// left edge of the block's own lines on that side, the right edge of every line on the page standing on that side (the
// column's measure), both held to the gutter. The column's measure and not the block's, because a list of short entries
// under such a line would otherwise reach its own longest entry and run into the next entry (ADR-0017's rejected
// candidate D). The crossing line keeps its block's edges, and a block that crosses nothing keeps its own. A column's
// measure says whose it is (col: 0 left, 1 right) and carries the block's edges (blk), for searchJoin. Pure.
function searchEdges(
  lines: SearchLine[],
): ({ l: number; r: number; col?: number; blk?: { l: number; r: number } } | null)[] {
  const blockOf = searchBlocks(lines),
    blockEdges: { l: number; r: number }[] = [];
  lines.forEach((line, index) => {
    const block = blockOf[index],
      box = line.box;
    if (block < 0 || !box) return; // a line in a block has a box (searchBlocks)
    blockEdges[block] = blockEdges[block]
      ? { l: Math.min(blockEdges[block].l, box.x0), r: Math.max(blockEdges[block].r, box.x1) }
      : { l: box.x0, r: box.x1 };
  });
  const out = lines.map((line, index) => (blockOf[index] < 0 ? null : blockEdges[blockOf[index]])),
    gutter = searchGutter(lines);
  if (!gutter) return out;
  // Each upright line's side of the gutter: 0 left, 1 right, 2 across it; the measure of each side, held to the gutter.
  const side = lines.map((line) =>
      !line.box || line.box.ang !== 0 ? -1 : line.box.x1 <= gutter[1] ? 0 : line.box.x0 >= gutter[0] ? 1 : 2,
    ),
    low = [-Infinity, gutter[1]],
    high = [gutter[0], Infinity];
  const col = [-Infinity, -Infinity];
  lines.forEach((line, index) => {
    const sideIndex = side[index];
    if (line.box && (sideIndex === 0 || sideIndex === 1))
      col[sideIndex] = Math.max(col[sideIndex], Math.min(line.box.x1, high[sideIndex]));
  });
  const crossed = new Set(
      lines.flatMap((line, index) => (side[index] === 2 && blockOf[index] >= 0 ? [blockOf[index]] : [])),
    ),
    left = new Map<string, number>();
  lines.forEach((line, index) => {
    const sideIndex = side[index],
      box = line.box;
    // side 0 or 1 is a line with a box
    if (sideIndex > 1 || sideIndex < 0 || !box || !crossed.has(blockOf[index])) return;
    const key = blockOf[index] + ':' + sideIndex,
      x = Math.max(box.x0, low[sideIndex]);
    left.set(key, Math.min(left.get(key) ?? x, x));
  });
  // a line of side 0 or 1 in a crossed block has its block's edges and its side's left edge (both set above)
  return out.map((edges, index) => {
    const sideIndex = side[index],
      edge = left.get(blockOf[index] + ':' + sideIndex);
    return sideIndex > 1 || sideIndex < 0 || !crossed.has(blockOf[index]) || edge === undefined || !edges
      ? edges
      : { l: edge, r: col[sideIndex], col: sideIndex, blk: edges };
  });
}
// What a line set flush left (searchRagged) shows: how long it is at least, in font sizes, how many lines of its page
// start where it does, and how many pairs of them stand at a pitch wider than SEARCH_PITCH.JOIN. TURN is the furthest
// two lines of a paragraph start from each other, in font sizes, and SPACE the narrowest word space.
const SEARCH_RAGGED = Object.freeze({ WIDTH: 15, LINES: 3, PAIRS: 3, TURN: 2.5, SPACE: 0.25, FLUSH: 0.5 });
/** Whether a line that stops short of its column's edge was broken there because the next line's first word had no more
 * room: Word, Typst and many Hangul documents set text flush left, and none of such a paragraph's lines has to reach the
 * edge. The edge is that of the page's lines of the same size that start where this one does, of which there are three
 * or more. A short line shows nothing (a title, an address, a table's cell), nor does one that ends a sentence or stands
 * before a list's mark or number: there a new paragraph as easily begins. At a pitch wider than SEARCH_PITCH.JOIN three
 * pairs of the page's lines have to stand at it, or the line ends with a Hangul or CJK letter at that very edge, where
 * another line of the page ends too (FLUSH points), and no two of the page's lines stand closer, which would make the
 * pitch the space between paragraphs: a page of paragraphs of two or three lines has no such pairs. index is that of the
 * next line in lines. Pure. */
function searchRagged(lines: SearchLine[], index: number): boolean {
  const line = lines[index - 1],
    next = lines[index],
    { box } = line,
    nextBox = next.box;
  if (!box || !nextBox || box.x1 - box.x0 <= SEARCH_RAGGED.WIDTH * box.size) return false;
  const pitch = (box.y - nextBox.y) / box.size,
    turn = SEARCH_RAGGED.TURN * box.size,
    text = next.t.trim();
  if (pitch < 0.99 || pitch > SEARCH_PITCH.MOST || Math.abs(nextBox.x0 - box.x0) > turn) return false;
  if (/[.:;!?\u3002\u2026]['")\]]*$/.test(line.t.trimEnd())) return false;
  if (/^(?:[^\p{L}\p{N}\s('"[{<]|\(?[\p{L}\p{N}]{1,3}[.)]\s|\d+[-.)]?\s|\[\d)/u.test(text)) return false;
  const alike = (other: SearchLine) =>
      other.plain && !!other.box && other.box.ang === box.ang && Math.abs(other.box.size - box.size) <= 0.1,
    peers = lines.flatMap((other) =>
      alike(other) && other.box && Math.abs(other.box.x0 - box.x0) <= turn
        ? [{ x1: other.box.x1, isMended: searchIsMended(other) }]
        : [],
    ),
    // A line of formulas runs over the edge where TeX finds no place to break it: it shows none to a line of text, and
    // another such line none of its own.
    shown = searchIsMended(line) ? peers : peers.filter((peer) => !peer.isMended),
    edge = shown.reduce((most, peer) => Math.max(most, peer.x1), -Infinity),
    word = Math.min(
      ((nextBox.x1 - nextBox.x0) * text.split(' ')[0].length) / text.length,
      SEARCH_RAGGED.WIDTH * box.size,
    );
  if (
    peers.length < SEARCH_RAGGED.LINES ||
    peers.every((peer) => peer.isMended) ||
    box.x1 + SEARCH_RAGGED.SPACE * box.size + word <= edge
  )
    return false;
  if (pitch <= SEARCH_PITCH.JOIN + 0.01) return true;
  const full = shown.filter((other) => edge - other.x1 <= SEARCH_RAGGED.FLUSH).length;
  let closer = false,
    pairs = 0,
    right = -Infinity;
  for (let k = 1; k < lines.length; k++) {
    const above = lines[k - 1].box,
      below = lines[k].box;
    if (!above || !below || k === index || !alike(lines[k - 1]) || !alike(lines[k])) continue;
    const wider = pitch - (above.y - below.y) / box.size;
    if (above.x1 - above.x0 < SEARCH_PITCH.WIDTH * box.size) continue;
    if (wider > SEARCH_PITCH.SAME && wider <= pitch - 0.99 && Math.abs(above.x0 - below.x0) <= turn) closer = true;
    if (Math.abs(wider) > SEARCH_PITCH.SAME || Math.abs(above.x0 - below.x0) > SEARCH_EDGE_POINTS) continue;
    pairs++;
    right = Math.max(right, above.x1, below.x1);
  }
  const flush = edge - box.x1 <= SEARCH_RAGGED.FLUSH && full > 1;
  if (flush && !closer && SEARCH_CJK.test(line.t.trimEnd().slice(-1))) return true;
  if (nextBox.x1 - right > SEARCH_EDGE_POINTS) return false;
  return pairs >= SEARCH_RAGGED.PAIRS;
}
/** Whether a line was put together from several rows (searchStacks). Pure. */
function searchIsMended({ rows }: SearchLine): boolean {
  return !!rows;
}
/** Where the printed line each line is a piece of starts, by the pieces right before it: a line stays cut at a formula that
 * is too tall for it (searchStacks), and the piece behind that is no cell of a table. TeX's largest bracket (\Bigg) is
 * three font sizes high; what ends further up or down where this line starts is elsewhere on the page. Pure. */
function searchHeads(lines: SearchLine[]): number[] {
  const heads: number[] = [];
  lines.forEach(({ box }, index) => {
    const before = lines[index - 1]?.box,
      goesOn =
        before &&
        box &&
        before.ang === box.ang &&
        Math.abs(before.x1 - box.x0) <= box.size &&
        Math.abs(before.y - box.y) <= 3 * box.size;
    heads.push(goesOn ? Math.min(heads[index - 1], box.x0) : (box?.x0 ?? 0));
  });
  return heads;
}
// The break between a line and the next one, with their column edges (searchEdges) and the page's widely set columns
// (searchWide): a SEARCH_BREAK mark. At a wide pitch a line has to reach the right edge of a column that shows it, not its
// block's - there a block is one line, which always reaches its own edges - and the next one starts no more than an indent
// further in or out: a paragraph's first line stands in from the rest, a list item's stands out. The text after a list's
// mark (hang) runs on into a line that starts right under it. A line that stands wholly beside the next, further off than
// an indent, is never of one paragraph with it: a cell in a table's last column over one in its first, a mark of an axis,
// a bracket over what follows it. That is told from where the printed line starts (head), for a short last line may end
// before the piece behind a tall formula does. A short line that was put together (searchStacks) is a table's cell or a
// row of a display as easily as a line of text, and joins no other short line: one shorter than SEARCH_RAGGED.WIDTH, or
// than SEARCH_STACK.ROW where either holds a gap that text has not (torn). A line that does not reach its edge joins all
// the same when ragged says that the next word had no room (searchRagged). Pure.
function searchJoin(
  line: SearchLine,
  next: SearchLine,
  lineEdges: { l: number; r: number; col?: number; blk?: { l: number; r: number } } | null,
  nextEdges: { l: number; r: number; col?: number; blk?: { l: number; r: number } } | null,
  wide: SearchWide[] = [],
  ragged: () => boolean = () => false,
  head = line.box?.x0 ?? 0,
) {
  const lineBox = line.box,
    nextBox = next.box;
  if (
    !lineBox ||
    !nextBox ||
    !lineEdges ||
    !nextEdges ||
    !(line.plain || line.hang) ||
    !next.plain ||
    (line.hang && Math.abs(lineBox.x0 - nextBox.x0) > SEARCH_EDGE_POINTS) ||
    lineBox.ang !== nextBox.ang ||
    Math.abs(lineBox.size - nextBox.size) > 0.1 ||
    nextBox.x0 > lineBox.x1 ||
    head - nextBox.x1 > 2.5 * lineBox.size ||
    ((searchIsMended(line) || searchIsMended(next)) &&
      Math.max(lineBox.x1 - lineBox.x0, nextBox.x1 - nextBox.x0) <
        (line.torn || next.torn ? SEARCH_STACK.ROW : SEARCH_RAGGED.WIDTH) * lineBox.size)
  )
    return SEARCH_BREAK.HARD;
  // Not both on one column's measure: both on their blocks' edges.
  if (lineEdges.col !== nextEdges.col) {
    lineEdges = lineEdges.blk ?? lineEdges;
    nextEdges = nextEdges.blk ?? nextEdges;
  }
  // PDF positions and font sizes can round independently at the same em boundary.
  const rounding = 0.01,
    pitch = lineBox.y - nextBox.y,
    starts = (x: number, edges: { l: number }, size: number) =>
      x - edges.l <= SEARCH_EDGE_POINTS ||
      (x - edges.l >= 0.9 * size - rounding && x - edges.l <= 2.5 * size + rounding);
  let joins: boolean;
  if (pitch > SEARCH_PITCH.JOIN * lineBox.size + rounding) {
    const reaches = wide.some(
      (column) =>
        Math.abs(pitch / lineBox.size - column.pitch) <= SEARCH_PITCH.SAME &&
        Math.abs(column.right - lineBox.x1) <= SEARCH_EDGE_POINTS &&
        nextBox.x1 - column.right <= SEARCH_EDGE_POINTS,
    );
    joins = reaches && Math.abs(nextBox.x0 - lineBox.x0) <= 2.5 * lineBox.size + rounding;
  } else
    joins =
      pitch >= lineBox.size - rounding &&
      lineEdges.r - lineBox.x1 <= SEARCH_EDGE_POINTS &&
      (line.hang || (starts(lineBox.x0, lineEdges, lineBox.size) && starts(nextBox.x0, nextEdges, nextBox.size)));
  if (!joins && !ragged()) return SEARCH_BREAK.HARD;
  if (/[-\u2010\u00AD]/.test(line.end)) return SEARCH_BREAK.HYPH;
  const lastCharacter = line.t.trimEnd().slice(-1),
    firstCharacter = next.t.trimStart().charAt(0);
  if (lastCharacter === '-') return SEARCH_BREAK.DASH;
  return SEARCH_CJK.test(lastCharacter) || SEARCH_CJK.test(firstCharacter) ? SEARCH_BREAK.CJK : SEARCH_BREAK.SPACE;
}
/** A line's folded text with the spaces inside its letter-spaced words as SEARCH_BREAK.CJK marks, a space or nothing: a
 * heading set wide comes as single letters with a space between each, and is found as the word it is and as it stands.
 * Such a run is three letters or more, or a whole line of Hangul or CJK letters. A pair that a kern brings together
 * ("wa l l s o") counts as one of them where most stand alone and there are five or more: "am a b" is a sentence's.
 * As long as the text. Pure. */
function searchSpaced(text: string): string {
  const letters = text.trim().split(' ');
  if (letters.length > 1 && letters.every((letter) => letter.length === 1 && SEARCH_CJK.test(letter)))
    return text.replace(/(?<=\S) (?=\S)/g, SEARCH_BREAK.CJK);
  const run = /(^| )((?:\p{L}|\p{Script=Latin}{2})(?: (?:\p{L}|\p{Script=Latin}{2})){2,})(?= |$)/gu;
  return text.replace(run, (whole, head: string, word: string) => {
    const parts = word.split(' '),
      pairs = parts.filter((part) => /../u.test(part)).length;
    return pairs * 3 > parts.length || (pairs && parts.length < 5) ? whole : head + parts.join(SEARCH_BREAK.CJK);
  });
}
// A page's lines as one flow of text, so a query may run over a line's end: each line's folded text (searchLines),
// trimmed, joined to the next by the mark of how they meet (searchJoin). The numbers in the margin are no part of the
// text they stand beside: a line meets the next line of text, whatever number is written between them, and the numbers
// follow the page's text, each on its own, where a query for one still finds it. A page of Hebrew or Arabic is measured
// as its mirror image, for its lines start at the right edge and are full at the left one. Returns {t, rows, order}: the flow, for
// each line where it starts in the flow (at), how many folded characters the trim takes off its head (cut) and its
// trimmed length (n), and the lines' numbers in the order the flow has them. Pure.
function searchFlow(lines: SearchLine[]): SearchFlow {
  const indexes = lines.map((_, index) => index),
    text = indexes.filter((index) => !lines[index].margin),
    order = [...text, ...indexes.filter((index) => lines[index].margin)],
    letters = text.map((index) => lines[index].t.replace(/\s+/g, '')).join(''),
    leftward = (letters.match(/[\p{Script=Hebrew}\p{Script=Arabic}]/gu) ?? []).length * 2 > letters.length,
    page = text.map((index) => {
      const { box } = lines[index];
      return leftward && box ? { ...lines[index], box: { ...box, x0: -box.x1, x1: -box.x0 } } : lines[index];
    }),
    edges = searchEdges(page),
    wide = searchWide(page),
    heads = searchHeads(page),
    rows = new Array<SearchFlow['rows'][number]>(lines.length);
  let flow = '';
  order.forEach((index, place) => {
    const line = lines[index],
      // The space between the parts of a formula is no space inside a word.
      body = searchStretches(line)
        .map(([from, to]) => searchSpaced(line.t.slice(from, to)))
        .join('')
        .trim();
    if (place)
      flow +=
        place < text.length
          ? searchJoin(
              page[place - 1],
              page[place],
              edges[place - 1],
              edges[place],
              wide,
              () => searchRagged(page, place),
              heads[place - 1],
            )
          : SEARCH_BREAK.HARD;
    rows[index] = { at: flow.length, cut: line.t.length - line.t.trimStart().length, n: body.length };
    flow += body;
  });
  return { t: flow, rows, order };
}
// The accents TeX's old font encoding prints as signs of their own, by the combining mark each stands for, as the folded
// text has them (searchFold makes a space and the mark of most).
const SEARCH_ACCENTS = new Map([
  ['\u0300', '`'],
  ['\u0301', ' ?\u0301'],
  ['\u0302', '[\\^\u02C6]'],
  ['\u0303', '(?: ?\u0303|~)'],
  ['\u0304', ' ?\u0304'],
  ['\u0306', ' ?\u0306'],
  ['\u0307', ' ?\u0307'],
  ['\u0308', ' ?\u0308'],
  ['\u030A', ' ?\u030A'],
  ['\u030B', ' ?\u030B'],
  ['\u030C', '\u02C7'],
  ['\u0327', ' ?\u0327'],
  ['\u0328', ' ?\u0328'],
]);
/** One character of a query as a pattern. A letter with an accent is also the sign and the letter by themselves, as a
 * document in TeX's default fonts has them: the sign first, over a dotless i or j, and a cedilla or an ogonek after its
 * letter. Pure. */
function searchCharacter(character: string): string {
  if (/[\\^$.*+?()[\]{}|]/.test(character)) return '\\' + character;
  const [letter, mark, more] = character.normalize('NFD'),
    accent = SEARCH_ACCENTS.get(mark);
  if (!accent || more) return character;
  if (/[\u0327\u0328]/.test(mark)) return `(?:${character}|${letter}${accent})`;
  return `(?:${character}|${accent}${letter === 'i' ? '[i\u0131]' : letter === 'j' ? '[j\u0237]' : letter})`;
}
// The folded query as a pattern over a page's flow (searchFlow): every character is itself (searchCharacter); a space is a space, a SPACE
// break or a CJK one; between two characters there may be a CJK break, a HYPH break (with the line's hyphen before it,
// or after the hyphen when the query types it) or a DASH break. A SPACE break is crossed only by a typed space and a
// HARD one never. Beside a Latin letter or a digit a Chinese or Japanese one may have a space or none, typed or printed:
// TeX sets a narrow one there that no one writes. null for an empty query. Pure.
function searchPattern(query: string): RegExp | null {
  const characters = [...query];
  if (!characters.length) return null;
  const meets = (one = '', other = '') =>
    (SEARCH_UNSPACED.test(one) && SEARCH_LATIN.test(other)) || (SEARCH_LATIN.test(one) && SEARCH_UNSPACED.test(other));
  let source = '';
  characters.forEach((character, index) => {
    const next = characters[index + 1];
    if (character === ' ') {
      source += meets(characters[index - 1], next) ? '[ \\n\\u0002]?' : '[ \\n\\u0002]';
      return;
    }
    source += searchCharacter(character);
    if (next && next !== ' ') source += `(?:${meets(character, next) ? ' |' : ''}\\u0002|-?\\u0003|\\u0004)?`;
  });
  return new RegExp(source, 'gu');
}
// Where a pattern matches in a page's flow, without overlap. Each hit is its pieces [line, from, to] - one for every line
// it lies on, from-to in that line's folded text - in reading order, and so are the hits, a number in the margin at its
// line; nothing without a pattern. Pure.
function searchFind(flow: SearchFlow, pattern: RegExp | null): number[][][] {
  const { rows, order } = flow,
    out: number[][][] = [];
  if (!pattern) return out;
  let place = 0;
  for (const match of flow.t.matchAll(pattern)) {
    const start = match.index,
      end = start + match[0].length,
      pieces: number[][] = [];
    while (place < order.length - 1 && rows[order[place + 1]].at <= start) place++;
    for (let i = place; i < order.length && rows[order[i]].at < end; i++) {
      const row = rows[order[i]],
        from = Math.max(start, row.at),
        to = Math.min(end, row.at + row.n);
      if (to > from) pieces.push([order[i], from - row.at + row.cut, to - row.at + row.cut]);
    }
    if (pieces.length) out.push(pieces);
  }
  return out.sort((one, other) => one[0][0] - other[0][0]);
}
// The hit after (direction 1) or before (direction -1) the current one of count hits, wrapping at both ends; from no
// current hit (current < 0) the first or the last; -1 with no hits. Pure.
function searchStep(current: number, count: number, direction: number) {
  if (!count) return -1;
  if (current < 0) return direction > 0 ? 0 : count - 1;
  return (((current + direction) % count) + count) % count;
}
// The field's width in the nav bar for `room` px left beside its neighbours: its full width, else the room in whole
// pixels down to its minimum, else 0 - it folds to the magnifier rather than squeeze them. Pure.
function searchWidth(room: number, full: number, min: number) {
  return room >= full ? full : room >= min ? Math.floor(room) : 0;
}
// The box of characters [start, end) of a text item on its page, as fractions [x, y, w, h] of the viewportWidth x
// viewportHeight viewport whose transform is viewportTransform: along the item's direction by the measured share of its
// width (measure(text, family) in any unit - the item's own width scales it, as PDF.js's text layer does), across it
// from the font's ascent to its descent (style; 0.8 and -0.2 when the font gives none, or gives an ascent that is not
// above its descent: LibreOffice may write 0 for both). A turned item gives the bounding box of its turned run, a slanted
// one the box its letters would have upright. Pure.
function searchBox(
  item: PdfTextItem,
  style: Partial<PdfTextStyle>,
  viewportTransform: number[],
  viewportWidth: number,
  viewportHeight: number,
  start: number,
  end: number,
  measure: (text: string, family: string) => number,
) {
  const matrix = item.transform,
    family = style.fontFamily || 'sans-serif';
  const transformed = [
    viewportTransform[0] * matrix[0] + viewportTransform[2] * matrix[1],
    viewportTransform[1] * matrix[0] + viewportTransform[3] * matrix[1],
    viewportTransform[0] * matrix[2] + viewportTransform[2] * matrix[3],
    viewportTransform[1] * matrix[2] + viewportTransform[3] * matrix[3],
    viewportTransform[0] * matrix[4] + viewportTransform[2] * matrix[5] + viewportTransform[4],
    viewportTransform[1] * matrix[4] + viewportTransform[3] * matrix[5] + viewportTransform[5],
  ];
  const run = Math.hypot(transformed[0], transformed[1]) || 1,
    slant = (transformed[0] * transformed[2] + transformed[1] * transformed[3]) / (run * run),
    upright = [transformed[2] - slant * transformed[0], transformed[3] - slant * transformed[1]],
    up = Math.hypot(upright[0], upright[1]) || 1,
    itemWidth = item.width * Math.hypot(viewportTransform[0], viewportTransform[1]),
    all = measure(item.str, family) || 1;
  const flat = style.ascent !== undefined && style.descent !== undefined && style.ascent <= style.descent,
    { ascent: high, descent: low } = flat ? {} : style;
  const ascent =
      typeof high === 'number' && Number.isFinite(high)
        ? high
        : typeof low === 'number' && Number.isFinite(low)
          ? 1 + low
          : 0.8,
    descent = typeof low === 'number' && Number.isFinite(low) ? low : -0.2;
  const cornersX: number[] = [],
    cornersY: number[] = [];
  for (const along of [
    (itemWidth * measure(item.str.slice(0, start), family)) / all,
    (itemWidth * measure(item.str.slice(0, end), family)) / all,
  ])
    for (const across of [ascent * up, descent * up]) {
      cornersX.push(transformed[4] + (along * transformed[0]) / run + (across * upright[0]) / up);
      cornersY.push(transformed[5] + (along * transformed[1]) / run + (across * upright[1]) / up);
    }
  const x0 = Math.min(...cornersX),
    y0 = Math.min(...cornersY);
  return [
    x0 / viewportWidth,
    y0 / viewportHeight,
    (Math.max(...cornersX) - x0) / viewportWidth,
    (Math.max(...cornersY) - y0) / viewportHeight,
  ];
}
// Whether a keydown is the search shortcut: Cmd on an Apple platform (isMac) and Ctrl elsewhere, alone, with the key
// that types f - whatever its place on the layout (Dvorak's f is the physical Y key; its physical F key types u and is
// not it). A key that types no Latin letter (a Hangul jamo, an input method's 'Process') counts by its place: the
// physical F key. Pure.
function searchKey(
  event: { key?: string; code?: string; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean; shiftKey?: boolean },
  isMac: boolean,
) {
  if (event.altKey || event.shiftKey || (isMac ? !event.metaKey || event.ctrlKey : !event.ctrlKey || event.metaKey))
    return false;
  const key = String(event.key || '');
  return /^\p{Script=Latin}$/u.test(key) ? key.toLowerCase() === 'f' : event.code === 'KeyF';
}

// Where a line piece stands (searchLines): along the line x0 to x1, across it y, with its font size and angle.
// One text item of a line being read (searchLines): its index among the page's items, the item, whether its matrix is
// upright (ok), where it starts along the line (x), how wide it is, where it stands across the line (y), its font size
// and the line's angle in whole degrees.
interface SearchRowItem {
  i: number;
  it: PdfTextItem;
  ok: boolean;
  x: number;
  w: number;
  y: number;
  size: number;
  ang: number;
  joint?: true; // the first ink of a row that goes on with the line before it (searchStacks)
  start?: number; // where the stack starts whose first ink this is
}
// A printed line (searchStacks): its items, of one put together from several rows where its text stands, and whether it
// is one of the rows left apart for a gap between them.
interface SearchPrinted {
  items: SearchRowItem[];
  text?: { y: number; size: number };
  torn?: true;
}
// Where a row's ink stands (searchStand): its text's size, baseline (y) and extent (from, to), and that of all of it
// (head: the leftmost up to the text, end, low, high), its least size, where the ink before its text ends (lead), the gap
// between its text and the ink off the baseline right behind it, where the row ends with such ink (behind: from end to x),
// its other gaps, the widest for each size of the largest letters before one, its first and last ink, the first one behind
// the text (tail), how many words of three letters or more it holds and whether a number of three digits, how many columns
// (searchColumns) its first and its last stretch of one size on one baseline show (opens, closes), and whether it was left
// apart from another row for a gap (torn).
interface SearchStand {
  ang: number;
  size: number;
  y: number;
  first: SearchRowItem;
  last: SearchRowItem;
  head: number;
  from: number;
  to: number;
  end: number;
  low: number;
  high: number;
  least: number;
  lead: number | null;
  behind: { item: SearchRowItem; end: number; size: number } | null;
  gaps: { gap: number; size: number }[];
  tail: SearchRowItem | null;
  words: number;
  hasDigits: boolean;
  opens: number;
  closes: number;
  torn?: true;
}
interface SearchPieceBox {
  x0: number;
  x1: number;
  y: number;
  size: number;
  ang: number;
}
// One piece of a line (searchLines): its folded text, the map back to its own text, the items it holds, its last
// character, whether its line is in one piece, whether it is of a printed line left in several for a gap (torn), whether
// it is the line's number in the margin, its geometry (null for text skewed past a slant, or mirrored) and that of each
// row it was put together from, with where its text starts in the line's own, where it was (searchStacks).
interface SearchLine {
  t: string;
  at: number[];
  parts: { i: number; from: number; joint?: true }[];
  end: string;
  plain: boolean;
  hang?: boolean;
  torn?: true;
  margin: boolean;
  box: SearchPieceBox | null;
  rows?: (SearchPieceBox & { from: number })[];
}
// A page's text as one flow (searchFlow): the flow, for each line where it starts, how many characters the trim cuts off
// its head and its trimmed length, and the lines' numbers in the flow's order.
interface SearchFlow {
  t: string;
  rows: { at: number; cut: number; n: number }[];
  order: number[];
}
// A page of the document as searchRead keeps it once read.
export interface SearchPage {
  items: PdfTextItem[];
  styles: Record<string, PdfTextStyle>;
  vt: number[];
  w: number;
  h: number;
  lines: SearchLine[];
  flow: SearchFlow;
  // Where each item's characters stand, read from the drawn glyphs (rules-glyphs.ts textEdges), and the same page
  // without them. A page the search reads has neither, and its boxes are estimated.
  edges?: (number[] | null)[];
  estimated?: SearchPage;
}
// One hit (searchPageHits): its page, where its first piece starts (line, a), its pieces as searchFind gives them and the
// boxes searchBoxes caches.
interface SearchHit {
  page: number;
  line: number;
  a: number;
  pieces: number[][];
  boxes: number[][] | null;
}
/** One search controls only its field, announcements, pages and scroller. */
interface SearchPane {
  root: HTMLElement;
  field: HTMLInputElement;
  count: HTMLElement;
  previous: HTMLButtonElement;
  next: HTMLButtonElement;
  status: HTMLElement;
  scroller: HTMLElement;
  pages: string;
  topPage: () => number;
}

/** A query and its hits in document order. The reference holds the previous hit or initial
 * reading page across refinements. Only pages near this pane carry boxes. */
interface PageSearch {
  pane: SearchPane;
  q: string;
  re: RegExp | null;
  doc: PdfDocument | null;
  hits: SearchHit[];
  cur: SearchHit | null;
  ref: { page: number; line: number; a: number };
  reading: PdfDocument | null;
  failed: Set<number>;
  composing: boolean;
  near: Set<number>;
  io: IntersectionObserver | null;
  boxes: HTMLElement[];
}

/** Keep all mutable navigation and indexing state local even for two views of the same build. */
function createPageSearch(pane: SearchPane): PageSearch {
  return {
    pane,
    q: '',
    re: null,
    doc: null,
    hits: [],
    cur: null,
    ref: { page: 1, line: 0, a: 0 },
    reading: null,
    failed: new Set(),
    composing: false,
    near: new Set(),
    io: null,
    boxes: [],
  };
}

/** Only the main field displaces neighbouring controls or borrows the phone's bottom bar. */
interface SearchState extends PageSearch {
  open: boolean;
  back: HTMLElement | null;
  away: boolean;
  side: boolean;
  ink: number;
}
const SEARCH: SearchState = {
  ...createPageSearch({
    root: $('#doc-search'),
    field: $('#search-q'),
    count: $('#search-count'),
    previous: $('#search-prev'),
    next: $('#search-next'),
    status: $('#search-sr'),
    scroller: $('#left'),
    pages: '.pg',
    topPage: () => topAnchor()?.page ?? 1,
  }),
  open: false,
  back: null,
  away: false,
  side: false,
  ink: 0,
};
const SEARCH_TEXT = new WeakMap<PdfDocument, (SearchPage | null)[]>();
/** Cache extracted text by PDF.js object. Closing a document releases its pages independently of other builds. */
function searchPages(doc: PdfDocument) {
  let pages = SEARCH_TEXT.get(doc);
  if (!pages) {
    pages = new Array<SearchPage | null>(doc.numPages).fill(null);
    SEARCH_TEXT.set(doc, pages);
  }
  return pages;
}
// The hits of a pattern on a read page, number pageNumber, in reading order.
function searchPageHits(page: SearchPage, pageNumber: number, pattern: RegExp | null) {
  return searchFind(page.flow, pattern).map((pieces): SearchHit => ({
    page: pageNumber,
    line: pieces[0][0],
    a: pieces[0][1],
    pieces,
    boxes: null,
  }));
}
// The width of text in a generic font family, in an arbitrary unit (a shared canvas, SEARCH_CONTEXT): searchBox()'s
// measure.
let SEARCH_CONTEXT: CanvasRenderingContext2D | null = null;
function searchMeasure(text: string, family: string) {
  const context = SEARCH_CONTEXT || (SEARCH_CONTEXT = document.createElement('canvas').getContext('2d'));
  if (!context) throw new Error('searchMeasure: no 2D canvas context');
  context.font = '100px ' + family;
  return context.measureText(text).width;
}
/** A line's own letters, as its map (at) and its items' places (from) count them: a space that searchLines put between two
 * items is one of them. Pure. */
function searchLetters({ items, lines }: Pick<SearchPage, 'items' | 'lines'>, line: number): string {
  return lines[line].parts.reduce((letters, part) => letters.padEnd(part.from) + items[part.i].str, '');
}
// The box of one piece of a hit - characters from to to of line `line`'s folded text - on a read page, as fractions [x,
// y, w, h]: the union of its run in each text item of the line. The folded run maps back to the line's own characters
// through the line's map, to the end of the last character's cluster - both letters of a ligature are the ligature's
// box. Where the item's character edges were read from its glyphs they place the piece; else a generic font's widths do.
function searchPieceBox(page: SearchPage, [line, from, to]: number[]) {
  const textLine = page.lines[line];
  let endUnit = to;
  while (endUnit < textLine.at.length - 1 && textLine.at[endUnit] <= textLine.at[to - 1]) endUnit++;
  const rawFrom = textLine.at[from],
    rawTo = textLine.at[endUnit];
  let x0 = Infinity,
    y0 = Infinity,
    x1 = -Infinity,
    y1 = -Infinity;
  // A line may have thousands of parts, and be asked for as many pieces: the walk starts at the last part that is not
  // behind the piece's first letter.
  const { parts } = textLine;
  let first = 0;
  for (let past = parts.length; past - first > 1;) {
    const middle = (first + past) >> 1;
    if (parts[middle].from <= rawFrom) first = middle;
    else past = middle;
  }
  for (let place = first; place < parts.length && parts[place].from < rawTo; place++) {
    const part = parts[place],
      item = page.items[part.i],
      start = Math.max(rawFrom, part.from) - part.from,
      end = Math.min(rawTo, part.from + item.str.length) - part.from;
    if (end <= start) continue;
    const edges = page.edges?.[part.i];
    // searchBox measures text from the item's start, so a text's length names the edge it ends at.
    const measure = edges ? (text: string) => edges[text.length] : searchMeasure;
    const box = searchBox(item, page.styles[item.fontName] || {}, page.vt, page.w, page.h, start, end, measure);
    x0 = Math.min(x0, box[0]);
    y0 = Math.min(y0, box[1]);
    x1 = Math.max(x1, box[0] + box[2]);
    y1 = Math.max(y1, box[1] + box[3]);
  }
  return x1 >= x0 ? [x0, y0, x1 - x0, y1 - y0] : [0, 0, 0, 0];
}
/** A hit's boxes on its page, one for each line it lies on. A hit is of the searched document, so none without one. */
function searchBoxes(search: PageSearch, hit: SearchHit): number[][] {
  if (hit.boxes) return hit.boxes;
  const doc = search.doc;
  if (!doc) return [];
  // A hit is found on a read page and a read page stays read, so the page is there; the type does not say so.
  const page = searchPages(doc)[hit.page - 1];
  if (!page) return [];
  return (hit.boxes = hit.pieces.map((piece) => searchPieceBox(page, piece)));
}
/** Where page pageNumber's hits begin in hits, which stand in document order: the index of the first hit on that page or
 * after it. A common letter has a hundred thousand hits in a long document, so they are not walked for every page. Pure. */
function firstHitOf(hits: readonly SearchHit[], pageNumber: number) {
  let from = 0,
    to = hits.length;
  while (from < to) {
    const middle = (from + to) >> 1;
    if (hits[middle].page < pageNumber) from = middle + 1;
    else to = middle;
  }
  return from;
}
/** Draws a page's hit boxes (the current hit's marked, every one of them), or removes them when the page is not near the
 * view or has none. */
function searchDrawPage(search: PageSearch, pageNumber: number) {
  const pageBox = search.boxes[pageNumber - 1];
  if (!pageBox) return;
  pageBox.querySelectorAll('.search-hit').forEach((element) => element.remove());
  if (!search.near.has(pageNumber)) return;
  for (let index = firstHitOf(search.hits, pageNumber); search.hits[index]?.page === pageNumber; index++) {
    const hit = search.hits[index];
    for (const box of searchBoxes(search, hit)) {
      const hitBox = document.createElement('div');
      hitBox.className = 'search-hit' + (hit === search.cur ? ' cur' : '');
      Object.assign(hitBox.style, {
        left: box[0] * 100 + '%',
        top: box[1] * 100 + '%',
        width: box[2] * 100 + '%',
        height: box[3] * 100 + '%',
      });
      pageBox.appendChild(hitBox);
    }
  }
}
/** Follows which pages are near the view (within one view height) while there is a query: only those carry hit boxes,
 * drawn as they come near and removed as they leave, so a common letter in a long document does not fill the page list
 * with boxes. */
function searchWatch(search: PageSearch) {
  if (search.io) return;
  const { scroller, pages } = search.pane;
  search.boxes = findAll(scroller, pages, HTMLElement);
  if (!window.IntersectionObserver) return;
  const io = (search.io = new IntersectionObserver(
    (entries) => {
      if (search.io !== io) return;
      for (const en of entries) {
        const pageNumber = Number(en.target instanceof HTMLElement ? en.target.dataset.page : undefined);
        if (en.isIntersecting) search.near.add(pageNumber);
        else search.near.delete(pageNumber);
        searchDrawPage(search, pageNumber);
      }
    },
    { root: scroller, rootMargin: '100% 0px' },
  ));
  search.boxes.forEach((pageBox) => io.observe(pageBox));
}
/** Stops following the pages and removes every hit box: the next query follows the pages that are on screen then. */
function searchUnwatch(search: PageSearch) {
  if (search.io) search.io.disconnect();
  search.io = null;
  search.near.clear();
  search.boxes = [];
  search.pane.scroller.querySelectorAll('.search-hit').forEach((element) => element.remove());
}
/** Whether the count is not final yet: the PDF is still opening (another document or build on its way), or pages of the
 * searched document are still to be read. A page whose text could not be read for this query is not waited for. */
function searchBusy(search: PageSearch) {
  return (
    !!search.q &&
    (!search.doc ||
      searchPages(search.doc).some((page: SearchPage | null, index: number) => !page && !search.failed.has(index + 1)))
  );
}
/** How many pages of the searched document could not be read for this query: they are left out of the count, and said
 * with it. */
function searchUnread(search: PageSearch) {
  return search.q && search.doc
    ? searchPages(search.doc).filter((page: SearchPage | null, index: number) => !page && search.failed.has(index + 1))
        .length
    : 0;
}
/** The part of the PDF area nothing covers, above the phone's search rows while they are up. */
function searchArea(search: PageSearch) {
  const scroller = search.pane.scroller,
    frame = scroller.getBoundingClientRect(),
    area =
      search === SEARCH
        ? popoverFreeArea()
        : {
            top: frame.top,
            left: frame.left,
            bottom: frame.top + scroller.clientHeight,
            right: frame.left + scroller.clientWidth,
          },
    navigationBar = $('#doc-search');
  if (BAND === LAYOUT_BAND.PHONE && SEARCH.open && navigationBar.getClientRects().length)
    area.bottom = Math.min(area.bottom, navigationBar.getBoundingClientRect().top);
  return area;
}
/** Scrolls a hit into the free part of the PDF area unless every line of it already is there, with 8px to spare: its
 * first line 30% down the area, as [보기] puts a mark, or higher so that its last line still shows when it runs over
 * lines; a hit taller than the area shows its first line at the area's top. Sideways only when a zoomed page has its
 * start off to a side. Its page counts as near the view from here on. A hit shown as the PDF's text is read can land on
 * a jump's way: the jump is over, and the hit is the place the pages settle on, for a glide stopped by a write goes on
 * a frame or two and would take it under the bar. */
function searchReveal(search: PageSearch, hit: SearchHit) {
  const shift = searchShift(search, hit),
    pdfArea = search.pane.scroller;
  if (!shift) return;
  if (search === SEARCH && (shift.by || shift.aside))
    endJumpForScroll(() => {
      const shiftNow = searchShift(search, hit);
      return shiftNow ? pdfArea.scrollTop + shiftNow.by : null;
    });
  if (shift.by) pdfArea.scrollTop += shift.by;
  if (shift.aside) pdfArea.scrollLeft += shift.aside;
  // In view now: its boxes are drawn at once, ahead of the observer.
  search.near.add(hit.page);
}
/** How far the PDF area has to scroll to show a hit as searchReveal does, down and across, 0 where it shows; null
 * without its page. */
function searchShift(search: PageSearch, hit: SearchHit) {
  const pageBox = search.boxes[hit.page - 1];
  if (!pageBox) return null;
  const boxes = searchBoxes(search, hit),
    area = searchArea(search);
  const rect = pageBox.getBoundingClientRect(),
    x = rect.left + pageBox.clientLeft,
    y = rect.top + pageBox.clientTop,
    width = pageBox.clientWidth,
    height = pageBox.clientHeight;
  const top = y + Math.min(...boxes.map((box) => box[1])) * height,
    bottom = y + Math.max(...boxes.map((box) => box[1] + box[3])) * height,
    left = x + boxes[0][0] * width,
    right = left + boxes[0][2] * width;
  const want =
    bottom - top > area.bottom - area.top - 16
      ? area.top + 8
      : Math.min(area.top + (area.bottom - area.top) * 0.3, area.bottom - 8 - (bottom - top));
  return {
    by: top < area.top + 8 || bottom > area.bottom - 8 ? top - want : 0,
    aside: left < area.left + 8 || right > area.right - 8 ? (left + right) / 2 - (area.left + area.right) / 2 : 0,
  };
}
/** Picks the current hit when there is none: the first at or after the reference, once every page between the two has
 * been read (or could not be); the first of all once the pages from the reference on hold none. */
function searchPick(search: PageSearch) {
  const doc = search.doc;
  if (search.cur || !search.hits.length || !doc) return;
  const reference = search.ref,
    pages = searchPages(doc);
  const candidate = search.hits.find(
    (hit) =>
      hit.page > reference.page ||
      (hit.page === reference.page &&
        (hit.line > reference.line || (hit.line === reference.line && hit.a >= reference.a))),
  );
  for (let pageNumber = reference.page; pageNumber <= (candidate ? candidate.page - 1 : pages.length); pageNumber++)
    if (!pages[pageNumber - 1] && !search.failed.has(pageNumber)) return;
  search.cur = candidate || search.hits[0];
  searchReveal(search, search.cur);
}
/** Draws the search's state: its count (searchCount) and the hit boxes of the pages near the view. */
function searchPaint(search: PageSearch) {
  search.near.forEach((number) => searchDrawPage(search, number));
  searchCount(search);
}
/** Draws what one step of the search changed: its count, page pageNumber's boxes and, when the current hit is no longer
 * before, the boxes of the pages it left and came to. The boxes of the other pages near the view stay. */
function searchPaintPage(search: PageSearch, pageNumber: number, before: SearchHit | null) {
  const changed = new Set([pageNumber]);
  if (search.cur !== before) for (const hit of [before, search.cur]) if (hit) changed.add(hit.page);
  changed.forEach((number) => searchDrawPage(search, number));
  searchCount(search);
}
/** Writes the count ('n/m'; with '…' while pages are still to be read, and with how many pages could not be read once
 * they have been tried; nothing without a query), the arrows and - once the count is final and no input method is
 * composing - the announcement for a screen reader. */
function searchCount(search: PageSearch) {
  const { pane } = search;
  const count = search.hits.length,
    position = search.cur ? search.hits.indexOf(search.cur) + 1 : 0,
    busy = searchBusy(search),
    lost = busy ? 0 : searchUnread(search);
  const miss = lost ? ' · ' + translateTemplate('못 읽은 쪽 {n}', { n: lost }) : '';
  pane.count.textContent = search.q ? position + '/' + count + (busy ? '…' : miss) : '';
  pane.previous.disabled = pane.next.disabled = !count;
  if (search === SEARCH) searchCover();
  if (busy || search.composing) return;
  const status = pane.status;
  const say = !search.q
    ? ''
    : (count
        ? translateTemplate('{m}개 중 {n}번째 · {page}쪽', {
            n: position,
            m: count,
            page: search.cur ? search.cur.page : 0,
          })
        : translate('결과 없음')) + miss;
  if (status.textContent !== say) status.textContent = say;
}
// A page's text in PDF document doc: its items (their letters as placedLetters reads them) and styles, and the page's viewport at scale 1. The one place a page's
// text is read - the search reads every page through it, and a selection made with no network the page it was drawn
// on (offline/flow.ts offlineQuote). Rejects as PDF.js does when the page cannot be read.
async function pageText(
  doc: PdfDocument,
  pageNumber: number,
): Promise<{ items: PdfTextItem[]; styles: Record<string, PdfTextStyle>; vp: PdfViewport }> {
  const page = await doc.getPage(pageNumber),
    textContent = await page.getTextContent(),
    viewport = page.getViewport({ scale: 1 });
  // Marked content, which has no text of its own, stands among the items too.
  const items = textContent.items.map((item) =>
    typeof item.str === 'string' ? { ...item, str: placedLetters(item.str) } : item,
  );
  return { items, styles: textContent.styles, vp: viewport };
}
// The most text a page may hold for a drag to follow it. Reading a page and each step of a drag over it cost by the
// text item, and a page of this many still answers a step well within a frame.
const PASSAGE_LIMIT = Object.freeze({ ITEMS: 8192, LETTERS: 65536 });
// Read-only measurement shared by quote recovery and interactive search.
async function readTextPage(doc: PdfDocument, number: number, bounded = false): Promise<SearchPage> {
  const { items, styles, vp: viewport } = await pageText(doc, number);
  // Dragging can happen on every page, including plots made of thousands of labels.
  // Bound the work before grouping columns. Explicit full-text search stays exhaustive.
  if (
    bounded &&
    (items.length > PASSAGE_LIMIT.ITEMS ||
      items.reduce((count, item) => count + item.str.length, 0) > PASSAGE_LIMIT.LETTERS)
  )
    throw new RangeError('Too many text items to select');
  const lines = searchLines(items);
  return {
    items,
    styles,
    vt: viewport.transform,
    w: viewport.width,
    h: viewport.height,
    lines,
    flow: searchFlow(lines),
  };
}
/** Reads the text of the searched document's unread pages, from the reference page on and then round to the pages
 * before it, one page at a time and never while a page is being drawn; each page read adds its hits. Stops when the
 * query is cleared or another document is searched. A page whose text cannot be read is left unread and not tried again
 * for this query (the next query tries it again); the pages after it are still read. */
async function searchRead(search: PageSearch) {
  const doc = search.doc;
  if (!doc || search.reading === doc) return;
  search.reading = doc;
  const pages = searchPages(doc),
    pageCount = pages.length;
  try {
    for (;;) {
      const from = Math.min(pageCount, Math.max(1, search.ref.page));
      let pageNumber = 0;
      for (let k = 0; k < pageCount && !pageNumber; k++) {
        const candidate = ((from - 1 + k) % pageCount) + 1;
        if (!pages[candidate - 1] && !search.failed.has(candidate)) pageNumber = candidate;
      }
      if (!pageNumber) return;
      while (search === SEARCH && (VECTOR_PDF.pumping || VECTOR_PDF.cur)) {
        await new Promise((resolve) => setTimeout(resolve, 60));
        if (search.doc !== doc || !search.q) return;
      }
      try {
        pages[pageNumber - 1] = await readTextPage(doc, pageNumber);
      } catch (error) {
        if (search === SEARCH && VECTOR_PDF.doc !== doc) return;
        if (search.doc === doc) search.failed.add(pageNumber);
      }
      if (search.doc !== doc || !search.q) return;
      const read = pages[pageNumber - 1],
        more = read ? searchPageHits(read, pageNumber, search.re) : [],
        before = search.cur;
      search.hits.splice(firstHitOf(search.hits, pageNumber), 0, ...more);
      searchPick(search);
      searchPaintPage(search, pageNumber, before);
    }
  } finally {
    if (search.reading === doc) search.reading = null;
    if (search.doc === doc) searchCount(search);
  }
}
// A Hangul jamo standing alone - what an input method shows between the first key of a syllable and its vowel.
const SEARCH_JAMO = /[\u1100-\u11FF\u3131-\u318E\uA960-\uA97F\uD7B0-\uD7FF]/;
/** Read the query against the PDF currently drawn in the main pane. */
function searchRun() {
  runPageSearch(SEARCH, VECTOR_PDF.doc);
}
/** Runs the field's query on the PDF on screen: the hits of the pages already read at once, the rest as searchRead
 * reads them. While an input method composes, a jamo standing alone before the caret is not part of the query yet (the
 * syllable has only begun). The current hit is looked for from the hit that was last current - through queries that
 * had none - and from the page on screen when the search starts from an empty field or on another document. No query,
 * or no PDF: no hits. */
function runPageSearch(search: PageSearch, doc: PdfDocument | null) {
  const { field, root } = search.pane;
  let value = field.value;
  if (search.composing) {
    const caret = field.selectionStart || 0;
    if (caret > 0 && SEARCH_JAMO.test(value[caret - 1])) value = value.slice(0, caret - 1) + value.slice(caret);
  }
  const query = searchFold(value).t.trim();
  if (query === search.q && doc === search.doc) return;
  if (search.cur && doc === search.doc) search.ref = { page: search.cur.page, line: search.cur.line, a: search.cur.a };
  else if (query && (doc !== search.doc || !search.q)) {
    search.ref = { page: search.pane.topPage(), line: 0, a: 0 };
  }
  search.q = query;
  search.re = searchPattern(query);
  search.doc = doc;
  search.cur = null;
  search.hits = [];
  search.failed.clear();
  root.classList.toggle('has-q', !!query);
  // With a query the overlay panel's width is kept clear of the page (responsive.css), as while composing: re-fit
  // before a hit is shown.
  const body = document.body;
  if (search === SEARCH && body.classList.contains('searching') !== !!query) {
    body.classList.toggle('searching', !!query);
    if (query && MID_OVERLAY && SIDE_OPEN) relayout();
  }
  if (!query || !doc) {
    searchUnwatch(search);
    searchPaint(search);
    return;
  }
  searchPages(doc).forEach((page: SearchPage | null, index: number) => {
    if (page) search.hits.push(...searchPageHits(page, index + 1, search.re));
  });
  searchWatch(search);
  searchPick(search);
  searchPaint(search);
  void searchRead(search);
}
/** Goes to the next (direction 1) or previous (direction -1) hit, wrapping, and shows it. */
function searchGo(direction: 1 | -1, search: PageSearch = SEARCH) {
  const count = search.hits.length;
  if (!count) return;
  const before = search.cur;
  search.cur = search.hits[searchStep(before ? search.hits.indexOf(before) : -1, count, direction)];
  searchReveal(search, search.cur);
  searchPaintPage(search, search.cur.page, before);
}

// The field's place for the layout now (docs/handbook/viewer.md §본문 검색): on the phone it is the dock; elsewhere its
// width is what the bar leaves beside its neighbours at their full width (searchWidth) - inline, or the magnifier alone
// - and --search-cap is how far the opened field may reach to the left inside the bar. A neighbour that may shrink (the
// paper's name) counts at its whole width, laid out for the moment unshrunk (as docFit counts it): counted as the bar
// has squeezed it, it would leave the field more room, and the field taking it would squeeze it further.
function searchFit() {
  const searchRoot = $('#doc-search'),
    navigationBar = searchRoot.parentElement ?? $('#doc-nav');
  if (BAND === LAYOUT_BAND.PHONE) {
    searchRoot.dataset.mode = 'dock';
    searchRoot.style.width = '';
    searchInk();
    searchCover();
    return;
  }
  if (searchRoot.hidden || !navigationBar.getClientRects().length) {
    searchCover();
    return;
  }
  const barStyle = getComputedStyle(navigationBar),
    root = getComputedStyle(searchRoot),
    px = (value: string) => parseFloat(value) || 0;
  let used = 0,
    counted = 0;
  for (const neighbour of findAll(navigationBar, ':scope > *', HTMLElement)) {
    if (neighbour === searchRoot || !neighbour.getClientRects().length) continue;
    const neighbourStyle = getComputedStyle(neighbour);
    let width = neighbour.getBoundingClientRect().width;
    // A section title can be arbitrarily long. Reserve a readable excerpt before allocating the field.
    if (neighbour.id === 'section-current') width = Math.min(neighbour.scrollWidth, 120);
    else if (neighbour.id === 'doc-links') width = Math.max(width, neighbour.scrollWidth);
    else if (neighbour.id === 'paper-identity') {
      neighbour.style.flex = 'none';
      width = neighbour.getBoundingClientRect().width;
      neighbour.style.flex = '';
    }
    used +=
      width +
      // The short row's page button owns the flexible space before the tools.
      (neighbour.id === 'bar1' || neighbour.id === 'nav-page' ? 0 : px(neighbourStyle.marginLeft)) +
      (neighbour.id === 'view-switch' ? 0 : px(neighbourStyle.marginRight));
    counted++;
  }
  const left = navigationBar.getBoundingClientRect().left + px(barStyle.paddingLeft),
    room =
      navigationBar.clientWidth -
      px(barStyle.paddingLeft) -
      px(barStyle.paddingRight) -
      used -
      px(barStyle.columnGap) * counted;
  const width = searchWidth(room, px(root.getPropertyValue('--search-w')), px(root.getPropertyValue('--search-min')));
  searchRoot.dataset.mode = width ? 'inline' : 'icon';
  searchRoot.style.width = width ? width + 'px' : '';
  searchRoot.style.setProperty('--search-cap', Math.max(0, searchRoot.getBoundingClientRect().right - left) + 'px');
  searchInk();
  searchCover();
}
// While the opened field lies over the bar, every neighbour its box meets - or comes within the bar's gap of - is taken
// off the bar whole (.search-covered: not drawn, no press, no focus; it keeps its place, so closing puts it back as it
// was), and the field takes their place: --search-span widens it to the left, from where it ends to one bar gap after
// the last neighbour left on its left (the bar's content edge when none is), so no blank run is left where they stood.
// The status line is never taken off (the short band holds it in this row): it moves to stand right after what is left
// on the left (.search-kept, flex order) and gives way to the field last (below) - it keeps its icon, its action and,
// as long as anything else can yield, its words: drawn, pressable, spoken. The natural box is measured first and the
// span set in the same task, so the field is drawn at its full span in the frame it opens and its text does not move
// after. Nothing is covered on the phone (it has no bar) or while the field is closed. A neighbour's right end is its
// box's, less what a negative right margin lets it reach into the bar's gap (the document row reaches 2px past its room
// so its links' focus rings stand clear of their words; frame.css): the field keeps one gap from the row's room.
function searchCover() {
  const searchRoot = $('#doc-search'),
    navigationBar = searchRoot.parentElement ?? $('#doc-nav'),
    box = $('#search-box'),
    neighbours = findAll(navigationBar, ':scope > *', HTMLElement).filter((neighbour) => neighbour !== searchRoot);
  const right = (neighbour: HTMLElement) =>
    neighbour.getBoundingClientRect().right + Math.min(0, parseFloat(getComputedStyle(neighbour).marginRight) || 0);
  // The natural box first: the span is worked out from it.
  if (searchRoot.style.getPropertyValue('--search-span')) searchRoot.style.removeProperty('--search-span');
  searchRoot.classList.remove('search-squeezed');
  // A rotation may have moved the field since the previous cover pass.
  for (const neighbour of findAll(document, '.search-covered,.search-left,.search-kept,.search-tight', HTMLElement)) {
    neighbour.classList.remove('search-covered', 'search-left', 'search-kept', 'search-tight');
    if (neighbour.style.maxWidth) neighbour.style.maxWidth = '';
  }
  const openBox =
    SEARCH.open && !searchRoot.hidden && BAND !== LAYOUT_BAND.PHONE && box.getClientRects().length
      ? box.getBoundingClientRect()
      : null;
  // Closed: nothing is measured.
  if (!openBox) return;
  const barStyle = getComputedStyle(navigationBar),
    gap = parseFloat(barStyle.columnGap) || 0,
    keep: HTMLElement[] = [],
    off: HTMLElement[] = [],
    left: HTMLElement[] = [];
  // Each neighbour before the search in the bar is left in place (it ends a gap short of the field), kept (the status
  // line) or taken off - also one the bar has squeezed to no width (a long status line at rest does that to the
  // document links), which would come back under the field as soon as the status is shortened.
  for (const neighbour of neighbours) {
    if (
      !neighbour.getClientRects().length ||
      !(neighbour.compareDocumentPosition(searchRoot) & Node.DOCUMENT_POSITION_FOLLOWING)
    )
      continue;
    const rect = neighbour.getBoundingClientRect();
    if (rect.width && right(neighbour) <= openBox.left - gap) left.push(neighbour);
    else if (rect.width || !(rect.left >= openBox.right))
      (neighbour.matches('[role=status],[aria-live]') || neighbour.querySelector('[role=status],[aria-live]')
        ? keep
        : off
      ).push(neighbour);
  }
  if (!off.length && !keep.length) return;
  off.forEach((neighbour) => neighbour.classList.add('search-covered'));
  left.forEach((neighbour) => neighbour.classList.add('search-left'));
  keep.forEach((neighbour) => neighbour.classList.add('search-kept'));
  const edge = () =>
    [...left, ...keep].reduce(
      (edgeReached, neighbour) => Math.max(edgeReached, right(neighbour) + gap),
      navigationBar.getBoundingClientRect().left + navigationBar.clientLeft + (parseFloat(barStyle.paddingLeft) || 0),
    );
  // Covering just the trailing tools must not turn the flexible space before them into input width.
  if (!keep.length && off[0]?.id === 'bar1') return;
  let span = searchRoot.getBoundingClientRect().right - edge();
  if (!keep.length) {
    searchRoot.style.setProperty('--search-span', Math.max(openBox.width, span) + 'px');
    return;
  }
  // The status line's words are what it says; as the row narrows they give way last. First the field shrinks, down to
  // its least width (the open box's min-content: the query keeps --search-q-min); then the neighbours left of the
  // status are taken off, the nearest first, all but the row's first (the outline toggle); then the status's dismiss
  // button goes (it can be dismissed once the search is closed); only then do its words shorten to an ellipsis.
  const status = keep[keep.length - 1];
  searchRoot.style.setProperty('--search-span', '0px');
  // min-width:min-content holds it there.
  const least = box.getBoundingClientRect().width;
  // The first (the outline toggle) stays.
  while (span < least && left.length > 1) {
    const nearest = left.pop();
    if (!nearest) break;
    nearest.classList.replace('search-left', 'search-covered');
    span = searchRoot.getBoundingClientRect().right - edge();
  }
  if (span < least) {
    status.classList.add('search-tight');
    span = searchRoot.getBoundingClientRect().right - edge();
  }
  if (span < least) {
    // floor: its icon and actions.
    const statusText = status.querySelector('.st-tx'),
      floor = Math.ceil(
        status.getBoundingClientRect().width - (statusText ? statusText.getBoundingClientRect().width : 0),
      );
    // Shortened again while the field still lacks room: a status wider than the bar at rest pushes the search to the
    // right, and each shortening brings it back left by as much.
    for (let attempt = 0; attempt < 4 && span < least; attempt++) {
      const width = status.getBoundingClientRect().width;
      if (width <= floor + 0.5) break;
      status.style.maxWidth = Math.max(floor, Math.floor(width - (least - span))) + 'px';
      span = searchRoot.getBoundingClientRect().right - edge();
    }
  }
  // (The field's right end is measured again each time: a status line wider than the bar at rest pushes the search to
  // the right until it is shortened.) Last, when even the status's icon and actions leave the field less than its least
  // width, the field goes under it (.search-squeezed: its query shorter than --search-q-min) rather than over the
  // status: nothing overlaps.
  searchRoot.classList.toggle('search-squeezed', span < least);
  searchRoot.style.setProperty('--search-span', (span < least ? span : Math.max(least, span)) + 'px');
}
// The field's text on the row's ink reference (docs/handbook/viewer.md §글자 가운데): its neighbours' labels are
// trimmed to their cap height (text-box: trim-both cap alphabetic) and centred, which an <input> cannot be - trimming
// does not reach its text. So the field holds that reference itself: #search-ref-row is a trimmed line at the row
// labels' size and #search-ref-own one at the field's own size, both centred in the field as a label would be.
// --search-ink moves the input, as a transform, from where its line box puts its baseline (#search-probe: the input's
// line laid out as an element, its baseline marked):
// - text of the labels' size (a mouse: 12px): onto the baseline a trimmed label is painted on - its layout baseline
//   rounded to a whole pixel - by whole pixels, so field and labels are painted alike, pixel for pixel;
// - text of another size (touch: 16px beside 12px labels): to where its cap height's centre is the row line's, exactly,
//   in layout; painting snaps the text and the labels to device pixels each in its own way, so their inks agree within
//   one device pixel (a fraction of a pixel in a transform does not blur text: it is drawn on the device grid).
// Without text-box-trim there is no reference and the text stays on its line box. Measured with every fit of the field,
// when it is disclosed and when a font arrives.
function searchInk() {
  const field = $('#search-q'),
    row = $('#search-ref-row'),
    own = $('#search-ref-own'),
    probe = $('#search-probe');
  if (!field.getClientRects().length || !row.getClientRects().length || !probe.getClientRects().length) return;
  let ink = 0;
  if (window.CSS && CSS.supports('text-box-trim', 'trim-both')) {
    const rowRect = row.getBoundingClientRect(),
      ownRect = own.getBoundingClientRect();
    const base =
        findElement(probe, ':scope > *', Element).getBoundingClientRect().bottom - probe.getBoundingClientRect().top,
      stands = field.getBoundingClientRect().top - SEARCH.ink + base;
    ink =
      getComputedStyle(row).fontSize === getComputedStyle(own).fontSize
        ? Math.round(rowRect.bottom) - Math.round(stands)
        : Math.round(((rowRect.top + rowRect.bottom) / 2 + ownRect.height / 2 - stands) * 1000) / 1000;
  }
  if (ink !== SEARCH.ink) {
    SEARCH.ink = ink;
    field.style.setProperty('--search-ink', ink + 'px');
  }
}
// Whether the search is offered: not in the changes view (its PDF is a comparison, not the manuscript) and not while
// the PDF on screen cannot be read (PNG fallback, or not open yet). Hides the field and the navigation sheet's row
// otherwise, and a search that was open ends.
function searchOffer() {
  const off = document.body.classList.contains('revision-open') || !VECTOR_PDF.doc;
  if (off) searchClose(false);
  $('#doc-search').hidden = off;
  $('#ns-search').hidden = off;
  searchFit();
  if (!off) searchRun();
}
// Discloses the field (the dock on the phone, where an open sheet folds away for it; the opened box elsewhere) without
// moving the focus.
function searchShow() {
  if (SEARCH.open) return;
  SEARCH.open = true;
  document.body.classList.add('search-open');
  $('#search-open').setAttribute('aria-expanded', 'true');
  if (BAND === LAYOUT_BAND.PHONE) {
    $('#search-close').before($('#status-dock'));
    SEARCH.side = SIDE_OPEN;
    if (SIDE_OPEN) setSide(false);
  }
  // The box is laid out only now where it was folded: it is measured here.
  searchInk();
  searchCover();
}
// Remembers what had the focus as the field is entered from outside it: that element, or nothing when that is the page,
// the magnifier (which leads here) or a control of a sheet that closes for the search. Moving inside the field changes
// nothing.
function searchFrom(previous: Element | null) {
  if (previous && $('#search-box').contains(previous)) return;
  SEARCH.back =
    previous instanceof HTMLElement &&
    previous !== document.body &&
    (previous !== $('#search-open') || BAND === LAYOUT_BAND.PHONE) &&
    !previous.closest('dialog')
      ? previous
      : null;
}
// The shortcut, the magnifier and the navigation sheet's row: discloses the field and puts the focus in it with its
// text selected, remembering what had the focus. The short band hides its top row while a panel field is typed in
// (body.typing, layout/flow.ts): the row comes back for the field - the focus then leaves the panel field, so the class
// would go anyway. Returns false, the search left as it was, when the field does not take the focus: it is not offered
// (the changes view, no PDF), or its row is out of the layout for another reason - the shortcut is then the browser's,
// and the search is never left open without the focus in its field.
function searchOpen() {
  const searchRoot = $('#doc-search'),
    field = $('#search-q'),
    was = SEARCH.open,
    from = document.activeElement;
  if (searchRoot.hidden) return false;
  searchShow();
  if (!field.getClientRects().length && BAND === LAYOUT_BAND.SHORT) document.body.classList.remove('typing');
  field.focus({ preventScroll: true });
  if (document.activeElement !== field) {
    if (!was) searchHide();
    return false;
  }
  searchFrom(from);
  field.select();
  return true;
}
/** Fold the main field and restore the phone sheet it replaced, except when a press or focus
 * moves to a split control. Restoring the sheet then would cover the control before its click. */
function searchHide(destination: Element | null = null) {
  if (!SEARCH.open) return;
  SEARCH.open = false;
  SEARCH.back = null;
  document.body.classList.remove('search-open');
  if (BAND === LAYOUT_BAND.PHONE) $('#btn-side').before($('#status-dock'));
  $('#search-open').setAttribute('aria-expanded', 'false');
  if (SEARCH.side) {
    SEARCH.side = false;
    const splitControl = destination?.closest('#split-head, #split-search, .split-divider');
    if (BAND === LAYOUT_BAND.PHONE && !SIDE_OPEN && !splitControl) {
      if ($('#list').hidden) showComposerPanel();
      else setSide(true);
    }
  }
  searchInk();
  searchCover();
}
// Whether an element is on screen to take the focus: in the document, laid out, and not hidden by visibility - an
// element hidden that way keeps its boxes.
function searchShown(element: HTMLElement) {
  return (
    document.contains(element) &&
    element.getClientRects().length > 0 &&
    getComputedStyle(element).visibility !== 'hidden'
  );
}
// Brings what the search was opened from back into view when it went out of it meanwhile: the note popover's selection
// box, scrolled back to where [보기] puts a mark while the note itself waits at the edge, or the composer's field in its
// panel.
function searchBringBack(to: HTMLElement) {
  // the box the note popover stands by, read only when the popover holds `to`
  const popoverBox = $('#sel-pop').contains(to) ? pageSelection().popoverBox() : null;
  if (popoverBox) {
    const boxRect = popoverBox.getBoundingClientRect(),
      area = popoverFreeArea(),
      pdfArea = $('#left');
    const off = boxRect.top < area.top + 8 || boxRect.bottom > area.bottom - 8,
      aside = boxRect.left < area.left + 8 || boxRect.right > area.right - 8;
    if (off || aside) endJumpForScroll();
    if (off) pdfArea.scrollTop += boxRect.top - (area.top + (area.bottom - area.top) * 0.3);
    if (aside) pdfArea.scrollLeft += (boxRect.left + boxRect.right) / 2 - (area.left + area.right) / 2;
    pageSelection().placePopover();
  } else if ($('#composer').contains(to)) to.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
// Esc, [검색 닫기] and leaving the manuscript: the query and its hits go and the field folds away. back moves the focus
// out of the closed field: to what had it before the field was entered if that is still on screen - the note popover or
// the composer is brought back into view for it - else to the PDF's scroller; with nothing remembered, to the control
// that leads to the search (the magnifier, the phone's position button) and without one to the PDF's scroller. The
// focus is never left in the closed field.
function searchClose(back: boolean) {
  const searchRoot = $('#doc-search'),
    field = $('#search-q'),
    had = searchRoot.contains(document.activeElement),
    to = SEARCH.back,
    was = SEARCH.open;
  field.value = '';
  searchRun();
  if (!was) return;
  // Clearing disables the arrows: one that had the focus loses it there, and the field folds at once.
  searchHide();
  if (!back || !had) return;
  if (to && (to.closest('#sel-pop') || (!searchShown(to) && to.closest('#composer')))) searchBringBack(to);
  const next = to
    ? searchShown(to)
      ? to
      : null
    : BAND === LAYOUT_BAND.PHONE
      ? $('#btn-pos')
      : searchRoot.dataset.mode === 'icon'
        ? $('#search-open')
        : null;
  if (next) next.focus({ preventScroll: true });
  // A control that would not take the focus leaves it on the page, never in the field.
  if (!next || document.activeElement !== next) searchToPage();
}
// Another build is on screen (openVectorDocument): the query, its hits and the reading of the old text end; the field
// stays open while it has the focus, else it folds away with the bar whole again.
function searchClear() {
  $('#search-q').value = '';
  searchRun();
  if (SEARCH.open && !$('#doc-search').contains(document.activeElement)) searchHide();
}
// Another document is being opened (switchDoc, by any route): the search ends at once - query, hits and the open field,
// the bar whole again in this frame - and a focus that was in the field goes back as Esc gives it.
function searchLeave() {
  searchClose(true);
}
/** Let the input method finish before announcing results or treating Enter and Escape as commands.
 * The pane may need to load its PDF on demand, so it supplies the action for a changed field. */
function listenToPageSearch(search: PageSearch, run: () => void, close: () => void) {
  const { field, root } = search.pane;
  field.addEventListener('input', run);
  field.addEventListener('compositionstart', () => {
    search.composing = true;
  });
  field.addEventListener('compositionend', () => {
    search.composing = false;
    run();
    searchPaint(search);
  });
  root.addEventListener('keydown', (event: KeyboardEvent) => {
    if (imeKey(event)) return;
    if (event.key === 'Escape') {
      if (search === SEARCH && !SEARCH.open && !search.q) return;
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === 'Enter' && event.target === field) {
      event.preventDefault();
      event.stopPropagation();
      searchGo(event.shiftKey ? -1 : 1, search);
    }
  });
}
listenToPageSearch(SEARCH, searchRun, () => searchClose(true));
// Entering the field (a click or a Tab into it) discloses it and remembers what had the focus - not when the window
// comes back with the focus still in it. It folds away again when the focus leaves the search with nothing typed.
$('#search-box').addEventListener('focusin', (event: FocusEvent) => {
  if (SEARCH.away) {
    SEARCH.away = false;
    return;
  }
  const from = event.relatedTarget instanceof Element ? event.relatedTarget : null;
  if (!(from && $('#search-box').contains(from))) searchFrom(from);
  if (event.target === $('#search-q')) searchShow();
});
$('#doc-search').addEventListener('focusout', (event: FocusEvent) => {
  const to = event.relatedTarget instanceof Element ? event.relatedTarget : null;
  if (to && $('#doc-search').contains(to)) return;
  // The window lost the focus, not the field.
  if (!document.hasFocus()) {
    SEARCH.away = $('#search-box').contains(eventElement(event));
    return;
  }
  if (SEARCH.open && !SEARCH.q) searchHide(to);
});
// The shortcut (searchKey): the field takes the focus instead of the browser's find, which finds nothing in a canvas.
// Pressed again in the field, under a sheet, or where the search is not offered, it is the browser's.
function searchShortcut(event: KeyboardEvent) {
  if (!searchKey(event, IS_MAC) || isMarkdownDoc()) return; // a Markdown document is searched with the browser's find
  if (document.activeElement === $('#search-q') || document.querySelector('dialog[open]')) return;
  if (searchOpen()) event.preventDefault();
}
document.addEventListener('keydown', searchShortcut);
$('#search-hint').textContent = IS_MAC ? '⌘F' : 'Ctrl F';
// The bar's room changes with its width and with its neighbours (the document links drawn, a page count growing, a font
// arriving), and the opened field's width with its count: fitted again on the next frame, never inside the observer.
if (window.ResizeObserver) {
  const fitObserver = new ResizeObserver(() => requestAnimationFrame(searchFit));
  fitObserver.observe($('#doc-nav'));
  fitObserver.observe($('#section-strip'));
  fitObserver.observe($('#section-page'));
  fitObserver.observe($('#bar1'));
  fitObserver.observe($('#search-box'));
  for (const child of $('#doc-nav').children) if (child.id !== 'doc-search') fitObserver.observe(child);
  // The short band moves the status line into the bar (documents/view-status.ts); a new message changes its width.
  fitObserver.observe($('#status'));
}
// ... or not: while the field holds the status to a max-width its box keeps that width whatever it says, so a new
// message is watched as it is drawn too.
new MutationObserver(() => requestAnimationFrame(searchFit)).observe($('#status'), {
  childList: true,
  subtree: true,
  characterData: true,
  attributes: true,
  attributeFilter: ['hidden'],
});
onFontsIn(searchFit);
/** Dismiss an empty main field on an outside press, even on pages that take no focus.
 * The press target identifies a transfer to another control before the field loses focus. */
function watchSearchDismissal() {
  document.addEventListener(
    'pointerdown',
    (event) => {
      const target = eventElement(event);
      if (!SEARCH.open || SEARCH.q || $('#doc-search').contains(target)) return;
      const focused = focusedElement();
      searchHide(target);
      if (focused && $('#doc-search').contains(focused)) focused.blur();
    },
    true,
  );
}

export {
  PASSAGE_LIMIT,
  SEARCH_BREAK,
  createPageSearch,
  listenToPageSearch,
  runPageSearch,
  searchKey,
  readTextPage,
  searchPages,
  searchPattern,
  searchFind,
  searchGutter,
  searchHeight,
  searchIsMended,
  searchLetters,
  searchPieceBox,
  searchStretches,
  searchLines,
  searchFlow,
  watchSearchDismissal,
  SEARCH,
  pageText,
  searchClear,
  searchClose,
  searchFit,
  searchGo,
  searchLeave,
  searchOffer,
  searchOpen,
};
