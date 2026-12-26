/** What the build chip says about the pull that ran before a build. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { pulled } from './viewer_rules.mjs';

const { pullSuffix } = pulled(['pullSuffix'], {
  translateTemplate: (text, values) => text.replace(/\{(\w+)\}/g, (_, name) => values[name]),
});

test('a pull that failed is not told as one that was skipped, and one with nothing new is not told', () => {
  const SAID = [
    [undefined, ''],
    [{ state: 'up_to_date' }, ''],
    [{ state: 'ok', head_before: '0123456789ab', head_after: 'abcdef012345' }, ' · 원격 반영 0123456..abcdef0'],
    [{ state: 'error', reason: 'no network' }, ' · git pull 실패(no network)'],
    [{ state: 'skipped', reason: 'dirty' }, ' · git pull 건너뜀(dirty)'],
    [{ state: 'error' }, ' · git pull 실패(?)'],
  ];
  for (const [pull, words] of SAID) assert.equal(pullSuffix({ pull }), words, JSON.stringify(pull));
});
