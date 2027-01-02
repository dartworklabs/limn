/** References a PDF only prints: which words name a figure, a table or an equation, and which caption or number is meant. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { chooseTarget, nameTargets, targetsOn } from '../../src/limn/viewer/js/pdf/rules-caption.ts';
import { destinationKind, destinationTarget, isOtherObject } from '../../src/limn/viewer/js/pdf/rules-destination.ts';
import { bareLabels, mentionsIn } from '../../src/limn/viewer/js/pdf/rules-mention.ts';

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
    'Tables I and II show': ['Tables I = table i', 'II = table ii'],
    'Tables I, II, and IV': ['Tables I = table i', 'II = table ii', 'IV = table iv'],
    'Tables II-IV': ['Tables II = table ii', 'IV = table iv'],
    'Tables I-V': ['Tables I = table i', 'V = table v'],
    'Tables I and in the text': ['Tables I = table i'],
    'Tables II, i.e. the errors': ['Tables II = table ii'],
    'Table II-A lists': ['Table II-A = table iia|ii'],
    'the figure 3 shows': ['figure 3 = figure 3'],
    '표 3 회귀분석': ['표 3 = table 3'],
    '그림 3 위의': ['그림 3 = figure 3'],
    '그림 3대로': ['그림 3 = figure 3'],
    '(Kim et al., 2019; Fig. 1)': ['Fig. 1 = figure 1'],
    'found before [3]. 그림 2는': ['그림 2 = figure 2'],
    'In contrast to [3], Table 2 lists': ['Table 2 = table 2'],
    'Fig. 3 in the appendix': ['Fig. 3 = figure 3'],
    'Fig. 3 of the paper': ['Fig. 3 = figure 3'],
    'measured (2015-2020, Fig. 1)': ['Fig. 1 = figure 1'],
    'Fig. 3 of Part A': ['Fig. 3 = figure 3'],
    'Table 2 in Section 3 [5]': ['Table 2 = table 2'],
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
    '표 5명',
    '표 3회를',
    '표 2배',
    '그림 2번',
    '그림 3차원',
    '표 3단계',
    '표 3 kg',
    'set the table 4 times',
    'a figure 8 loop',
    'The equation 2 + 2',
  ])
    assert.deepEqual(
      named(text).filter((item) => !item.startsWith('표 1 =')),
      [],
      text,
    );
});

test('the figure of another work is no reference to this document', () => {
  for (const text of [
    '[12, Fig. 1]',
    '[3, 7, Figs. 1 and 2]',
    '[KL+20, Table 2]',
    '[3, 그림 2]',
    '[3] 그림 2',
    'Smith (2019) Fig. 2',
    '(Kim et al., 2019, Fig. 1)',
    '(Kim, 2019b, p. 4, Fig. 1 and Table 2)',
    'Figs. 1 and 2 of [5]',
    'Figure 1 of the Supplementary Material',
    'Table 2 in the supporting information',
    'Fig. 3 of Smith (2019)',
    'Fig. 3(a) in Kim et al. (2019)',
    'Fig. 3 from Smith and Kim, 2019',
    'Fig. 3 of Smith et al. [5]',
    'Fig. 2 of their paper',
    'Supp. Fig. 1',
    'Suppl. Table 1',
    'Supporting Information Fig. 1',
    '보충자료 그림 1',
  ])
    assert.deepEqual(named(text), [], text);
  assert.deepEqual(named('Tables 1 and 30 participants'), ['Tables 1 = table 1']);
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
    '[12, fig. 1 ',
    '(kim, 2019 table 2 ',
    'fig. 1 of Kim ',
    'Kim and ',
    '[1, ',
  ];
  // The process's own CPU time: on a busy machine the clock also counts what other programs take.
  const spent = () => {
    const { user, system } = process.cpuUsage();
    return (user + system) / 1000;
  };
  const time = (text) => {
    let least = Infinity;
    for (let i = 0; i < 3; i++) {
      const start = spent();
      mentionsIn(text.toLowerCase(), text);
      targetsOn([row(text, 72, 100, 528)], 600);
      least = Math.min(least, spent() - start);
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

test('a name alone on the last line of a ragged paragraph is no caption', () => {
  const ragged = [row('as the first run of it shows, in', 72, 200, 230), row('Figure 1.', 72, 214, 112)];
  assert.deepEqual(targets([...body(100, 4), ...ragged]), []);
  assert.deepEqual(targets([...body(100, 4), ragged[0], row('Figure 1.', 72, 240, 112)]), ['figure 1'], 'set apart');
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

test('an equation number stands at the left edge too, and close to an equation as wide as its column', () => {
  const lines = (...rows) => targets([...body(100, 4), ...rows, ...body(260, 4)]);
  assert.deepEqual(lines(row('(4)', 72, 200, 87), row('Q = UA (T - t)', 220, 200, 330)), ['equation 4']);
  assert.deepEqual(lines(row('(4)', 72, 200, 87), row('we then compare the two of them', 95, 200, 300)), [], 'a list');
  assert.deepEqual(lines(row('+ k + l + m + n', 300, 200, 503), row('(5)', 513, 200, 528)), ['equation 5']);
  assert.deepEqual(lines(row('+ k + l + m + n (6)', 300, 200, 528)), ['equation 6']);
  assert.deepEqual(lines(row('as we have seen in (6)', 300, 200, 528)), [], 'words before it');
  const permanent = row('(−1)|I| per A(I|I) det A(I ∪ {l}|I ∪ {l})', 300, 200, 503);
  assert.deepEqual(lines(permanent, row('(7)', 513, 200, 528)), ['equation 7'], 'a word in the equation');
  assert.deepEqual(lines(row('where the rank of M = 3 is used', 300, 200, 503), row('(7)', 513, 200, 528)), []);
});

test('what the other column prints at the same height does not hide a caption', () => {
  const side = (left, right, skip) =>
    Array.from({ length: 30 }, (_, index) => index)
      .filter((index) => !skip.includes(index))
      .map((index) => row('Text of a column that runs from edge to edge', left, 100 + 14 * index, right));
  const left = [...side(60, 290, [5]), row('TABLE IV', 155, 170, 195)];
  assert.deepEqual(targets([...left, ...side(310, 540, [])]), ['table IV']);
  const captions = [row('Figure 1: A plot', 60, 170, 200), row('Figure 2: A plot', 60, 198, 200)];
  const numbers = [
    row('a = b', 380, 170, 420),
    row('(6)', 525, 170),
    row('c = d', 380, 184, 420),
    row('(7)', 525, 184),
  ];
  assert.deepEqual(
    targets([...side(60, 290, [4, 5, 6, 7, 8]), ...captions, ...side(310, 540, [4, 5, 6, 7, 8]), ...numbers]),
    ['figure 1', 'figure 2', 'equation 6', 'equation 7'],
  );
});

test('an equation that prints only the numbers of its parts is known by its own number', () => {
  const line = (number, base) => [row('a = b', 200, base, 240), row('(' + number + ')', 505, base, 528)];
  const page = (...numbers) => [...body(60, 3), ...numbers.flatMap((number, at) => line(number, 200 + 20 * at))];
  assert.deepEqual(targets(page('4a', '4b', '4c')), ['equation 4a', 'equation 4', 'equation 4b', 'equation 4c']);
  assert.deepEqual(targets(page('4', '4a', '4b')), ['equation 4', 'equation 4a', 'equation 4b']);
  assert.deepEqual(targets(page('4a')), ['equation 4a'], 'one part may be a variant of another equation');
  const found = (...pages) =>
    chooseTarget(nameTargets(pages.flatMap((numbers) => targetsOn(page(...numbers), 600))), 'equation', ['4']);
  assert.deepEqual(found(['4a', '4b'], ['4c', '4d']).parts, [4, 6], 'it is named where it begins');
  assert.equal(found(['4a', '4b'], ['4']).parts, undefined, 'a number of its own comes first');
});

test('a destination named after another counter is no figure, whatever is printed beside the link', () => {
  for (const name of ['cite.smith2019', 'section.2', 'theorem.4', 'cite.0@key']) assert.ok(isOtherObject(name), name);
  for (const name of ['figure.2', 'equation.2.4', 'fig:flow', '_Ref123', 'G1.1', undefined])
    assert.ok(!isOtherObject(name), String(name));
});

test('the words of a link are a number with or without its kind', () => {
  const cases = { '(6)': ['6'], 6: ['6'], '2b': ['2b', '2'], iv: ['iv'], 'fig. 3a': ['3a', '3'], '(a.1),': ['a.1'] };
  for (const [text, labels] of Object.entries(cases)) assert.deepEqual(bareLabels(text), labels, text);
  for (const text of ['', 'the model', 'section 2 and 3', '6 of them', 'smith 2019'])
    assert.equal(bareLabels(text), null);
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

test('a sentence that opens a page with a name does not take it from the caption', () => {
  const sentence = targetsOn(
    [row('Table II. We then compare the two models on the', 72, 72, 528), ...body(86, 4)],
    600,
  );
  assert.equal(sentence.length, 1, 'the line alone has the form of a caption');
  const captions = (...lines) => lines.flatMap((text) => targetsOn([...body(400, 4), row(text, 150, 300)], 600));
  const styles = {
    'TABLE II': ['TABLE I', 'TABLE II', 'TABLE III'],
    'Table II Errors of the models': ['Table I Loads', 'Table II Errors of the models'],
    'Table II: Errors': ['Table I: Loads', 'Table II: Errors'],
    'TABLE II. ERRORS': ['TABLE I. LOADS', 'TABLE II. ERRORS'],
    'Table II': ['Table I', 'Table II'],
  };
  for (const [caption, lines] of Object.entries(styles)) {
    const own = captions(...lines);
    const chosen = chooseTarget(nameTargets([...sentence, ...own]), 'table', ['ii']);
    assert.equal(chosen, own[1], caption);
  }
  // Hangul prints 그림 with a space in one caption and without it in the next: one form all the same.
  const spaced = captions('그 림 1 순서', '그림 2 배치', '그림 3 모형', '그 림. 2 우리는', '그 림. 4 다음');
  assert.equal(chooseTarget(nameTargets(spaced), 'figure', ['2']), spaced[1]);
  // One of each tells nothing: no link is better than a wrong one.
  assert.equal(chooseTarget(nameTargets([...sentence, ...captions('TABLE II')]), 'table', ['ii']), null);
  // The usual form names one and the surer form another.
  const mixed = captions('Table 1 Loads', 'Table 3 Errors', 'Table 1: Loads');
  assert.equal(chooseTarget(nameTargets(mixed), 'table', ['1']), null);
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
  const twice = [
    row('Table 2. We compare the two models here and find that the', 72, 60, 528),
    ...body(74, 4),
    row('Table 1. One model', 150, 300),
    row('Table 2. Two models', 150, 500),
  ];
  const lead = (y) => destinationTarget(twice, targetsOn(twice, 600), 'table', ['2'], y && { x: 72, y }, 600)?.row;
  assert.equal(lead(280), 6, 'of two lines with the name, the one the destination stands at');
  assert.equal(lead(null), undefined);
});
