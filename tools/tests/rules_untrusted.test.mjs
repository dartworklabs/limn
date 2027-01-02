/** What the viewer takes from a manuscript it does not trust: the attributes of a drawing made from a diagram's text,
 * and the links a PDF carries. Each case is known to be good or bad by how it was made. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { holds, pulled } from './viewer_rules.mjs';

const { drawingAttribute, internalReference } = pulled(['drawingAttribute', 'internalReference']);

const ARGUMENTS = { M: 2, L: 2, H: 1, V: 1, Q: 4, C: 6 };
/** A number a drawing may hold, as the worker writes it. */
const place = (random) => `${random.chance(0.3) ? '-' : ''}${random.int(0, 9999)}${random.pick(['', '.5', '.123456'])}`;
/** One segment of a path: its letter and its numbers. */
function segment(random, letter) {
  if (letter === 'Z') return 'Z';
  if (letter !== 'A') return letter + Array.from({ length: ARGUMENTS[letter] }, () => place(random)).join(',');
  const radius = () => place(random).replace('-', '');
  return `A${radius()},${radius()},${place(random)},${random.int(0, 1)},${random.int(0, 1)},${place(random)},${place(random)}`;
}

test('a path of whole segments is drawn, and one with a broken segment is not', () => {
  const BROKEN = [
    'L1',
    'L1,2,3',
    'H',
    'L1,x',
    'L1,1e3',
    'L1,NaN',
    'A-1,2,0,0,1,3,4',
    'A1,-2,0,0,1,3,4',
    'A1,2,0,2,1,3,4',
  ];
  BROKEN.push('A1,2,0,0,5,3,4', 'l1,2', 'L1,2;', 'L1,2url(#a)', 'L123456,1', 'Z1', 'C1,2,3,4,5', 'Q1,2,3');
  holds(
    3000,
    (random) => {
      const parts = ['M', ...random.many(0, 6, () => random.pick([...'MLHVQCAZ']))].map((letter) =>
          segment(random, letter),
        ),
        broken = random.pick(BROKEN),
        at = random.int(1, parts.length);
      return { good: parts.join(''), bad: [...parts.slice(0, at), broken, ...parts.slice(at)].join('') };
    },
    ({ good, bad }) => {
      assert.equal(drawingAttribute('d', good), true);
      assert.equal(drawingAttribute('d', bad), false);
    },
  );
  assert.equal(drawingAttribute('d', 'L1,2'), false);
  assert.equal(drawingAttribute('d', ''), false);
  const long = (count) => 'M1,2' + 'L1,2'.repeat(count);
  assert.equal(drawingAttribute('d', long(4095)), true);
  assert.equal(drawingAttribute('d', long(4096)), false);
});

test('a drawing keeps the few attributes its shapes need, each only with a value of its kind', () => {
  const TAKES = {
    fill: ['none', '#00ff7F'],
    stroke: ['none', '#123456'],
    'stroke-width': ['0', '1.5', '8'],
    'stroke-linecap': ['butt', 'round', 'square'],
    'stroke-dasharray': ['3', '3,4', '10, 12'],
    'text-anchor': ['start', 'middle', 'end'],
    'font-size': ['12', '14'],
    'font-weight': ['bold'],
    'font-style': ['italic'],
    transform: ['translate(1,2)', 'translate(-1.5,20)'],
    points: ['1,2 3,4', '1,2 3,4 -5,6'],
  };
  const REFUSES = {
    fill: ['#12345', '#1234567', 'red', 'x#123456'],
    'stroke-width': ['-1', '8.5', '2px'],
    'stroke-dasharray': ['3,', '100', '3,4,5'],
    'font-size': ['13', '120', '012'],
    'font-weight': ['bolder', ''],
    'font-style': ['oblique', ''],
    transform: ['translate(1)', 'translate(1,x)', 'translate(x,1)', 'translate(1,2)scale(9)', 'atranslate(1,2)'],
    points: ['1,2', '1,2 3', '1,2 3,x', Array.from({ length: 5000 }, () => '1,2').join(' ')],
  };
  for (const [names, taken, refused] of [
    [
      ['x', 'x1', 'x2', 'y', 'y1', 'y2', 'cx', 'cy'],
      ['0', '-3', '4.5'],
      ['', '1e3', '123456', '3px'],
    ],
    [
      ['r', 'rx', 'ry', 'width', 'height'],
      ['0', '4.5'],
      ['-3', '', '100%'],
    ],
  ])
    for (const name of names) [TAKES[name], REFUSES[name]] = [taken, refused];
  for (const [name, values] of Object.entries(TAKES))
    for (const value of values) assert.equal(drawingAttribute(name, value), true, `${name}=${value}`);
  for (const [name, values] of Object.entries(REFUSES))
    for (const value of values) assert.equal(drawingAttribute(name, value), false, `${name}=${value.slice(0, 40)}`);
  const POISON = ['url(#a)', 'javascript:alert(1)', 'expression(1)', '"><script>', '1;fill:red', 'var(--x)'];
  for (const name of [...Object.keys(TAKES), 'd'])
    for (const value of [...POISON, ...POISON.map((bad) => (TAKES[name]?.[0] ?? 'M1,2') + bad)])
      assert.equal(drawingAttribute(name, value), false, `${name}=${value}`);
  for (const name of ['href', 'xlink:href', 'style', 'onload', 'filter', 'mask', 'id', 'x3', 'dx', 'clip-path'])
    assert.equal(drawingAttribute(name, '1'), null, name);
});

test('of the links of a PDF only one to a place in the same PDF is followed', () => {
  const link = { subtype: 'Link', rect: [1, 2, 3, 4], dest: 'cite.a' },
    ref = { num: 4, gen: 0 },
    takes = (other) => internalReference({ ...link, ...other });
  for (const dest of [
    'cite.a',
    [ref, { name: 'Fit' }],
    [0, { name: 'XYZ' }, 10, 20, null],
    [ref, { name: 'FitR' }, 1, 2, 3, 4],
  ])
    assert.equal(takes({ dest }), true, JSON.stringify(dest));
  const BAD = [
    { subtype: 'Widget' },
    { url: 'https://example.com' },
    { unsafeUrl: 'file:///a' },
    { action: 'NextPage' },
    { dest: undefined },
    { dest: null },
    { dest: '' },
    { rect: '1,2,3,4' },
    { rect: [1, 2, 3] },
    { rect: [1, 2, 3, NaN] },
    ...[
      [ref],
      [ref, { name: 'FitR' }, 1, 2, 3, 4, 5],
      [ref, null],
      [ref, 'Fit'],
      [ref, {}],
      [ref, { name: 7 }],
      [null, { name: 'Fit' }],
      [1.5, { name: 'Fit' }],
      [{ num: 4 }, { name: 'Fit' }],
      [{ num: 4, gen: 'x' }, { name: 'Fit' }],
      [{ num: 'x', gen: 0 }, { name: 'Fit' }],
      [ref, { name: 'XYZ' }, '10', 20, null],
      [ref, { name: 'XYZ' }, Infinity, 20, null],
    ].map((dest) => ({ dest })),
  ];
  for (const other of BAD) assert.equal(takes(other), false, JSON.stringify(other));
  for (const other of [null, undefined, 'Link', {}]) assert.equal(internalReference(other), false);
  for (const name of ['dest', 'rect', 'subtype']) {
    const { [name]: _, ...rest } = link;
    assert.equal(internalReference(rest), false, `no ${name}`);
  }
});
