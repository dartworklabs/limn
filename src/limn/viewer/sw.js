'use strict';
// The viewer's service worker: the offline shell and document copies (docs/handbook/viewer.md §끊긴 채 보기와 핀 쌓기), and
// the clicks on a notification.
//
// Online nothing changes: every request goes to the network first, and a copy of each successful same-origin GET of a
// static file, this build's PDF or its page images is kept. A copy answers only when the network fails, so an online
// visit never reads a stale screen. `/api/*` is neither kept nor answered from a copy - a stale pin list must never
// read as the current one. A navigation the network refuses is answered with the kept page: the viewer is one HTML
// page for every document and query (viewer/assemble.py), so one entry serves them all, and the script it loads
// (/viewer.js?v=<key>) is kept under its own address like any other static file.
const CACHE = 'limn-offline-v1';
const SHELL = '/';
// Where a page waits whose own script is not kept yet (keepShell).
const NEXT_SHELL = '/?next-shell';
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) =>
  e.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(names.filter((n) => n !== CACHE).map((n) => caches.delete(n)));
      try {
        await dropOldScripts(await caches.open(CACHE));
      } catch (_) {}
      await self.clients.claim();
    })(),
  ),
);
// Whether a GET of this URL may be kept: this origin, and not an API call or the worker itself. The manuscript's PDF
// and page images are kept on purpose - that is what reading offline needs - and they already sit in the browser's
// own HTTP cache (immutable, a year) for the same build.
function cacheable(url) {
  if (url.origin !== self.location.origin) return false;
  const p = url.pathname;
  return p !== '/sw.js' && !p.startsWith('/api/');
}
// Whether this URL is a document's own file - its PDF or a page image - the only copies a page may ask to drop one by
// one ('drop'). The page and the static files serve every document and are never dropped that way.
function docFile(url) {
  return url.pathname === '/pdf' || url.pathname.startsWith('/pages/');
}
// Whether this answer is the viewer page itself. The page is the same HTML for every document - which one is on screen
// rides in the hash (#doc=), which is never sent - so every such answer, whatever its query, is kept under the one shell
// key: a copy taken by [오프라인으로 받기] on `/#doc=ms` is then what a later visit to `/` or to another document gets.
function isShell(request, response) {
  if (request.mode === 'navigate') return true;
  const t = (response && response.headers && response.headers.get('content-type')) || '';
  return t.indexOf('text/html') === 0;
}
// The key a response is kept under: the page is the shell whatever its query, everything else its full URL.
function cacheKey(request, url, response) {
  return isShell(request, response) ? new Request(self.location.origin + SHELL) : new Request(url.href);
}
// The kept copy under this path, and the address of the script a page loads (index.html's one /viewer.js?v=<key>).
const heldAt = (c, path) => c.match(new Request(self.location.origin + path));
function scriptOf(page) {
  const m = /<script src="(\/viewer\.js\?v=[^"]+)"/.exec(page);
  return m ? m[1] : null;
}
// Keep the page. A page opens only with the script it names, so one whose script is not here yet waits under NEXT_SHELL
// and the page kept before it goes on answering, whole; the script's arrival puts the new one in its place (keep). A
// connection lost between the two leaves the version that opens.
async function keepShell(c, page) {
  const script = scriptOf(await page.clone().text());
  if (script && !(await heldAt(c, script))) {
    await c.put(new Request(self.location.origin + NEXT_SHELL), page.clone());
    if (!(await heldAt(c, script))) return; // it may have come while the page was being written
  }
  await c.put(new Request(self.location.origin + SHELL), page);
  await c.delete(new Request(self.location.origin + NEXT_SHELL));
  await dropOldScripts(c);
}
// A script was kept: the page waiting for it, if that is the one, becomes the page.
async function scriptKept(c, script) {
  const next = await heldAt(c, NEXT_SHELL);
  if (next && scriptOf(await next.clone().text()) === script) await keepShell(c, next);
}
// Drop the scripts of other versions (about 2 MB each) once the kept page's own is here. A tab open on an older version
// runs the script it has loaded and never asks for that address again: opened again, it asks for the page, and gets the
// kept one with its script.
async function dropOldScripts(c) {
  const page = await heldAt(c, SHELL),
    script = page && scriptOf(await page.text());
  if (!script || !(await heldAt(c, script))) return;
  for (const request of await c.keys()) {
    const url = new URL(request.url);
    if (url.pathname === '/viewer.js' && url.pathname + url.search !== script) await c.delete(request);
  }
}
// The copy is taken before anything is awaited: the answer goes to the page at the same moment, and a body it has begun
// reading can no longer be cloned (observed - every copy was refused this way and the cache stayed empty).
// Answers whether the copy was written: the cache may refuse it (the browser is out of room), and a file reported as
// kept that is not there leaves a build recorded as whole with pages missing.
async function keep(request, url, response) {
  if (!response || !response.ok || response.type === 'opaque' || response.type === 'error') return false;
  let copy;
  try {
    copy = response.clone();
  } catch (_) {
    return false;
  }
  try {
    const c = await caches.open(CACHE);
    if (isShell(request, response)) await keepShell(c, copy);
    else {
      await c.put(cacheKey(request, url, response), copy);
      if (url.pathname === '/viewer.js') await scriptKept(c, url.pathname + url.search);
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
  e.waitUntil(
    new Promise((resolve) => {
      written = resolve;
    }),
  );
  e.respondWith(
    (async () => {
      let copy;
      try {
        copy = await caches.match(cacheKey(request, url, null));
      } catch (_) {}
      if (copy && Date.now() < downUntil) {
        written();
        return copy;
      }
      // Only a request that has a copy is ever ended: its signal is what lets go of a connection that stopped answering.
      const ctl = copy ? new AbortController() : null;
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
          const hit = await caches.match(cacheKey(request, url, r));
          if (hit) {
            downUntil = 0;
            written();
            return hit;
          }
          r = await ask(new Request(request.url, { credentials: 'same-origin' }), { cache: 'reload' });
        }
        if (copy) {
          r = await whole(r, WAIT_MS);
          if (!r) return down();
        }
        downUntil = 0;
        keep(request, url, r).then(written, written);
        return r;
      } catch (err) {
        written();
        if (copy) return copy;
        if (request.mode === 'navigate') {
          const shell = await caches.match(new Request(self.location.origin + SHELL));
          if (shell) return shell;
        }
        throw err;
      }
    })(),
  );
});
// Keep one file a page has loaded without this worker. It was just downloaded, so it is read from the browser's own HTTP
// cache and never from the network: a manuscript's PDF fetched twice is megabytes of a phone's data. A file that cache
// does not hold is left for the next visit, which passes through this worker. Two are asked for all the same, since
// nothing opens without them: the page (about 15 KB, never in that cache) and its script (about 500 KB packed).
async function adopt(url, page) {
  if (!cacheable(url)) return false;
  if (!page && (await caches.match(new Request(url.href)))) return true;
  const from = (cache) => fetch(new Request(url.href, { credentials: 'same-origin', mode: 'same-origin', cache }));
  let r = null;
  if (!page) r = await from('only-if-cached').catch(() => null);
  if ((!r || !r.ok) && (page || url.pathname === '/viewer.js')) r = await from('default');
  return !!r && keep(new Request(url.href), url, r);
}
// What the page asks of this worker (offline.js). Each reply goes back on the port the page sent, so a page never
// waits on a worker that was replaced meanwhile.
//   {type:'keep', urls}   fetch each URL and keep it; replies {kept, failed:[url...]}
//   {type:'adopt', page, urls}  keep what a page loaded without this worker, its first visit: the files from the
//                         browser's own HTTP cache; replies {kept, failed:[url...]}
//   {type:'held', urls}   how many of these are already kept; replies {held}
//   {type:'drop', urls}   drop the copies kept under exactly these addresses - a document's PDF and page images only,
//                         never the page or a static file; replies {dropped}
//   {type:'forget'}       drop every copy; replies {}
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
            const r = await fetch(request, { cache: 'no-store' });
            if (!r.ok) {
              failed.push(u);
              continue;
            }
            if (await keep(request, url, r)) kept++;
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
        try {
          await caches.delete(CACHE);
        } catch (_) {}
        say({});
      })(),
    );
});
self.addEventListener('notificationclick', (e) => {
  e.notification.close();
  const d = e.notification.data || {};
  const url = new URL(d.url || '/', self.location.origin).href;
  e.waitUntil(
    (async () => {
      const cs = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (const c of cs) {
        if (new URL(c.url).origin !== self.location.origin) continue;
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
