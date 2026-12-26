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
const NEXT = new RegExp('(?<open>\\()?(?:(?<number>' + NUMBER + ')|(?<roman>' + ROMAN + '))', 'uy');
// A part of a figure: 3a, 3(a), 3 (a), 3-a and 3(가).
const PART = /(?: ?\((?<inside>[a-z가나다라마바사])\)|-?(?<letter>[a-z])(?![\p{L}\p{N}]))/uy;
const COUNTED_END = '(?:[은는이가을를의에로와과도만씩]|(?![\\p{L}\\p{N}]))';
// A Korean number followed by one of these counts things: 표 2개, 그림 3 장. Some do so only without a space: 표 3 회의
// goes on with another word.
const COUNTED = new RegExp(
  '(?:' +
    SPACE +
    '?(?:개|장|종|점|건|편|컷|매|칸|줄|행|열|단|쪽|명|가지|페이지|번째|월|일|년|차)|회|배|번|차원|단계|시간|분|초|살|권|곳|문항|종류)' +
    COUNTED_END,
  'uy',
);
// A number followed by one of these is an amount: 표 3 kg, the table 4 times.
const AMOUNT = new RegExp(
  SPACE +
    '?(?:(?:[kmcg]?(?:hz|pa|wh)|kg|mg|km|cm|mm|ml|kw|mw|db|ppm)(?![\\p{L}\\p{N}])|[℃°])|' +
    SPACE +
    '(?:times|percent|people)(?![a-z])',
  'uy',
);
// Behind the last number of a list these say what it counts: Tables 1 and 30 participants.
const LIST_COUNTED = new RegExp(
  SPACE +
    '(?:others?|more|further|additional|participants|patients|subjects|samples|cases|years|days|hours|minutes|seconds)(?![a-z])',
  'uy',
);
// The equation 2 + 2 is a sum.
const SUM = /[ \n\u0002]?[+\u00d7*\u00f7=]/uy;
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
// Another document's figure: Supplementary Fig. 1, [3]의 그림 2, [3] 그림 2, Smith (2019) Fig. 2.
const ELSEWHERE_BEFORE = new RegExp(
  '(?:(?<!\\p{L})(?:supp(?:l|lement(?:ary|al)?)?\\.?|supporting|extended data|online|보충)' +
    '(?: ?(?:information|materials?|data|자료))?|[\\])]의|et al\\.?의|등의|\\[\\d[\\d, -]*\\]|\\((?:19|20)\\d\\d[a-z]?\\))' +
    SPACE +
    '?$',
  'u',
);
// A citation that the name stands in: [12, Fig. 1], [KL+20, Table 2] and (Kim et al., 2019, Fig. 1). Behind a semicolon
// something else begins.
const CITED_BEFORE = /(?:\[(?:\d|[\p{L}+]+\d\d(?!\d))[^[\];]*|\([^();]*\p{L}\.?,? ?(?:19|20)\d\d(?!\d)[^();]*)$/u;
// A figure 8 is a shape, not the eighth figure.
const ARTICLE_BEFORE = /(?<!\p{L})(?:an?|per|each|every)[ \n\u0002]$/u;
const CONTEXT = 80; // letters before a name that are looked at for these
// Fig. 2 of [5], Figure 1 of the Supplementary Material, Fig. 2 of their paper.
const ELSEWHERE_AFTER = new RegExp(
  SPACE +
    '(?:of|in|from)' +
    SPACE +
    '(?:\\[|(?:the' +
    SPACE +
    '|our' +
    SPACE +
    ')?(?:refs?|references?|supplement(?:ary|al)?|supporting|extended data|online|their)(?![a-z]))',
  'uy',
);
// Fig. 3 of Smith (2019), Fig. 3 in Kim et al. 2019, Fig. 3 from Smith and Kim [5]: read in the text as printed.
const AUTHOR = "\\p{Lu}[\\p{L}'’-]*";
const AUTHORS_AFTER = new RegExp(
  SPACE +
    '(?:of|in|from)' +
    SPACE +
    AUTHOR +
    '(?:(?:,|,?' +
    SPACE +
    '(?:and|&))?' +
    SPACE +
    AUTHOR +
    '){0,4}(?:,?' +
    SPACE +
    'et al|,?' +
    SPACE +
    '?(?:\\(?(?:19|20)\\d\\d|\\[\\d))',
  'uy',
);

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
    const before = text.slice(Math.max(0, word.index - CONTEXT), word.index);
    if (ELSEWHERE_BEFORE.test(before) || CITED_BEFORE.test(before)) continue;
    const korean = /\p{Script=Hangul}/u.test(word[0]);
    const plural = !korean && /s\.?$/.test(word[0]);
    if (!korean && ARTICLE_BEFORE.test(before)) continue;
    const read = readNumber(text, FIRST.lastIndex, (number || roman).length, !!open, korean);
    if (!read || matchAt(AMOUNT, text, read.to) || (kind === 'equation' && !open && matchAt(SUM, text, read.to)))
      continue;
    const named: Mention[] = [];
    const range = plural && !open ? /^(\d+)(- ?)(\d+)$/.exec(number || '') : null;
    if (range && Number(range[1]) < Number(range[3]) && !matchAt(COMPOUND_NEXT, text, read.to)) {
      // Figs. 3-5 names two figures and those between them.
      const start = FIRST.lastIndex - number.length;
      const end = start + range[1].length;
      named.push({ from: word.index, to: end, number: start, kind, labels: [range[1]] });
      const last = end + range[2].length;
      named.push({ from: last, to: read.to, number: last, kind, labels: [range[3]] });
    } else {
      named.push({ from: word.index, to: read.to, number: read.number, kind, labels: read.labels });
    }
    let place = read.to;
    while (plural || korean || (kind === 'equation' && open)) {
      const join = matchAt(plural ? PLURAL_JOIN : KOREAN_JOIN, text, place);
      if (!join) break;
      const start = place + join[0].length;
      const next = matchAt(NEXT, text, start);
      if (!next?.groups || !!next.groups.open !== !!open || !!next.groups.roman !== !!roman) break;
      const digits = next.groups.number || next.groups.roman;
      if (roman && !isCapital(printed, NEXT.lastIndex - digits.length)) break;
      const more = readNumber(text, NEXT.lastIndex, digits.length, !!open, korean);
      if (!more || (korean && !open && !matchAt(LIST_END, text, more.to))) break;
      if (matchAt(AMOUNT, text, more.to) || matchAt(LIST_COUNTED, text, more.to)) break;
      named.push({ from: start, to: more.to, number: more.number, kind, labels: more.labels });
      place = more.to;
    }
    // Figs. 1 and 2 of [5]: what stands behind the last number tells whose they all are.
    if (!matchAt(ELSEWHERE_AFTER, text, place) && !matchAt(AUTHORS_AFTER, printed, place)) found.push(...named);
    WORD.lastIndex = place;
  }
  return found;
}

/** The rest of a number that ends at `end` and is `length` long: its part letter, its closing bracket and its labels.
 * Null where the number goes on (1,000), counts something (2개) or its bracket is never closed. */
function readNumber(text: string, end: number, length: number, open: boolean, korean: boolean) {
  const label = labelOf(text.slice(end - length, end));
  let to = end;
  const after = matchAt(PART, text, to);
  // Tables I-V is a range of Roman numbers, not the part v of table I.
  const part = after?.groups?.letter && /[ivxlc]/.test(after.groups.letter) && !/\d/.test(label) ? null : after;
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

const BARE = new RegExp(
  '^[ ,;(\\[]*(?:' +
    KIND_WORDS +
    SPACE +
    '?)?\\(?(?:(?<number>' +
    NUMBER +
    ')(?<part>[a-z])?|(?<roman>' +
    ROMAN +
    '))[ .,;:)\\]]*$',
  'u',
);
/** The labels that a link's own words give where they are a number, with or without the word for its kind: (6), 2b, IV and
 * Fig. 3. Null for other words. The text is folded. Pure. */
function bareLabels(text: string): string[] | null {
  const found = BARE.exec(text)?.groups;
  if (!found) return null;
  const label = labelOf(found.number || found.roman);
  return found.part ? [label + found.part, label] : [label];
}

export { bareLabels, mentionsIn, matchAt, labelOf, isCapital, KIND_WORDS, NUMBER, PARTICLE, ROMAN };
export type { Mention, ObjectKind };
