import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  isUnchanged,
  pairParagraphs,
  readParagraphPatch,
  regroupedSteps,
} from '../../src/limn/viewer/js/revisions/rules-paragraph-diff.ts';

/** Numbers from 0 to 1 that are the same on every run (mulberry32). */
function seeded(seed) {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let mixed = Math.imul(state ^ (state >>> 15), 1 | state);
    mixed = (mixed + Math.imul(mixed ^ (mixed >>> 7), 61 | mixed)) ^ mixed;
    return ((mixed ^ (mixed >>> 14)) >>> 0) / 4294967296;
  };
}
/** Paragraphs numbered from `from`, one for each text. */
const numbered = (texts, from = 1) => texts.map((text, index) => ({ n: from + index, text }));
/** The steps of a place in short: 'was>now' by their numbers, '-' for a side that is not there. */
const short = (steps) => steps.map(({ was, now }) => (was?.n ?? '-') + '>' + (now?.n ?? '-'));

const HEAD =
  'diff --git a/보고서.docx b/보고서.docx\nindex 1111111..2222222 100644\n--- a/보고서.docx\n+++ b/보고서.docx\n';

test('every paragraph of a patch is one step, in order on both sides, whatever the patch holds', () => {
  const words = ['', '', ' ', '가나 다라 마바', '가나 다라 사아', '-- 빼기', '++ 더하기', '@@ 골뱅이', 'diff --git'];
  for (let seed = 0; seed < 300; seed++) {
    const random = seeded(seed),
      hunks = [],
      expected = [];
    let was = 1,
      now = 1;
    for (let hunk = 0; hunk < 1 + Math.floor(random() * 3); hunk++) {
      const lines = [],
        seen = { was: [], now: [] };
      was += Math.floor(random() * 9);
      now += Math.floor(random() * 9);
      const at = `@@ -${was} +${now} @@`;
      for (let line = 0; line < Math.floor(random() * 14); line++) {
        const text = words[Math.floor(random() * words.length)],
          mark = ' -+'[Math.floor(random() * 3)];
        lines.push(mark + text);
        if (mark !== '+') seen.was.push([was++, text]);
        if (mark !== '-') seen.now.push([now++, text]);
      }
      hunks.push([at, ...lines].join('\n'));
      expected.push(seen);
    }
    const { places, notes } = readParagraphPatch(HEAD + hunks.join('\n') + '\n');
    assert.deepEqual(notes, []);
    assert.deepEqual(
      places.map((steps) => ({
        was: steps.filter((step) => step.was).map((step) => [step.was.n, step.was.text]),
        now: steps.filter((step) => step.now).map((step) => [step.now.n, step.now.text]),
      })),
      expected,
      'seed ' + seed,
    );
  }
});

test('a rewritten paragraph pairs with its rewriting, and one put in between stands alone', () => {
  const removed = numbered(['둘째 문장은 방법을 자세히 설명한다.', '셋째 문장은 결과를 짧게 말한다.'], 4),
    added = numbered(
      ['둘째 문장은 방법을 짧게 설명한다.', '전혀 다른 새 글이다', '셋째 문장은 결과를 길게 말한다.'],
      4,
    );
  assert.deepEqual(pairParagraphs(removed, added), [
    [0, 0],
    [1, 2],
  ]);
});

test('as many removed as added pair by their order though no word is the same', () => {
  assert.deepEqual(pairParagraphs(numbered(['가', '나']), numbered(['다', '라'])), [
    [0, 0],
    [1, 1],
  ]);
  assert.deepEqual(pairParagraphs(numbered(['가']), numbered(['다', '라'])), []);
  // an empty paragraph added beside a rewriting does not keep the two versions apart
  assert.deepEqual(pairParagraphs(numbered(['가']), numbered(['', '라'])), [[0, 1]]);
});

test('a long run of changed paragraphs pairs by its order alone, not by weighing every pair', () => {
  const rewritten = (count) =>
    pairParagraphs(
      numbered(Array.from({ length: count }, (_, index) => `${index} 번째 문장은 방법을 말한다`)),
      numbered(['새 글', ...Array.from({ length: count }, (_, index) => `${index} 번째 문장은 결과를 말한다`)]),
    );
  assert.deepEqual(
    rewritten(20),
    Array.from({ length: 20 }, (_, index) => [index, index + 1]),
  );
  assert.deepEqual(rewritten(300), []); // one more was added than taken out, so the order tells no pair
  const same = (word) => numbered(Array.from({ length: 300 }, (_, index) => word + index));
  assert.equal(pairParagraphs(same('옛'), same('새')).length, 300);
});

/** The regroupings of one run of changed paragraphs in short: the first and last step and the numbers of each side. */
const regrouped = (removed, added) => {
  const lines = [...removed.map((text) => '-' + text), ...added.map((text) => '+' + text)],
    [steps] = readParagraphPatch(HEAD + ['@@ -4 +4 @@', ...lines, ''].join('\n')).places;
  return regroupedSteps(steps).map(({ from, to, was, now }) => [
    [from, to],
    was.map((paragraph) => paragraph.n),
    now.map((paragraph) => paragraph.n),
  ]);
};
const AIM = '이 연구의 목적은 두 가지에 초점을 맞추는 것이다.',
  CLAIM = '그래서 가설 세 개를 세우고 기업 자료로 하나씩 검증하며 남은 한계도 함께 적는다.';

test('a paragraph that was split is one change with its parts, whichever part keeps most of it', () => {
  const aim = '이 연구의 목적은 두 가지이다.',
    claim = '가설 세 개를 세우고 기업 자료로 하나씩 검증하며 남은 한계도 함께 적는다.';
  assert.deepEqual(regrouped([AIM + ' ' + CLAIM], [aim, claim]), [[[0, 1], [4], [4, 5]]]);
  assert.deepEqual(regrouped([CLAIM + ' ' + AIM], [claim, aim]), [[[0, 1], [4], [4, 5]]]);
  // the same part put in twice: the text it was is there once
  assert.deepEqual(regrouped([CLAIM + ' ' + AIM], [CLAIM, aim, aim]), [[[0, 1], [4], [4, 5]]]);
  // an empty paragraph between the parts is among them, and one behind them is not
  assert.deepEqual(regrouped([AIM + ' ' + CLAIM], [aim, '', claim, '']), [[[0, 2], [4], [4, 5, 6]]]);
});

test('paragraphs that were joined are one change with the paragraph they became', () => {
  assert.deepEqual(regrouped([AIM, CLAIM], [AIM + ' ' + CLAIM.replace('그래서 ', '')]), [[[0, 1], [4, 5], [4]]]);
});

test('a paragraph put in beside a rewritten one is no part of it unless most of its words came from there', () => {
  const rewritten = CLAIM.replace('하나씩 검증하며', '확인하며');
  assert.deepEqual(regrouped([CLAIM], [rewritten, '자료를 하나씩 모은 방법은 부록에 따로 적었다.']), []);
  // one that repeats what the rewriting still says
  assert.deepEqual(regrouped([CLAIM], [rewritten, '가설 세 개를 세우고 기업 자료로 검증한 까닭을 적는다.']), []);
  assert.deepEqual(regrouped([CLAIM], [rewritten]), []);
});

test('what git says of the file, and the sentences after a patch that was cut, are read apart from its paragraphs', () => {
  const made = readParagraphPatch(
    'diff --git a/b.hwp b/b.hwp\nnew file mode 100644\nindex 0000000..2222222\n--- /dev/null\n+++ b/b.hwp\n@@ -0,0 +1,2 @@\n+가\n+나\n\n\n잘렸습니다.',
  );
  assert.ok(made.made && !made.removed && !made.renamed && !made.mode);
  assert.deepEqual(made.places.map(short), [['->1', '->2']]);
  assert.deepEqual(made.notes, ['잘렸습니다.']);
  const moved = readParagraphPatch(
    'diff --git "a/\\354\\230\\233.hwp" b/new.hwp\nsimilarity index 90%\nrename from "\\354\\230\\233.hwp"\nrename to new.hwp\nindex 1111111..2222222 100644\n--- "a/\\354\\230\\233.hwp"\n+++ b/new.hwp\n@@ -1,3 +1,2 @@\n 가\n-나\n 다\n',
  );
  assert.deepEqual(moved.renamed, { from: '옛.hwp', to: 'new.hwp' });
  assert.deepEqual(moved.places.map(short), [['1>1', '2>-', '3>2']]);
  assert.deepEqual(moved.places[0].map(isUnchanged), [true, false, true]);
  assert.deepEqual(readParagraphPatch('글은 그대로입니다.'), {
    places: [],
    made: false,
    removed: false,
    renamed: null,
    mode: null,
    notes: ['글은 그대로입니다.'],
  });
});
