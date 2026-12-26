/** What the viewer understands while a note is written or looked for: the people it names, the word being typed, the
 * region a drag keeps. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { findTerms, pinHits, unfinishedTerms } from '../../src/limn/viewer/js/pins/rules-find.ts';
import { searchFold } from '../../src/limn/viewer/js/platform/text-fold.ts';
import { holds, pulled } from './viewer_rules.mjs';

const { keptRegion, kindFor, mentionResolve, mentionShift, quoteDrag } = pulled([
  'keptRegion',
  'kindFor',
  'mentionResolve',
  'mentionShift',
  'quoteDrag',
]);
const PEOPLE = [
  { login: 'alice@example.com', name: 'Alice Kim' },
  { login: 'al@example.com', name: 'Alice Lee' },
  { login: 'bob@example.com', name: '박 밥' },
];
/** A random note, half of it names. */
const note = (random) =>
  random
    .many(0, 7, () => random.pick(['@Alice Kim', '@Alice', '@박 밥', '@alice', ' ', 'see ', '\n', 'x', '@', '값', '.']))
    .join('');

test('a chosen name keeps its person while the note is edited around it, and loses them when it is changed', () => {
  const TAGS = ['@Alice Kim', '@박 밥'];
  holds(
    5000,
    (random) => {
      const was = note(random),
        at = random.int(0, was.length);
      return {
        was,
        at,
        cut: random.int(0, Math.min(4, was.length - at)),
        typed: random.pick(['', 'a', ' ', '@', '@Alice Kim ', '값']),
      };
    },
    ({ was, at, cut, typed }) => {
      const now = was.slice(0, at) + typed + was.slice(at + cut),
        tags = TAGS.flatMap((tok) =>
          [...was.matchAll(tok)].map(({ index }) => ({ login: `${index}`, at: index, tok })),
        );
      if (was === now) return;
      const kept = new Map(mentionShift(tags, was, now, at + typed.length).map((tag) => [tag.login, tag]));
      for (const { at: place, tok } of kept.values()) assert.equal(now.slice(place, place + tok.length), tok);
      for (const { login, at: place, tok } of tags) {
        const end = place + tok.length;
        if (end < at) assert.equal(kept.get(login)?.at, place);
        if (place > at + cut) assert.equal(kept.get(login)?.at, place + typed.length - cut);
        if (!now.includes(tok)) assert.equal(kept.has(login), false);
      }
    },
  );
});
test('a note names the same people however its letters are composed, and only people it knows', () => {
  holds(
    2000,
    (random) => ({ text: note(random), hints: random.pick([[], ['alice@example.com'], ['al@example.com']]) }),
    ({ text, hints }) => {
      const found = mentionResolve(text, hints, PEOPLE, false);
      assert.deepEqual(mentionResolve(text.normalize('NFD'), hints, PEOPLE, false), found);
      assert.equal(new Set(found.hit).size, found.hit.length);
      if (/(^|\s)@Alice Kim(\s|$)/.test(text)) assert.ok(found.hit.includes('alice@example.com'));
      if (/(^|\s)@박 밥(\s|$)/.test(text)) assert.ok(found.hit.includes('bob@example.com'));
      if (!text.includes('@')) assert.deepEqual(found.hit, []);
    },
  );
});

const INITIALS = 'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ',
  VOWELS = 'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ',
  FINALS = ['', ...'ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ'],
  PAIRS = {
    ㅘ: 'ㅗㅏ',
    ㅙ: 'ㅗㅐ',
    ㅚ: 'ㅗㅣ',
    ㅝ: 'ㅜㅓ',
    ㅞ: 'ㅜㅔ',
    ㅟ: 'ㅜㅣ',
    ㅢ: 'ㅡㅣ',
    ㄳ: 'ㄱㅅ',
    ㄵ: 'ㄴㅈ',
    ㄶ: 'ㄴㅎ',
  };
Object.assign(PAIRS, {
  ㄺ: 'ㄹㄱ',
  ㄻ: 'ㄹㅁ',
  ㄼ: 'ㄹㅂ',
  ㄽ: 'ㄹㅅ',
  ㄾ: 'ㄹㅌ',
  ㄿ: 'ㄹㅍ',
  ㅀ: 'ㄹㅎ',
  ㅄ: 'ㅂㅅ',
});
/** What an input method shows after each key of a Hangul word on a two-set keyboard: a consonant closes the syllable
 * before it until a vowel takes it along. */
function shownWhileTyped(word) {
  const keys = [...word].flatMap((syllable) => {
    const code = syllable.charCodeAt(0) - 0xac00,
      parts = [INITIALS[Math.floor(code / 588)], VOWELS[Math.floor((code % 588) / 28)], FINALS[code % 28]];
    return parts.flatMap((part, index) => (index && PAIRS[part] ? [...PAIRS[part]] : part ? [part] : []));
  });
  const joined = (one, two) => Object.keys(PAIRS).find((pair) => PAIRS[pair] === one + two);
  let done = '',
    initial = '',
    vowel = '',
    final = '';
  const syllable = () =>
    initial && vowel
      ? String.fromCharCode(
          0xac00 + INITIALS.indexOf(initial) * 588 + VOWELS.indexOf(vowel) * 28 + FINALS.indexOf(final),
        )
      : initial || vowel;
  return keys.map((key) => {
    if (VOWELS.includes(key)) {
      if (!vowel) vowel = key;
      else if (!final) vowel = joined(vowel, key);
      else {
        const next = PAIRS[final]?.[1] ?? final;
        final = PAIRS[final]?.[0] ?? '';
        done += syllable();
        [initial, vowel, final] = [next, key, ''];
      }
    } else if (vowel && !final && FINALS.includes(key)) final = key;
    else if (final && FINALS.includes(joined(final, key))) final = joined(final, key);
    else {
      done += syllable();
      [initial, vowel, final] = [key, '', ''];
    }
    return done + syllable();
  });
}
test('a pin stays found at every key of a Hangul word being typed', () => {
  assert.deepEqual(shownWhileTyped('닭고'), ['ㄷ', '다', '달', '닭', '닭ㄱ', '닭고']);
  for (const word of [
    '유사도',
    '갑시다',
    '값이',
    '과학',
    '의미',
    '닭고기',
    '읽는',
    '괜찮다',
    '웬일',
    '없음',
    '않는',
    '끓다',
    '꽃잎',
    '핥다',
    '뷁',
  ]) {
    const texts = [{ key: 'note', text: `앞의 ${word}` }];
    for (const typed of shownWhileTyped(word)) {
      const terms = findTerms(typed),
        found = pinHits(texts, terms, searchFold);
      if (found) continue;
      const near = unfinishedTerms(terms);
      assert.ok(near && (!near.length || pinHits(texts, near, searchFold)), `${typed} loses ${word}`);
    }
  }
});

test('a drag over lines of one column keeps the box of those lines, and one over two columns its own stroke', () => {
  const page = { width: 600, height: 800 },
    region = { x0: 60, y0: 80, x1: 360, y1: 240, frac: [0.1, 0.1, 0.5, 0.2] };
  const choice = (...pieces) => ({ mode: 'text', text: { pieces } });
  holds(
    1000,
    (random) =>
      random.many(2, 5, (row) => [random.int(100, 200) / 1000, 0.1 + row / 20, random.int(200, 400) / 1000, 0.02]),
    (pieces) => {
      const kept = keptRegion(region, choice(...pieces)),
        [left, top, width, height] = kept.frac;
      const close = (one, two) => assert.ok(Math.abs(one - two) < 1e-9, `${one} is not ${two}`);
      close(left, Math.min(...pieces.map((piece) => piece[0])));
      close(top, 0.1);
      close(left + width, Math.max(...pieces.map((piece) => piece[0] + piece[2])));
      close(top + height, 0.1 + (pieces.length - 1) / 20 + 0.02);
      const sides = [left * page.width, top * page.height, (left + width) * page.width, (top + height) * page.height];
      [kept.x0, kept.y0, kept.x1, kept.y1].forEach((side, index) => close(side, sides[index]));
    },
  );
  const columns = [
    [0.1, 0.1, 0.35, 0.02],
    [0.55, 0.1, 0.3, 0.02],
  ];
  assert.equal(keptRegion(region, choice(...columns)), region);
  assert.equal(keptRegion(region, choice(columns[0], [0.45, 0.1, 0.3, 0.02])), region);
  assert.equal(keptRegion(region, choice(columns[0])), region);
  assert.equal(keptRegion(region, { mode: 'box', text: choice(...columns).text }), region);
  assert.equal(keptRegion(region, undefined), region);
});
test('the range a person picks names the kind the pin is stored with', () => {
  const KINDS = [
    [null, 'figure', null],
    ['env', 'figure', 'env:figure'],
    ['env2', 'table*', 'env:table*'],
    ['env', null, 'env:?'],
    ['block', 'code', 'md:code'],
    ['block', null, 'md:paragraph'],
    ['section', null, 'md:section'],
    ['indent', null, 'indent'],
    ['para', null, 'paragraph'],
    ['exact', null, 'lines'],
  ];
  for (const [scope, env, kind] of KINDS) assert.equal(kindFor(scope, env), kind, `${scope} ${env}`);
});
test('the words a pin was drawn over are shown again only on its own build and where its mark still is', () => {
  const pin = {
      via: 'synctex',
      kind: 'paragraph',
      lo: 1,
      hi: 2,
      quote: 'some words',
      page: 3,
      frac: [0.4, 0.4, 0.2, 0.1],
      pdf_build: 'b1',
    },
    mark = (x, y, page = 3) => [{ page, frac: [x, y, 0.1, 0.1] }],
    drag = { page: 3, frac: pin.frac };
  assert.deepEqual(quoteDrag(pin, [], 'b1'), drag);
  for (const [x, y] of [
    [0.4, 0.4],
    [0.31, 0.4],
    [0.59, 0.4],
    [0.4, 0.31],
    [0.4, 0.49],
  ])
    assert.deepEqual(quoteDrag(pin, mark(x, y), 'b1'), drag, `a mark at ${x}, ${y}`);
  for (const [x, y] of [
    [0.29, 0.4],
    [0.61, 0.4],
    [0.4, 0.29],
    [0.4, 0.51],
  ])
    assert.equal(quoteDrag(pin, mark(x, y), 'b1'), null, `a mark at ${x}, ${y}`);
  assert.equal(quoteDrag(pin, mark(0.4, 0.4, 2), 'b1'), null);
  assert.equal(quoteDrag(pin, [], 'b2'), null);
  assert.equal(quoteDrag({ ...pin, pdf_build: '' }, [], ''), null);
  assert.equal(quoteDrag({ ...pin, page: 0 }, [], 'b1'), null);
  for (const other of [{ quote: ' ' }, { via: '' }, { el: 'fig1' }, { kind: 'section' }])
    assert.equal(quoteDrag({ ...pin, ...other }, [], 'b1'), null, JSON.stringify(other));
  for (const frac of [null, [0.4, 0.4, 0, 0.1], [0.4, 0.4, 0.2, 0]])
    assert.equal(quoteDrag({ ...pin, frac }, [], 'b1'), null);
});
