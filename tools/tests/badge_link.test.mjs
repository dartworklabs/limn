/** A mark's number and the links near it: who gets a press, and when the number moves aside. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { linkRooms, stepOffLinks } from '../../src/limn/viewer/js/pdf/rules-badge-link.ts';

const PAGE = { x: 0, y: 0, w: 400, h: 600 };
const FREE = { t: 14.5, r: 14.5, b: 14.5, l: 14.5 };
/** The area two boxes share. */
function shared(one, other) {
  const wide = Math.min(one.x + one.w, other.x + other.w) - Math.max(one.x, other.x);
  const tall = Math.min(one.y + one.h, other.y + other.h) - Math.max(one.y, other.y);
  return Math.max(0, wide) * Math.max(0, tall);
}
/** A drawn number with its press area round it. */
function reached(badge, { t, r, b, l }) {
  return { x: badge.x - l, y: badge.y - t, w: badge.w + l + r, h: badge.h + t + b };
}

test('a number with no link near it keeps its whole press area', () => {
  const badge = { x: 100, y: 100, w: 15, h: 15 };
  assert.deepEqual(linkRooms(badge, [], FREE), FREE);
  assert.deepEqual(linkRooms(badge, [{ x: 200, y: 100, w: 30, h: 10 }], FREE), FREE);
});

test('a link beside the number takes the press area on its side only, up to its edge', () => {
  const badge = { x: 100, y: 100, w: 15, h: 15 };
  assert.deepEqual(linkRooms(badge, [{ x: 120, y: 102, w: 30, h: 10 }], FREE), { ...FREE, r: 5 });
});

test('wherever links stand, a press on one outside the drawn number is never the number', () => {
  let state = 77;
  const random = () => (state = (state * 48271) % 2147483647) / 2147483647;
  for (let i = 0; i < 3000; i++) {
    const badge = { x: 100, y: 100, w: 15 + Math.floor(random() * 12), h: 15 };
    const links = Array.from({ length: 1 + Math.floor(random() * 4) }, () => ({
      x: 70 + 70 * random(),
      y: 70 + 60 * random(),
      w: 4 + 40 * random(),
      h: 5 + 14 * random(),
    }));
    const rooms = linkRooms(badge, links, FREE);
    for (const side of ['t', 'r', 'b', 'l']) assert.ok(rooms[side] >= 0 && rooms[side] <= FREE[side], 'case ' + i);
    for (const link of links)
      assert.ok(Math.abs(shared(reached(badge, rooms), link) - shared(badge, link)) < 1e-6, 'case ' + i);
  }
});

test('a number that hides a link takes the shortest move off it, clear of other links and numbers', () => {
  const badge = { x: 100, y: 100, w: 15, h: 15 };
  const link = { x: 102, y: 108, w: 5, h: 6 };
  assert.deepEqual(stepOffLinks(badge, [link], [], PAGE), { ...badge, x: 107 });
  const beside = { x: 110, y: 100, w: 30, h: 12 };
  assert.deepEqual(stepOffLinks(badge, [link, beside], [], PAGE), { ...badge, x: 87 });
  const number = { x: 84, y: 100, w: 15, h: 15 };
  assert.deepEqual(stepOffLinks(badge, [link, beside], [number], PAGE), { ...badge, y: 114 });
  assert.equal(stepOffLinks(badge, [{ x: 112, y: 100, w: 30, h: 12 }], [], PAGE), null, 'most of the link is free');
  const around = { x: 60, y: 60, w: 100, h: 100 };
  assert.equal(stepOffLinks(badge, [link, around], [], PAGE), null, 'no free place that near');
  assert.equal(stepOffLinks(badge, [link], [], { x: 100, y: 100, w: 15, h: 15 }), null, 'nor off the page');
});
