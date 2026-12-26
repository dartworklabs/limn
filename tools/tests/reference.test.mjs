/** Citation targets use PDF points, so the same geometry must work at different font sizes and margins. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { citationLines } from '../../src/limn/viewer/js/pdf/rules-reference.ts';

/** A horizontal piece as measured by the viewer's PDF text search. */
function line(t, x0, y, size = 10, width = 150) {
  return { t, box: { x0, x1: x0 + width, y, size, ang: 0 } };
}

test('varying pitch, label inset and entry length never pick the preceding line or an adjacent column', () => {
  let seed = 182;
  const random = () => (seed = (seed * 48271) % 2147483647) / 2147483647;
  for (let i = 0; i < 100; i++) {
    const size = 8 + 6 * random();
    const x = 50 + 50 * random();
    const y = 600 + 30 * random();
    const left = x + size * random();
    const hanging = left + size * 1.6;
    const pitch = size * (1.05 + 0.4 * random());
    const baseline = y - size * (0.92 + 0.85 * random());
    const target = Array.from({ length: 1 + Math.floor(random() * 6) }, (_, index) =>
      line(index ? 'Continuation.' : '[19] Target.', index ? hanging : left, baseline - index * pitch, size),
    );
    const lines = [
      line('[18] Previous.', left, baseline + 2 * pitch, size),
      line('Previous continuation.', hanging, baseline + pitch, size),
      ...target.flatMap((item) => [line('[30] Right.', left + 200, item.box.y, size), item]),
      line('[20] Next.', left, baseline - target.length * pitch, size),
    ];
    assert.deepEqual(
      citationLines(lines, { x, y }, 'cite.0@key'),
      { boxes: target.map((item) => item.box), number: '19' },
      'seed 182, case ' + i,
    );
  }
});

test('a separately typeset label joins only its own row, and a named author-year citation has a start cue', () => {
  const author = line('Brown, Anne (2026).', 72, 590);
  assert.deepEqual(citationLines([author], { x: 72, y: 600 }, 'cite.brown'), { boxes: [author.box], number: null });
  const label = line('[1]', 72, 585, 10, 10);
  const title = line('A sufficiently long title. 2025.', 95, 585);
  const next = line('[2] Next.', 72, 570);
  const beside = line('A title two ems from the label. 2025.', 91, 585);
  assert.equal(citationLines([label, beside, next], { x: 72, y: 600 }, 'cite.key')?.number, '1');
  assert.deepEqual(citationLines([label, title, next], { x: 72, y: 600 }), {
    boxes: [{ ...label.box, x1: title.box.x1 }],
    number: '1',
  });
});

test('an author-year entry is known by a year on any of its own lines, never by one of the next entry', () => {
  // plainnat ends an entry with its year, so a first line of names alone is the usual one
  const names = line('Mina Kim, Joon Park, and Ada Reyes. A field study of', 72, 588);
  const wrapped = [line('classroom ventilation. Building Notes, 12(3):', 82, 576), line('45-61, 2021.', 82, 564)];
  const next = line('Sora Lee. Another title.', 72, 546);
  const point = { x: 72, y: 600 };
  assert.deepEqual(citationLines([names, ...wrapped, next], point, 'cite.kim'), {
    boxes: [names, ...wrapped].map((item) => item.box),
    number: null,
  });
  const undated = line('Mina Kim. A title with no year', 72, 588);
  const following = [line('Sora Lee. Another title.', 72, 576), line('Notes, 2020.', 82, 564)];
  assert.equal(citationLines([undated, ...following], point, 'cite.kim'), null);
  assert.equal(citationLines([names, line('45-61, 2021.', 82, 540)], point, 'cite.kim'), null);
});

test('a link set over the empty label of an author-year entry finds the entry that starts right of it', () => {
  // natbib in a 10pt article: the anchor stands two ems left of the entry and an em and a half over its first line
  const entry = (y, ...words) =>
    words.map((text, index) => line(text, index ? 61.93 : 51.02, y - 13.93 * index, 10.91));
  const lee = entry(
    495.81,
    'sora lee and jun han. heating energy in korean apart-',
    'ments. energy, 240:110-121, 2021.',
  );
  const park = entry(
    454.86,
    'jisoo park and hyun moon. window opening after',
    'renovation. building, 158:12-24,',
    '2019.',
  );
  for (const [y, target] of [
    [511.795, lee],
    [470.853, park],
  ]) {
    assert.deepEqual(citationLines([...lee, ...park], { x: 29.205, y }, 'cite.key'), {
      boxes: target.map((item) => item.box),
      number: null,
    });
  }
  // An anchor at the entry's own edge, close over its first line: the second line starts no entry.
  const near = { x: 51.02, y: 495.81 + 0.7 * 10.91 };
  const dated = entry(495.81, 'sora lee, 2021. heating energy in korean apart-', 'ments. energy, 240:110-121, 2021.');
  dated[1].box.y = 495.81 - 1.1 * 10.91;
  assert.equal(citationLines(dated, near, 'cite.key')?.boxes.length, 2);
});

test('an entry of a double-spaced manuscript, and one far right of its empty label, are found with all lines', () => {
  const wide = (label, y) => [
    line(label + ' Names and a title that', 72, y),
    line('wraps over the line, 2021.', 88, y - 20),
  ];
  const lines = [...wide('[1]', 600), ...wide('[2]', 560), ...wide('[3]', 520)];
  assert.deepEqual(citationLines(lines, { x: 72, y: 581 }, 'cite.two'), {
    boxes: lines.slice(2, 4).map((item) => item.box),
    number: '2',
  });
  const entry = [line('smith, s. on the error of flow in', 99, 588), line('steady systems, 2001.', 110, 574)];
  assert.equal(citationLines(entry, { x: 74, y: 600 }, 'cite.smith')?.boxes.length, 2);
});

test('a named citation finds its entry in each style of label', () => {
  const styles = {
    'the alpha style, its label apart from the text': [
      [
        line('[sch87]', 72, 588, 10, 30),
        line('c.-p. schnorr. a hierarchy of', 112, 588),
        line('algorithms, 1987.', 112, 576),
      ],
      [line('[lll82]', 72, 560, 10, 30), line('a. k. lenstra. factoring', 112, 560)],
    ],
    'round brackets': [
      [line('(1) abarca, a.; mena, m. synthesis of', 72, 588), line('mono complexes. 2000, 39.', 88, 576)],
      [line('(2) next, a. another title', 72, 560)],
    ],
    'a list set in from the margin': [
      [line('[2] scrbook: the komascript classes', 103, 588)],
      [line('[3] cite: the cite package', 103, 569)],
    ],
    'entries set flush and parted by a blank': [
      [
        line('araujo, l. c. a classe: modelo de', 72, 588),
        line('trabalhos. 2015. disponivel em:', 72, 576),
        line('example.com', 72, 564),
      ],
      [line('associacao. resumo', 72, 542), line('apresentacao. 2003.', 72, 530)],
    ],
    'a number set to the right edge of the list, 8. over 10.': [
      [line('8. rossi, r. on the tests of coils. a', 77, 590), line('title that wraps, 18(3), 2008', 91, 578)],
      [line('10. novak, n. on the drift', 72, 566)],
    ],
    'the last entry of a list set flush': [
      [
        line('lyu, j. tabulars and arrays with', 72, 588),
        line('latex3. [s. l.: s. n.], 2025. disponivel em:', 72, 576),
        line('example.com. acesso em: 14 mar. 2025.', 72, 564),
      ],
      [],
    ],
    'a long label on one line with its text': [
      [
        line('[lam94] l. lamport. a document preparation system. addison', 72, 588),
        line('second edition, 1994.', 116, 576),
      ],
      [line('[wil96] p. wilson. the next', 72, 554)],
    ],
    'a year at the start of the last line': [
      [
        line('[4] r. whitney. authors guide', 72, 588),
        line('10(3):378-385, november', 88, 576),
        line('1989. example.com', 88, 564),
      ],
      [line('[5] t. zandt. the next', 72, 548)],
    ],
  };
  for (const [style, [entry, next]] of Object.entries(styles)) {
    const boxes = entry.map((item) => item.box);
    if (/apart/.test(style)) boxes.splice(0, 2, { ...boxes[0], x1: boxes[1].x1 });
    assert.deepEqual(citationLines([...entry, ...next], { x: 72, y: 602 }, 'cite.key')?.boxes, boxes, style);
  }
});

test('entries of one line each, set flush, are not taken for the lines of one entry', () => {
  const list = ['adams, 1901, apj, 1, 101', 'brown, 1902, mnras, 2, 202', 'clark, 1903, nat, 3, 303'];
  const tight = [
    line('references', 72, 612),
    ...list.map((text, at) => line(text, 72, 588 - 12 * at)),
    line('appendix', 72, 520),
  ];
  assert.deepEqual(citationLines(tight, { x: 72, y: 600 }, 'cite.key')?.boxes, [tight[1].box]);
  assert.deepEqual(citationLines(tight, { x: 72, y: 588 }, 'cite.key')?.boxes, [tight[2].box]);
  const apart = [
    line('adams, 1901.', 72, 588),
    line('brown, b. another', 72, 566),
    line('title. 1902.', 72, 554),
    line('clark', 72, 532),
  ];
  assert.deepEqual(citationLines(apart, { x: 72, y: 600 }, 'cite.key')?.boxes, [apart[0].box]);
});

test('the label of a double-spaced list may stand a little lower than two lines under its link', () => {
  const entry = [line('[6] weber, w. on the noise of', 77, 578), line('fans. journal, 16(3), 2006.', 92, 554)];
  const lines = [line('2005.', 92, 606), ...entry, line('[7] tanaka, t.', 77, 530)];
  assert.deepEqual(
    citationLines(lines, { x: 72, y: 602.4 }, 'cite.key')?.boxes,
    entry.map((item) => item.box),
  );
});

test('a line that the search splits at a wide word space is one line of its entry', () => {
  const entry = [
    line('[3] p. maragos.', 72, 588, 10, 80),
    line('pattern spectrum and', 158, 588, 10, 100),
    line('representation.', 88, 576, 10, 70),
    line('ieee trans., 1989.', 164, 576, 10, 90),
  ];
  const across = line('[9] of the other column', 320, 588);
  assert.deepEqual(citationLines([...entry, across], { x: 72, y: 600 }, 'cite.key')?.boxes, [
    { ...entry[0].box, x1: 258 },
    { ...entry[2].box, x1: 254 },
  ]);
});

test('direct links follow the printed label even when the fixed top margin spans more than a line', () => {
  for (const size of [6, 7, 8, 10, 11, 12, 14]) {
    const lines = [1, 2, 3].map((number) =>
      line('[' + number + '] A. Author, “Title,” Journal, 2025.', 72, 700 - number * 1.308 * size, size),
    );
    for (const [index, entry] of lines.entries()) {
      const point = { x: 72, y: entry.box.y + 10 + size * 0.658 };
      assert.deepEqual(citationLines(lines, point), { number: String(index + 1), boxes: [entry.box] });
    }
  }
});

test('direct links ignore quantities, distant or reversed labels, skipped numbers and competing starts', () => {
  const point = { x: 72, y: 600 };
  const numbered = line('[2] A. Author, “Title,” Journal, 2025.', 72, 583);
  const demand = line('[2] Hourly demand must stay under 1500 kW.', 72, 583);
  const following = line('[3] Another item.', 72, 565);
  for (const rows of [
    [demand, line('[1] Elsewhere.', 72, 280)],
    [demand, following],
    [line('[2] Output of 2025 kW.', 72, 583), following],
    [line('[2] Complete by 2025.', 72, 583), following],
    [numbered, line('[3] Far away.', 72, 280)],
    [numbered, line('[1] Reversed.', 72, 565)],
    [numbered, line('[4] Skipped.', 72, 565), line('[3] Further.', 72, 550)],
    [numbered, line('[1] Overlap.', 72, 584), following],
  ]) {
    assert.equal(citationLines(rows, point), null);
  }
});

test('a volume can immediately follow the year on a bibliography page without a heading', () => {
  const previous = line('[1] Previous item.', 72, 600);
  for (const year of ['2025;', '(2025)']) {
    const target = line(`[2] Lee A. Title. J Med. ${year}12(3):123–7.`, 72, 583);
    assert.deepEqual(citationLines([previous, target], { x: 72, y: 600 }), { number: '2', boxes: [target.box] });
  }
});

for (const quantity of ['2000.5', '2000,5']) {
  test(`a direct link to ${quantity} kW has no publication year`, () => {
    const notes = [
      line('[1] Record the peak.', 72, 600),
      line(`[2] At full load, ${quantity} kW is the limit.`, 72, 583),
    ];
    assert.equal(citationLines(notes, { x: 72, y: 600 }), null);
  });
}

test('other named links, stray numbers, ambiguous and invalid positions leave the page unmarked', () => {
  const first = line('[2] Article.', 72, 585);
  const entries = [first, line('[3] Next.', 72, 568)];
  const point = { x: 72, y: 600 };
  for (const name of ['figure.2', 'equation.1', 'cite.', 'section.19']) {
    assert.equal(citationLines(entries, point, name), null);
  }
  for (const lines of [entries, [first], [line('Figure 2: Chart.', 72, 585)], [first, ...entries]]) {
    assert.equal(citationLines(lines, point), null);
  }
  assert.equal(citationLines([first, ...entries], point, 'cite.alpha'), null);
  for (const anchor of [
    { x: NaN, y: 600 },
    { x: 300, y: 600 },
    { x: 72, y: 630 },
  ]) {
    assert.equal(citationLines(entries, anchor, 'cite.0@key'), null);
  }
});
