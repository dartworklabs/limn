/** References a PDF only prints: which words name a figure, a table or an equation, and which caption or number is meant. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { chooseTarget, nameTargets, targetsOn } from '../../src/limn/viewer/js/pdf/rules-caption.ts';
import { destinationKind, destinationTarget } from '../../src/limn/viewer/js/pdf/rules-destination.ts';
import { mentionsIn } from '../../src/limn/viewer/js/pdf/rules-mention.ts';

/** What a text names, each as "kind label|label" with the words it takes. */
function named(printed) {
  const text = printed.toLowerCase();
  return mentionsIn(text, printed).map(
    ({ from, to, kind, labels }) => printed.slice(from, to) + ' = ' + kind + ' ' + labels.join('|'),
  );
}

/** A printed line in points from the page's top left. */
function row(printed, left, base, right = left + 5 * printed.length, size = 10, turn = 0) {
  return { text: printed.toLowerCase(), printed, left, right, base, size, turn };
}

/** The targets of a page 600 points wide, each as "kind number". */
function targets(rows) {
  return targetsOn(rows, 600).map(({ kind, printed }) => kind + ' ' + printed);
}

/** Body text that fills the column from 72 to 528, line by line from `base`. */
function body(base, count, pitch = 14) {
  return Array.from({ length: count }, (_, index) =>
    row('Body text that runs from one edge of the column to the other one,', 72, base + index * pitch, 528),
  );
}

/** Numbers from 0 to 1 that repeat with the seed. */
function randomFrom(seed) {
  let state = seed;
  return () => (state = (state * 48271) % 2147483647) / 2147483647;
}

test('each way to print a reference names its kind and number', () => {
  const cases = {
    '그림 1은 순서를 보인다.': ['그림 1 = figure 1'],
    '결과는 표2-3에 있다.': ['표2-3 = table 2-3'],
    '<표 2- 3> 참조': ['표 2- 3 = table 2-3'],
    '식 (4)로 나타낸다': ['식 (4) = equation 4'],
    '수식 (4)와': ['수식 (4) = equation 4'],
    'see Fig. 3(a) and': ['Fig. 3(a) = figure 3a|3'],
    'in Table E-1.': ['Table E-1 = table e-1'],
    'by Eq. (2.1),': ['Eq. (2.1) = equation 2.1'],
    'Equation 7 gives': ['Equation 7 = equation 7'],
    'in Table IV,': ['Table IV = table iv'],
    'the table in question': [],
    'Figs. 1 and 2 show': ['Figs. 1 = figure 1', '2 = figure 2'],
    'Tables 1, 2, and 3': ['Tables 1 = table 1', '2 = table 2', '3 = table 3'],
    'Eqs. (1)–(3)': ['Eqs. (1) = equation 1'],
    '그림 1, 2 및 3을': ['그림 1 = figure 1', '2 = figure 2', '3 = figure 3'],
  };
  for (const [text, expected] of Object.entries(cases)) assert.deepEqual(named(text), expected, text);
});

test('words that count, or that name something else, are no reference', () => {
  for (const text of [
    '표 2개를 만들었다',
    '그림 3장',
    '표 1,000원',
    '별표 1에 따른',
    '발표 2',
    'Supplementary Fig. 1',
    '[3]의 그림 2',
    'Fig. 2 of [5]',
    'configure 2',
    'stable 3',
    '(표 1, 3월)의 3월',
  ])
    assert.deepEqual(
      named(text).filter((item) => !item.startsWith('표 1 =')),
      [],
      text,
    );
});

test('a reference broken over two lines of a paragraph is one, and never one over a hard break', () => {
  assert.equal(mentionsIn('그림\n3을').length, 1);
  assert.equal(mentionsIn('table\u00022.').length, 1);
  assert.equal(mentionsIn('그림\u00033').length, 0);
});

test('any text gives ordered ranges that never overlap, and the same ones each time', () => {
  const parts =
    '그림|표|식|수식|fig.|figs.|table|tables|eq.|(|)|<|>|1|2-3|a.1|iv|a|,| |  |\n|\u0002|\u0003|및|and|–|-|은|개|[5]|of';
  const words = parts.split('|');
  const random = randomFrom(20260101);
  for (let i = 0; i < 4000; i++) {
    const text = Array.from(
      { length: Math.floor(random() * 24) },
      () => words[Math.floor(random() * words.length)],
    ).join('');
    const found = mentionsIn(text);
    let end = 0;
    for (const { from, to, number, labels } of found) {
      const place = 'case ' + i + ': ' + JSON.stringify(text);
      assert.ok(from >= end && to > from && to <= text.length, place);
      assert.ok(number >= from && number < to && /[\da-z]/.test(text[number]), place);
      assert.ok(labels.length && labels.every((label) => label && !/[ ()]/.test(label)), place);
      end = to;
    }
    assert.deepEqual(mentionsIn(text), found);
  }
});

test('a long run of one repeated piece takes time in proportion to its length', () => {
  const pieces = [
    '그림 ',
    '표 1,',
    '(',
    'fig. 1-',
    'tables 1 and ',
    '1-1-',
    ' ',
    '...',
    '식 (1',
    'supplementary ',
    'iv',
  ];
  const time = (text) => {
    let least = Infinity;
    for (let i = 0; i < 3; i++) {
      const start = performance.now();
      mentionsIn(text);
      targetsOn([row(text, 72, 100, 528)], 600);
      least = Math.min(least, performance.now() - start);
    }
    return least;
  };
  for (const piece of pieces) {
    const short = time(piece.repeat(Math.ceil(16_000 / piece.length)));
    const long = time(piece.repeat(Math.ceil(128_000 / piece.length)));
    // Eight times the text: a quadratic pattern would take 64 times as long.
    assert.ok(long < 30 * Math.max(short, 5), piece + ': ' + short + ' ms, then ' + long + ' ms');
  }
});

test('a caption is told from a sentence that opens with the same words', () => {
  const captions = {
    '표 2-3. 변수의 요약': 'table 2-3',
    '<표 2-3> 변수의 요약': 'table 2-3',
    '[그림 1] 연구의 흐름': 'figure 1',
    '【표 1】 결과': 'table 1',
    '그림 4 연구의 흐름': 'figure 4',
    'Figure 3: Loads by month': 'figure 3',
    'Table A1 Constants': 'table A1',
    'TABLE IV. RESULTS': 'table IV',
    'Fig. 2 | The apparatus': 'figure 2',
  };
  for (const [text, expected] of Object.entries(captions))
    assert.deepEqual(targets([...body(100, 4), row(text, 150, 300)]), [expected], text);
  for (const text of [
    '표 2 는 변수들 간의 상관관계를 보여준다.',
    '그림 1에서 보듯이',
    '<표 1>은 결과이다',
    '(표 1)을 보면',
    'Table 2 shows the errors',
    'Figure 3 and the text',
    'Table 10: Operators (continued)',
    '표 3 (계속)',
    'fig.1',
  ])
    assert.deepEqual(targets([...body(100, 4), row(text, 150, 300)]), [], text);
});

test('a line that goes on with a paragraph is no caption', () => {
  const lines = body(100, 3);
  assert.deepEqual(
    targets([...lines, row('Table 9. It also holds the constants of the model and the', 72, 142, 528)]),
    [],
  );
});

test('entries of a list of tables are no captions', () => {
  const list = [1, 2, 3, 4].flatMap((number) => [
    row('<표 1-' + number + '> 제목의 글', 72, 100 + 18 * number, 200),
    row(String(10 + number), 515, 100 + 18 * number, 528),
  ]);
  assert.deepEqual(targets([...body(400, 4), ...list]), []);
  assert.deepEqual(targets([...body(400, 4), row('표 1. 제목 ........ 12', 72, 100, 528)]), []);
});

test('of two captions with one name on a page, the one punctuated like the others is kept', () => {
  const rows = [
    row('Table 9. LaTeX also provides non-Latin letters for the languages that', 72, 60, 528),
    ...body(74, 3),
    row('Table 9: Common diacritics', 200, 300),
    row('Table 10: Letters', 200, 500),
  ];
  const [first] = targetsOn(rows, 600);
  assert.equal(rows[first.row].printed, 'Table 9: Common diacritics');
  assert.deepEqual(targets(rows), ['table 9', 'table 10']);
});

test('an equation number stands at the right edge of its column behind an equation', () => {
  const equation = [row('Q = UA (T - t)', 220, 200, 330), row('(4)', 513, 200, 528)];
  assert.deepEqual(targets([...body(100, 4), ...equation]), ['equation 4']);
  assert.deepEqual(targets([...body(100, 4), equation[0], row('(4)', 400, 200, 415)]), [], 'inside the column');
  assert.deepEqual(targets([...body(100, 4), equation[1]]), [], 'with nothing before it');
  const heads = [1, 2, 3].map((number) => row('(' + number + ')', 72 + 147 * number, 200, 87 + 147 * number));
  assert.deepEqual(targets([...body(100, 4), ...heads]), [], 'the heads of columns');
});

test('a name leads to its only caption, a sure one before a doubtful one, and nowhere when two fit', () => {
  const page = (...lines) =>
    targetsOn([...body(100, 4), ...lines.map((text, at) => row(text, 150, 300 + 60 * at))], 600);
  const choose = (found, labels) => chooseTarget(nameTargets(found), 'table', labels)?.printed ?? null;
  assert.equal(choose(page('Table 1: One'), ['1']), '1');
  assert.equal(choose(page('Table 1: One', 'Table 1: Two'), ['1']), null);
  assert.equal(choose(page('Table 1: One'), ['2']), null);
  assert.equal(choose(page('Table 3: One'), ['3a', '3']), '3');
  const found = page('Table 1 One', 'Table 1: Two');
  assert.equal(chooseTarget(nameTargets(found), 'table', ['1']), found[1]);
});

test('a destination tells its kind by its name, and its object by the words on the link or by its place', () => {
  const kinds = {
    'figure.caption.3': 'figure',
    'table.2': 'table',
    'equation.2.4': 'equation',
    'AMS.7': 'equation',
    'fig:flow': 'figure',
    'tbl-cases': 'table',
    'section.2': null,
    'cite.brown': null,
  };
  for (const [name, kind] of Object.entries(kinds)) assert.equal(destinationKind(name), kind, name);
  assert.equal(destinationKind(undefined), null);
  const rows = [...body(60, 4), row('Table 1: One', 150, 300), row('Table 2: Two', 150, 500)];
  const found = targetsOn(rows, 600);
  const meant = (labels, y) => destinationTarget(rows, found, 'table', labels, { x: 72, y }, 600)?.printed ?? null;
  assert.equal(meant(['2'], 280), '2', 'the words settle it');
  assert.equal(meant(['7'], 280), null, 'a page without that number is no answer');
  assert.equal(meant(null, 280), '1');
  assert.equal(meant(null, 400), '2');
  assert.equal(meant(null, 600), null);
});
