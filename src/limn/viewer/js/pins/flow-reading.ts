// Reading a closed pin must not reopen it or change the range used by the editor.
import { DOC, META, SWITCHSEQ, findAnyPin } from '../app/state.ts';
import { pdoc, pinHasComparison } from '../documents/state.ts';
import { VECTOR_PDF, vectorSettled } from '../pdf/state-vector.ts';
import { commonSubsequence } from '../revisions/view-rendered-compare.ts';
import { locateQuotation, locateReading, locateSentence } from '../pdf/view-recovery.ts';
import { readVisualRegion } from '../pdf/flow-pixels.ts';
import { readFigureElement } from '../pdf/flow-figure-recovery.ts';
import { HAND_SCROLL_AT } from '../layout/flow-scroll.ts';
import { arrivePage } from '../pdf/view-page-jump.ts';
import { readSourcePlace, sourceObject } from './flow-source-place.ts';
import { hasMark, isElementLost, pastPlace, pinPieces } from '../pdf/view-figure.ts';
import { disputedRow, rowQuote, dragPage, isTextSelection, pinQuotePieces } from '../pdf/view-quote.ts';
import { searchFold } from '../platform/text-fold.ts';
import { $, $$ } from '../platform/dom.ts';
import { endNotice, lineNote } from '../platform/notices.ts';
import { translateTemplate } from '../platform/i18n.ts';
import { NOTICE_KIND } from '../platform/tables.ts';
import { readPinEdit } from './flow-inline-change.ts';
import type { InlineEdit } from './rules-inline-change.ts';

// Source formatting is usable as evidence only if the resulting text also occurs in the PDF.
function readingText(source: string) {
  return searchFold(
    source.replace(/\\(?:emph|textbf|textit|texttt|textrm|text|underline)\b/g, '').replace(/[{}$]/g, ''),
  ).t.replace(/\s/g, '');
}

// Align the selected substring through its own Git edit, even when the surrounding line also
// changed. Take only the interval between surviving neighbours. Never use the whole hunk for
// a missing boundary or substitute adjacent words for a deletion.
function changedQuotation(original: string, edits: InlineEdit[]): string | null {
  const text = readingText(original);
  if (text.length < 4 || text.length > 2048) return null;
  let result: string | null = null;
  for (const edit of edits) {
    const before = readingText(edit.before),
      after = readingText(edit.after);
    let at = before.indexOf(text),
      length = text.length;
    if (at < 0) {
      const part = locateQuotation([before], text);
      if (!part || part.end - part.start < text.length * 0.65) continue;
      at = part.start;
      length = part.end - part.start;
    } else if (before.lastIndexOf(text) !== at) return null;
    if (result || !after) return null;
    const end = at + length;
    const same = commonSubsequence(
      before.split(''),
      after.split(''),
      (previous, updated) => previous === updated,
    ).filter((step) => step.t === 'eq');
    const left = same.filter((step) => step.a < at).at(-1),
      right = same.find((step) => step.a >= end);
    if ((at && (!left || at - left.a > 8)) || (end < before.length && (!right || right.a - end > 8))) return null;
    const startAfter = left ? left.b + 1 : 0,
      endAfter = right ? right.b : after.length;
    if (endAfter <= startAfter || endAfter - startAfter > Math.max(24, 2 * length)) return null;
    result = after.slice(startAfter, endAfter);
  }
  return result;
}

let readingVisit = 0;
function clearPassage() {
  readingVisit++;
  $$('.reading-passage').forEach((mark) => mark.remove());
}

function flashPassage(id: number, pieces: MarkPiece[], quoted: boolean, place: (mark: HTMLElement) => void) {
  let first: HTMLElement | undefined;
  for (const { page, frac } of pieces) {
    const host = document.getElementById('p' + page);
    if (!host) continue;
    const mark = document.createElement('div');
    mark.className = 'mark reading-passage flash est' + (quoted ? ' quoted' : '');
    mark.dataset.pin = String(id);
    mark.dataset.build = META?.pages_build; // a redraw of the marks keeps it on this build alone (marks)
    Object.assign(mark.style, {
      left: frac[0] * 100 + '%',
      top: frac[1] * 100 + '%',
      width: frac[2] * 100 + '%',
      height: frac[3] * 100 + '%',
    });
    host.appendChild(mark);
    first ??= mark;
    setTimeout(() => mark.remove(), 5000);
  }
  if (first) place(first);
}

// How long a reading waits for a PDF on its way - a long manuscript on a slow line, or a fetch the server does not
// answer - before it tries what needs no PDF, and before it says that the place cannot be told.
const PDF_PATIENCE_MS = 2000;
const PDF_WAIT_MS = 10000;
// Only a requested pin can read Git. A late result cannot take the reader away from a new
// document, a new selection, a newer pin revision, or a place they have scrolled to.
/** Shows where pin's passage is on the build on screen, through place, or says on the status line that it cannot be
 * told. A pin whose place is an estimate or lost waits for the PDF still being opened (a document just switched to, a
 * boot): a text not read yet is no missing text. Past PDF_PATIENCE_MS its place in the source, its figure element or
 * its look in the page images is shown if there is one; the PDF opening meanwhile comes before such a guess. Past
 * PDF_WAIT_MS, whatever request is still out, it says that it cannot tell. It takes that back and reads again if the
 * PDF opens after all. A hand on the pages meanwhile keeps them. */
async function readPassage(pin: Pin, place: (mark: HTMLElement) => void) {
  const visit = readingVisit,
    seq = SWITCHSEQ,
    build = META?.pages_build,
    pane = $('#left');
  const { scrollTop, scrollLeft } = pane;
  const lost = pin.el && !hasMark(pin) && (isElementLost(pin) || pin.est);
  const past = pastPlace(pin),
    structural = sourceObject(pin),
    disputed = disputedRow(pin);
  /** Whether the reading asked for still stands, whatever became of the PDF. */
  function asked() {
    const live = findAnyPin(pin.id);
    return (
      visit === readingVisit &&
      seq === SWITCHSEQ &&
      build === META?.pages_build &&
      !!live &&
      pdoc(live) === DOC &&
      live.rev === pin.rev &&
      live.close_ref === pin.close_ref &&
      live.quote === pin.quote &&
      !document.body.classList.contains('revision-open') &&
      pane.scrollTop === scrollTop &&
      pane.scrollLeft === scrollLeft
    );
  }
  /** Shows the place read from the current source, said to be an estimate. */
  function showSource(pieces: MarkPiece[]) {
    // A line is context, not a replacement for a short selection.
    const [{ page, frac }] = pieces,
      [x, y, width, height] = frac;
    flashPassage(pin.id, structural ? pieces : [{ page, frac: [x, y, width, Math.min(height, 0.021)] }], false, place);
    lineNote(translateTemplate('핀 #{id}의 현재 원문을 기준으로 추정한 위치입니다.', { id: pin.id }), NOTICE_KIND.INFO);
  }
  /** Shows where a lost figure element is now, or the figure it was in; answers false when neither can be told. */
  async function showElement(still: () => boolean) {
    const target = await readFigureElement(pin, still).catch(() => null);
    if (!target || !still()) return false;
    if (target.kind === 'page') arrivePage(target.page);
    else flashPassage(pin.id, target.pieces, false, place);
    lineNote(
      translateTemplate(
        target.kind === 'element'
          ? '핀 #{id}의 도형 위치를 추정했습니다.'
          : '핀 #{id}이 속한 그림입니다. 세부 위치는 확인되지 않았습니다.',
        { id: pin.id },
      ),
      NOTICE_KIND.INFO,
    );
    return true;
  }
  /** Shows the part of the pages that looks like the pin's place on its own build; answers false without one. */
  async function showLikeness(still: () => boolean) {
    const visual = await readVisualRegion(pin, still).catch(() => null);
    if (!visual || !still()) return false;
    flashPassage(pin.id, [visual], false, place);
    lineNote(translateTemplate('핀 #{id}의 이전 이미지와 비슷한 부분입니다.', { id: pin.id }), NOTICE_KIND.INFO);
    return true;
  }
  const pictured = lost || past || (pin.est && pin.kind === 'region');
  /** Says that the place cannot be told and returns the message - or lights an estimate that needs no text to check. */
  function sayUnknown() {
    if (!disputed && pictured && pin.page > 0 && META?.pages[pin.page - 1])
      return lineNote(
        translateTemplate('핀 #{id}의 위치를 현재 문서에서 특정할 수 없습니다.', { id: pin.id }),
        NOTICE_KIND.INFO,
        {
          label: translateTemplate('이전 {page}쪽 보기', { page: pin.page }),
          fn: () => {
            if (seq === SWITCHSEQ && build === META?.pages_build && DOC === pdoc(pin)) arrivePage(pin.page);
          },
        },
      );
    if (!disputed && !lost && !past && !(pin.est && (pin.kind === 'region' || isTextSelection(pin)))) {
      flashPassage(pin.id, pinPieces(pin), false, place);
      return null;
    }
    return lineNote(
      translateTemplate('핀 #{id}의 구절을 현재 PDF에서 특정할 수 없습니다.', { id: pin.id }),
      NOTICE_KIND.INFO,
    );
  }
  /** Shows what can be told of the place without the PDF; answers false when that is nothing. */
  async function showWithoutPdf(still: () => boolean, patience: number) {
    // A disputed row's source place is the distant line its printed words are read to check.
    const readable = !pin.el && !disputed && (structural || (past && pin.kind !== 'region' && !!pin.anchor?.head));
    const hit = readable && still() ? await readSourcePlace(pin, still).catch(() => null) : null;
    if (hit?.length && still()) {
      showSource(hit);
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, patience));
    if (lost && still() && (await showElement(still))) return true;
    return pictured && !disputed && still() && (await showLikeness(still));
  }
  if (lost || pin.est) {
    const hand = HAND_SCROLL_AT,
      waiting = () => hand === HAND_SCROLL_AT && asked(),
      after = (milliseconds: number) => new Promise<void>((resolve) => setTimeout(resolve, milliseconds));
    let opened = false;
    const opening = vectorSettled().then(() => {
        opened = true;
      }),
      over = Promise.race([opening, after(PDF_WAIT_MS)]).then(() => false);
    // An environment past its build is read from the source first, PDF or not.
    const patience = past && structural && !pin.el && !disputed && pin.kind !== 'region' ? 0 : PDF_PATIENCE_MS;
    await Promise.race([opening, after(patience)]);
    if (!opened) {
      const guess = showWithoutPdf(() => !opened && waiting(), PDF_PATIENCE_MS - patience);
      const shown = await Promise.race([guess.then((found) => found || over), over]);
      if (shown || !waiting()) return;
      if (!opened) {
        const unknown = sayUnknown();
        const takeBack = () => {
          if (unknown) endNotice(unknown, true);
        };
        void guess.then((found) => {
          if (found) takeBack();
        });
        void opening.then(() => {
          if (!VECTOR_PDF.doc || !waiting()) return;
          takeBack();
          void readPassage(pin, place);
        });
        return;
      }
    }
    if (!waiting()) return;
  }
  const doc = VECTOR_PDF.doc;
  const current = () => VECTOR_PDF.doc === doc && asked();
  if (lost && ((await showElement(current)) || !current())) return;
  if (disputed) {
    await Promise.all([dragPage(disputed.page)?.ready, dragPage(pin.page)?.ready]);
    if (!current()) return;
    const hit = rowQuote(pin, disputed);
    if (hit) flashPassage(pin.id, hit, true, place);
    else sayUnknown();
    return;
  }
  const quote = pin.quote?.trim() || '';
  let pieces = past ? null : pinQuotePieces(pin);
  let context = false;
  if (!pieces && pin.kind === 'region' && pin.est && quote) pieces = await locateReading(pin, quote);
  if (!pieces && !pin.el && (past || pin.est) && structural) {
    const hit = await readSourcePlace(pin, current).catch(() => null);
    if (!current()) return;
    if (hit?.length) {
      showSource(hit);
      return;
    }
  }
  if (!pieces && !pin.el && pin.kind !== 'region' && (past || pin.est)) {
    const original = quote || pin.anchor?.head || '';
    if (quote) pieces = await locateReading(pin, quote);
    if (!pieces && current() && original && !structural && pin.close_ref && pinHasComparison(pin)) {
      try {
        const change = await readPinEdit(pin, current);
        const updated = change && changedQuotation(original, change.edits);
        if (updated) {
          pieces = await locateReading(pin, updated, !quote);
          context = !quote;
        }
      } catch {
        // A document may not have readable Git history. Never open the comparison as a fallback.
      }
    }
    if (!pieces && past && !structural && current()) {
      pieces = await locateSentence(pin);
      context = !!pieces;
    }
    if (!pieces && past && !structural && current() && pin.anchor?.head) {
      const nearby = await readSourcePlace(pin, current).catch(() => null);
      if (nearby?.length) {
        if (!current()) return;
        showSource(nearby);
        return;
      }
    }
    if (!pieces && past && current() && pin.anchor?.head) {
      pieces = await locateReading(pin, readingText(pin.anchor.head), true);
      context = true;
    }
  }
  if (!current()) return;
  if (!pieces && pictured && ((await showLikeness(current)) || !current())) return;
  if (pieces && context)
    lineNote(translateTemplate('핀 #{id}의 원문을 바탕으로 추정한 문맥입니다.', { id: pin.id }), NOTICE_KIND.INFO);
  if (pieces) flashPassage(pin.id, pieces, true, place);
  else sayUnknown();
}

export { clearPassage, readPassage };
