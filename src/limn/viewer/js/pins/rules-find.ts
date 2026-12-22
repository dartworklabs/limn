/** What the pin list's find looks for and where it found it (docs/handbook/viewer.md §핀 찾기). Pure: the words of a query
 * and the texts of a pin in, the places that hold them out. */
import { searchFold } from '../platform/text-fold.ts';

/** One text of a pin the find reads. key names it: 'id', 'author', 'note', 'quote', 'reply' (what closed it) or 't:N',
 * the thread's Nth entry. */
interface FindPlace {
  key: string;
  text: string;
}
/** One word of a query: how it is looked for in folded text, and the pin number it names when it is one. */
interface FindTerm {
  text: string;
  pattern: RegExp;
  id: number | null;
}
/** Where a word stands in a place, as offsets into the place's own text. */
interface FindHit {
  place: FindPlace;
  from: number;
  to: number;
}
type FoldedText = ReturnType<typeof searchFold>;

const HANGUL_FIRST = 0xac00,
  HANGUL_LAST = 0xd7a3,
  FINALS = 28,
  SYLLABLES_PER_INITIAL = 588;
// For each final consonant (its index in a syllable block): the final that stays, and the initial the next syllable takes
// when a vowel follows - 갑 + ㅏ is 가바, 값 + ㅏ is 갑사.
const FINAL_MOVES: readonly (readonly [number, number])[] = [
  [0, -1],
  [0, 0],
  [0, 1],
  [1, 9],
  [0, 2],
  [4, 12],
  [4, 18],
  [0, 3],
  [0, 5],
  [8, 0],
  [8, 6],
  [8, 7],
  [8, 9],
  [8, 16],
  [8, 17],
  [8, 18],
  [0, 6],
  [0, 7],
  [17, 9],
  [0, 9],
  [0, 10],
  [0, 11],
  [0, 12],
  [0, 14],
  [0, 15],
  [0, 16],
  [0, 17],
  [0, 18],
];
// The last compound final each single final can still grow into: ㄱ to ㄳ, ㄴ to ㄶ, ㄹ to ㅀ, ㅂ to ㅄ.
const FINAL_GROWS: Readonly<Record<number, number>> = { 1: 3, 4: 6, 8: 15, 17: 18 };

function escapePattern(text: string) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}
/** @param tail a pattern for what the word's last character may be, in place of that character */
function findTerm(text: string, tail?: string): FindTerm {
  const number = /^#?(\d+)$/.exec(text);
  const body = tail === undefined ? escapePattern(text) : escapePattern(text.slice(0, -1)) + tail;
  // '#12' is that pin's number, not the start of a longer one, and a text may write it 'No. 12' as the cards do.
  return {
    text,
    pattern: new RegExp(number && text[0] === '#' ? `(?:#|(?<![a-z])no\\.? ?)${number[1]}(?!\\d)` : body, 'g'),
    id: number ? Number(number[1]) : null,
  };
}
/** The words of a query, each of which a pin must hold somewhere. The cards say 'No. 12', so that reads as '#12'. */
function findTerms(query: string): FindTerm[] {
  return searchFold(query)
    .t.replace(/(^|\s)no\.? ?(?=\d+(\s|$))/g, '$1#')
    .split(' ')
    .filter(Boolean)
    .map((word) => findTerm(word));
}
// The compound vowels a vowel still grows into, as how many more there are after it: ㅗ to ㅘ ㅙ ㅚ, ㅜ to ㅝ ㅞ ㅟ, ㅡ to ㅢ.
const VOWEL_GROWS: Readonly<Record<number, number>> = { 8: 3, 13: 3, 18: 1 };
/** What a syllable still being typed may become: 미 is on its way to 밀, 고 to 과, and 갑 to 가방. */
function syllableAhead(syllable: string): string | null {
  const code = syllable.charCodeAt(0);
  if (code < HANGUL_FIRST || code > HANGUL_LAST) return null;
  const final = (code - HANGUL_FIRST) % FINALS,
    bare = code - final;
  const span = (from: number, to: number) => '[' + String.fromCharCode(from) + '-' + String.fromCharCode(to) + ']';
  if (!final) {
    const vowel = ((code - HANGUL_FIRST) % SYLLABLES_PER_INITIAL) / FINALS;
    return span(code, code + ((VOWEL_GROWS[vowel] || 0) + 1) * FINALS - 1);
  }
  const [stays, initial] = FINAL_MOVES[final],
    next = HANGUL_FIRST + initial * SYLLABLES_PER_INITIAL;
  return `(?:${span(code, bare + (FINAL_GROWS[final] || final))}|${String.fromCharCode(bare + stays)}${span(next, next + SYLLABLES_PER_INITIAL - 1)})`;
}
/** The same words with the last one read as unfinished Hangul, or null when it cannot be: a letter that is no syllable yet
 * is left out. Used only when the words as they stand find nothing, so the list does not blink empty between two keys. */
function unfinishedTerms(terms: FindTerm[]): FindTerm[] | null {
  const last = terms[terms.length - 1];
  if (!last) return null;
  const letter = last.text.slice(-1);
  if (/[\u1100-\u11FF]/.test(letter)) {
    const rest = last.text.slice(0, -1);
    return [...terms.slice(0, -1), ...(rest ? [findTerm(rest)] : [])];
  }
  const ahead = syllableAhead(letter);
  return ahead ? [...terms.slice(0, -1), findTerm(last.text, ahead)] : null;
}
/** Every place a word stands in a folded text, as offsets into the text it was folded from. */
function termSpans(term: FindTerm, folded: FoldedText): { from: number; to: number }[] {
  return [...folded.t.matchAll(term.pattern)].map((match) => {
    let end = match.index + match[0].length;
    // A match that ends inside one written character - the f of 'ﬁ', the m of '㎡' - takes the whole of it.
    while (end < folded.t.length && folded.at[end] === folded.at[end - 1]) end++;
    return { from: folded.at[match.index], to: folded.at[end] };
  });
}
/** For each word, the first place it stands in each text that holds it; null when some word stands in none.
 * @param fold searchFold, or one that remembers its answers */
function pinHits(places: FindPlace[], terms: FindTerm[], fold: (text: string) => FoldedText): FindHit[][] | null {
  const hits: FindHit[][] = [];
  for (const term of terms) {
    const found = places.flatMap((place) => {
      if (place.key === 'id') return term.id === Number(place.text) ? [{ place, from: 0, to: place.text.length }] : [];
      const span = termSpans(term, fold(place.text))[0];
      return span ? [{ place, ...span }] : [];
    });
    if (!found.length) return null;
    hits.push(found);
  }
  return hits;
}
const EXCERPT_BEFORE = 22,
  EXCERPT_AFTER = 70;
/** The found words with a little of the text round them, on one line, cut at spaces where there are some. */
function hitExcerpt(hit: FindHit): { before: string; found: string; after: string } {
  const flat = (text: string) => text.replace(/\s+/g, ' '),
    text = hit.place.text;
  let start = Math.max(0, hit.from - EXCERPT_BEFORE),
    end = Math.min(text.length, hit.to + EXCERPT_AFTER);
  if (start) start += /^\S*\s+(?=\S)/.exec(text.slice(start, hit.from))?.[0].length || 0;
  if (end < text.length) end -= /\s\S*$/.exec(text.slice(hit.to, end))?.[0].length || 0;
  return {
    before: (start ? '…' : '') + flat(text.slice(start, hit.from)),
    found: flat(text.slice(hit.from, hit.to)),
    after: flat(text.slice(hit.to, end)) + (end < text.length ? '…' : ''),
  };
}

export { findTerms, unfinishedTerms, termSpans, pinHits, hitExcerpt };
export type { FindPlace, FindTerm, FindHit };
