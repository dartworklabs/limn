/** Where a page's printed references stand among the PDF's own links. Boxes are [left, top, width, height]. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { isTaken, linksBefore } from '../../src/limn/viewer/js/pdf/rules-reference-order.ts';

const TALL = 0.014;
/** Two columns of five lines each, the left one first. */
const LINES = [0.1, 0.55].flatMap((left) => [0.1, 0.12, 0.14, 0.16, 0.18].map((top) => [left, top, 0.35, TALL]));

test('on one line the reference further left comes first', () => {
  const link = [0.3, 0.1, 0.02, TALL];
  assert.equal(linksBefore([0.15, 0.1, 0.06, TALL], [link], LINES), 0);
  assert.equal(linksBefore([0.36, 0.1, 0.06, TALL], [link], LINES), 1);
});

test('a link a little higher or lower than the words beside it is on their line', () => {
  const link = [0.3, 0.103, 0.02, 0.009];
  assert.equal(linksBefore([0.15, 0.1, 0.06, TALL], [link], LINES), 0);
  assert.equal(linksBefore([0.36, 0.1, 0.06, TALL], [link], LINES), 1);
});

test('the whole left column comes before the right one', () => {
  const links = [
    [0.2, 0.12, 0.02, TALL],
    [0.2, 0.18, 0.02, TALL],
    [0.7, 0.16, 0.02, TALL],
  ];
  assert.equal(linksBefore([0.6, 0.1, 0.06, TALL], links, LINES), 2);
  assert.equal(linksBefore([0.6, 0.18, 0.06, TALL], links, LINES), 3);
  assert.equal(linksBefore([0.12, 0.16, 0.06, TALL], links, LINES), 1);
});

test('references put in one after another among links stand in the order of the page', () => {
  const spots = LINES.flatMap(([left, top], line) =>
    [0, 1, 2].map((at) => ({ line, box: [left + 0.1 * at, top, 0.05, TALL] })),
  );
  for (let turn = 0; turn < 3; turn++) {
    const links = spots.filter((_, index) => index % 3 === turn).map(({ box }) => box);
    for (const { box } of spots.filter((_, index) => index % 3 !== turn)) {
      const before = spots.filter(
        (spot) => links.includes(spot.box) && spots.findIndex((other) => other.box === box) > spots.indexOf(spot),
      );
      assert.equal(linksBefore(box, links, LINES), before.length);
    }
  }
});

test('a link lies on a reference only where they really share a spot', () => {
  const words = [0.2, 0.1, 0.06, TALL];
  assert.equal(isTaken(words, [[0.24, 0.101, 0.01, 0.01]]), true);
  assert.equal(isTaken(words, [[0.26, 0.1, 0.05, TALL]]), false, 'beside it');
  assert.equal(isTaken(words, [[0.2, 0.112, 0.06, TALL]]), false, 'the line below, whose box meets it at the edge');
  assert.equal(isTaken(words, []), false);
});
