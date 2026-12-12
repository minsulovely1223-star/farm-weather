// 기상 신호등 알림: 알림 서비스가 보낸 위험 알림을 휴대폰 알림으로 보여 주고, 누르면 해당 지역 화면을 엽니다.
// 화면 저장(캐시)은 하지 않으므로 사이트를 고쳐도 옛 화면이 남지 않습니다.
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()));

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) { d = { body: e.data ? e.data.text() : '' }; }
  e.waitUntil(self.registration.showNotification(d.title || '기상 신호등', {
    body: d.body || '',
    icon: 'icon-192.png',
    badge: 'icon-192.png',
    tag: d.tag || undefined,
    data: { url: d.url || './' }
  }));
});

// 알림을 누르면 이 사이트(기상 신호등) 안의 주소만 엽니다. 다른 사이트 주소가 들어 있으면 첫 화면을 엽니다.
const safeUrl = u => {
  const scope = self.registration.scope;
  try {
    const x = new URL(u || './', scope);
    if ((x.protocol === 'https:' || x.protocol === 'http:') && x.href.startsWith(scope)) return x.href;
  } catch (_) {}
  return scope;
};

self.addEventListener('notificationclick', e => {
  e.notification.close();
  const url = safeUrl(e.notification.data && e.notification.data.url);
  e.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(ws => {
    for (const w of ws) { if (w.url === url && 'focus' in w) return w.focus(); }
    return self.clients.openWindow(url);
  }));
});
