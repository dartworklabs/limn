/** What the viewer says about lines of a source that changed under a reader: which lines are new, where a chosen
 * passage stands now, and where reading goes on. Each case is an edit whose truth is known. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  carriedLines,
  followedLine,
  linesWhere,
  locateSourceLines,
  snippetLines,
  sourceIndex,
} from '../../src/limn/viewer/js/markdown/rules-location.ts';
import { holds, pulled } from './viewer_rules.mjs';

const { lineChanges } = pulled(['lineChanges']);

/** An edit of a text whose lines are all different: `to[i]` is the new number of old line i + 1, 0 when it is gone. */
function edited(random) {
  const before = [],
    after = [],
    to = [];
  const add = () => after.push(...random.many(1, 3, () => `new ${after.length + 1}`));
  for (let line = 1; line <= random.int(1, 12); line++) {
    if (random.chance(0.15)) add();
    before.push(`line ${line}`);
    if (random.chance(0.2)) to.push(0);
    else to.push(after.push(`line ${line}`));
  }
  if (random.chance(0.15)) add();
  return { before, after, to };
}
/** Whether a line number lies in one of the ranges. */
const inside = (ranges, line) => ranges.some(({ lo, hi }) => lo <= line && line <= hi);

test('the changed lines are the new ones, and one line at each place where lines went away', () => {
  holds(3000, edited, ({ before, after, to }) => {
    const ranges = lineChanges(before, after, 400);
    ranges.forEach(({ lo, hi }, index) => {
      assert.ok(1 <= lo && lo <= hi && hi <= Math.max(1, after.length), 'a range outside the text');
      if (index) assert.ok(lo > ranges[index - 1].hi, 'ranges out of order');
    });
    const gone = to.flatMap((place, index) => (place ? [] : [index]));
    // the place of a removed line: right after the nearest line above it that stayed
    const places = gone.map((index) => (to.slice(0, index).findLast(Boolean) ?? 0) + 1);
    after.forEach((text, index) => {
      const line = index + 1;
      if (text.startsWith('new')) assert.ok(inside(ranges, line), `new line ${line} is not said`);
      else if (inside(ranges, line))
        assert.ok(
          places.some((place) => {
            let last = place;
            while (after[last - 1]?.startsWith('new')) last++;
            return line === place || line === Math.min(last, after.length);
          }),
          `line ${line} stayed, and nothing went away before it`,
        );
    });
    for (const place of places) {
      let last = place;
      while (after[last - 1]?.startsWith('new')) last++;
      const line = Math.max(1, Math.min(after.length, last));
      assert.ok(inside(ranges, line) || inside(ranges, line - 1), `lines went away before ${place}, unsaid`);
    }
  });
});
test('a line that is written again elsewhere is not taken for the one that stayed', () => {
  const lines = (text) => text.split('');
  assert.deepEqual(lineChanges(lines('abcab'), lines('abcab'), 400), []);
  assert.deepEqual(lineChanges(lines('abab'), lines('ababab'), 400), [{ lo: 5, hi: 6 }]);
  assert.deepEqual(lineChanges(lines('xaay'), lines('xaaay'), 400), [{ lo: 4, hi: 4 }]);
  assert.deepEqual(lineChanges(lines('abcde'), lines('aXcYe'), 400), [
    { lo: 2, hi: 2 },
    { lo: 4, hi: 4 },
  ]);
  assert.deepEqual(lineChanges(lines('abcdef'), lines('acdf'), 400), [
    { lo: 2, hi: 2 },
    { lo: 4, hi: 4 },
  ]);
  assert.deepEqual(lineChanges(lines('abc'), [], 400), [{ lo: 1, hi: 1 }]);
});
test('past the limit of changes the whole changed part is one range', () => {
  const before = ['top', ...'abcdef', 'end'],
    after = ['top', ...'uvwxyz', 'end'];
  assert.deepEqual(lineChanges(before, after, 5), [{ lo: 2, hi: 7 }]);
  // two far places of one line each stay two when the limit is just enough for them
  const [one, two] = ['abcdefgh', 'aXcdefYh'].map((text) => text.split(''));
  assert.deepEqual(lineChanges(one, two, 4), [
    { lo: 2, hi: 2 },
    { lo: 7, hi: 7 },
  ]);
  assert.deepEqual(lineChanges(one, two, 3), [{ lo: 2, hi: 7 }]);
});

test('chosen lines are carried to where all of them stand together, and nowhere else', () => {
  holds(
    3000,
    (random) => {
      const text = edited(random),
        first = random.int(1, text.before.length);
      return { ...text, first, last: random.int(first, text.before.length) };
    },
    ({ before, after, to, first, last }) => {
      const places = to.slice(first - 1, last),
        whole = places.every((place, index) => place && place === places[0] + index);
      assert.deepEqual(
        carriedLines(before, after, first, last),
        whole ? { lo: places[0], hi: places[0] + last - first } : null,
      );
    },
  );
});
test('a line that stands more than once is carried only where the text around it did not move', () => {
  const before = ['[a]', 'on = 1', '[b]', 'on = 1', '[c]'];
  const grown = ['[a]', 'on = 1', '[b]', 'new', 'on = 1', '[c]'];
  assert.deepEqual(carriedLines(before, grown, 2, 2), { lo: 2, hi: 2 });
  assert.deepEqual(carriedLines(before, grown, 4, 4), { lo: 5, hi: 5 });
  assert.equal(carriedLines(before, ['new', ...before.slice(0, 4), 'more', '[c]'], 4, 4), null);
  assert.equal(carriedLines(before, before, 0, 1), null);
  assert.equal(carriedLines(before, before, 5, 6), null);
});
test('reading goes on at the same line, or by the line kept above one that is gone', () => {
  holds(3000, edited, ({ before, after, to }) => {
    let last = 1;
    to.forEach((place, index) => {
      const got = followedLine(before, after, index + 1);
      if (place) assert.equal(got, place);
      assert.ok(got >= last && got <= Math.max(1, after.length), `line ${index + 1} goes to ${got}, after ${last}`);
      last = got;
    });
  });
});
test('lines known by their text are found only where they stand once, or still at their numbers', () => {
  const source = ['a', 'b', 'a', 'b', 'c'];
  assert.deepEqual(linesWhere(source, { lo: 3, text: 'a\nb' }), { lo: 3, hi: 4 });
  assert.equal(linesWhere(source, { lo: 2, text: 'a\nb' }), null);
  assert.deepEqual(linesWhere(source, { lo: 9, text: 'b\nc' }), { lo: 4, hi: 5 });
  assert.equal(linesWhere(source, { lo: 5, text: 'c\nd' }), null);
  assert.equal(linesWhere(source, { lo: 1, text: 'gone' }), null);
});
test('a numbered snippet gives each line its number', () => {
  const lines = snippetLines('    9  \\begin{table}\n   10\n   11    two spaces in\nno number');
  assert.deepEqual(
    [...lines],
    [
      [9, '\\begin{table}'],
      [10, ''],
      [11, '  two spaces in'],
    ],
  );
  assert.equal(snippetLines(undefined).size, 0);
});

const WORDS = ['alpha', 'beta', 'gamma', '결과는', '표에서', 'delta-3', 'omega'];
test('a quoted passage is found on the very lines it stands on, over soft breaks and marks', () => {
  holds(
    2000,
    (random) => {
      const lines = random.many(1, 8, (row) =>
          [...random.many(1, 4, () => random.pick(WORDS)), `row${row}`, random.pick(WORDS)].join(' '),
        ),
        first = random.int(1, lines.length);
      return { lines, first, last: random.int(first, lines.length) };
    },
    ({ lines, first, last }) => {
      const passage = lines.slice(first - 1, last).join(' ');
      const marked = lines.map((line) => line.replace('alpha', '**alpha**').replace(' ', '   '));
      const found = sourceIndex(marked).passage(passage);
      if (passage.length >= 24) assert.deepEqual(found, { lo: first, hi: last, context: false });
    },
  );
});
test('a passage that stands twice, crosses an empty line or says too little is not found', () => {
  const index = sourceIndex(['the same long sentence', '', 'the same long sentence', 'aaaaaaaaaaaaaaaa', 'short one']);
  assert.equal(index.passage('the same long sentence'), null);
  assert.equal(index.passage('sentence the same long'), null);
  assert.equal(index.passage('aaaaaaaaaaaaaaaa'), null);
  assert.equal(index.passage('short one'), null);
  assert.equal(sourceIndex(['a sentence, a sentence, a sentence']).passage('a sentence, a sentence'), null);
});

/** A pin on lines lo..hi of a source, as the server stores it: its first and last line that hold text. */
function pinOn(source, lo, hi, more = {}) {
  return {
    lo,
    hi,
    stale: false,
    anchor: { head: source[lo - 1], tail: source[hi - 1], head_off: 0, tail_off: 0 },
    ...more,
  };
}
test('a pin whose block moved or grew inside is found by its first and last line', () => {
  const source = ['intro', 'The block begins here', 'middle', 'and it ends here', 'after'],
    pin = pinOn(source, 2, 4);
  assert.deepEqual(locateSourceLines(pin, source), { lo: 2, hi: 4, context: false });
  const moved = ['one', 'two', 'three', ...source.slice(0, 3), 'more', ...source.slice(3)];
  assert.deepEqual(locateSourceLines(pin, moved), { lo: 5, hi: 8, context: false });
  assert.equal(locateSourceLines(pin, [...moved, ...source.slice(1, 4)]), null);
  assert.equal(locateSourceLines({ ...pin, lo: 0 }, source), null);
  assert.equal(locateSourceLines({ ...pin, lo: 5 }, source), null);
  assert.equal(locateSourceLines(pin, []), null);
});
test('a pin that begins and ends with empty lines keeps them where its block goes', () => {
  const source = ['', 'The block begins here', 'middle', 'and it ends here', '', 'after'],
    anchor = { head: source[1], tail: source[3], head_off: 1, tail_off: 1 },
    pin = pinOn(source, 1, 5, { anchor });
  assert.deepEqual(locateSourceLines(pin, source), { lo: 1, hi: 5, context: false });
  const moved = ['x', 'y', ...source.slice(0, 3), 'more', ...source.slice(3)];
  assert.deepEqual(locateSourceLines(pin, moved), { lo: 3, hi: 8, context: false });
  // without room for one of them the block is not the pin's any more: only its first words lead there
  assert.deepEqual(locateSourceLines(pin, moved.slice(3)), { lo: 1, hi: 1, context: true });
  assert.deepEqual(locateSourceLines(pin, moved.slice(0, 7)), { lo: 4, hi: 4, context: true });
  // one line that is both ends of its pin, with an empty line on each side
  const one = pinOn(source, 1, 3, { anchor: { ...anchor, head: 'only', tail: 'only' }, stale: true });
  assert.deepEqual(locateSourceLines(one, ['a', '', 'only', '', 'b']), { lo: 2, hi: 4, context: false });
  assert.equal(locateSourceLines(one, ['', 'only', '', 'only', '']), null);
});
test('a pin without its lines leads to the one line that keeps their first words, as context', () => {
  const head = 'Reviewers asked how the samples were drawn from the pool',
    pin = pinOn([head], 1, 1);
  const source = ['x', `${head.slice(0, 30)} and why`, 'y'];
  assert.deepEqual(locateSourceLines(pin, source), { lo: 2, hi: 2, context: true });
  assert.equal(locateSourceLines(pin, [...source, source[1]]), null);
  assert.equal(locateSourceLines(pin, ['x', 'y']), null);
  const image = pinOn(['![Old caption](figures/a.png)'], 1, 1);
  assert.deepEqual(locateSourceLines(image, ['z', '![A new caption](figures/a.png)']), {
    lo: 2,
    hi: 2,
    context: false,
  });
  assert.equal(locateSourceLines(image, ['![Old caption](figures/b.png)']), null);
});
test('of two like fences the pin is in the one that holds its quote', () => {
  const source = ['```', 'first = compute(alpha)', '```', '', '```', 'second = compute(beta)', '```'];
  const pin = pinOn(source, 5, 7, { quote: 'second = compute(beta)', stale: true });
  assert.deepEqual(locateSourceLines(pin, ['new', ...source]), { lo: 6, hi: 8, context: false });
});
