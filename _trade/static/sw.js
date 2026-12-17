/* Handral Trading Desk service worker: shows the phone notifications the server pushes,
   and opens the right screen when one is tapped. Nothing is cached: prices must always be live. */
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', e => {
  let m = {};
  try { m = e.data ? e.data.json() : {}; } catch (err) { m = {title: 'Handral Trading Desk', body: e.data ? e.data.text() : ''}; }
  e.waitUntil(self.registration.showNotification(m.title || 'Handral Trading Desk', {
    body: m.body || '', tag: m.tag || undefined, icon: '/icon.png', badge: '/icon.png',
    data: {url: m.url || '/'}, timestamp: (m.ts || Date.now() / 1000) * 1000,
    vibrate: m.vibrate || undefined, renotify: !!(m.renotify && m.tag),   // trade updates: own buzz, replace the last one
  }));
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
    for (const w of wins) {
      if ('focus' in w) { await w.focus(); w.postMessage({open: url}); return; }   // the app opens that trade's card
    }
    if (self.clients.openWindow) await self.clients.openWindow(url);
  })());
});
