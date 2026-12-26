import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  findTerms,
  hitExcerpt,
  pinHits,
  termSpans,
  unfinishedTerms,
} from '../../src/limn/viewer/js/pins/rules-find.ts';
import { searchFold } from '../../src/limn/viewer/js/platform/text-fold.ts';

const places = [
  { key: 'id', text: '12' },
  { key: 'note', text: '유사도 지표를 다시 계산해 주세요.' },
  { key: 't:0', text: 'Bob: see #123 and the Café table' },
  { key: 'author', text: 'Alice Kim' },
];
/** The keys of the texts that hold each word of a query, or null when the pin is not found. */
const keys = (query, texts = places) =>
  pinHits(texts, findTerms(query), searchFold)?.map((hits) => hits.map((hit) => hit.place.key)) ?? null;

test('every word must stand somewhere, each in any text of the pin, whatever its case, width or composition', () => {
  assert.deepEqual(keys('지표'), [['note']]);
  assert.deepEqual(keys('유사도 alice'), [['note'], ['author']]);
  assert.deepEqual(keys('  ＣＡＦÉ '), [['t:0']]);
  assert.deepEqual(keys('지표'.normalize('NFD')), [['note']]);
  assert.deepEqual(keys('표'), [['note']]);
  assert.equal(keys('유사도 없는말'), null);
});
test('a Greek word is found whichever of its two small sigmas or its capital is written', () => {
  const texts = [
    { key: 'small', text: 'ο λόγος' },
    { key: 'capital', text: 'Ο ΛΌΓΟΣ' },
  ];
  for (const query of ['λόγος', 'ΛΌΓΟΣ', 'λόγοσ']) assert.deepEqual(keys(query, texts), [['small', 'capital']], query);
});
test('a German word with a sharp s is found by the two letters its capitals have, and by its own', () => {
  const texts = [
    { key: 'small', text: 'die Straße' },
    { key: 'capital', text: 'DIE STRASSE' },
  ];
  for (const query of ['Straße', 'STRASSE', 'strasse', 'STRAẞE'])
    assert.deepEqual(keys(query, texts), [['small', 'capital']], query);
  const { t, at } = searchFold('aßb');
  assert.equal(t, 'assb');
  assert.deepEqual(at, [0, 1, 1, 2, 3]);
});
test('a number finds its pin and the texts that name it, and a mark before it only whole numbers', () => {
  assert.deepEqual(keys('12'), [['id', 't:0']]);
  for (const query of ['#12', 'No. 12', 'no.12', 'No 12']) assert.deepEqual(keys(query), [['id']], query);
  assert.deepEqual(keys('#123'), [['t:0']]);
  assert.equal(keys('#1'), null);
  assert.deepEqual(keys('1'), [['t:0']]);
  const written = [{ key: 'note', text: 'Table No. 5, not piano 7' }];
  assert.deepEqual(keys('Table No. 5', written), [['note'], ['note']]);
  assert.equal(keys('No. 7', written), null);
});
test('characters a pattern would read stand for themselves', () => {
  const texts = [{ key: 'note', text: '\\cite{a+b} (1.5)?' }];
  for (const query of ['\\cite{', 'a+b', '(1.5)?', '}']) assert.deepEqual(keys(query, texts), [['note']], query);
  assert.equal(keys('1x5', texts), null);
});
test('a syllable still being typed reads as what it may become, and a letter that is none yet is left out', () => {
  const finds = (typed, text) => {
    const terms = unfinishedTerms(findTerms(typed));
    return terms && pinHits([{ key: 'note', text }], terms, searchFold) !== null;
  };
  assert.equal(finds('미', '밀도'), true);
  assert.equal(finds('갑', '가방'), true);
  assert.equal(finds('고', '과학'), true);
  assert.equal(finds('그', '긔'), true);
  assert.equal(finds('가', '개'), false);
  assert.equal(finds('값', '갑시다'), true);
  assert.equal(finds('달', '닭'), true);
  assert.equal(finds('유삳', '유사도'), true);
  assert.equal(finds('갑', '가지'), false);
  assert.equal(finds('유사도ㅈ', '유사도 지표'), true);
  assert.deepEqual(unfinishedTerms(findTerms('ㅇ')), []);
  assert.equal(unfinishedTerms(findTerms('abc')), null);
  assert.equal(unfinishedTerms([]), null);
});
test('a hit is an offset into the text as it was written, though the folded one is shorter or longer', () => {
  const text = '“ﬁgure”  ２ 유사도';
  const [term] = findTerms('유사도');
  const [span] = termSpans(term, searchFold(text));
  assert.equal(text.slice(span.from, span.to), '유사도');
});
test('an excerpt keeps a little of the text round the words, on one line and cut at spaces', () => {
  const text =
    '처음부터 아주 길게 이어지는 문장이 여기에서 끝나고\n다음 줄에 유사도 지표가 나온 뒤 ' + '다시 길게 '.repeat(30);
  const from = text.indexOf('유사도');
  const cut = hitExcerpt({ place: { key: 'note', text }, from, to: from + 3 });
  assert.equal(cut.found, '유사도');
  assert.match(cut.before, /^…\S.*다음 줄에 $/);
  assert.match(cut.after, /^ 지표가 .*\S…$/);
  assert.ok(!/\n/.test(cut.before + cut.after));
  assert.ok((cut.before + cut.found + cut.after).length < 110);
  const whole = hitExcerpt({ place: { key: 'note', text: '유사도 지표' }, from: 0, to: 3 });
  assert.deepEqual(whole, { before: '', found: '유사도', after: ' 지표' });
});
test('a match that ends inside one written character takes the whole of it', () => {
  const text = 'ﬁt 12㎡';
  const found = (query) => findTerms(query).flatMap((term) => termSpans(term, searchFold(text)));
  assert.deepEqual(found('f'), [{ from: 0, to: 1 }]);
  assert.deepEqual(found('12m'), [{ from: 3, to: 6 }]);
});
