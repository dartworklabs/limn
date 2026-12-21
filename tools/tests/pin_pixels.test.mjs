import assert from 'node:assert/strict';
import { test } from 'node:test';
import { locatePixels, gridSize } from '../../src/limn/viewer/js/pdf/rules-pixels.ts';
const size = gridSize;
function page(left, top) {
  const pixels = new Uint8Array(size * size).fill(255);
  for (let y = 0; y < 32; y++)
    for (let x = 0; x < 48; x++) pixels[(top + y) * size + left + x] = (x * 11 + y * 17 + x * y) % 250;
  return pixels;
}
test('read a distinct image patch on another page without guessing between copies', () => {
  const old = page(10, 24),
    moved = page(52, 63),
    blank = new Uint8Array(size * size).fill(255);
  const drag = [10, 24, 48, 32].map((x) => x / size);
  assert.deepEqual(
    locatePixels(old, drag, [
      { page: 4, pixels: blank },
      { page: 5, pixels: moved },
    ]),
    { page: 5, frac: [52, 63, 48, 32].map((x) => x / size) },
  );
  assert.equal(
    locatePixels(old, drag, [
      { page: 4, pixels: moved },
      { page: 5, pixels: old },
    ]),
    null,
  );
  assert.equal(locatePixels(blank, drag, [{ page: 5, pixels: moved }]), null);
  assert.equal(locatePixels(old, drag, [{ page: 4, pixels: blank }]), null);
});
