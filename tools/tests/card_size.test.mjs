/** How a reference's card and the picture in it change size together (docs/handbook/viewer.md §PDF 참조 미리보기). */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { cutSides, pulledView, viewAt, zoomedView } from '../../src/limn/viewer/js/pdf/rules-card-size.ts';

const FIGURE = { width: 300, height: 200 };
const ROOM = { width: 900, height: 700 };
const PHONE = { width: 350, height: 600 };
const RANGE = { least: 0.25, most: 6 };
const opened = viewAt(FIGURE, 1, ROOM);
const near = (got, wanted) => assert.ok(Math.abs(got - wanted) < 0.01, `${got} is not ${wanted}`);

test('a pulled card keeps the shape of a picture it shows whole, and the picture fills it', () => {
  for (const [byX, byY, scale] of [
    [150, 100, 1.5],
    [150, 0, 1.5],
    [0, 100, 1.5],
    [-150, -100, 0.5],
    [-150, 0, 0.5],
    [30, 100, 1.5],
  ]) {
    const view = pulledView(FIGURE, opened, byX, byY, ROOM, RANGE);
    near(view.scale, scale);
    near(view.width, 300 * scale);
    near(view.height, 200 * scale);
  }
});

test('where the card is as wide as the screen a pull down goes on enlarging, and the picture scrolls across', () => {
  const phone = viewAt(FIGURE, 350 / 300, PHONE);
  const view = pulledView(FIGURE, phone, 0, phone.height, PHONE, RANGE);
  near(view.scale, (2 * 350) / 300);
  assert.equal(view.width, 350);
  near(view.height, 2 * phone.height);
  assert.deepEqual(cutSides(FIGURE, view), { across: true, down: false });
});

test('a pull changes the size without a jump, whatever its direction', () => {
  let last = null;
  for (let turn = 0; turn <= 360; turn += 1) {
    const [byX, byY] = [Math.cos((turn * Math.PI) / 180) * 120, Math.sin((turn * Math.PI) / 180) * 120];
    const { scale } = pulledView(FIGURE, opened, byX, byY, ROOM, RANGE);
    if (last !== null) assert.ok(Math.abs(scale - last) < 0.03, `${last} to ${scale} at ${turn} degrees`);
    last = scale;
  }
});

test('a hand that shakes while it holds an equation, one line high, does not make it jump', () => {
  const line = { width: 270, height: 15 };
  const start = viewAt(line, 1, ROOM);
  for (const shake of [-8, 8]) {
    const { scale } = pulledView(line, start, 0, shake, ROOM, RANGE);
    assert.ok(Math.abs(scale - 1) < 0.1, `a shake of ${shake} px enlarges it to ${scale}`);
    near(pulledView(line, start, 135, shake, ROOM, RANGE).scale, 1.5);
  }
});

test('a side that shows a part opens at the same scale to the picture’s end, and only then enlarges it', () => {
  const start = { scale: 1, width: 200, height: 200 };
  const part = pulledView(FIGURE, start, 60, 0, ROOM, RANGE);
  assert.deepEqual(part, { scale: 1, width: 260, height: 200 });
  const all = pulledView(FIGURE, start, 100, 0, ROOM, RANGE);
  assert.deepEqual(all, { scale: 1, width: 300, height: 200 });
  const more = pulledView(FIGURE, start, 250, 0, ROOM, RANGE);
  assert.deepEqual(more, { scale: 1.5, width: 450, height: 300 });
  assert.equal(pulledView(FIGURE, start, -500, 0, ROOM, RANGE).width, 120);
});

test('no pull or zoom leaves the room, the range of scales or paper beside the picture', () => {
  for (const room of [ROOM, PHONE])
    for (const start of [viewAt(FIGURE, 1, room), viewAt(FIGURE, 4, room), { scale: 2, width: 150, height: 90 }])
      for (const by of [-900, -40, 0, 40, 900])
        for (const other of [-900, -40, 0, 40, 900])
          for (const view of [
            pulledView(FIGURE, start, by, other, room, RANGE),
            zoomedView(FIGURE, start, 1 + by / 1000, room, RANGE),
          ]) {
            assert.ok(view.scale >= RANGE.least && view.scale <= RANGE.most);
            assert.ok(view.width > 0 && view.width <= Math.min(room.width, FIGURE.width * view.scale) + 0.01);
            assert.ok(view.height > 0 && view.height <= Math.min(room.height, FIGURE.height * view.scale) + 0.01);
          }
});

test('a zoom grows the window while there is room and keeps a side that shows a part', () => {
  const view = zoomedView(FIGURE, viewAt(FIGURE, 1, PHONE), 2, PHONE, RANGE);
  assert.deepEqual(view, { scale: 2, width: 350, height: 400 });
  assert.deepEqual(zoomedView(FIGURE, { scale: 1, width: 200, height: 200 }, 2, ROOM, RANGE), {
    scale: 2,
    width: 200,
    height: 400,
  });
  assert.deepEqual(zoomedView(FIGURE, view, 0.5, PHONE, RANGE), { scale: 1, width: 300, height: 200 });
});
