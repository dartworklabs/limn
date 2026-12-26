/** Where a mark's number stands on a page and which press reaches it, and where each letter of a line stands. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { drawnGlyphs, textEdges } from '../../src/limn/viewer/js/pdf/rules-glyphs.ts';
import { holds, pulled } from './viewer_rules.mjs';

const { badgeStep, docTabsShown, markHitRooms, markShift, markSlide } = pulled([
  'badgeStep',
  'docTabsShown',
  'markHitRooms',
  'markShift',
  'markSlide',
]);
/** Whether two boxes given by their sides overlap by more than a rounding. */
const meet = (one, two) =>
  Math.min(one.right, two.right) - Math.max(one.left, two.left) > 0.01 &&
  Math.min(one.bottom, two.bottom) - Math.max(one.top, two.top) > 0.01;
const sides = ({ x, y, w, h }) => ({ left: x, top: y, right: x + w, bottom: y + h });

test('the press areas of two numbers never overlap where the numbers themselves do not', () => {
  const REACH = 44;
  holds(
    3000,
    (random) =>
      random.many(2, 7, () => ({ x: random.int(0, 90), y: random.int(0, 90), w: random.pick([18, 26, 34]), h: 18 })),
    (boxes) => {
      const areas = markHitRooms(boxes, REACH).map((room, index) => {
        const { x, y, w, h } = boxes[index],
          across = (REACH - w) / 2,
          down = (REACH - h) / 2;
        return {
          left: x - Math.min(room.l ?? across, across),
          right: x + w + Math.min(room.r ?? across, across),
          top: y - Math.min(room.t ?? down, down),
          bottom: y + h + Math.min(room.b ?? down, down),
        };
      });
      areas.forEach((area, index) => {
        for (let other = 0; other < index; other++)
          if (!meet(sides(boxes[index]), sides(boxes[other])))
            assert.ok(!meet(area, areas[other]), `${other}, ${index}`);
      });
    },
  );
});

/** Scrolls a number by `shift` and says whether it is whole in view and under no cover. */
const isClear = (badge, view, covers, shift) => {
  const there = { ...badge, top: badge.top - shift, bottom: badge.bottom - shift };
  return (
    there.top >= view.top - 0.5 && there.bottom <= view.bottom + 0.5 && !covers.some((cover) => meet(there, cover))
  );
};
test('a pin asked for scrolls its number clear of every cover, no further than it must, or says it cannot', () => {
  const view = { left: 0, top: 0, right: 400, bottom: 300 };
  holds(
    3000,
    (random) => {
      const left = random.int(0, 380),
        top = random.int(-600, 900);
      return {
        badge: { left, top, right: left + 26, bottom: top + 18 },
        covers: random.many(0, 3, () => {
          const x = random.int(0, 300),
            y = random.int(0, 280);
          return { left: x, top: y, right: x + random.int(1, 400), bottom: y + random.int(1, 200) };
        }),
        least: -random.int(0, 900),
        most: random.int(0, 900),
      };
    },
    ({ badge, covers, least, most }) => {
      const shift = markShift(badge, view, covers, least, most);
      if (isClear(badge, view, covers, 0) && badge.top >= 0 && badge.bottom <= 300) {
        const isUncovered = covers.every(
          (cover) => !meet({ ...badge, top: badge.top - 0.5, bottom: badge.bottom + 0.5 }, cover),
        );
        if (isUncovered) assert.equal(Math.abs(shift), 0);
      }
      if (shift !== null) {
        assert.ok(least <= shift && shift <= most, 'past the end of the pages');
        assert.ok(isClear(badge, view, covers, shift), 'still hidden');
      }
      const nearest = (step) => {
        for (let by = 0; by <= 900; by++)
          if (step * by >= least && step * by <= most && isClear(badge, view, covers, step * by)) return by;
        return Infinity;
      };
      const need = Math.min(nearest(1), nearest(-1));
      if (shift === null) {
        const strict = (by) => {
          const at = { ...badge, top: badge.top - by, bottom: badge.bottom - by };
          return (
            at.top >= 0 &&
            at.bottom <= 300 &&
            covers.every(
              (cover) =>
                cover.right <= at.left || cover.left >= at.right || at.bottom <= cover.top || at.top >= cover.bottom,
            )
          );
        };
        for (let by = least; by <= most; by++) assert.ok(!strict(by), `could be seen after ${by}`);
      } else assert.ok(Math.abs(shift) <= need + 8.5, `moves ${shift} where ${need} would do`);
    },
  );
});
test('a number past the side of the view slides in beside a cover as high as the view', () => {
  const view = { left: 0, top: 0, right: 400, bottom: 300 },
    badge = (left) => ({ left, right: left + 26, top: 50, bottom: 68 }),
    panel = { left: 300, right: 400, top: -10, bottom: 300 };
  assert.equal(markSlide(badge(100), view, [panel], -500, 500), 0);
  assert.equal(markSlide(badge(-40), view, [], -500, 500), -48);
  assert.equal(markSlide(badge(420), view, [], -500, 500), 54);
  assert.equal(markSlide(badge(420), view, [panel], -500, 500), 154);
  assert.equal(markSlide(badge(-40), view, [{ ...panel, left: 0, right: 60 }], -500, 500), -108);
  assert.equal(markSlide(badge(420), view, [{ ...panel, bottom: 200 }], -500, 500), 54);
  assert.equal(markSlide(badge(420), view, [], -500, 20), 20);
  assert.equal(markSlide(badge(-40), view, [], -30, 500), -30);
});
test('a number steps to the nearest room free of the printed text on its line, or stays when none is near', () => {
  holds(
    3000,
    (random) => ({
      badge: { x: random.int(0, 200), y: 20, w: random.pick([18, 26]), h: 18 },
      text: random.many(0, 5, () => ({ x: random.int(0, 220), y: random.int(0, 45), w: random.int(5, 90), h: 10 })),
    }),
    ({ badge, text }) => {
      const level = text.filter((each) => each.y < badge.y + badge.h && each.y + each.h > badge.y),
        isFree = (x) =>
          x >= 0 && x + badge.w <= 230 && level.every((each) => x >= each.x + each.w + 3 || x + badge.w <= each.x - 3);
      const far = Array.from({ length: badge.h + 1 }, (_, by) => by).find(
        (by) => isFree(badge.x - by) || isFree(badge.x + by),
      );
      const got = badgeStep(badge, 0, 230, text);
      if (far === undefined) assert.equal(got, null);
      else {
        assert.ok(got !== null && isFree(got), `${got} is not free`);
        assert.equal(Math.abs(got - badge.x), far);
      }
    },
  );
});
test('of the document tabs as many show as fit, in order, and the open one always does', () => {
  holds(
    3000,
    (random) => {
      const widths = random.many(1, 9, () => random.int(30, 160));
      return { widths, open: random.int(-1, widths.length - 1), room: random.int(0, 900) };
    },
    ({ widths, open, room }) => {
      const shown = docTabsShown(widths, 4, open, room, () => 40);
      const needs = (list) =>
        list.reduce((sum, index) => sum + widths[index], 0) +
        4 * Math.max(0, list.length - 1) +
        (list.length && list.length < widths.length ? 44 : 0);
      assert.deepEqual(
        shown,
        [...new Set(shown)].sort((first, second) => first - second),
      );
      assert.ok(needs(shown) <= room + 0.1, 'wider than the room');
      if (shown.length && open >= 0) assert.ok(shown.includes(open));
      if (needs(widths.map((_, index) => index)) <= room) assert.equal(shown.length, widths.length);
    },
  );
});

const CODES = Object.fromEntries(
  [
    'save',
    'restore',
    'transform',
    'beginText',
    'setTextMatrix',
    'moveText',
    'setLeadingMoveText',
    'nextLine',
    'setLeading',
    'setCharSpacing',
    'setWordSpacing',
    'setHScale',
    'setTextRise',
    'setFont',
    'showText',
  ].map((name, index) => [name, index + 1]),
);
/** An operator list as PDF.js gives it, from [name, ...arguments] rows. */
const operators = (rows) => ({
  fnArray: rows.map(([name]) => CODES[name]),
  argsArray: rows.map(([, ...args]) => args),
});
test('each letter of a text item stands where the operators draw it: spaced, stretched, scaled and moved', () => {
  const pick = (random) => ({
    size: random.pick([8, 10]),
    scale: random.pick([1, 2]),
    letter: random.pick([0, 0.5]),
    word: random.pick([0, 3]),
    stretch: random.pick([100, 80]),
    lines: random.many(1, 4, () =>
      random.many(1, 7, () => random.pick([['a', 500], ['w', 700], ['값', 1000], [' ', 250], -200, 120])),
    ),
  });
  holds(1500, pick, ({ size, scale, letter, word, stretch, lines }) => {
    const rows = [
        ['save'],
        ['transform', scale, 0, 0, scale, 5, 7],
        ['beginText'],
        ['setFont', 'f1', size],
        ['setCharSpacing', letter],
        ['setWordSpacing', word],
        ['setHScale', stretch],
        ['setLeading', 14],
        ['setTextMatrix', [1, 0, 0, 1, 72, 700]],
      ],
      items = [],
      truth = [];
    lines.forEach((line, row) => {
      if (row) rows.push(['nextLine']);
      const y = 700 - 14 * row;
      let x = 0,
        str = '';
      const edges = [];
      rows.push([
        'showText',
        line.map((each) =>
          typeof each === 'number' ? each : { unicode: each[0], width: each[1], isSpace: each[0] === ' ' },
        ),
      ]);
      for (const each of line) {
        if (typeof each === 'number') {
          x -= (each / 1000) * size * (stretch / 100);
          continue;
        }
        const wide = (each[1] / 1000) * size * (stretch / 100);
        if (each[0] !== ' ' || str) {
          str += each[0];
          edges.push([x, x + wide]);
        }
        x += wide + (letter + (each[0] === ' ' ? word : 0)) * (stretch / 100);
      }
      while (str.endsWith(' ')) {
        str = str.slice(0, -1);
        edges.pop();
      }
      if (!str) return;
      const start = edges[0][0];
      items.push({
        str,
        width: (edges.at(-1)[1] - start) * scale,
        transform: [size * scale, 0, 0, size * scale, (72 + start) * scale + 5, y * scale + 7],
        dir: 'ltr',
      });
      truth.push(edges.map(([from, to]) => [(from - start) * scale, (to - start) * scale]));
    });
    rows.push(['restore']);
    const found = textEdges(
      items,
      drawnGlyphs(operators(rows), CODES, () => 0.001),
    );
    items.forEach(({ str }, index) => {
      // a letter pulled back over the one before it starts where that one does: such a line is not compared
      const least = (at) =>
        str[at - 1] === ' ' ? Math.max(...truth[index].slice(0, at - 1).map(([, to]) => to)) : truth[index][at - 1][0];
      if (truth[index].some(([from], at) => at && from < least(at))) return;
      assert.ok(found[index], `no letters found for ${JSON.stringify(str)}`);
      [...str].forEach((letterText, at) => {
        if (letterText !== ' ')
          assert.ok(
            Math.abs(found[index][at] - truth[index][at][0]) < 1e-6,
            `${str}: letter ${at} at ${found[index][at]}, drawn at ${truth[index][at][0]}`,
          );
      });
      assert.ok(Math.abs(found[index].at(-1) - truth[index].at(-1)[1]) < 1e-6);
    });
  });
});
