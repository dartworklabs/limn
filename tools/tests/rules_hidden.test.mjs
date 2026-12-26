/** Which characters that cannot be seen the viewer marks, and which it leaves because a script or an emoji needs them. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { holds, pulled } from './viewer_rules.mjs';

const { clipMarkedText, countAddedHidden, findHidden, markHiddenPlain } = pulled([
  'clipMarkedText',
  'countAddedHidden',
  'findHidden',
  'markHiddenPlain',
]);
const at = String.fromCodePoint;
/** Whether any character of the text is marked. */
const isMarked = (text, first = false) => findHidden(text, first).length > 0;

test('between plain letters every hidden character is marked, and no other', () => {
  const unseen = /[\p{Default_Ignorable_Code_Point}\u2028\u2029\ufff9-\ufffb\u0000-\u0008\u000b-\u001f\u007f-\u009f]/u;
  for (let code = 1; code < 0xe1000; code++) {
    if (code === 0x30000) code = 0xe0000;
    if (code === 0xd800) code = 0xe000;
    const character = at(code);
    if (unseen.test(character)) assert.ok(isMarked(`a${character}b`), `U+${code.toString(16)} is not marked`);
    else if (isMarked(`a${character}b`))
      assert.ok(code >= 0xfff0 && code <= 0xfff8, `U+${code.toString(16)} is marked`);
  }
});
test('a joiner stays between two letters of a script that joins, and in an emoji, at the ends of every range', () => {
  const [ka, ba, zwnj, zwj] = ['\u0915', '\u0628', '\u200c', '\u200d'];
  for (const joiner of [zwnj, zwj]) {
    assert.equal(isMarked(`${ka}${joiner}${ka}`), false);
    assert.equal(isMarked(`${ba}${joiner}${ba}`), false);
    for (const text of [`${ka}${joiner}a`, `a${joiner}${ka}`, `${ka}${joiner}`, `${joiner}${ka}`])
      assert.ok(isMarked(text));
  }
  const woman = at(0x1f469),
    laptop = at(0x1f4bb);
  assert.equal(isMarked(woman + zwj + laptop), false);
  assert.equal(isMarked(`\u2764\ufe0f${zwj}${at(0x1f525)}`), false);
  for (const tone of [0x1f3fb, 0x1f3fd, 0x1f3ff]) assert.equal(isMarked(woman + at(tone) + zwj + laptop), false);
  assert.ok(isMarked(woman + zwnj + laptop));
  assert.ok(isMarked(`a${zwj}${laptop}`));
  assert.ok(isMarked(`${woman}${zwj}a`));
});
test('a variation selector stays after an emoji, a keycap, a Han ideograph and a Mongolian letter alone', () => {
  for (const text of [
    '\u2764\ufe0f',
    '\u2764\ufe0e',
    '#\ufe0f\u20e3',
    '*\ufe0f\u20e3',
    '0\ufe0f\u20e3',
    '9\ufe0f\u20e3',
  ])
    assert.equal(isMarked(text), false, JSON.stringify(text));
  for (const text of [
    '9\ufe0f',
    '9\ufe0e\u20e3',
    '/\ufe0f\u20e3',
    ':\ufe0f\u20e3',
    '"\ufe0f\u20e3',
    '$\ufe0f\u20e3',
    '+\ufe0f\u20e3',
    ')\ufe0f\u20e3',
  ])
    assert.ok(isMarked(text), JSON.stringify(text));
  for (const code of [0xfe00, 0xfe0f, 0xe0100, 0xe01ef]) {
    assert.equal(isMarked(`漢${at(code)}`), false);
    assert.ok(isMarked(`가${at(code)}`));
  }
  for (const code of [0xe00ff, 0xe01f0]) assert.ok(isMarked(`漢${at(code)}`));
  for (const code of [0x180b, 0x180d, 0x180f]) {
    assert.equal(isMarked(`\u1820${at(code)}`), false);
    assert.ok(isMarked(`a${at(code)}`));
  }
  assert.ok(isMarked('\u1820\u180e'));
});
test('a Hangul filler stays where the letters beside it make a syllable with it', () => {
  const [initial, vowel] = ['\u115f', '\u1160'];
  for (const after of ['\u1161', '\u11a7', '\ud7b0', '\ud7c6']) assert.equal(isMarked(initial + after), false);
  for (const after of ['\u11a8', '\ud7cb', 'a', '']) assert.ok(isMarked(initial + after));
  for (const before of ['\u1100', '\u115e', '\ua960', '\ua97c']) assert.equal(isMarked(before + vowel), false);
  for (const before of ['\u1161', '\ua95f', 'a', '']) assert.ok(isMarked(before + vowel));
});
test('a byte-order mark stays only as the first character of a file', () => {
  assert.equal(isMarked('\ufeffa', true), false);
  assert.ok(isMarked('\ufeffa'));
  assert.ok(isMarked('a\ufeff', true));
});

const PIECES = ['a', '값', ' ', '\u202e', '\u200b', '\u0000', at(0xe0041), at(0x1f469), '\u200d', '\u00ad', 'word'];
/** A random line, some of it hidden. */
const line = (random) => random.many(0, 9, () => random.pick(PIECES)).join('');
test('a text cut to a length shows no more, hides nothing and never cuts a name', () => {
  holds(
    3000,
    (random) => ({ text: line(random), most: random.int(1, 30) }),
    ({ text, most }) => {
      const whole = markHiddenPlain(text),
        cut = clipMarkedText(text, most);
      assert.equal(isMarked(cut), false);
      if ([...whole].length <= most) return assert.equal(cut, whole);
      assert.ok(cut.endsWith('…') && [...cut].length <= most + 1, cut);
      const kept = cut.slice(0, -1);
      assert.ok(whole.startsWith(kept), cut);
      assert.equal(kept.split('⟨').length, kept.split('⟩').length, 'half a name');
      const next = /^(⟨[^⟩]*⟩|[^])/u.exec(whole.slice(kept.length))[0];
      assert.ok([...kept].length + [...next].length > most, 'room for more');
    },
  );
});
test('a suggestion adds the hidden characters its lines did not have, each counted by name', () => {
  assert.deepEqual(countAddedHidden('a\u202eb\u202e\nc\u200b', 'a\u202eb'), [
    ['U+202E', 1],
    ['U+200B', 1],
  ]);
  holds(1000, line, (text) => assert.deepEqual(countAddedHidden(text, `${text}\n${text}`), []));
});
