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
  assert.deepEqual(citationLines([label, title, next], { x: 72, y: 600 }), {
    boxes: [{ ...label.box, x1: title.box.x1 }],
    number: '1',
  });
});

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
