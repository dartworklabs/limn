// Reading a closed pin must not reopen it or change the range used by the editor.
import { DOC, META, SWITCHSEQ, findAnyPin } from '../app/state.ts';
import { pdoc, pinHasComparison } from '../documents/state.ts';
import { VECTOR_PDF } from '../pdf/state-vector.ts';
import { commonSubsequence } from '../revisions/view-rendered-compare.ts';
import { locateQuotation, locateReading, locateSentence } from '../pdf/view-recovery.ts';
import { readVisualRegion } from '../pdf/flow-pixels.ts';
import { readFigureElement } from '../pdf/flow-figure-recovery.ts';
import { arrivePage } from '../pdf/view-page-jump.ts';
import { readSourcePlace, sourceObject } from './flow-source-place.ts';
import { hasMark, isElementLost, pastPlace, pinPieces } from '../pdf/view-figure.ts';
import { disputedRow, rowQuote, dragPage, isTextSelection, pinQuotePieces } from '../pdf/view-quote.ts';
import { searchFold } from '../platform/text-fold.ts';
import { $, $$ } from '../platform/dom.ts';
import { lineNote } from '../platform/notices.ts';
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

// Only a requested pin can read Git. A late result cannot take the reader away from a new
// document, a new selection, a newer pin revision, or a place they have scrolled to.
async function readPassage(pin: Pin, place: (mark: HTMLElement) => void) {
  const visit = readingVisit,
    seq = SWITCHSEQ,
    build = META?.pages_build,
    doc = VECTOR_PDF.doc,
    pane = $('#left');
  const { scrollTop, scrollLeft } = pane;
  function current() {
    const live = findAnyPin(pin.id);
    return (
      visit === readingVisit &&
      seq === SWITCHSEQ &&
      build === META?.pages_build &&
      VECTOR_PDF.doc === doc &&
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
  const lost = pin.el && !hasMark(pin) && (isElementLost(pin) || pin.est);
  if (lost) {
    const target = await readFigureElement(pin, current).catch(() => null);
    if (!current()) return;
    if (target) {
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
      return;
    }
  }
  const disputed = disputedRow(pin);
  if (disputed) {
    await Promise.all([dragPage(disputed.page)?.ready, dragPage(pin.page)?.ready]);
    if (!current()) return;
    const hit = rowQuote(pin, disputed);
    if (hit) flashPassage(pin.id, hit, true, place);
    else
      lineNote(
        translateTemplate('핀 #{id}의 구절을 현재 PDF에서 특정할 수 없습니다.', { id: pin.id }),
        NOTICE_KIND.INFO,
      );
    return;
  }
  const past = pastPlace(pin);
  const quote = pin.quote?.trim() || '';
  let pieces = past ? null : pinQuotePieces(pin);
  let context = false;
  const structural = sourceObject(pin);
  if (!pieces && pin.kind === 'region' && pin.est && quote) pieces = await locateReading(pin, quote);
  if (!pieces && !pin.el && (past || pin.est) && structural) {
    const hit = await readSourcePlace(pin, current).catch(() => null);
    if (!current()) return;
    if (hit?.length) {
      flashPassage(pin.id, hit, false, place);
      lineNote(
        translateTemplate('핀 #{id}의 현재 원문을 기준으로 추정한 위치입니다.', { id: pin.id }),
        NOTICE_KIND.INFO,
      );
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
        // A line is context, not a replacement for a short selection.
        const focus = nearby[0];
        const [x, y, width, height] = focus.frac;
        flashPassage(pin.id, [{ page: focus.page, frac: [x, y, width, Math.min(height, 0.021)] }], false, place);
        lineNote(
          translateTemplate('핀 #{id}의 현재 원문을 기준으로 추정한 위치입니다.', { id: pin.id }),
          NOTICE_KIND.INFO,
        );
        return;
      }
    }
    if (!pieces && past && current() && pin.anchor?.head) {
      pieces = await locateReading(pin, readingText(pin.anchor.head), true);
      context = true;
    }
  }
  if (!current()) return;
  if (!pieces && (lost || past || (pin.est && pin.kind === 'region'))) {
    const visual = await readVisualRegion(pin, current).catch(() => null);
    if (!current()) return;
    if (visual) {
      flashPassage(pin.id, [visual], false, place);
      lineNote(translateTemplate('핀 #{id}의 이전 이미지와 비슷한 부분입니다.', { id: pin.id }), NOTICE_KIND.INFO);
      return;
    }
  }
  if (pieces && context)
    lineNote(translateTemplate('핀 #{id}의 원문을 바탕으로 추정한 문맥입니다.', { id: pin.id }), NOTICE_KIND.INFO);
  if (pieces) flashPassage(pin.id, pieces, true, place);
  else if ((lost || past || (pin.est && pin.kind === 'region')) && pin.page > 0 && META?.pages[pin.page - 1]) {
    lineNote(
      translateTemplate('핀 #{id}의 위치를 현재 문서에서 특정할 수 없습니다.', { id: pin.id }),
      NOTICE_KIND.INFO,
      {
        label: translateTemplate('이전 {page}쪽 보기', { page: pin.page }),
        fn: () => {
          if (seq === SWITCHSEQ && build === META?.pages_build && DOC === pdoc(pin)) arrivePage(pin.page);
        },
      },
    );
  } else if (!lost && !past && !(pin.est && (pin.kind === 'region' || isTextSelection(pin))))
    flashPassage(pin.id, pinPieces(pin), false, place);
  else
    lineNote(translateTemplate('핀 #{id}의 구절을 현재 PDF에서 특정할 수 없습니다.', { id: pin.id }), NOTICE_KIND.INFO);
}

export { clearPassage, readPassage };
