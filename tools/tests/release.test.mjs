/** How fast a dragged panel or sheet was moving when it was let go (docs/handbook/viewer.md §패널 폭과 시트 높이). */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { dragSample, dragSpeed } from '../../src/limn/viewer/js/layout/rules-release.ts';

/** The samples a drag keeps of moves [[time, position], ...], the press first. */
function dragged(...moves) {
  const samples = [moves[0]];
  for (const [time, position] of moves.slice(1)) dragSample(samples, time, position);
  return samples;
}
const near = (got, wanted) => assert.ok(Math.abs(got - wanted) < 1e-9, `${got} is not ${wanted}`);

test('a steady drag is let go at the speed it moved at, whichever way', () => {
  for (const speed of [0.2, 1.5, -0.7]) {
    const moves = Array.from({ length: 60 }, (_, step) => [1000 + step * 10, 300 + step * 10 * speed]);
    near(dragSpeed(dragged(...moves), 1590), speed);
  }
});

test('a drag shorter than the window is measured from its press, even when it came as one move', () => {
  near(dragSpeed(dragged([500, 100], [520, 130], [540, 160]), 548), 60 / 48);
  near(dragSpeed(dragged([500, 100], [540, 160]), 548), 60 / 48);
});

test('a finger that stopped a window before it lifted has no speed, however fast it came there', () => {
  const samples = dragged([0, 0], [10, 40], [20, 80], [30, 120]);
  assert.ok(dragSpeed(samples, 38) > 3);
  assert.equal(dragSpeed(samples, 130), 0);
  assert.equal(dragSpeed(samples, 5000), 0);
});

test('a finger that rested before it moved is judged by the move', () => {
  near(dragSpeed(dragged([0, 0], [900, 0], [910, 30], [920, 60]), 925), 60 / 100);
  near(dragSpeed(dragged([0, 0], [910, 30], [920, 60]), 925), 60 / 100);
});

test('what a drag drops on the way changes no release after it', () => {
  // A fixed pseudo-random walk (a linear congruential generator), so a failure is the same on every run.
  let seed = 20261224;
  const next = (most) => (seed = (seed * 1103515245 + 12345) % 2147483648) % most;
  for (let walk = 0; walk < 200; walk += 1) {
    const all = [[next(1000), next(500)]],
      kept = [all[0]];
    for (let step = 0; step < 40; step += 1) {
      const time = all[all.length - 1][0] + next(60),
        position = all[all.length - 1][1] + next(41) - 20;
      all.push([time, position]);
      dragSample(kept, time, position);
      const released = time + next(200);
      near(dragSpeed(kept, released), dragSpeed(all, released));
    }
    assert.ok(kept.length < all.length);
  }
});

test('a press with no move has no speed', () => {
  assert.equal(dragSpeed([[10, 200]], 400), 0);
  assert.equal(dragSpeed([], 400), 0);
});
