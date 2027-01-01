'use strict';
// The viewer's service worker: the offline shell and document copies (docs/handbook/viewer.md §끊긴 채 보기와 핀 쌓기), and
// the clicks on a notification.
//
// Online nothing changes: every request goes to the network first, and a copy of each successful same-origin GET of a
// static file, this build's PDF or its page images is kept. A copy answers only when the network fails, so an online
// visit never reads a stale screen. `/api/*` is neither kept nor answered from a copy - a stale pin list must never
// read as the current one. When the server refuses the person (401, 403), every copy goes (forget). The page opened with
// no network is the kept one: the viewer is one HTML page for every
// document (viewer/assemble.py) - which one is on screen rides in the hash (#doc=), which is never sent - so one entry
// serves them all, and the script it loads (/viewer.js?v=<key>) is kept under its own address like any other file.
//
// Several papers may be served from one origin, each under a path of its own (docs/handbook/viewer.md §바탕 경로). The
// worker stands at that path and serves only what is below it; at() and own() are the page's (js/platform/base.ts): the
// address of one of this paper's files, and the name of what this paper stores in the browser.
const BASE = self.location.pathname.slice(0, -'/sw.js'.length);
const at = (path) => BASE + path;
const own = (name) => name + BASE;
// The path this paper's server is asked for where the browser asks for this URL; '' for one that is not this paper's.
function serverPath(url) {
  return url.origin === self.location.origin && url.pathname.startsWith(at('/')) ? url.pathname.slice(BASE.length) : '';
}
const CACHE = own('limn-offline-v1');
const SHELL = at('/');
// Where a page waits whose own script is not kept yet (keepShell).
const NEXT_SHELL = at('/?next-shell');
self.addEventListener('install', () => self.skipWaiting());
// Older caches go, this paper's own: another paper's name ends with another path.
self.addEventListener('activate', (e) =>
  e.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(names.filter((n) => n !== CACHE && n.endsWith(BASE)).map((n) => caches.delete(n)));
      try {
        await inTurn(async () => dropOldScripts(await caches.open(CACHE)));
        await dropOldBuilds(await caches.open(CACHE));
      } catch (_) {}
      await self.clients.claim();
    })(),
  ),
);
// Whether a GET of this URL may be kept: this paper's, and not an API call or the worker itself. The manuscript's PDF
// and page images are kept on purpose - that is what reading offline needs - and they already sit in the browser's
// own HTTP cache (immutable, a year) for the same build.
function cacheable(url) {
  const p = serverPath(url);
  return !!p && p !== '/sw.js' && !p.startsWith('/api/');
}
// Whether this URL is a document's own file - its PDF or a page image - the only copies a page may ask to drop one by
// one ('drop'). The page and the static files serve every document and are never dropped that way.
function docFile(url) {
  const p = serverPath(url);
  return p === '/pdf' || p.startsWith('/pages/');
}
// The document and the build this file is of, or null for one whose address names no build.
function buildOf(url) {
  const p = serverPath(url),
    build = p === '/pdf' ? url.searchParams.get('build') : /^\/pages\/([^/]+)\/./.exec(p)?.[1];
  return build ? { doc: url.searchParams.get('doc') || '', build: decodeURIComponent(build) } : null;
}
// Whether this URL is the viewer page itself: '/', whatever its query, for the page is the same HTML for every document.
// A file opened in a tab of its own (a page image, the PDF) is a navigation too, and is that file.
function isShell(url) {
  return serverPath(url) === '/';
}
// Whether this URL is the viewer's script, of any version.
function isScript(url) {
  return serverPath(url) === '/viewer.js';
}
// The key a response is kept under: the page is the shell whatever its query, everything else its full URL.
function cacheKey(url) {
  return new Request(isShell(url) ? self.location.origin + SHELL : url.href);
}
// The kept page and its script change in one step at a time, in the order the answers came: tabs open at the same moment,
// on two versions of the viewer, and a step that waits between looking and writing would write what is no longer so -
// a page put by after another tab's step had dropped its script. Everything that changes the page or a script goes
// through here; answers what the step answers.
let turn = Promise.resolve();
function inTurn(step) {
  const done = turn.then(step);
  turn = done.catch(() => {});
  return done;
}
// The kept copy under this path, and the address of the script a page loads (index.html's one /viewer.js?v=<key>).
const heldAt = (c, path) => c.match(new Request(self.location.origin + path));
function scriptOf(page) {
  const m = /<script src="([^"]*\/viewer\.js\?v=[^"]+)"/.exec(page);
  return m && m[1].startsWith(at('/viewer.js?')) ? m[1] : null;
}
// Keep the page (in turn). A page opens only with the script it names, so one whose script is not here yet waits under
// NEXT_SHELL and the page kept before it goes on answering, whole; the script's arrival puts the new one in its place
// (keepScript). A connection lost between the two leaves the version that opens. The page is read whole first, for no
// longer than a piece of it may take: the steps after this one wait for it. An answer that loads no script is not the
// viewer but what stands before the server, as a network's sign-in page does, and is not kept. Answers whether it was.
async function keepShell(answer) {
  const page = await whole(answer, WAIT_MS);
  if (!page) return false;
  const c = await caches.open(CACHE),
    script = scriptOf(await page.clone().text());
  if (!script) return false;
  if (!(await heldAt(c, script))) await c.put(new Request(self.location.origin + NEXT_SHELL), page);
  else await openWith(c, page, script);
  return true;
}
// Keep a script (in turn), if a kept page names it: the page waiting for it becomes the page. One that no kept page
// names is an older tab's, about 2 MB that nothing would open with. One that is here already is left as it is: its
// address names its content, but the server answers any version's address with the script it has now.
async function keepScript(script, answer) {
  const c = await caches.open(CACHE);
  if (await heldAt(c, script)) return;
  const named = async (path) => {
    const page = await heldAt(c, path);
    return page && scriptOf(await page.clone().text()) === script ? page : null;
  };
  const next = await named(NEXT_SHELL);
  if (!next && !(await named(SHELL))) return;
  await c.put(new Request(self.location.origin + script), answer);
  if (next) await openWith(c, next, script);
}
// Whether a tab opens with no network: the page is kept, and the script it names.
async function opens() {
  const c = await caches.open(CACHE),
    page = await heldAt(c, SHELL),
    script = page && scriptOf(await page.text());
  return !!script && !!(await heldAt(c, script));
}
// This page, whose script is here, is the one that opens (in turn). It waits no longer; another version's page that
// waits for its own script goes on waiting.
async function openWith(c, page, script) {
  await c.put(new Request(self.location.origin + SHELL), page);
  const next = await heldAt(c, NEXT_SHELL);
  if (next && scriptOf(await next.text()) === script) await c.delete(new Request(self.location.origin + NEXT_SHELL));
  await dropOldScripts(c);
}
// Drop the scripts of other versions (about 2 MB each) once the kept page's own is here (in turn). A tab open on an
// older version runs the script it has loaded and never asks for that address again: opened again, it asks for the
// page, and gets the kept one with its script.
async function dropOldScripts(c) {
  const page = await heldAt(c, SHELL),
    script = page && scriptOf(await page.text());
  if (!script || !(await heldAt(c, script))) return;
  for (const request of await c.keys()) {
    const url = new URL(request.url);
    if (isScript(url) && url.pathname + url.search !== script) await c.delete(request);
  }
}
// How many builds of a document keep their copies besides the newest, by when they were copied last: what a changes view
// lays over each other, and the build before, which a tab left on it opens again with.
const BUILDS_KEPT = 2;
// The build each document's last copy was of, so the copies are looked through once per build and not at every page.
const lastBuild = new Map();
// Drop the copies of a document's older builds. A page left open all day meets a new PDF at every rebuild, and what no
// address asks for any more would stay until the browser, out of room, clears this whole site - the pins waiting to be
// sent among it. The newest build stays - older ones looked at since do not take its place - with the builds copied last
// (BUILDS_KEPT), and whatever their age those the page wrote down: the ones kept for offline use, which it drops itself,
// and the ones a waiting pin was drawn on. Without that record nothing goes. A build is named for the time it was made
// (pages-<time>, then -1, -2 within a second). only is the one document to look at, or undefined for all.
async function dropOldBuilds(c, only) {
  const builds = new Map(); // document -> build -> its copies, the build copied last at the end
  for (const request of await c.keys()) {
    const url = new URL(request.url),
      of = docFile(url) ? buildOf(url) : null;
    if (!of || (only !== undefined && of.doc !== only)) continue;
    const held = builds.get(of.doc) || new Map(),
      copies = held.get(of.build) || [];
    held.delete(of.build);
    builds.set(of.doc, held.set(of.build, [...copies, request]));
  }
  const going = Array.from(builds).flatMap(([doc, held]) => {
    const newest = Array.from(held.keys()).reduce((a, b) => (newer(a, b) ? a : b)),
      others = Array.from(held).filter(([build]) => build !== newest);
    return others.slice(0, -BUILDS_KEPT).map(([build, copies]) => ({ doc, build, copies }));
  });
  if (!going.length) return;
  const wanted = await recordedBuilds();
  if (!wanted) return;
  for (const { doc, build, copies } of going) {
    if (wanted.some((one) => one.build === build && (!one.doc || one.doc === doc))) continue;
    for (const request of copies) await c.delete(request);
  }
}
// Whether build a was made after build b.
function newer(a, b) {
  return a.localeCompare(b, 'en', { numeric: true }) > 0;
}
// The builds the page's store names (offline/flow.ts), as {doc, build}: those kept for offline use with the older ones
// it has not dropped yet, and those a waiting pin was drawn on - of any document where the pin names none. None for a
// browser with no such store; null when it cannot be read. A record that is not of that shape is an error.
async function recordedBuilds() {
  const records = await pageRecords();
  if (!records) return null;
  const { docs, old } = records.kept || {};
  return [
    ...Object.entries(docs || {}).map(([doc, entry]) => ({ doc, build: entry.build })),
    ...(old || []),
    ...records.pins,
  ];
}
// What the page's store holds of builds, as it is written: {kept, pins}. No pins for a browser with no such store; null
// when it cannot be read.
function pageRecords() {
  return new Promise((resolve) => {
    let opening,
      absent = false;
    try {
      opening = indexedDB.open(own('limnOffline'));
    } catch (_) {
      resolve(null);
      return;
    }
    opening.onupgradeneeded = () => {
      absent = true;
      opening.transaction.abort(); // it is the page's to make
    };
    opening.onerror = () => resolve(absent ? { pins: [] } : null);
    opening.onsuccess = () => {
      const db = opening.result;
      const done = (records) => {
        db.close();
        resolve(records);
      };
      try {
        const read = db.transaction(['pins', 'state'], 'readonly'),
          pins = read.objectStore('pins').getAll(),
          kept = read.objectStore('state').get('kept');
        read.oncomplete = () => done({ kept: kept.result, pins: pins.result });
        read.onabort = () => done(null);
      } catch (_) {
        done(null);
      }
    };
  });
}
// Whether the server refused the person: 401, it does not know them, or 403, it does not let them in. A redirect's answer
// is another address's, and a server that is broken (5xx) or does not answer says nothing about the person. Neither does
// one that cannot read its own member files (UNTOLD): it lets nobody in until its owner has mended them.
const UNTOLD = ['access_unreadable', 'people_unreadable'];
// Nor does any other 404 than the one of a whole paper: one of several on a server is not there for who may not see it.
const NO_PAPER = 'no_such_paper';
function refused(response) {
  return (
    (response.status === 401 ||
      response.status === 403 ||
      (response.status === 404 && response.headers.get('X-Limn-Reason') === NO_PAPER)) &&
    !response.redirected &&
    !UNTOLD.includes(response.headers.get('X-Limn-Reason'))
  );
}
// How many times the copies were dropped. An answer asked for before a refusal may come whole after it, and is not kept
// then: each is kept with the count its request went out at.
let forgotten = 0;
// Drop every copy of the manuscript: the page, the scripts and the files, and the document reads the page stored. What
// the person wrote and has not sent is not here, or is left: the queue (IndexedDB limnOffline, pins), the replies on
// their way (localStorage) and the drafts (sessionStorage).
function forget() {
  forgotten++;
  downUntil = 0;
  return inTurn(async () => {
    await caches.delete(CACHE).catch(() => {});
    await forgetReads();
  });
}
// Drop the stored document reads (offline/flow.ts offStash, kept under their /api/ addresses) and empty the record of
// what is kept (OFF_KEPT), which goes on saying that the person chose to keep this instance: let in again, the page
// fetches it anew. The queue's own records in that store (OFF_WROTE, OFF_HOLDER) stay. A browser that has no such
// store, or refuses it, has nothing to drop.
function forgetReads() {
  return new Promise((resolve) => {
    let opening;
    try {
      opening = indexedDB.open(own('limnOffline'));
    } catch (_) {
      resolve();
      return;
    }
    opening.onupgradeneeded = () => opening.transaction.abort(); // there was none: it is the page's to make
    opening.onerror = () => resolve();
    opening.onsuccess = () => {
      const db = opening.result;
      const done = () => {
        db.close();
        resolve();
      };
      try {
        const change = db.transaction('state', 'readwrite'),
          state = change.objectStore('state');
        change.oncomplete = change.onabort = done;
        state.delete(IDBKeyRange.bound('/api/', '/api/\uffff'));
        const kept = state.get('kept');
        kept.onsuccess = () => {
          if (kept.result) state.put({ key: 'kept', docs: {}, old: [] });
        };
      } catch (_) {
        done();
      }
    };
  });
}
// The copy is taken before anything is awaited: the answer goes to the page at the same moment, and a body it has begun
// reading can no longer be cloned (observed - every copy was refused this way and the cache stayed empty).
// Answers whether the copy was written: the cache may refuse it (the browser is out of room), and a file reported as
// kept that is not there leaves a build recorded as whole with pages missing. A page takes its turn at once, before the
// tab has read it and asked for its script; a script takes its turn once it has come whole, so a slow one holds up
// nothing. A refusal is no copy, and takes the others with it. since is what `forgotten` was when the answer was asked
// for.
async function keep(url, response, since) {
  if (response && refused(response)) await forget();
  if (!response || !response.ok || response.type === 'opaque' || response.type === 'error') return false;
  let copy;
  try {
    copy = response.clone();
  } catch (_) {
    return false;
  }
  try {
    if (isShell(url)) return await inTurn(() => forgotten === since && keepShell(copy));
    if (isScript(url)) {
      const script = new Response(await copy.blob(), { status: copy.status, headers: copy.headers });
      await inTurn(() => keepScript(url.pathname + url.search, script));
      return true;
    }
    const c = await caches.open(CACHE);
    if (forgotten !== since) return false; // a cache dropped from here on takes what is written to it along
    await c.put(cacheKey(url), copy);
    const of = docFile(url) ? buildOf(url) : null;
    if (of && lastBuild.get(of.doc) !== of.build) {
      lastBuild.set(of.doc, of.build);
      await dropOldBuilds(c, of.doc).catch(() => {}); // the copy is written all the same
    }
    return true;
  } catch (_) {
    return false;
  }
}
// How long the network is waited for when a copy could answer instead, and how long copies then answer without asking.
// A server that cannot be reached does not always refuse: on a tailnet with no internet behind it a request goes into
// the tunnel and nothing comes back for a minute and more, so a tab opened again during a flight waited that long for
// the page, and again for every file after it. A request that has a copy waits WAIT_MS for the network to start
// answering and WAIT_MS for each piece of the answer after that - a connection lost mid-answer leaves a body that
// never ends, and an answer already handed to the page cannot be taken back, so the answer is read whole here before
// it is passed on. When either wait runs out the request is ended and the copy answers, and for DOWN_MS so does every
// other copy, at once. A request with no copy waits and streams as it always did - there is nothing else to answer it
// with - and an answer the network gave whole ends the window.
const WAIT_MS = 4000,
  DOWN_MS = 20000;
let downUntil = 0;
// p's value, or null if it has not settled within ms. A rejection is passed on.
function within(p, ms) {
  return new Promise((resolve, reject) => {
    const t = setTimeout(() => resolve(null), ms);
    p.then(
      (v) => {
        clearTimeout(t);
        resolve(v);
      },
      (err) => {
        clearTimeout(t);
        reject(err);
      },
    );
  });
}
// Response r with its body read to the end, or null when a piece of it did not come within ms of the one before.
// An answer that has no body (204, 304) is itself.
async function whole(r, ms) {
  if (!r.body) return r;
  const reader = r.body.getReader(),
    parts = [];
  for (;;) {
    const piece = await within(reader.read(), ms);
    if (!piece) {
      reader.cancel().catch(() => {});
      return null;
    }
    if (piece.done) break;
    parts.push(piece.value);
  }
  return new Response(new Blob(parts), { status: r.status, statusText: r.statusText, headers: r.headers });
}
// Response r for the page, of whose body a copy is being kept. A page that gives it up - it has gone to another document -
// calls left: reading the copy to its end by itself would hold a thin line for what nobody looks at.
function handedOn(r, left) {
  const reader = r.body.getReader(),
    body = new ReadableStream({
      async pull(page) {
        const piece = await reader.read();
        if (piece.done) page.close();
        else page.enqueue(piece.value);
      },
      cancel: left,
    });
  return new Response(body, { status: r.status, statusText: r.statusText, headers: r.headers });
}
self.addEventListener('fetch', (e) => {
  const request = e.request;
  if (request.method !== 'GET') return;
  let url;
  try {
    url = new URL(request.url);
  } catch (_) {
    return;
  }
  if (!cacheable(url)) return; // the network answers for itself, failure included
  // waitUntil has to be called while the event is still being dispatched, so the worker is held awake here, before the
  // first await, and let go once the copy is written (an await and then a waitUntil throws, and the request failed).
  let written;
  const since = forgotten;
  e.waitUntil(
    new Promise((resolve) => {
      written = resolve;
    }),
  );
  e.respondWith(
    (async () => {
      let copy;
      try {
        copy = await caches.match(cacheKey(url));
      } catch (_) {}
      if (copy && Date.now() < downUntil) {
        written();
        return copy;
      }
      // What ends the request: a connection that stopped answering, where there is a copy to answer with, or a page that
      // wants a document's file no longer (handedOn).
      const ctl = copy || docFile(url) ? new AbortController() : null;
      const ask = (req, init) => fetch(req, ctl ? Object.assign({ signal: ctl.signal }, init) : init);
      const down = () => {
        downUntil = Date.now() + DOWN_MS;
        ctl.abort();
        written();
        return copy;
      };
      try {
        const head = ask(request);
        let r = copy ? await within(head, WAIT_MS) : await head;
        if (!r) {
          head.catch(() => {});
          return down();
        }
        // A conditional request this worker passed on can be answered 304, which is no body to answer the page with: the
        // kept copy is what 304 says is current. Without one the request is made again for the whole answer.
        if (r.status === 304) {
          const hit = await caches.match(cacheKey(url));
          if (hit) {
            downUntil = 0;
            written();
            return hit;
          }
          r = await ask(new Request(request.url, { credentials: 'same-origin' }), { cache: 'reload' });
        }
        // A refusal goes to the page as it is: however slowly the rest of it comes, no copy answers in its place.
        if (copy && !refused(r)) {
          r = await whole(r, WAIT_MS);
          if (!r) return down();
        }
        downUntil = 0;
        keep(url, r, since).then(written, written);
        return !copy && docFile(url) && r.ok && r.body ? handedOn(r, () => ctl.abort()) : r;
      } catch (err) {
        written();
        if (copy) return copy;
        throw err;
      }
    })(),
  );
});
// A request of this worker's own for a file of this origin, answered as `cache` says (Request.cache).
function ask(url, cache) {
  return fetch(new Request(url.href, { credentials: 'same-origin', mode: 'same-origin', cache }));
}
// Keep one file a page has loaded without this worker. It was just downloaded, so it is read from the browser's own HTTP
// cache and never from the network: a manuscript's PDF fetched twice is megabytes of a phone's data. A file that cache
// does not hold is left for the next visit, which passes through this worker. Two are asked for all the same, since
// nothing opens without them: the page (about 15 KB, never in that cache) and its script (about 500 KB packed), which
// comes with the page that names it (keepFetched) and not for the tab that loaded one.
async function adopt(url, page) {
  if (!cacheable(url)) return false;
  if (isScript(url)) return opens();
  if (!page && (await caches.match(new Request(url.href)))) return true;
  const since = forgotten,
    r = page ? await ask(url, 'default') : await ask(url, 'only-if-cached').catch(() => null);
  return !!r && keepFetched(url, r, since);
}
// Keep an answer to a request of this worker's own, and with the page the script it names if that is not here yet. No
// tab loads that page, so nobody else would ask for its script: it may be a newer version than the tab that asked for
// it to be kept, and it would wait for good. Answers whether all of it was kept.
async function keepFetched(url, response, since) {
  if (!(await keep(url, response, since))) return false;
  if (!isShell(url)) return true;
  const next = await heldAt(await caches.open(CACHE), NEXT_SHELL),
    script = next && scriptOf(await next.text());
  if (!script) return true;
  const address = new URL(script, self.location.origin);
  let r = await ask(address, 'only-if-cached').catch(() => null);
  if (!r || !r.ok) r = await ask(address, 'default');
  return keep(address, r, since);
}
// What the page asks of this worker (offline.js). Each reply goes back on the port the page sent, so a page never
// waits on a worker that was replaced meanwhile.
//   {type:'keep', urls}   fetch each URL and keep it; replies {kept, failed:[url...]}
//   {type:'adopt', page, urls}  keep what a page loaded without this worker, its first visit: the files from the
//                         browser's own HTTP cache; replies {kept, failed:[url...]}
//   {type:'held', urls}   how many of these are already kept; replies {held}
//   {type:'drop', urls}   drop the copies kept under exactly these addresses - a document's PDF and page images only,
//                         never the page or a static file; replies {dropped}
//   {type:'forget'}       drop every copy and the stored document reads (forget): the page's own reads, which do not
//                         pass through here, were refused; replies {}
//   {type:'down'}         whether copies are answering because the network did not (downUntil); replies {down}
self.addEventListener('message', (e) => {
  const d = e.data || {},
    port = e.ports && e.ports[0];
  const say = (v) => {
    if (port) port.postMessage(v);
  };
  if (d.type === 'keep')
    e.waitUntil(
      (async () => {
        const urls = Array.isArray(d.urls) ? d.urls : [],
          failed = [];
        let kept = 0;
        for (const u of urls) {
          let url;
          try {
            url = new URL(u, self.location.origin);
          } catch (_) {
            failed.push(u);
            continue;
          }
          if (!cacheable(url)) {
            failed.push(u);
            continue;
          }
          const request = new Request(url.href, { credentials: 'same-origin' });
          try {
            // The script came with the page (keepFetched); a tab open on an older version names a script nothing needs.
            if (isScript(url)) {
              if (await opens()) kept++;
              else failed.push(u);
              continue;
            }
            const since = forgotten,
              r = await fetch(request, { cache: 'no-store' });
            if (await keepFetched(url, r, since)) kept++;
            else failed.push(u);
          } catch (_) {
            failed.push(u);
          }
        }
        say({ kept, failed });
      })(),
    );
  else if (d.type === 'adopt')
    e.waitUntil(
      (async () => {
        const urls = Array.isArray(d.urls) ? d.urls : [],
          failed = [];
        let kept = 0;
        for (const u of typeof d.page === 'string' ? [d.page, ...urls] : urls) {
          try {
            if (await adopt(new URL(u, self.location.origin), u === d.page)) kept++;
            else failed.push(u);
          } catch (_) {
            failed.push(u);
          }
        }
        say({ kept, failed });
      })(),
    );
  else if (d.type === 'held')
    e.waitUntil(
      (async () => {
        const urls = Array.isArray(d.urls) ? d.urls : [];
        let held = 0;
        for (const u of urls) {
          let url;
          try {
            url = new URL(u, self.location.origin);
          } catch (_) {
            continue;
          }
          if (await caches.match(new Request(url.href))) held++;
        }
        say({ held });
      })(),
    );
  else if (d.type === 'drop')
    e.waitUntil(
      (async () => {
        const urls = Array.isArray(d.urls) ? d.urls : [];
        let dropped = 0;
        let c;
        try {
          c = await caches.open(CACHE);
        } catch (_) {
          say({ dropped });
          return;
        }
        for (const u of urls) {
          let url;
          try {
            url = new URL(u, self.location.origin);
          } catch (_) {
            continue;
          }
          if (!docFile(url)) continue;
          try {
            if (await c.delete(new Request(url.href))) dropped++;
          } catch (_) {}
        }
        say({ dropped });
      })(),
    );
  else if (d.type === 'down') say({ down: Date.now() < downUntil });
  else if (d.type === 'forget')
    e.waitUntil(
      (async () => {
        await forget();
        say({});
      })(),
    );
});
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const d = e.notification.data || {};
  const url = new URL(d.url || SHELL, self.location.origin).href;
  e.waitUntil(
    (async () => {
      const cs = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (const c of cs) {
        const open = new URL(c.url);
        if (!serverPath(open)) continue; // another paper's tab
        try {
          await c.focus();
        } catch (_) {}
        c.postMessage({ type: e.action === 'restore' ? 'restore-pin' : 'open-pin', pin: d.pin, doc: d.doc });
        return;
      }
      if (self.clients.openWindow) await self.clients.openWindow(url + (e.action === 'restore' ? '&act=restore' : ''));
    })(),
  );
});
