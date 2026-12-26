/** What the viewer reads out of an edit: where a pin's lines went, which words changed, which block became which. Each
 * case is an edit whose truth is known, written as the patch git would write. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { trackPatch } from '../../src/limn/viewer/js/pins/rules-history.ts';
import { inlinePairs } from '../../src/limn/viewer/js/pins/rules-inline-change.ts';
import { recordedReviewEdit, reviewCandidateKey } from '../../src/limn/viewer/js/pins/rules-review-groups.ts';
import { commonSubsequence } from '../../src/limn/viewer/js/revisions/rules-sequence.ts';
import { holds, pulled } from './viewer_rules.mjs';

const { blockOps, changedWords, suggestDiff, suggestFold } = pulled([
  'blockOps',
  'changedWords',
  'suggestDiff',
  'suggestFold',
]);

/** An edit as lines that stayed (' '), went ('-') or came ('+'); in a run of changes those that went come first. */
function edited(random, word = () => `line ${random.int(1, 9)}`) {
  const steps = [];
  let came = [];
  const settle = () => steps.push(...came.splice(0));
  for (let count = random.int(1, 20); count > 0; count--) {
    if (random.chance(0.15)) came.push(...random.many(1, 3, () => ({ sign: '+', text: word() })));
    if (random.chance(0.2)) steps.push({ sign: '-', text: word() });
    else {
      settle();
      steps.push({ sign: ' ', text: word() });
    }
  }
  settle();
  return steps;
}
/** The patch git writes for an edit with so many lines of context, and each step with its old and new line numbers and
 * whether the patch shows it. */
function patchOf(steps, context) {
  let old = 1,
    now = 1;
  const rows = steps.map((step) => ({
    ...step,
    old: step.sign === '+' ? old : old++,
    now: step.sign === '-' ? now : now++,
  }));
  const isNear = (index) =>
    rows.slice(Math.max(0, index - context), index + context + 1).some(({ sign }) => sign !== ' ');
  let patch = 'diff --git a/main.tex b/main.tex\nindex 1..2 100644\n--- a/main.tex\n+++ b/main.tex\n';
  for (let first = 0; first < rows.length; first++) {
    if (!isNear(first)) continue;
    let end = first;
    while (end < rows.length && isNear(end)) end++;
    const hunk = rows.slice(first, end),
      span = (start, count) => `${count ? start : start - 1}${count === 1 ? '' : `,${count}`}`;
    const olds = span(hunk[0].old, hunk.filter(({ sign }) => sign !== '+').length),
      news = span(hunk[0].now, hunk.filter(({ sign }) => sign !== '-').length);
    patch += `@@ -${olds} +${news} @@ x\n${hunk.map(({ sign, text }) => `${sign}${text}\n`).join('')}`;
    first = end;
  }
  return { patch, rows: rows.map((row, index) => ({ ...row, isShown: isNear(index) })) };
}
const isEdit = (steps) => steps.some(({ sign }) => sign !== ' ');

test('a pin follows an edit to all of its lines that stayed and to no line that stood outside it', () => {
  holds(
    4000,
    (random) => {
      const steps = edited(random),
        lines = steps.filter(({ sign }) => sign !== '+').length,
        lo = random.int(1, Math.max(1, lines));
      return { steps, lo, hi: random.int(lo, Math.max(lo, lines)), context: random.int(0, 3) };
    },
    ({ steps, lo, hi, context }) => {
      if (!isEdit(steps) || !steps.some(({ sign }) => sign !== '+')) return;
      const { patch, rows } = patchOf(steps, context);
      const got = trackPatch({ file: '/project/main.tex', rel_path: 'main.tex', lo, hi }, patch);
      assert.equal(got.path, 'main.tex');
      const stayed = rows.filter(({ sign }) => sign === ' '),
        isPinned = ({ old }) => old >= lo && old <= hi;
      if (got.lo === null) return assert.ok(!stayed.some(isPinned), 'its lines stayed and are lost');
      assert.ok(got.lo >= 1 && got.hi <= rows.filter(({ sign }) => sign !== '-').length);
      for (const row of stayed) assert.equal(row.now >= got.lo && row.now <= got.hi, isPinned(row), `line ${row.old}`);
      const pinned = rows.filter((row) => row.sign !== '+' && isPinned(row));
      assert.deepEqual(got.prior, pinned.every(({ isShown }) => isShown) ? pinned.map(({ text }) => text) : []);
      const came = got.added.flatMap(({ start, lines }) => lines.map((text, index) => `${start + index} ${text}`));
      for (const { sign, now, text } of rows) if (sign === '+') assert.ok(came.includes(`${now} ${text}`));
    },
  );
});
test("the before and after of a pin's changes are the runs of its patch, also where a line looks like a header", () => {
  holds(
    3000,
    (random) => ({
      steps: edited(random, () =>
        random.pick(['a', 'b', '', '-', '--- x', '+++ y', '@@ -1 +1 @@', '\\ No newline', 'c']),
      ),
      context: random.int(1, 3),
      end: random.pick(['\n', '\n', '\r\n']),
    }),
    ({ steps, context, end }) => {
      const runs = [];
      steps.forEach(({ sign, text }, index) => {
        if (sign === ' ') return;
        if (!index || steps[index - 1].sign === ' ') runs.push({ before: [], after: [] });
        runs.at(-1)[sign === '-' ? 'before' : 'after'].push(text);
      });
      const wanted = runs.map(({ before, after }) => ({ before: before.join('\n'), after: after.join('\n') }));
      if (!wanted.length || wanted.some(({ before, after }) => before === after)) return;
      assert.deepEqual(inlinePairs(patchOf(steps, context).patch.replaceAll('\n', end), wanted.length), wanted);
    },
  );
});
test('a change recorded for a pin gives exactly its old and its new lines', () => {
  holds(
    2000,
    (random) => ({
      above: random.many(0, 4, () => ({ sign: ' ', text: `c${random.int(1, 9)}` })),
      before: random.many(1, 3, () => ({ sign: '-', text: `old ${random.int(1, 99)}` })),
      after: random.many(1, 3, () => ({ sign: '+', text: `new ${random.pick(['값', '-', '@@ x', '  two'])}` })),
      below: random.many(0, 4, () => ({ sign: ' ', text: 'd' })),
      context: random.int(0, 3),
    }),
    ({ above, before, after, below, context }) => {
      const { patch, rows } = patchOf([...above, ...before, ...after, ...below], context),
        came = rows.filter(({ sign }) => sign === '+');
      const scope = { pin: 1, source: 'changes', hunks: 1, mode: 'pin', diff: patch, truncated: false },
        pin = { id: 1, changes: [{ file: '/project/main.tex', lo: came[0].now, hi: came.at(-1).now }] };
      const got = recordedReviewEdit({ id: 'c', scope }, 'c', pin);
      assert.equal(got.before, before.map(({ text }) => text).join('\n'));
      assert.equal(got.after, after.map(({ text }) => text).join('\n'));
    },
  );
});

/** How many items the longest common subsequence of two lists has, by the table of every two ends. */
function longest(left, right) {
  const best = Array.from({ length: left.length + 1 }, () => new Array(right.length + 1).fill(0));
  left.forEach((one, i) =>
    right.forEach((two, j) => {
      best[i + 1][j + 1] = one === two ? best[i][j] + 1 : Math.max(best[i][j + 1], best[i + 1][j]);
    }),
  );
  return best[left.length][right.length];
}
test('two lists are matched as far as they can be, in order, with every item said once', () => {
  const list = (random) => random.many(0, 9, () => random.int(0, 3));
  holds(
    3000,
    (random) => ({ left: list(random), right: list(random), budget: random.pick([null, null, 0, 20]) }),
    ({ left, right, budget }) => {
      const steps = commonSubsequence(
        left,
        right,
        (one, two) => one === two,
        budget === null ? undefined : { left: budget },
      );
      assert.deepEqual(
        steps.filter(({ t }) => t !== 'ins').map(({ a }) => a),
        [...left.keys()],
      );
      assert.deepEqual(
        steps.filter(({ t }) => t !== 'del').map(({ b }) => b),
        [...right.keys()],
      );
      const same = steps.filter(({ t }) => t === 'eq');
      for (const { a, b } of same) assert.equal(left[a], right[b]);
      if (budget === null) assert.equal(same.length, longest(left, right));
    },
  );
});
test('the words left unmarked in a changed passage read the same before and after', () => {
  const WORDS = ['the', 'of', 'result', '값', '값이', '\\cite{a}', '.', ',', '👩‍👩‍👧', '--', '++', 'a b c'];
  const side = (random) =>
    random.many(1, 3, () => random.many(0, 8, () => random.pick(WORDS)).join(random.pick([' ', ''])));
  holds(
    3000,
    (random) => ({ gone: side(random), come: side(random) }),
    ({ gone, come }) => {
      const lines = ['@@ -1 +1 @@', ...gone.map((text) => `-${text}`), ...come.map((text) => `+${text}`)],
        marks = changedWords(lines);
      if (!marks.size) return;
      const unmarked = (texts, first) =>
        texts
          .map((text, index) => {
            let kept = '',
              at = 0;
            for (const [from, to] of marks.get(first + index) ?? []) {
              assert.ok(at <= from && from <= to && from <= text.length, 'marks out of order or past the line');
              kept += text.slice(at, from);
              at = to;
            }
            return kept + text.slice(at);
          })
          .join('')
          .replaceAll(' ', '');
      assert.equal(unmarked(gone, 1), unmarked(come, 1 + gone.length));
    },
  );
  const marks = changedWords(['@@ -1 +1 @@', '-the old result of it', '+the new result of it']);
  assert.deepEqual(
    [...marks],
    [
      [1, [[4, 7]]],
      [2, [[4, 7]]],
    ],
  );
});
test('a suggested edit shows both texts whole, each line at its number, with folded lines counted', () => {
  const text = (random) => random.many(1, 9, () => random.pick(['a', 'b', 'c', '}', '', '값'])).join('\n');
  holds(
    3000,
    (random) => ({ base: text(random), edit: text(random), first: random.int(1, 90) }),
    ({ base, edit, first }) => {
      const rows = suggestDiff(base, edit, first),
        old = rows.filter(({ k }) => k !== 'add'),
        now = rows.filter(({ k }) => k !== 'del');
      assert.equal(old.map(({ t }) => t).join('\n'), base);
      assert.equal(now.map(({ t }) => t).join('\n'), edit);
      now.forEach(({ n }, index) => assert.equal(n, first + index));
      for (const { k, n, t } of old) if (k === 'del') assert.equal(base.split('\n')[n - first], t);
      const kept = rows.filter(({ k }) => k !== 'add' && k !== 'del').length;
      assert.equal(kept, edit ? longest(base.split('\n'), edit.split('\n')) : 0); // an empty edit has no line
      const folded = suggestFold(rows, false);
      assert.equal(
        folded.reduce((sum, row) => sum + (row.k === 'fold' ? row.n : 1), 0),
        rows.length,
      );
      for (const row of folded) assert.ok(row.k === 'fold' || rows.includes(row));
      assert.deepEqual(suggestFold(rows, true), rows);
    },
  );
});
test('of two versions of a page every block shows once, and a moved one names both of its places', () => {
  const block = (random) => {
    const text = random
        .many(0, 6, () => random.pick(['a', 'bb', 'ccc', '값', 'long enough words here', '.']))
        .join(' '),
      tag = random.pick(['P', 'H2', 'LI', 'PRE']);
    return { key: tag + text, tag, text, pics: '', blobs: '', alts: '', shape: '', box: '', grp: [] };
  };
  holds(
    2000,
    (random) => {
      const pool = random.many(2, 6, () => block(random)),
        side = () => random.many(0, 9, () => ({ ...random.pick(pool) }));
      return { left: side(), right: side() };
    },
    ({ left, right }) => {
      const steps = blockOps(left, right),
        of = (...kinds) => steps.filter(({ t }) => kinds.includes(t));
      assert.deepEqual(
        of('eq', 'mod', 'del', 'from').map(({ a }) => a),
        [...left.keys()],
      );
      assert.deepEqual(
        of('eq', 'mod', 'ins', 'to').map(({ b }) => b),
        [...right.keys()],
      );
      assert.deepEqual(
        of('from')
          .map(({ a, b }) => `${a} ${b}`)
          .sort(),
        of('to')
          .map(({ a, b }) => `${a} ${b}`)
          .sort(),
      );
      for (const { a, b } of of('eq', 'from')) assert.equal(left[a].key, right[b].key);
    },
  );
});
test('only a pin closed with one exact range of a commit is offered in a group, apart per document, commit and range', () => {
  const pin = {
      close_ref: 'abc1234',
      done_at: '2026-01-02T03:04:05Z',
      changes_at: '2026-01-02T03:04:05Z',
      changes: [{ file: 'main.tex', lo: 3, hi: 5 }],
    },
    [change] = pin.changes,
    key = (other, doc = 'paper') => reviewCandidateKey({ ...pin, ...other }, doc);
  assert.equal(key({}), key({ note: 'another pin of the same edit' }));
  const apart = [
    key({}),
    key({}, 'letter'),
    key({ close_ref: 'def5678' }),
    ...[{ file: 'other.tex' }, { lo: 4 }, { hi: 6 }].map((part) => key({ changes: [{ ...change, ...part }] })),
  ];
  assert.ok(apart.every((one) => typeof one === 'string'));
  assert.equal(new Set(apart).size, apart.length);
  const REFUSED = [
    { changes: undefined },
    { changes: [] },
    { changes: [change, change] },
    { done_at: undefined, changes_at: undefined },
    { changes_at: '2026-01-01T00:00:00Z' },
    { close_ref: undefined },
    { close_ref: ' ' },
    ...[{ file: '' }, { lo: 0 }, { lo: 3.5 }, { hi: undefined }, { lo: 6 }].map((part) => ({
      changes: [{ ...change, ...part }],
    })),
  ];
  for (const other of REFUSED) assert.equal(key(other), null, JSON.stringify(other));
  assert.notEqual(key({ changes: [{ ...change, lo: 5 }] }), null);
});
