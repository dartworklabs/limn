import assert from 'node:assert/strict';
import { test } from 'node:test';
import { historyBase, trackPatch, projectSelection } from '../../src/limn/viewer/js/pins/rules-history.ts';

const pin = { file: '/project/paper.tex', rel_path: 'paper.tex', lo: 12, hi: 15 };
const header = 'diff --git a/paper.tex b/paper.tex\n--- a/paper.tex\n+++ b/paper.tex\n';
const patch =
  header + '@@ -1,2 +1,4 @@\n A\n+B\n+C\n D\n@@ -11,6 +13,6 @@\n pre\n start\n-old\n+new\n label\n end\n post\n';
test('follow an interval through preceding inserts and an internal edit, retaining its old text', () => {
  const t = trackPatch(pin, patch);
  assert.deepEqual([t.lo, t.hi, t.prior], [14, 17, ['start', 'old', 'label', 'end']]);
  assert.equal(trackPatch(pin, patch.slice(0, -7)), null);
  assert.equal(trackPatch(pin, patch.replaceAll('paper.tex', 'other.tex')), null);
});
test('insertions on either edge stay outside, deletion never selects a neighbour', () => {
  const t = trackPatch(pin, header + '@@ -11,6 +11,8 @@\n a\n+b\n c\n d\n e\n f\n+g\n h\n');
  assert.deepEqual([t.lo, t.hi], [13, 16]);
  const removed = trackPatch(pin, header + '@@ -12,4 +11,0 @@\n-a\n-b\n-c\n-d\n');
  assert.equal(removed.lo, null);
  assert.deepEqual(removed.prior, ['a', 'b', 'c', 'd']);
});
test('choose the source revision for the pin, even across multiple referenced changes', () => {
  const rows = ['1', '2', '3'].map((x, i) => ({ id: x.repeat(40), time: '2026-12-21T0' + (9 - i) + ':00:00+09:00' }));
  const p = { ...pin, close_ref: '2222222 and 9999999', changes: [{ file: pin.file, lo: 12, hi: 15 }] };
  assert.equal(historyBase(p, rows)?.id, rows[1].id);
  assert.equal(historyBase({ ...p, close_ref: '2222222 3333333' }, rows), null);
  assert.equal(historyBase({ ...pin, pdf_build: 'pages-20261221073000' }, rows)?.id, rows[2].id);
});
test('preserve distinct subregions on a moved image and reject invalid or unrelated coordinates', () => {
  const old = [0, 0, 0.5, 0.5],
    next = [0.25, 0.25, 0.75, 0.75];
  assert.deepEqual(projectSelection([0.25, 0, 0.125, 0.125], old, next), [0.625, 0.25, 0.1875, 0.1875]);
  assert.equal(projectSelection([0.8, 0, 0.125, 0.125], old, next), null);
  assert.equal(projectSelection([0, 0, 0.1, 0.1], [0, 0, 0, 0], next), null);
});
test('a pure rename keeps line numbers and refuses incomplete similarity evidence', () => {
  const diff = 'diff --git a/paper.tex b/main.tex\nsimilarity index 100%\nrename from paper.tex\nrename to main.tex\n';
  const moved = trackPatch(pin, diff);
  assert.deepEqual([moved.path, moved.lo, moved.hi], ['main.tex', 12, 15]);
  assert.equal(trackPatch(pin, diff.replace('100%', '90%')), null);
});

test('a passage can move through a rewrite even when the net diff deletes its old line', async () => {
  const { tracePassage } = await import('../../src/limn/viewer/js/pins/rules-history.ts');
  const original = 'Wind speed along the coast increased during winter storms.';
  const edited = 'Wind speed along the shore increased during winter storms.';
  const first = header + '@@ -12,1 +12,2 @@\n-' + original + '\n+Data collection\n+' + edited + '\n';
  const second = header + '@@ -13,1 +12,0 @@\n-' + edited + '\n@@ -80,0 +80,1 @@\n+' + edited + '\n';
  const source = { ...pin, hi: 12, anchor: { head: original, tail: original } };
  assert.equal(tracePassage(source, [first, second])?.lo, 80);
  assert.equal(tracePassage(source, [first, second.split('@@ -80')[0]]), null);
  assert.equal(tracePassage(source, [first, second.replace('+80,1', '+80,2') + '+' + edited + '\n']), null);
  assert.equal(tracePassage(source, [first, second.replace('+80,1', '+80,4')]), null);
});
