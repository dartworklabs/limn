// Reading a closed pin must not reopen it or change the range used by the editor.
import { DOC, SWITCHSEQ, findAnyPin } from '../app/state.ts';
import { pdoc, pinHasComparison } from '../documents/state.ts';
import { VECTOR_PDF } from '../pdf/state-vector.ts';
import { commonSubsequence } from '../revisions/view-rendered-compare.ts';
import { locateQuotation, locateReading } from '../pdf/view-recovery.ts';
import { pastPlace, pinPieces } from '../pdf/view-figure.ts';
import { isTextSelection, pinQuotePieces } from '../pdf/view-quote.ts';
import { searchFold } from '../pdf/flow.ts';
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
    doc = VECTOR_PDF.doc,
    pane = $('#left');
  const { scrollTop, scrollLeft } = pane;
  function current() {
    const live = findAnyPin(pin.id);
    return (
      visit === readingVisit &&
      seq === SWITCHSEQ &&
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
  const past = pastPlace(pin);
  const quote = pin.quote?.trim() || '';
  let pieces = past ? null : pinQuotePieces(pin);
  let context = false;
  if (!pieces && !pin.el && pin.kind !== 'region' && (past || pin.est)) {
    const original = quote || pin.anchor?.head || '';
    if (quote) pieces = await locateReading(pin, quote);
    if (!pieces && current() && original && pin.close_ref && pinHasComparison(pin)) {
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
    if (!pieces && past && current() && pin.anchor?.head) {
      pieces = await locateReading(pin, readingText(pin.anchor.head), true);
      context = true;
    }
  }
  if (!current()) return;
  if (pieces && context)
    lineNote(translateTemplate('핀 #{id}의 원문과 일치하는 주변 문맥입니다.', { id: pin.id }), NOTICE_KIND.INFO);
  if (pieces) flashPassage(pin.id, pieces, true, place);
  else if (!past && !(pin.est && isTextSelection(pin))) flashPassage(pin.id, pinPieces(pin), false, place);
  else
    lineNote(translateTemplate('핀 #{id}의 구절을 현재 PDF에서 특정할 수 없습니다.', { id: pin.id }), NOTICE_KIND.INFO);
}

export { clearPassage, readPassage };
