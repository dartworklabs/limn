/** A verdict's reason that is typed, taken along from another verdict and written: no word of it is lost or written
 * twice, also when the answer to a write is lost. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { holds, pulled } from './viewer_rules.mjs';

const ME = 'alice@example.com';
const rules = pulled(
  [
    'cutWrittenParts',
    'editParts',
    'hasAppend',
    'hasLanded',
    'lostWriteAt',
    'ownText',
    'parseDraft',
    'reasonEditBody',
    'rebaseOnLanded',
  ],
  { isMe: (login) => login === ME },
);
const WORDS = ['ab', 'a', ' ', '\n', '값', 'xyz'];

test('a part of the text keeps its very words wherever the person types beside it, and goes when they change', () => {
  holds(
    6000,
    (random) => {
      const was = random.many(2, 8, () => random.pick(WORDS)).join(''),
        s = random.int(0, was.length - 1),
        at = random.int(0, was.length);
      return {
        was,
        part: { k: '3', s, e: random.int(s + 1, was.length), tried: [] },
        at,
        cut: random.int(0, Math.min(4, was.length - at)),
        typed: random.pick(['', 'a', 'ab', '\n', '값']),
      };
    },
    ({ was, part, at, cut, typed }) => {
      const now = was.slice(0, at) + typed + was.slice(at + cut),
        [kept] = rules.editParts([part], was, now, at + typed.length);
      if (kept) assert.equal(now.slice(kept.s, kept.e), was.slice(part.s, part.e));
      const isBeside = at + cut <= part.s || at >= part.e;
      if (isBeside) assert.ok(kept, 'typing beside a part drops it');
      if (isBeside && cut === 0 && at + cut < part.s) assert.equal(kept.s, part.s + typed.length);
      if (!now.includes(was.slice(part.s, part.e))) assert.equal(kept, undefined);
    },
  );
  const parts = [{ k: '3', s: 0, e: 1, tried: [] }];
  assert.equal(rules.editParts(parts, 'a', 'a', 1), parts);
});

test('a reason written elsewhere leaves the draft with its line, and every other line stays to the letter', () => {
  holds(
    4000,
    (random) => ({
      lines: random.many(1, 5, () => random.pick(['ok', 'no good', '값', '', 'ok ok', '  in'])),
      at: random.int(0, 4),
      end: random.pick(['\n', '\r\n']),
      other: random.chance(0.4),
    }),
    ({ lines, at, end, other }) => {
      const line = Math.min(at, lines.length - 1),
        written = lines[line];
      if (!written.trim()) return;
      const text = lines.join(end),
        placeOf = (index) => {
          const s = lines.slice(0, index).reduce((sum, each) => sum + each.length + end.length, 0);
          return { s, e: s + lines[index].length, tried: [] };
        };
      const parts = [{ k: '7', ...placeOf(line) }],
        next = line + 1 < lines.length && lines[line + 1] ? line + 1 : -1;
      if (other && next > 0) parts.push({ k: '8', ...placeOf(next) });
      const cut = rules.cutWrittenParts(text, parts, '7', ` ${written}\r\n`);
      assert.equal(cut.text, lines.filter((_, index) => index !== line).join(end));
      assert.deepEqual(
        cut.from.map((part) => cut.text.slice(part.s, part.e)),
        parts.slice(1).map((part) => text.slice(part.s, part.e)),
      );
      assert.equal(rules.cutWrittenParts(text, parts, '9', written), null);
      assert.equal(rules.cutWrittenParts(text, parts, '7', `${written}!`), null);
    },
  );
});
test('a part that words were typed next to is a sentence of its own and is not cut', () => {
  const part = (s, e) => [{ k: '7', s, e, tried: [] }];
  assert.equal(rules.cutWrittenParts('ok but', part(0, 2), '7', 'ok'), null);
  assert.equal(rules.cutWrittenParts('so ok', part(3, 5), '7', 'ok'), null);
  assert.deepEqual(rules.cutWrittenParts('ok  \nrest', part(0, 2), '7', 'ok'), { text: 'rest', from: [] });
  assert.deepEqual(rules.cutWrittenParts('rest\n  ok', part(7, 9), '7', 'ok'), { text: 'rest', from: [] });
  assert.equal(rules.cutWrittenParts('ok', part(0, 2), '7', ' '), null);
});

/** What the server makes of a pin when it takes a body (limn.pins.editing.rules), or null for its 409. */
function taken(pin, body, by) {
  if (body.base_rev !== pin.rev) return null;
  const note =
    'note' in body ? body.note : `${pin.note}${pin.note ? '\n' : ''}(추가 10:0${pin.rev % 10}) ${body.note_append}`;
  return { ...pin, note, rev: pin.rev + 1, edited_by: by };
}
test('a reason whose answers are lost stands once in the note at last, and nobody loses a line', () => {
  holds(
    4000,
    (random) => ({
      note: random.pick(['', 'first', 'first\nsecond', 'ok', '(추가 09:59) ok']),
      steps: random.many(1, 5, () => ({
        text: random.pick(['ok', 'not ok', 'ok\nand more']),
        lands: random.chance(0.6),
        after: random.pick([null, null, 'bob adds', 'ok']),
      })),
    }),
    ({ note, steps }) => {
      let pin = { id: 1, note, rev: 4, edited_by: 'bob@example.com' };
      const session = { mode: 'new', rev: -1, base: '', tried: [], conflict: null },
        others = note ? note.split('\n') : [];
      for (const step of steps) {
        const write = rules.reasonEditBody(session, step.text, pin);
        if (write?.sent) session.tried.push(write.sent);
        if (write && step.lands) {
          const next = taken(pin, write.body, ME);
          assert.ok(next, 'a write against the pin just read is refused');
          pin = next;
        }
        if (step.after) {
          pin = taken(pin, { note_append: step.after, base_rev: pin.rev }, 'bob@example.com');
          others.push(step.after);
        }
      }
      const last = steps.at(-1).text + '!',
        write = rules.reasonEditBody(session, last, pin);
      pin = taken(pin, write.body, ME);
      const lines = pin.note.split('\n').map((line) => line.replace(/^\(추가 \d\d:\d\d\) /, ''));
      assert.equal(pin.note.split(last).length - 1, 1, `the reason stands not once: ${pin.note}`);
      for (const line of others)
        assert.ok(lines.includes(line.replace(/^\(추가 \d\d:\d\d\) /, '')), `${line} is lost: ${pin.note}`);
      const mine = lines.filter((line) => /^(not ok|and more)!?$/.test(line));
      assert.ok(mine.length <= 1, `an earlier wording stays beside the last: ${pin.note}`);
      assert.equal(rules.reasonEditBody({ ...session, tried: [{ ...write.sent }] }, last, pin), null);
    },
  );
});

test("a write is known by its words where it put them, and another person's like words are not it", () => {
  const sent = { text: 'ok', rev: 4, pre: 'first\n', stamp: true, post: '' };
  const pin = (note, rev, by = ME) => ({ note, rev, edited_by: by });
  assert.deepEqual(rules.lostWriteAt(sent, 'first\n(추가 9:05) ok'), [16, 18]);
  assert.equal(rules.lostWriteAt(sent, 'first\nok'), null);
  assert.equal(rules.lostWriteAt(sent, 'first\n(추가 9:05) okay'), null);
  assert.equal(rules.lostWriteAt(sent, 'other\n(추가 9:05) ok'), null);
  assert.deepEqual(rules.lostWriteAt(sent, 'first\n(추가 9:05) ok\r\nmore'), [16, 18]);
  assert.equal(rules.lostWriteAt(sent, 'first\n(추가 9:05) ok\nmore', true), null);
  assert.equal(rules.hasLanded(sent, pin('first\n(추가 09:05) ok', 5)), true);
  assert.equal(rules.hasLanded(sent, pin('first\n(추가 09:05) ok', 4)), false);
  assert.equal(rules.hasLanded(sent, pin('first\n(추가 09:05) ok', 5, 'bob@example.com')), false);
  assert.equal(rules.hasLanded(sent, pin('first\n(추가 09:05) ok\nmore', 6, 'bob@example.com')), true);
  assert.equal(rules.hasLanded(sent, pin('first\n(추가 09:05) ok\nmore', 5)), false);
});
test('a change of a saved reason is sent against the note it was read at, until its own lost write is seen', () => {
  const session = { mode: 'replace', rev: 4, base: 'old', tried: [], conflict: null };
  const pin = { note: 'old, by bob', rev: 6, edited_by: 'bob@example.com' };
  const write = rules.reasonEditBody(session, 'new', pin);
  assert.deepEqual(write.body, { note: 'new', base_rev: 4 });
  assert.equal(rules.reasonEditBody(session, 'old, by bob', pin), null);
  assert.equal(rules.rebaseOnLanded(session, pin), false);
  session.tried.push(write.sent);
  assert.equal(rules.rebaseOnLanded(session, pin), false);
  session.conflict = 5;
  assert.equal(rules.rebaseOnLanded(session, { note: 'new', rev: 5, edited_by: ME }), true);
  assert.deepEqual(session, { mode: 'replace', rev: 5, base: 'new', tried: [], conflict: null });
  assert.deepEqual(rules.reasonEditBody(session, 'newer', { note: 'new', rev: 5 }).body, {
    note: 'newer',
    base_rev: 5,
  });
});
test('an added comment is known again by its words, whatever was added after it', () => {
  holds(
    2000,
    (random) => ({
      note: random.pick(['', 'a', 'a\n(추가 08:00) b']),
      text: random.pick(['ok', 'two\nlines', '값 (1)', 'ok\n']),
      more: random.pick(['', '\n(추가 10:11) x']),
    }),
    ({ note, text, more }) => {
      const now = `${note}${note ? '\n' : ''}(추가 09:01) ${text}${more}`;
      assert.equal(rules.hasAppend({ rev: 3, note: now }, note, 2, text), true);
      assert.equal(rules.hasAppend({ rev: 2, note: now }, note, 2, text), false);
      assert.equal(rules.hasAppend({ rev: 3, note: now }, note, 2, `${text}!`), false);
      assert.equal(rules.hasAppend({ rev: 3, note: `x${now}` }, note, 2, text), false);
      assert.equal(rules.hasAppend(null, note, 2, text), false);
    },
  );
});
test('a kept draft comes back with its words and the parts that lie in them, whatever else is damaged', () => {
  const part = { k: '3', s: 0, e: 2, tried: [] };
  const read = (value) => rules.parseDraft({ text: 'ok then', ...value });
  assert.equal(rules.parseDraft({ text: '  ' }), null);
  assert.equal(rules.parseDraft('ok'), null);
  assert.deepEqual(
    read({ from: [part, { ...part, e: 8 }, { ...part, s: -1 }, { ...part, k: '' }, { ...part, s: 2 }, 5] }).from,
    [part],
  );
  assert.deepEqual(read({ from: '3' }).from, [{ k: '3', s: 0, e: 7, tried: [] }]);
  assert.deepEqual(
    [read({}).mode, read({ base: 'x' }).mode, read({ base: 'x', mode: 'add' }).mode],
    ['add', 'replace', 'add'],
  );
  assert.deepEqual([read({}).rev, read({ rev: 2 }).rev, read({ rev: 'a' }).rev], [-1, 2, -1]);
  const note = 'mine\n(추가 09:00) theirs';
  assert.equal(rules.ownText('replace', `${note}\n(추가 09:30) typed`, note), 'mine\n(추가 09:30) typed');
  assert.equal(rules.ownText('add', note, note), note);
});
