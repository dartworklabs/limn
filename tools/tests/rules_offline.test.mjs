/** What a browser without the server keeps: the documents it can open again, and the pins that wait to be sent. A rule
 * that forgets here loses a person's note or leaves files nobody frees. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { holds, pulled } from './viewer_rules.mjs';

const {
  isKeptRecord,
  isQueuedPin,
  offFree,
  offKeptHeld,
  offKeptPart,
  offKeptWith,
  offlineBody,
  offReadKey,
  offUiRows,
  offUiWhy,
  quoteIn,
  storedRead,
} = pulled(
  [
    'isKeptRecord',
    'isQueuedPin',
    'offFree',
    'offKeptHeld',
    'offKeptPart',
    'offKeptWith',
    'offlineBody',
    'offReadKey',
    'offUiRows',
    'offUiWhy',
    'quoteIn',
    'storedRead',
  ],
  { LANG: 'ko', I18N_EN: {} },
);

test('every file asked for stays listed until it is freed, and no build a waiting pin was drawn on is freed', () => {
  holds(
    3000,
    (random) =>
      random.many(1, 9, () => ({
        does: random.pick(['keep', 'keep', 'part', 'hold', 'free']),
        doc: random.pick(['a', 'b']),
        build: random.pick(['b1', 'b2', 'b3']),
        seen: random.int(1, 9),
      })),
    (steps) => {
      let kept = null;
      const asked = new Set();
      for (const { does, doc, build, seen } of steps) {
        const files = [0, 1, 2].map((index) => `${doc}/${build}/${index}`);
        if (does === 'keep') kept = offKeptWith(kept, doc, { build, files, at: seen, seen });
        const part = does === 'part' ? offKeptPart(kept, doc, build, files) : null;
        if (part) kept = part;
        if (does === 'keep' || part) files.forEach((file) => asked.add(file));
        if (does === 'hold') kept = offKeptHeld(kept, doc, build, seen);
        if (does === 'free' && kept) {
          const free = offFree(kept.old, [{ doc: 'a', build: 'b1' }]);
          assert.ok(!free.some((old) => old.doc === 'a' && old.build === 'b1'), 'a waiting pin loses its build');
          free.forEach((old) => old.files.forEach((file) => asked.delete(file)));
          kept = { ...kept, old: kept.old.filter((old) => !free.includes(old)) };
        }
        if (!kept) continue;
        assert.ok(isKeptRecord(JSON.parse(JSON.stringify(kept))), 'the record is not read back');
        const listed = new Set([...Object.values(kept.docs), ...kept.old].flatMap((entry) => entry.files));
        for (const file of asked) assert.ok(listed.has(file), `${file} is forgotten after ${does}`);
        for (const old of kept.old) assert.notEqual(kept.docs[old.doc]?.build, old.build, 'the kept build is old too');
        const olds = kept.old.map((old) => `${old.doc} ${old.build}`);
        assert.equal(new Set(olds).size, olds.length, 'an old build twice');
      }
    },
  );
});
test('of two visits the later one decides which build is kept', () => {
  const entry = (build, seen) => ({ build, files: [build], at: seen, seen });
  const first = offKeptWith(null, 'a', entry('b1', 5));
  assert.equal(offKeptWith(first, 'a', entry('b2', 4)).docs.a.build, 'b1');
  assert.deepEqual(
    offKeptWith(first, 'a', entry('b2', 4)).old.map(({ build }) => build),
    ['b2'],
  );
  const second = offKeptWith(first, 'a', entry('b2', 5));
  assert.equal(second.docs.a.build, 'b2');
  assert.deepEqual(
    second.old.map(({ build }) => build),
    ['b1'],
  );
  assert.deepEqual(
    offKeptWith(second, 'a', entry('b1', 6)).old.map(({ build }) => build),
    ['b2'],
  );
});

/** A waiting pin as the page writes it. */
const queued = (more = {}) => ({
  id: 3,
  v: 1,
  label: 'x',
  doc: 'a',
  build: 'b1',
  page: 2,
  rect: { x0: 0, y0: 0, x1: 1, y1: 2 },
  frac: [0.1, 0.1, 0.2, 0.2],
  pt: { w: 612, h: 792 },
  quote: 'quoted',
  note: 'a note',
  kind_req: null,
  assignee: null,
  mentions: ['bob@example.com'],
  at: '2026-12-18 14:02:11',
  held: false,
  why: '',
  sent: false,
  place: null,
  lines: null,
  idem: 'k',
  ...more,
});
test('a waiting pin is read back as it was written, and one with a damaged field is not taken for a pin', () => {
  const LINES = { file: 'a.md', name: 'a.md', lo: 1, hi: 3, text: 'x', kind: null, scope: null };
  const whole = [
    {},
    { doc: null, page: null, rect: null, frac: null, pt: null },
    { page: undefined, frac: undefined, by: undefined, top: undefined },
    { by: 'alice@example.com', top: 7, assignee: 'agent', kind_req: 'fix', mentions: [] },
    { place: { name: 'main.tex', file: 'main.tex', lo: 1, hi: 2 } },
    { place: { name: '' } },
    { lines: LINES },
    { lines: { ...LINES, file: undefined, kind: 'paragraph', scope: 'env' } },
  ];
  for (const more of whole) assert.ok(isQueuedPin(queued(more)), JSON.stringify(more));
  const damaged = {
    id: '3',
    v: null,
    label: 1,
    doc: 1,
    build: null,
    page: '2',
    rect: {},
    frac: 'x',
    pt: { w: 1 },
    quote: null,
  };
  Object.assign(damaged, {
    note: null,
    kind_req: 1,
    assignee: 1,
    mentions: [1],
    at: 1,
    held: 0,
    why: null,
    sent: 1,
    place: {},
  });
  Object.assign(damaged, { lines: { ...LINES, lo: '1' }, idem: null, by: 1, top: '7' });
  for (const [name, value] of Object.entries(damaged))
    assert.equal(isQueuedPin(queued({ [name]: value })), false, name);
  for (const side of ['x0', 'y0', 'x1', 'y1'])
    assert.equal(isQueuedPin(queued({ rect: { ...queued().rect, [side]: '0' } })), false, side);
  for (const name of ['name', 'hi', 'text', 'kind', 'scope', 'file'])
    assert.equal(
      isQueuedPin(queued({ lines: { ...LINES, [name]: 5, ...(name === 'hi' ? { hi: '5' } : {}) } })),
      false,
      name,
    );
  for (const place of [{ name: 1 }, { name: 'x', file: 1 }, { name: 'x', lo: '1' }, { name: 'x', hi: '1' }])
    assert.equal(isQueuedPin(queued({ place })), false, JSON.stringify(place));
  for (const value of [null, 'x', [], undefined]) assert.equal(isQueuedPin(value), false);
});
test('what is sent for a waiting pin is what the person wrote, at the place the server found', () => {
  const record = queued({ assignee: 'agent', kind_req: 'fix' });
  const said = {
    note: 'a note',
    kind_req: 'fix',
    assignee: 'agent',
    mentions: ['bob@example.com'],
    idem: 'k',
    doc: 'a',
  };
  const region = offlineBody(record, { page: 2 });
  assert.deepEqual(region, { ...said, page: 2, frac: record.frac, quote: 'quoted', pdf_build: 'b1' });
  const place = {
    page: 3,
    file: 'main.tex',
    name: 'main.tex',
    lo: 4,
    hi: 6,
    raw_lo: 4,
    raw_hi: 5,
    kind: 'paragraph',
    via: 'synctex',
  };
  Object.assign(place, {
    score: 1,
    fill: 0.5,
    rival: null,
    frac: [0, 0, 1, 1],
    quote: 'found',
    pdf_build: 'b2',
    src_mtime: 9,
    scope: 'env',
  });
  assert.deepEqual(offlineBody(record, place), { ...said, ...place });
  const bare = offlineBody(queued({ mentions: [], idem: '', doc: null, quote: '' }), {
    page: 2,
    pdf_build: 'b3',
    frac: [0, 0, 1, 1],
  });
  assert.deepEqual([bare.quote, bare.pdf_build, bare.frac, bare.doc], ['', 'b3', [0, 0, 1, 1], undefined]);
  assert.ok(!('mentions' in bare) && !('idem' in bare) && !('scope' in offlineBody(record, { ...place, scope: null })));
});
test('the waiting pins show each once, this document first, with a mark only where it can stand', () => {
  holds(
    2000,
    (random) => ({
      records: random.many(0, 6, (index) =>
        queued({
          id: index,
          doc: random.pick([null, 'a', 'b']),
          build: random.pick(['b1', 'b2']),
          page: random.pick([null, 0, 1, 3, 9, 1.5]),
          frac: random.pick([null, [0.1, 0.1, 0.2, 0.2], [1]]),
          held: random.chance(0.3),
          lines: random.pick([null, null, { name: 'a.md', lo: 1, hi: 3, text: '', kind: null, scope: null }]),
        }),
      ),
      doc: random.pick(['a', 'b']),
      pages: random.int(0, 5),
    }),
    ({ records, doc, pages }) => {
      const rows = offUiRows(records, doc, 'a', 'b1', pages),
        isHere = (record) => (record.doc || 'a') === doc;
      assert.deepEqual(
        rows.map(({ rec }) => rec.id),
        [...records.filter(isHere), ...records.filter((record) => !isHere(record))].map(({ id }) => id),
      );
      for (const row of rows) {
        assert.equal(row.here, isHere(row.rec));
        if (row.mark) assert.ok(row.here && !row.lines && row.rec.build === 'b1' && row.page >= 1 && row.page <= pages);
        if (row.rec.held) assert.ok(offUiWhy(row.rec), 'held back without a reason');
      }
    },
  );
});

test('the words quoted without the server are those in the box, cut to 160 whole letters', () => {
  const item = (str, x, y, more = {}) => ({ str, transform: [10, 0, 0, 10, x, y], width: 40, height: 10, ...more });
  const box = { x0: 100, y0: 100, x1: 200, y1: 120 };
  // the middle of a line is its base's height from the page's foot, less half of its own
  const within = (one) => quoteIn([one], 800, box) !== '';
  assert.deepEqual(
    [60, 59, 200, 201].map((x) => within(item('a', x, 690))),
    [true, false, true, false],
  );
  assert.deepEqual(
    [675, 674, 695, 696].map((y) => within(item('a', 150, y))),
    [true, false, true, false],
  );
  assert.equal(within(item('a', 150, 695, { height: 0 })), true);
  assert.equal(within(item('a', 150, 696, { height: 0 })), false);
  assert.equal(
    quoteIn([item('  two ', 110, 690), item(' ', 110, 690), item('words', 150, 690)], 800, box),
    'two words',
  );
  const long = [item('😀'.repeat(160), 110, 690)];
  assert.equal(quoteIn(long, 800, box), '😀'.repeat(160));
  assert.equal(quoteIn([...long, item('b', 110, 690)], 800, box), `${'😀'.repeat(159)}…`);
  assert.equal(quoteIn([null, { str: 'x' }, { str: 5, transform: [1, 0, 0, 1, 110, 690] }], 800, box), '');
});
test('an answer kept for later is read whole or not at all, and a poll is never answered from the store', () => {
  const answer = { key: 'k', data: null, status: 200, at: 5 };
  assert.deepEqual(storedRead({ ...answer, more: 1 }), answer);
  for (const damaged of [
    null,
    'x',
    { key: 'k', status: 200, at: 5 },
    { ...answer, key: 1 },
    { ...answer, status: '200' },
    { ...answer, at: null },
  ])
    assert.equal(storedRead(damaged), null);
  assert.ok(offReadKey('GET /api/meta', '/api/meta?doc=a'));
  for (const query of ['?light=1', '?doc=a&light=1']) assert.ok(!offReadKey('GET /api/meta', `/api/meta${query}`));
});
