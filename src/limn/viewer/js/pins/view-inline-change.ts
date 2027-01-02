import { markHiddenHtml } from '../platform/hidden-chars.ts';
import { translate } from '../platform/i18n.ts';
import { html, type Html } from '../platform/markup.ts';
import { wordsAlone } from '../revisions/view-source-diff.ts';
import type { InlineEdit } from './rules-inline-change.ts';

/** Keep intervening punctuation and space, and mark one run per change instead of wrapping every word. */
function markedPassage(words: string[], changed: Set<number>) {
  const runs: Html[] = [];
  for (let start = 0; start < words.length;) {
    const mark = changed.has(start);
    let end = start + 1;
    while (end < words.length && changed.has(end) === mark) end++;
    const text = markHiddenHtml(words.slice(start, end).join(''));
    runs.push(mark ? html`<mark>${text}</mark>` : text);
    start = end;
  }
  return runs;
}

/** Mark the space between two changed words too, so a changed phrase reads as one. */
function joinAcrossSpace(words: string[], changed: Set<number>) {
  words.forEach((word, index) => {
    if (!word.trim() && changed.has(index - 1) && changed.has(index + 1)) changed.add(index);
  });
}

/** Read in document order even in a phone-sized popover. Keep the author's commands and mathematical notation
 * literal. Guessing at TeX markup here could make a real change disappear from the review. */
function inlinePassages(edits: InlineEdit[], inferred: boolean) {
  const budget = { left: 200000 };
  const words = (text: string) => text.match(/[\p{L}\p{N}\p{M}]+|[ \t]+|./gsu) || [];
  const passages = edits.map(({ before, after }) => {
    const left = words(before),
      right = words(after);
    const gone = new Set<number>(),
      added = new Set<number>();
    const { alone } = wordsAlone(
      left.map((word, at) => ({ word, at, changed: gone })),
      right.map((word, at) => ({ word, at, changed: added })),
      budget,
    );
    for (const { at, changed } of alone) changed.add(at);
    joinAcrossSpace(left, gone);
    joinAcrossSpace(right, added);
    return html`<div class="review-change-pair">
      ${before ? html`<div class="review-change-before"><strong>${translate('이전 버전')}</strong><div translate="no">${markedPassage(left, gone)}</div></div>` : ''}
      ${after ? html`<div class="review-change-after"><strong>${translate('이후 버전')}</strong><div translate="no">${markedPassage(right, added)}</div></div>` : ''}
    </div>`;
  });
  return html`${inferred ? html`<small>${translate('핀 자리로 추정')}</small>` : ''}${passages}`;
}

export { inlinePassages };
