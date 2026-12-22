/** The pin list's find as the list draws it: which pins it keeps, the line a card shows for words it holds out of sight,
 * the wash over the words in view, and what is said when a tab holds none (docs/handbook/viewer.md §핀 찾기). */
import { EDITOR, MENTION_ONLY, REPLY } from '../app/state.ts';
import { who } from '../app/state-people.ts';
import { $, findAll, findMaybe } from '../platform/dom.ts';
import { html, setHtml } from '../platform/markup.ts';
import type { Html } from '../platform/markup.ts';
import { translate, translateTemplate } from '../platform/i18n.ts';
import { searchFold } from '../platform/text-fold.ts';
import { isRegion } from '../documents/state.ts';
import { findTerms, hitExcerpt, pinHits, termSpans, unfinishedTerms } from './rules-find.ts';
import type { FindHit, FindPlace } from './rules-find.ts';
import { FIND, finding, setFind } from './state-find.ts';
import { threadOf } from './view-card-parts.ts';

// The texts folded so far while the find is open: a pin's note is read again at every key and once more where it is
// drawn. Dropped when the find closes (forgetFolds).
const FOLDS = new Map<string, ReturnType<typeof searchFold>>();
function foldOnce(text: string) {
  let folded = FOLDS.get(text);
  if (!folded) {
    folded = searchFold(text);
    FOLDS.set(text, folded);
  }
  return folded;
}
function forgetFolds() {
  FOLDS.clear();
}

/** The texts of a pin the find reads. What closed it stands once, though its thread says it again. */
function pinPlaces(pin: Pin): FindPlace[] {
  const reply = String(pin.close_reply || '').trim();
  const thread = threadOf(pin).map((entry, index) => ({ key: 't:' + index, text: String(entry.text || '') }));
  return [
    { key: 'id', text: String(pin.id) },
    { key: 'note', text: String(pin.note || '') },
    { key: 'quote', text: isRegion(pin) ? '' : String(pin.quote || '').trim() },
    ...thread,
    { key: 'reply', text: thread.some((place) => place.text.trim() === reply) ? '' : reply },
    { key: 'author', text: who(pin.author) || '' },
  ].filter((place) => place.text);
}
/** Looks for the query in every pin, whatever tab or document lists it, so the other tabs and documents can say what they
 * hold. Words that find nothing as they stand among the pins the list may show are tried once more as Hangul still being
 * typed: what another document holds must not empty this one between two keys.
 * @param listed the pins the list may show */
function readFind(pins: Pin[], listed: () => Pin[]) {
  const look = (terms: typeof FIND.terms) => {
    const hits = new Map<number, FindHit[][]>();
    if (terms.length)
      for (const pin of pins) {
        const found = pinHits(pinPlaces(pin), terms, foldOnce);
        if (found) hits.set(pin.id, found);
      }
    return hits;
  };
  const terms = FIND.open ? findTerms(FIND.query) : [],
    hits = look(terms);
  setFind({ terms, hits });
  if (!terms.length) return;
  const here = (found: typeof hits) => found.size > 0 && listed().some((pin) => found.has(pin.id));
  const unfinished = here(hits) ? null : unfinishedTerms(terms);
  if (!unfinished) return;
  const near = look(unfinished);
  if (here(near) || !hits.size) setFind({ terms: unfinished, hits: near });
}
/** The pins of a list that stay in it: the found ones, and those a person is at work on or was just taken to. */
function foundIn(list: Pin[]): Pin[] {
  if (!finding()) return list;
  return list.filter(
    (pin) => FIND.hits.has(pin.id) || pin.id === FIND.guest || pin.id === EDITOR.current?.id || pin.id === REPLY?.id,
  );
}
/** Whether the words found the pin: not one that only stands among the results. */
function isFound(pin: Pin) {
  return !finding() || FIND.hits.has(pin.id);
}
/** How many pins of a list the words found: the number its tab says. */
function foundCount(list: Pin[]) {
  return list.filter(isFound).length;
}

/** The line of a card or row for a word it holds where it is not in view: whose text it is and the words with some of
 * what stands round them. A press opens that text in its place (pins/flow-find.ts showFound). Nothing when every word is
 * in view already.
 * @param shown whether the card draws that place, at that offset, as it stands now
 * @param opens whether the card has the text to open: an archive row has no place for the quote */
function foundLine(
  pin: Pin,
  shown: (place: FindPlace, from: number) => boolean,
  opens: (place: FindPlace) => boolean = () => true,
): Html | '' {
  const unseen = FIND.hits.get(pin.id)?.find((hits) => !hits.some((hit) => shown(hit.place, hit.from)));
  if (!unseen) return '';
  const hit = unseen[0],
    { before, found, after } = hitExcerpt(hit),
    entry = hit.place.key.startsWith('t:') ? threadOf(pin)[Number(hit.place.key.slice(2))] : null;
  const where =
    hit.place.key === 'note'
      ? translate('메모')
      : hit.place.key === 'quote'
        ? translate('인용')
        : hit.place.key === 'author'
          ? translate('작성자')
          : entry
            ? who(entry.by) || translate('답글')
            : translate('설명');
  const line = html`<span class="find-where">${where}</span> ${before}<mark>${found}</mark>${after}`;
  return opens(hit.place)
    ? html`<button type="button" class="find-in" translate="no" data-act="find-show" data-id="${pin.id}" data-place="${hit.place.key}">${line}</button>`
    : html`<div class="find-in" translate="no">${line}</div>`;
}

const FOUND_TEXT = '.note,.sum,.msg-t,.q-t,.arc-reply,.arc-orig,.rv-ask,.note-h .nm',
  FOUND_NUMBER = '.pin-id,.arc-l1 .n,.rv-no',
  FOUND_INK = 'limn-pin-find';
/** A run of an element's text as a DOM range, across the elements inside it. */
function textRange(nodes: { node: Text; start: number }[], from: number, to: number): Range | null {
  const at = (offset: number, end: boolean) => {
    for (let i = nodes.length - 1; i >= 0; i--)
      if (nodes[i].start < offset || (!end && nodes[i].start === offset)) return nodes[i];
    return null;
  };
  const first = at(from, false),
    last = at(to, true);
  if (!first || !last) return null;
  const range = document.createRange();
  range.setStart(first.node, from - first.start);
  range.setEnd(last.node, Math.min(to - last.start, last.node.length));
  return range;
}
/** Washes the found words in the tab on screen. The cards' markup is left as it is (CSS Custom Highlight); a browser
 * without it shows the results unwashed, and foundLine marks its own words. */
function paintFound() {
  if (typeof Highlight !== 'function' || !CSS.highlights) return;
  CSS.highlights.delete(FOUND_INK);
  if (!finding()) return;
  const ink = new Highlight();
  for (const section of findAll(document, '#pins,#review-pins,#done-list', HTMLElement)) {
    if (!section.getClientRects().length) continue;
    for (const element of findAll(section, FOUND_TEXT, HTMLElement)) {
      const nodes: { node: Text; start: number }[] = [];
      let text = '';
      const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
      while (walker.nextNode()) {
        const node = walker.currentNode;
        if (!(node instanceof Text)) continue;
        nodes.push({ node, start: text.length });
        text += node.data;
      }
      for (const term of FIND.terms)
        for (const span of termSpans(term, foldOnce(text))) {
          const range = textRange(nodes, span.from, span.to);
          if (range) ink.add(range);
        }
    }
    const numbers = new Set(FIND.terms.map((term) => term.id));
    for (const element of findAll(section, FOUND_NUMBER, HTMLElement)) {
      const number = /\d+/.exec(element.textContent || ''),
        node = element.firstChild;
      if (!number || !(node instanceof Text) || !numbers.has(Number(number[0]))) continue;
      const range = document.createRange();
      range.setStart(node, number.index);
      range.setEnd(node, Math.min(node.length, number.index + number[0].length));
      ink.add(range);
    }
  }
  CSS.highlights.set(FOUND_INK, ink);
}

type ListTab = 'open' | 'review' | 'done';
let noneDrawn = '';
/** Says that the tab on screen holds none of the words, and offers what does: the other tabs, the pins the list leaves out
 * (the other documents', or those that do not call this person while [나를 부른 핀] is on), and the whole list again.
 * @param tab the tab on screen
 * @param elsewhere how many of the pins the list leaves out hold them */
function drawFindNone(tab: ListTab, elsewhere: number) {
  const counts: Record<ListTab, number> = FIND.counts,
    box = $('#find-none');
  // A button pressed here goes with what it said, or leads to another tab: the focus goes to the tab on screen.
  const held = box.contains(document.activeElement),
    settleFocus = () => held && findMaybe($('#sheet-tabs'), '[aria-checked=true]', HTMLElement)?.focus();
  box.hidden = !finding() || counts[tab] > 0;
  if (box.hidden) {
    box.replaceChildren();
    noneDrawn = '';
    settleFocus();
    return;
  }
  const names: Record<ListTab, string> = { open: '열린 핀', review: '검토 대기', done: '완료' };
  const others = (['open', 'review', 'done'] as const).filter((key) => key !== tab && counts[key] > 0);
  const query = FIND.query.trim();
  const none = html`<p>${others.length || elsewhere ? translateTemplate('{tab}에 ‘{query}’ 없음', { tab: translate(names[tab]), query }) : translateTemplate('‘{query}’ 없음', { query })}</p>\
<div class="find-ways">${others.map((key) => html`<button type="button" class="btn-sm btn-soft" data-act="sec-toggle" data-sec="${key}">${translateTemplate('{tab} {n}건 보기', { tab: translate(names[key]), n: counts[key] })}</button>`)}\
${elsewhere ? html`<button type="button" class="btn-sm btn-soft" data-act="${MENTION_ONLY ? 'mention-filter' : 'all-docs'}">${MENTION_ONLY ? translate('나를 부른 핀 밖에서 찾기') : translateTemplate('다른 문서 {n}건 보기', { n: elsewhere })}</button>` : ''}\
<button type="button" class="btn-sm btn-ghost" data-act="find-clear">${translate('찾기 지우기')}</button></div>`;
  if (none.text === noneDrawn) return; // a poll says the same again: the buttons and a focus in them stay
  noneDrawn = none.text;
  setHtml(box, none);
  settleFocus();
}

export { readFind, foundIn, isFound, foundCount, foundLine, paintFound, drawFindNone, forgetFolds };
