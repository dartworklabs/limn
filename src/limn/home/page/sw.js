'use strict';
// Ends the service worker that an instance of one manuscript left in a browser at this address. That one answers from its
// copies when nothing else does, so it would go on showing the old viewer once the old address is closed. A paper of this
// server has a worker of its own below /p/<id>/, whose copies are named with that path and are left alone.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) =>
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(names.filter((name) => !name.includes('/p/')).map((name) => caches.delete(name)));
      await self.registration.unregister();
      for (const page of await self.clients.matchAll({ type: 'window' })) await page.navigate(page.url);
    })(),
  ),
);
