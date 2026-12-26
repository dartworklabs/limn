// When the server's picture of a page stands in for its canvas (src/limn/viewer/js/pdf/rules-lost-ink.ts).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CELLS_ACROSS, isEmpty, isFlat, lacksInk } from '../../src/limn/viewer/js/pdf/rules-lost-ink.ts';
const ROWS = 64,
  WHITE = [255, 255, 255],
  BLACK = [0, 0, 0],
  WORDS = [215, 215, 215]; // the mean colour of a cell that a line of text crosses
/** The cells of a page, each with the colour that colourAt(column, row) gives, white where it gives none. */
function page(colourAt) {
  const cells = new Uint8ClampedArray(CELLS_ACROSS * ROWS * 4).fill(255);
  for (let i = 0; i < CELLS_ACROSS * ROWS; i++)
    cells.set(colourAt(i % CELLS_ACROSS, Math.floor(i / CELLS_ACROSS)) ?? WHITE, i * 4);
  return cells;
}
/** Whether a cell is on a line of text: every other row, inside the margins. */
const isText = (x, y) => y % 2 === 0 && y > 4 && y < 60 && x > 5 && x < 42;
const paper = page(() => WHITE),
  text = page((x, y) => (isText(x, y) ? WORDS : null));

test('a dark spot of the picture that is bare paper on the canvas is a loss, however small', () => {
  const logo = page((x, y) => (x === 7 && y === 7 ? BLACK : isText(x, y) ? WORDS : null));
  assert.equal(lacksInk(text, logo), true);
  assert.equal(lacksInk(logo, logo), false);
});

test('missing text is a loss once it is a good part of the page', () => {
  const upTo = (row) => page((x, y) => (isText(x, y) && y < row ? WORDS : null));
  assert.equal(lacksInk(paper, text), true);
  assert.equal(lacksInk(upTo(30), text), true);
  assert.equal(lacksInk(upTo(56), text), false);
});

test('the faint borders of links, which the picture alone has, are no loss', () => {
  const BORDER = [209, 255, 255],
    linked = page((x, y) => (isText(x, y) ? WORDS : y === 9 && x > 10 && x < 30 ? BORDER : null));
  assert.equal(lacksInk(text, linked), false);
});

test('a page that shows its ink in any other colour or sharpness lacks nothing', () => {
  let seed = 7;
  const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  for (let round = 0; round < 200; round++) {
    const picture = page(() => (random() < 0.5 ? [0, 0, 0].map(() => Math.floor(random() * 256)) : null)),
      drawn = picture.map((value, i) => (i % 4 === 3 || value === 255 ? value : Math.floor(random() * 250)));
    assert.equal(lacksInk(drawn, picture), false);
    assert.equal(lacksInk(picture, paper), false);
  }
});

test('a canvas is bare in any one colour, and not with one other cell', () => {
  assert.equal(isFlat(paper), true);
  assert.equal(isFlat(page(() => BLACK)), true);
  assert.equal(isFlat(page((x, y) => (x === 47 && y === 63 ? BLACK : null))), false);
});

test('only a bitmap with nothing in it reads as empty', () => {
  assert.equal(isEmpty(page(() => BLACK)), true);
  assert.equal(isEmpty(paper), false);
  assert.equal(isEmpty(page((x, y) => (x === 7 && y === 7 ? WORDS : BLACK))), false);
});
