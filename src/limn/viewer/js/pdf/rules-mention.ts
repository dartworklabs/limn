/** Find the places in a page's text that name a figure, a table or an equation by its number. */

/** What a printed reference names. The words for one kind stand for each other: 그림, Figure and Fig. */
type ObjectKind = 'figure' | 'table' | 'equation';
/** One reference in a text: its range, where its number starts, and the labels it may mean, the most exact first. */
interface Mention {
  from: number;
  to: number;
  number: number;
  kind: ObjectKind;
  labels: string[];
}

// The text is folded for search (platform/text-fold.ts) and may be a page's flow, whose lines meet at a mark. A word and
// its number may stand on two lines of one paragraph, never on either side of a hard break.
const SPACE = '[ \\n\\u0002]';
// 1, 2-3, 2- 3 (HWP sets a space after the hyphen), 4.1, A1, E-1, A.1 and Ⅱ-1.
const NUMBER = '(?:(?:[a-z]{1,2}|[ivxlc]{3,6})(?:- ?|\\.)|[a-z]{1,2})?\\d{1,3}(?:(?:- ?|\\.)\\d{1,3}){0,3}(?!\\d)';
const ROMAN = '[ivxlc]{1,6}(?![\\p{L}\\p{N}])';
const KIND_WORDS =
  '(?:(?<figure>그 ?림|fig(?:ure)?s?(?![a-z])\\.?)|(?<table>표|tables?(?![a-z]))|(?<equation>(?:수|방정)?식|eqn?s?(?![a-z])\\.?|equations?(?![a-z])))';
// 별표 (an annex of a Korean regulation) ends in the word for a table and is another thing.
const WORD = new RegExp('(?<![\\p{L}\\p{N}])(?<!별 )' + KIND_WORDS, 'gu');
const FIRST = new RegExp(SPACE + '?(?<open>\\()?(?:(?<number>' + NUMBER + ')|(?<roman>' + ROMAN + '))', 'uy');
const NEXT = new RegExp('(?<open>\\()?(?<number>' + NUMBER + ')', 'uy');
// A part of a figure: 3a, 3(a), 3 (a), 3-a and 3(가).
const PART = /(?: ?\((?<inside>[a-z가나다라마바사])\)|-?(?<letter>[a-z])(?![\p{L}\p{N}]))/uy;
// A Korean number followed by one of these counts things: 표 2개, 그림 3 장.
const COUNTED =
  /[ \n\u0002]?(?:개|장|종|점|건|편|컷|매|칸|줄|행|열|단|쪽|가지|페이지|번째|월|일|년|차)(?:[은는이가을를의에로와과도만씩]|(?![\p{L}\p{N}]))/uy;
const PARTICLE =
  '(?:은|는|이|가|을|를|과|와|의|에|에서|에는|에서는|으로|로|도|만|및|부터|까지|처럼|보다|이나|나)(?![\\p{L}\\p{N}])';
// What may follow the last number of an unbracketed Korean list, so that "표 1, 3월" does not name table 3.
const LIST_END = new RegExp(
  '(?:$|(?!' + SPACE + '?[\\p{L}\\p{N}])|' + SPACE + '?(?:' + PARTICLE + '|참조|참고))',
  'uy',
);
const PLURAL_JOIN = new RegExp(
  '(?:,?' + SPACE + '?(?:and|or|to|&)' + SPACE + '|,' + SPACE + '?|' + SPACE + '?[-~]' + SPACE + '?)',
  'uy',
);
// Tables 2-1 and 2-3: numbers with a chapter, not a range.
const COMPOUND_NEXT = new RegExp(PLURAL_JOIN.source + '\\d{1,3}[-.]\\d', 'uy');
const KOREAN_JOIN = new RegExp(
  '(?:,' + SPACE + '?|~|-(?=\\()|' + SPACE + '?및' + SPACE + '|[과와]' + SPACE + ')',
  'uy',
);
// Another document's figure: Supplementary Fig. 1, [3]의 그림 2, Fig. 2 of [5].
const ELSEWHERE_BEFORE =
  /(?:supplementa(?:ry|l)|supporting|extended data|online|[\])]의|et al\.?의|등의)[ \n\u0002]?$/u;
const ELSEWHERE_AFTER = /[ \n\u0002](?:of|in|from)[ \n\u0002](?:\[|ref(?:s|erences?)?(?![a-z]))/uy;

/** A sticky pattern's match exactly at a place of the text, or null. */
function matchAt(pattern: RegExp, text: string, place: number) {
  pattern.lastIndex = place;
  return pattern.exec(text);
}

/** A printed number as its label: 2- 1 and 2-1 are one. */
function labelOf(number: string) {
  return number.replace(/ /g, '');
}

/** Whether a letter of the text was printed as a capital. The folded text has none; `printed` keeps them in place. */
function isCapital(printed: string, place: number) {
  return /^\p{Lu}/u.test(printed.slice(place, place + 2));
}

/**
 * The references of a text to a numbered figure, table or equation, in order and without overlap. `printed` is the text
 * before it was folded, letter for letter, and tells a Roman number (Table IV) from a word. A plural or a bracketed list
 * gives one reference for each number it prints. A part of a figure (3a) falls back to the whole (3). Pure.
 */
function mentionsIn(text: string, printed = text): Mention[] {
  const found: Mention[] = [];
  WORD.lastIndex = 0;
  for (let word = WORD.exec(text); word; word = WORD.exec(text)) {
    const kind: ObjectKind = word.groups?.figure ? 'figure' : word.groups?.table ? 'table' : 'equation';
    const after = WORD.lastIndex;
    const first = matchAt(FIRST, text, after);
    if (!first?.groups) continue;
    const { open, number, roman } = first.groups;
    if (roman && !(isCapital(printed, word.index) && isCapital(printed, FIRST.lastIndex - roman.length))) continue;
    // 방정식 and 수식 name a numbered equation only with its bracket: 수식 2 may as well count them.
    if (word[0].length > 1 && word[0].endsWith('식') && !open) continue;
    if (ELSEWHERE_BEFORE.test(text.slice(Math.max(0, word.index - 20), word.index))) continue;
    const korean = /\p{Script=Hangul}/u.test(word[0]);
    const plural = !korean && /s\.?$/.test(word[0]);
    const read = readNumber(text, FIRST.lastIndex, (number || roman).length, !!open, korean);
    if (!read || matchAt(ELSEWHERE_AFTER, text, read.to)) continue;
    const range = plural && !open ? /^(\d+)(- ?)(\d+)$/.exec(number || '') : null;
    if (range && Number(range[1]) < Number(range[3]) && !matchAt(COMPOUND_NEXT, text, read.to)) {
      // Figs. 3-5 names two figures and those between them.
      const start = FIRST.lastIndex - number.length;
      const end = start + range[1].length;
      found.push({ from: word.index, to: end, number: start, kind, labels: [range[1]] });
      const last = end + range[2].length;
      found.push({ from: last, to: read.to, number: last, kind, labels: [range[3]] });
    } else {
      found.push({ from: word.index, to: read.to, number: read.number, kind, labels: read.labels });
    }
    let place = read.to;
    while (plural || korean || (kind === 'equation' && open)) {
      const join = matchAt(plural ? PLURAL_JOIN : KOREAN_JOIN, text, place);
      if (!join) break;
      const start = place + join[0].length;
      const next = matchAt(NEXT, text, start);
      if (!next?.groups || !!next.groups.open !== !!open) break;
      const more = readNumber(text, NEXT.lastIndex, next.groups.number.length, !!open, korean);
      if (!more || (korean && !open && !matchAt(LIST_END, text, more.to))) break;
      found.push({ from: start, to: more.to, number: more.number, kind, labels: more.labels });
      place = more.to;
    }
    WORD.lastIndex = place;
  }
  return found;
}

/** The rest of a number that ends at `end` and is `length` long: its part letter, its closing bracket and its labels.
 * Null where the number goes on (1,000), counts something (2개) or its bracket is never closed. */
function readNumber(text: string, end: number, length: number, open: boolean, korean: boolean) {
  const label = labelOf(text.slice(end - length, end));
  let to = end;
  const part = matchAt(PART, text, to);
  const letter = part?.groups?.letter ?? part?.groups?.inside;
  if (part && !(open && part.groups?.inside)) to += part[0].length;
  if (open) {
    if (text[to] !== ')') return null;
    to += 1;
  }
  if (/^(?:[-.]?\d|,\d{3}(?!\d)|%)/.test(text.slice(to, to + 5))) return null;
  if (korean && !open && matchAt(COUNTED, text, to)) return null;
  const labels = letter && to > end ? [label + letter, label] : [label];
  return { to, number: end - length, labels };
}

export { mentionsIn, matchAt, labelOf, isCapital, KIND_WORDS, NUMBER, PARTICLE, ROMAN };
export type { Mention, ObjectKind };
