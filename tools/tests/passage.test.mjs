import assert from 'node:assert/strict';
import { test } from 'node:test';
import { passageIndex } from '../../src/limn/viewer/js/pdf/rules-passage.ts';

const shore = '강변에서기록한기온은폭염이이어지는동안어떻게달라졌는가';
const wind = '겨울철해풍이강해지면인근마을의강수량은얼마나증가하는가';
const old = '\\item \\textbf{해풍:} 겨울철 해풍이 강해지면 주변 마을의 강수량은 얼마나 증가하는가.';
test('a rewritten list folded into prose identifies the right sentence independently of page order', () => {
  for (let n = 0; n < 24; n++) {
    const pages = Array.from({ length: 24 }, (_, i) => 'page' + i + shore + '.');
    pages[n] += wind + '.';
    const found = passageIndex(pages).find('해풍', old);
    assert.equal(found?.page, n + 1);
    assert.equal(pages[n].slice(found.start, found.end), wind);
  }
});
test('no location from duplicates, near ties, two unrelated fragments, or a vanished heading', () => {
  for (const pages of [
    [wind, wind],
    [wind, wind.replace('인근', '주변')],
    [shore],
    ['겨울철해풍이', '강수량은얼마나'],
  ]) {
    assert.equal(passageIndex(pages).find('해풍', old), null);
  }
  assert.equal(passageIndex([wind + '.' + wind]).find('', old), null);
  assert.equal(passageIndex([wind]).find('', '\\end{itemize}'), null);
});
test('a changed quote remains bounded to its current sentence across soft edits', () => {
  const page = shore + '?' + wind + '!' + shore;
  const hit = passageIndex([page]).find(wind.replace('인근', '주변').replace('강수량', '강우량'), '');
  assert.ok(hit);
  assert.equal(page.slice(hit.start, hit.end), wind);
});

import { figureProbe, figureSelection } from '../../src/limn/viewer/js/pdf/rules-figure-recovery.ts';
test('a moved named group requires both a stable leaf and its label under the same figure', () => {
  const frac = [0.15, 0.2, 0.21, 0.18];
  const old = {
    id: 'map/old/river-gauge',
    path: ['map', 'map/old', 'map/old/river-gauge'],
    label: 'River gauge',
    part: 'Group',
    frac,
  };
  const moved = {
    ...old,
    id: 'map/new/row/river-gauge',
    path: ['map', 'map/new', 'map/new/row', 'map/new/row/river-gauge'],
    frac: [0.32, 0.35, 0.17, 0.16],
  };
  assert.deepEqual(figureSelection({ el: old }, { el: moved }, 'map'), moved.frac);
  for (const el of [
    { ...moved, label: 'Water level' },
    { ...moved, part: 'Text' },
    { ...moved, path: ['other', moved.id] },
  ]) {
    assert.equal(figureSelection({ el: old }, { el }, 'map'), null);
  }
  assert.equal(figureProbe({ el: old }, [{ figure: 'map' }, { figure: 'map' }], []), null);
});

test('partial preparation cannot hide duplicates and excessive or numeric inputs abstain', () => {
  const index = passageIndex([wind, shore, wind]);
  assert.equal(index.prepare(1), false);
  assert.equal(index.find('해풍', old), null);
  assert.equal(passageIndex([wind, 'x'.repeat(500000)]).find('해풍', old), null);
  assert.equal(passageIndex([wind]).find('123456789012345', old), null);
  assert.equal(passageIndex(['northstationreadings']).find('', '\\item \\textbf{North station readings}'), null);
  assert.equal(passageIndex([wind]).find('해풍', old.repeat(300)), null);
});

test('an English dataset name in otherwise unrelated prose cannot stand in for a rewritten sentence', () => {
  const name = 'RiverbankLongitudinalSurveyArchive';
  const query = '장마철의기온과습도가어떤영향을미치는지파악하고자' + name + '를참조하였다';
  assert.equal(passageIndex(['문헌목록' + name + '연구자료의인용규칙은다음과같다']).find(query, ''), null);
});

test('a short selection can find a heavily rewritten item using separated runs in the same order', () => {
  const head =
    '\\item \\textbf{해안관측보고서} 지난해초부터해안에서십개월동안매주높은파도를관측하여바닷물의온도에따른풍속의변화와측정결과에미치는영향을정량화한다.';
  const target =
    '첫째,해안관측보고서에서누락된폭풍이나태풍등예외적인조건도포괄해시간에따른풍속의변화와측정결과사이의긴밀한관련성을정량화한다';
  const index = passageIndex([shore, target]);
  assert.equal(index.find('십개월', head)?.page, 2);
});

test('ambiguous and oversized indexes explain why the reviewer has no mark', () => {
  const reasons = [];
  for (const pages of [
    [wind, wind],
    [wind, 'x'.repeat(500000)],
  ]) {
    assert.equal(
      passageIndex(pages).find('해풍', old, (reason) => reasons.push(reason)),
      null,
    );
  }
  assert.deepEqual(reasons, ['ambiguous', 'limit']);
});
