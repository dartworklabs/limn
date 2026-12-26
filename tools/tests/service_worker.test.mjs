/** The page and the script the service worker keeps for opening with no network, whatever the order of the tabs'
 * requests (src/limn/viewer/sw.js, docs/handbook/viewer.md §끊긴 채 보기와 핀 쌓기). The worker runs as it is served, on
 * a cache and a server made here, whose every step waits until the test lets it go on: a schedule is the order in which
 * they are let go. What a real browser does with the copies is
 * src/limn/viewer/tests/test_viewer_offline_live.py's. */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import vm from 'node:vm';

const ORIGIN = 'http://127.0.0.1:18300';
const WORKER = readFileSync(new URL('../../src/limn/viewer/sw.js', import.meta.url), 'utf8');

/** The address of a version's script, and the page that loads it. */
const scriptAt = (version) => `/viewer.js?v=${version}`;
const pageOf = (version) => `<script src="${scriptAt(version)}"></script>`;
/** The script a page loads, or null. */
const scriptIn = (page) => /src="([^"]+)"/.exec(page)?.[1] ?? null;
/** The path and query of what is asked for: an address or a request. */
const pathOf = (asked) => {
  const url = new URL(typeof asked === 'string' ? asked : asked.url, ORIGIN);
  return url.pathname + url.search;
};

/** A fixed pseudo-random sequence (a linear congruential generator), so a failure is the same on every run. */
function sequence(seed) {
  let state = seed;
  return (most) => {
    state = (state * 1103515245 + 12345) % 2147483648;
    return Math.floor((state / 2147483648) * most);
  };
}

/** The order of one schedule: mostly the step that came last goes on, so one left behind waits while whole visits pass
 * it by - the orders in which what it looked at before it waited is no longer so. */
function schedule(seed) {
  const next = sequence(seed);
  return (waiting) => (next(8) ? waiting - 1 : next(waiting));
}

/** A browser with the worker, and the server it asks. `next(n)` picks which of n waiting steps goes on. `held` is what
 * the cache holds, address to text; `broken` says of each change of it that left a page which does not open, since the
 * worker would swallow an error thrown there. */
class Browser {
  held = new Map();
  httpCache = new Map();
  version = 1;
  down = false;
  refusing = false;
  refused = 0;
  reason = null; // the refusal's reason, where the server gives one
  stalled = null; // while a promise, the bodies on their way come once it is kept
  asked = [];
  broken = [];
  store = null; // the page's IndexedDB records: {kept, pins}, or null where there is none, or 'unreadable'
  #waiting = [];
  #listeners = {};
  #open = 0;

  constructor(next) {
    this.next = next;
    vm.runInNewContext(WORKER, {
      self: {
        location: new URL(ORIGIN + '/sw.js'),
        addEventListener: (type, listener) => (this.#listeners[type] = listener),
        clients: { claim: async () => {} },
      },
      caches: {
        open: async () => {
          await this.#step();
          return this.#cacheOn(this.held);
        },
        match: (asked) => this.#cacheOn(this.held).match(asked),
        delete: async () => {
          await this.#step();
          this.held = new Map();
        },
        keys: async () => ['limn-offline-v1'],
      },
      fetch: (request, init) => this.#answer(request, init),
      indexedDB: { open: () => this.#openStore() },
      ...{ URL, Request: SameOriginRequest, Response, Blob, AbortController, setTimeout, clearTimeout },
    });
  }

  /** The cache as it was opened: once the browser drops it, what is written to it goes nowhere. */
  #cacheOn(held) {
    return {
      match: async (asked) => {
        await this.#step();
        const text = held.get(pathOf(asked));
        return text === undefined ? undefined : new Response(text);
      },
      put: async (asked, response) => {
        const text = await response.text();
        await this.#step();
        held.set(pathOf(asked), text);
        this.#look();
      },
      delete: async (asked) => {
        await this.#step();
        const was = held.delete(pathOf(asked));
        this.#look();
        return was;
      },
      keys: async () => {
        await this.#step();
        return Array.from(held.keys(), (path) => new Request(ORIGIN + path));
      },
    };
  }

  /** The page's own store opened, as IndexedDB answers: by events, later. */
  #openStore() {
    const store = this.store,
      opening = { transaction: { abort() {} } };
    setImmediate(() => {
      if (store === 'unreadable') return opening.onerror();
      if (!store) {
        opening.onupgradeneeded();
        return opening.onerror();
      }
      const reads = {
        pins: { getAll: () => ({ result: store.pins }) },
        state: { get: () => ({ result: store.kept }) },
      };
      opening.result = {
        close() {},
        transaction: () => {
          const read = { objectStore: (name) => reads[name] };
          setImmediate(() => read.oncomplete());
          return read;
        },
      };
      return opening.onsuccess();
    });
    return opening;
  }

  /** The kept page names a script that is kept: a connection lost at this very moment leaves a page that opens. */
  #look() {
    if (this.held.has('/') && !this.held.has(this.named))
      this.broken.push(`the page names ${this.named}, kept: ${this.scripts.join(' ') || 'none'}`);
  }

  /** Wait until the test lets this step go on. */
  #step() {
    return new Promise((go) => this.#waiting.push(go));
  }

  /** The server's answer, or the browser's own HTTP cache's where the request asks for that. */
  async #answer(request, init) {
    const path = pathOf(request),
      mode = init?.cache ?? request.asked?.cache;
    await this.#step();
    if (mode === 'only-if-cached') {
      if (!this.httpCache.has(path)) throw new TypeError('not in the HTTP cache');
      return new Response(this.httpCache.get(path));
    }
    if (this.down) throw new TypeError('Failed to fetch');
    this.asked.push(path);
    if (this.refusing) {
      this.refused += 1;
      return new Response('refused', { status: 403, headers: this.reason ? { 'X-Limn-Reason': this.reason } : {} });
    }
    if (path === '/') return new Response(this.#body(pageOf(this.version)));
    const text = `the script asked for as ${path}`;
    this.httpCache.set(path, text);
    return new Response(this.#body(text));
  }

  /** An answer's body, which comes some time after its head. */
  #body(text) {
    return new ReadableStream({
      pull: async (body) => {
        await this.#step();
        await this.stalled;
        body.enqueue(new TextEncoder().encode(text));
        body.close();
      },
    });
  }

  /** One event to the worker: what it answers with. `finish` waits for all it was held awake for. */
  #send(type, event) {
    this.#open += 1;
    const work = [];
    let answer = null;
    this.#listeners[type]({
      ...event,
      waitUntil: (promise) => work.push(promise),
      respondWith: (promise) => (answer = promise),
    });
    void Promise.allSettled([...work, answer]).then(() => (this.#open -= 1));
    return answer;
  }

  /** A request of a page passing through the worker -> its text, or null when it failed. */
  async #load(path) {
    try {
      return await (await this.#send('fetch', { request: new Request(ORIGIN + path) })).text();
    } catch {
      return null;
    }
  }

  /** A file of the document loaded by a tab under the worker. */
  file(path) {
    void this.#load(path);
  }

  /** A tab opened under the worker at some moment of the schedule: the page, then the script it names -> that
   * script's address. */
  async visit() {
    this.#open += 1;
    await this.#step();
    this.#open -= 1;
    const page = await this.#load('/');
    const script = page && scriptIn(page);
    if (script) await this.#load(script);
    return script;
  }

  /** The worker of a new version takes over. */
  async activate() {
    this.#send('activate', {});
    await this.settle();
  }

  /** What a page asks the worker by message -> its reply, copied as a port copies it. */
  ask(data) {
    return new Promise((resolve) => {
      const port = { postMessage: (reply) => resolve(structuredClone(reply)) };
      this.#send('message', { data, ports: [port] });
    });
  }

  /** The first visit: the page and its script came without the worker, and are handed to it (offlineAdopt). `loaded`
   * is the version that came. */
  adopt(loaded) {
    this.httpCache.set(scriptAt(loaded), `the script asked for as ${scriptAt(loaded)}`);
    void this.ask({ type: 'adopt', page: '/', urls: [] });
    void this.ask({ type: 'adopt', urls: [ORIGIN + scriptAt(loaded)] });
  }

  /** A new version comes to the server, at some moment of the schedule. */
  deploy() {
    this.#open += 1;
    void this.#step().then(() => {
      this.version += 1;
      this.#open -= 1;
    });
  }

  /** The server no longer lets this person in, from some moment of the schedule on. */
  refuse() {
    this.#open += 1;
    void this.#step().then(() => {
      this.refusing = true;
      this.#open -= 1;
    });
  }

  /** Let the waiting steps go on, one at a time in the order `next` picks, until nothing is left to do but `stalled`
   * requests. The worker itself waits four seconds at most: a request still open after eight without a step never ends. */
  async settle(stalled = 0) {
    for (let last = performance.now(); ;) {
      await new Promise((resolve) => setImmediate(resolve));
      if (this.#waiting.length) {
        this.#waiting.splice(this.next(this.#waiting.length), 1)[0]();
        last = performance.now();
      } else if (this.#open <= stalled) return;
      else if (performance.now() - last > 8000) throw new Error(`${this.#open} of the worker's requests never end`);
    }
  }

  /** The versions of the script the cache holds, and the one the kept page names. */
  get scripts() {
    return Array.from(this.held.keys()).filter((path) => path.startsWith('/viewer.js'));
  }
  get named() {
    return this.held.has('/') ? scriptIn(this.held.get('/')) : null;
  }
}

/** A request that remembers what it was made with: Node refuses the cache mode only a page's own origin may use. */
class SameOriginRequest extends Request {
  constructor(url, init = {}) {
    super(url);
    this.asked = init;
  }
}

test('the kept page names a kept script after every step, whatever the order of the tabs’ requests', async () => {
  for (let seed = 1; seed <= 300; seed += 1) {
    const next = sequence(seed),
      browser = new Browser(schedule(seed));
    for (let round = 0; round < 3; round += 1) {
      for (let tab = 0; tab < 4; tab += 1) {
        void browser.visit();
        if (next(2)) browser.deploy();
      }
      await browser.settle();
      assert.deepEqual(browser.broken, [], `schedule ${seed}`);
    }
  }
});

test('a visit with nothing beside it leaves the newest page with its script, and no other', async () => {
  for (let seed = 1; seed <= 60; seed += 1) {
    const browser = new Browser(schedule(seed));
    for (let tab = 0; tab < 3; tab += 1) {
      void browser.visit();
      browser.deploy();
    }
    await browser.settle();
    void browser.visit();
    await browser.settle();
    assert.equal(browser.named, scriptAt(browser.version));
    assert.deepEqual(browser.scripts, [browser.named]);
  }
});

test('a first visit while the server is updated ends with a page that opens', async () => {
  for (let seed = 1; seed <= 60; seed += 1) {
    const browser = new Browser(schedule(seed));
    browser.adopt(1);
    browser.deploy();
    await browser.settle();
    assert.deepEqual(browser.broken, [], `schedule ${seed}`);
    assert.ok(browser.named, `schedule ${seed}: no page is kept: ${Array.from(browser.held.keys())}`);
  }
});

test('a first visit asks the server for nothing but the page when its script is in the HTTP cache', async () => {
  const browser = new Browser(schedule(1));
  browser.adopt(1);
  await browser.settle();
  assert.equal(browser.named, scriptAt(1));
  assert.deepEqual(browser.asked, ['/']);
});

test('one script is kept, the page’s own, when tabs of older versions ask to be kept for offline use', async () => {
  for (let seed = 1; seed <= 200; seed += 1) {
    const next = sequence(seed),
      browser = new Browser(schedule(seed));
    const older = [];
    for (let round = 0; round < 3; round += 1) {
      older.push(scriptAt(browser.version));
      void browser.visit();
      if (next(2)) browser.deploy();
      void browser.ask({ type: 'keep', urls: ['/', older[next(older.length)]] });
      if (next(2)) void browser.visit();
      await browser.settle();
      assert.deepEqual(browser.broken, [], `schedule ${seed}`);
      assert.deepEqual(browser.scripts, [browser.named], `schedule ${seed}`);
    }
  }
});

test('an older tab’s script is not reported as missed, and not downloaded, when the kept page has its own', async () => {
  const browser = new Browser(schedule(1));
  const old = scriptAt(browser.version);
  browser.version += 1;
  void browser.visit();
  await browser.settle();
  browser.asked = [];
  const reply = browser.ask({ type: 'keep', urls: ['/', old] });
  await browser.settle();
  assert.deepEqual(await reply, { kept: 2, failed: [] });
  assert.deepEqual(browser.asked, ['/']);
});

test('a script is reported as missed when no page that opens is kept', async () => {
  const browser = new Browser(schedule(1));
  browser.down = true;
  const reply = browser.ask({ type: 'keep', urls: ['/', scriptAt(1)] });
  await browser.settle();
  assert.deepEqual((await reply).failed, ['/', scriptAt(1)]);
});

test('nothing is kept after a refusal, whatever was still on its way', async () => {
  let refused = 0;
  for (let seed = 1; seed <= 300; seed += 1) {
    const browser = new Browser(schedule(seed));
    void browser.visit();
    browser.file('/pdf?build=1');
    await browser.settle();
    void browser.visit();
    for (const page of [1, 2, 3]) browser.file(`/pages/1/page-${page}.png`);
    browser.refuse();
    browser.file('/pdf?build=1');
    await browser.settle();
    if (!browser.refused) continue; // everything was asked for before the refusal
    refused += 1;
    assert.deepEqual(Array.from(browser.held.keys()), [], `schedule ${seed}`);
  }
  assert.ok(refused > 100, `${refused} schedules met the refusal`);
});

test('an answer asked for before a refusal and come whole after it is not kept', async () => {
  for (const path of ['/', '/pdf?build=1']) {
    const browser = new Browser(schedule(1));
    void browser.visit();
    browser.file('/pdf?build=1');
    await browser.settle();
    let arrive;
    browser.stalled = new Promise((resolve) => (arrive = resolve));
    browser.file(path);
    await browser.settle(1);
    browser.refusing = true;
    browser.file('/pages/1/page-1.png');
    await browser.settle(1);
    assert.equal(browser.refused, 1);
    assert.equal(browser.held.size, 0);
    arrive();
    await browser.settle();
    assert.deepEqual(Array.from(browser.held.keys()), [], path);
  }
});

test('a refusal because the server cannot read its own member files takes no copy', async () => {
  for (const [reason, stays] of [
    ['access_unreadable', true],
    ['people_unreadable', true],
    ['not_member', false],
  ]) {
    const browser = new Browser(schedule(1));
    void browser.visit();
    browser.file('/pdf?build=1');
    await browser.settle();
    const kept = Array.from(browser.held.keys());
    assert.ok(kept.length >= 3, `${kept}`);
    Object.assign(browser, { refusing: true, reason });
    browser.file('/pdf?build=1');
    browser.file('/');
    await browser.settle();
    assert.equal(browser.refused, 2);
    assert.deepEqual(Array.from(browser.held.keys()), stays ? kept : [], reason);
  }
});

/** What a tab open through one rebuild of a document asks for: the PDF and the two pages in sight. */
const filesOf = (doc, build) => [
  `/pdf?build=${build}&v=${build}&doc=${doc}`,
  `/pages/${build}/page-1.png?doc=${doc}`,
  `/pages/${build}/page-2.png?doc=${doc}`,
];
/** A tab that stays open through `count` rebuilds of the document. */
async function rebuilds(browser, doc, count) {
  for (let build = 1; build <= count; build += 1) {
    for (const path of filesOf(doc, `b${build}`)) browser.file(path);
    await browser.settle();
  }
}

test('the copies of a document do not grow with its rebuilds, and another document keeps its own', async () => {
  const browser = new Browser(schedule(1));
  await rebuilds(browser, 'note', 1);
  const sizes = [];
  for (const count of [3, 6, 12, 24]) {
    await rebuilds(browser, 'paper', count);
    sizes.push(browser.held.size);
  }
  assert.deepEqual(sizes, [12, 12, 12, 12]);
  const last = ['b22', 'b23', 'b24'].flatMap((build) => filesOf('paper', build));
  assert.deepEqual(Array.from(browser.held.keys()).sort(), [...filesOf('note', 'b1'), ...last].sort());
});

test('the build kept for offline use, and the one a waiting pin was drawn on, keep their copies', async () => {
  const browser = new Browser(schedule(1));
  browser.store = {
    kept: { key: 'kept', docs: { paper: { build: 'b1' } }, old: [{ doc: 'paper', build: 'b2' }] },
    pins: [
      { id: 1, doc: 'paper', build: 'b3' },
      { id: 2, build: 'b4' },
      { id: 3, doc: 'note', build: 'b5' },
    ],
  };
  await rebuilds(browser, 'paper', 12);
  const stay = ['b1', 'b2', 'b3', 'b4', 'b10', 'b11', 'b12'].flatMap((build) => filesOf('paper', build));
  assert.deepEqual(Array.from(browser.held.keys()).sort(), stay.sort());
});

test('no copy goes while the record of the waiting pins cannot be read', async () => {
  const browser = new Browser(schedule(1));
  browser.store = 'unreadable';
  await rebuilds(browser, 'paper', 6);
  assert.equal(browser.held.size, 18);
});

test('a worker that takes over drops the older builds an earlier version left', async () => {
  const browser = new Browser(schedule(1));
  for (const doc of ['paper', 'book'])
    for (let build = 1; build <= 8; build += 1)
      for (const path of filesOf(doc, `b${build}`)) browser.held.set(path, 'copy');
  browser.held.set('/fonts/a.woff2', 'font');
  await browser.activate();
  assert.equal(browser.held.size, 2 * 3 * 3 + 1);
});

test('stepping through older changes of a document does not cost the build on screen its copies', async () => {
  const browser = new Browser(schedule(1));
  await rebuilds(browser, 'paper', 12);
  for (const build of ['b9', 'b8', 'b7', 'b6'])
    for (const path of filesOf('paper', build)) {
      browser.file(path);
      await browser.settle();
    }
  const held = Array.from(browser.held.keys());
  for (const path of filesOf('paper', 'b12')) assert.ok(held.includes(path), path);
  assert.equal(held.length, 3 * 3);
});

test('a record of the page that is not of its shape drops nothing, and the copies go on being written', async () => {
  for (const kept of [
    { key: 'kept', docs: { paper: null }, old: [] },
    { key: 'kept', docs: {}, old: 7 },
  ]) {
    const browser = new Browser(schedule(1));
    browser.store = { kept, pins: [] };
    await rebuilds(browser, 'paper', 5);
    assert.equal(browser.held.size, 15);
    const reply = browser.ask({ type: 'keep', urls: ['/pdf?build=b6&v=b6&doc=paper'] });
    await browser.settle();
    assert.deepEqual({ ...(await reply) }, { kept: 1, failed: [] });
  }
});
