// 기상 신호등 알림 서버 (Cloudflare Worker)
// 하는 일: 휴대폰이 알림을 켜면 "알림 받을 기기 주소 + 고른 지역·품목·단계"를 저장하고, 끄면 지웁니다.
// 알림 보내기는 GitHub Actions(push/send.mjs)가 3시간마다 합니다.
// 저장하는 것: 기기 주소(브라우저 알림 주소), 시도·시군, 가축/품목, 알림 단계, 밤 알림 설정. 이름·전화번호는 받지 않습니다.

const ORIGINS = ['https://minsulovely1223-star.github.io'];
// 브라우저 회사의 알림 서버 주소만 받음 (다른 곳으로 보내는 일을 막음)
const PUSH_HOSTS = [/^fcm\.googleapis\.com$/, /^android\.googleapis\.com$/, /^updates\.push\.services\.mozilla\.com$/,
  /^web\.push\.apple\.com$/, /\.push\.apple\.com$/, /\.notify\.windows\.com$/];
const PAGES = ['live', 'crop'];

export const okEndpoint = e => {
  if (typeof e !== 'string' || e.length > 1000) return false;
  try { const u = new URL(e); return u.protocol === 'https:' && PUSH_HOSTS.some(r => r.test(u.hostname)); } catch { return false; }
};
const str = (v, n) => typeof v === 'string' && v.length > 0 && v.length <= n;

async function hash(s) {
  const b = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(s));
  return [...new Uint8Array(b)].slice(0, 16).map(x => x.toString(16).padStart(2, '0')).join('');
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url), origin = req.headers.get('Origin') || '';
    const cors = {
      'Access-Control-Allow-Origin': ORIGINS.includes(origin) ? origin : ORIGINS[0],
      'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type',
      'Access-Control-Max-Age': '86400',
      'Vary': 'Origin'
    };
    const J = (o, s = 200) => new Response(JSON.stringify(o), { status: s, headers: { ...cors, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' } });
    if (req.method === 'OPTIONS') return new Response(null, { status: 204, headers: cors });
    if (req.method === 'GET') {
      if (url.pathname === '/key') {
        const v = await env.SUBS.get('vapid', { type: 'json' });
        return v && v.publicKey ? J({ key: v.publicKey }) : J({ error: 'not ready' }, 503);
      }
      return J({ ok: true, service: '기상 신호등 알림 서버' });
    }
    if (req.method !== 'POST') return J({ error: 'method' }, 405);
    if (!ORIGINS.includes(origin)) return J({ error: 'origin' }, 403);
    if (+(req.headers.get('Content-Length') || 0) > 8000) return J({ error: 'size' }, 413);
    let b;
    try { b = JSON.parse(await req.text()); } catch { return J({ error: 'json' }, 400); }
    const sub = b && b.sub, page = b && b.page;
    const all = url.pathname === '/unsub' && page === 'all'; // 이 기기의 가축·농작물 알림 모두 끄기
    if (!sub || !okEndpoint(sub.endpoint) || !(all || PAGES.includes(page))) return J({ error: 'sub' }, 400);
    const h = await hash(sub.endpoint), key = `s:${page}:${h}`;

    if (all) { await Promise.all(PAGES.map(p => env.SUBS.delete(`s:${p}:${h}`))); return J({ ok: true }); }
    if (url.pathname === '/unsub') { await env.SUBS.delete(key); return J({ ok: true }); }
    if (url.pathname !== '/sub') return J({ error: 'path' }, 404);

    const k = sub.keys || {};
    const items = Array.isArray(b.items) ? b.items.filter(x => str(x, 40)).slice(0, 80) : [];
    if (!str(k.p256dh, 200) || !str(k.auth, 100) || !str(b.sido, 30) || !str(b.sgg, 30) || !items.length || ![1, 2, 3].includes(b.lv))
      return J({ error: 'data' }, 400);
    const old = await env.SUBS.get(key, { type: 'json' });
    const same = old && old.sido === b.sido && old.sgg === b.sgg && old.lv === b.lv && old.items.join('|') === items.join('|');
    const rec = {
      sub: { endpoint: sub.endpoint, keys: { p256dh: k.p256dh, auth: k.auth } },
      page, sido: b.sido, sgg: b.sgg, items, lv: b.lv, quiet: b.quiet !== false,
      freq: ['once', 'day', '3h'].includes(b.freq) ? b.freq : 'once',
      created: (old && old.created) || Date.now(), updated: Date.now(),
      welcomed: !!(old && old.welcomed), sent: same ? (old.sent || null) : null
    };
    await env.SUBS.put(key, JSON.stringify(rec));
    return J({ ok: true });
  }
};
