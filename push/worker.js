// 기상 신호등 알림 서버 (Cloudflare Worker)
// 하는 일: 휴대폰이 알림을 켜면 "알림 받을 기기 주소 + 고른 지역·품목·단계"를 저장하고, 끄면 지웁니다.
// 알림 보내기는 GitHub Actions(push/send.mjs)가 3시간마다 합니다.
// 저장하는 것: 기기 주소(브라우저 알림 주소), 시도·시군, 가축/품목, 알림 단계·간격, 밤 알림 설정(심각은 밤에도 받을지 포함). 이름·전화번호는 받지 않습니다.
// 이용자 수: 화면(가축·농작물)마다 날짜별 숫자만 셉니다 (기기·위치·IP 는 저장하지 않음). 화면을 열 때마다 1번씩 셉니다.

const ORIGINS = ['https://minsulovely1223-star.github.io'];
// 브라우저 회사의 알림 서버 주소만 받음 (다른 곳으로 보내는 일을 막음)
const PUSH_HOSTS = [/^fcm\.googleapis\.com$/, /^android\.googleapis\.com$/, /^updates\.push\.services\.mozilla\.com$/,
  /^web\.push\.apple\.com$/, /\.push\.apple\.com$/, /\.notify\.windows\.com$/];
const PAGES = ['live', 'crop'];
// 사이트와 같은 시도·시군 목록 (site/regions.js) 으로 지역 이름을 검사
import RG from '../site/regions.js';
const REG = Object.fromEntries(Object.entries(RG.REGIONS).map(([k, v]) => [k, new Set(v.map(x => x[0]))]));
const okRegion = (sido, sgg) => typeof sido === 'string' && typeof sgg === 'string' && !!REG[sido] && REG[sido].has(sgg);
// 품목 이름: 한글·영문·숫자·가운뎃점·괄호만, 30자까지
const okItem = x => typeof x === 'string' && x.length <= 30 && /^[가-힣A-Za-z0-9·()\s,]+$/.test(x);

export const okEndpoint = e => {
  if (typeof e !== 'string' || e.length > 1000) return false;
  try { const u = new URL(e); return u.protocol === 'https:' && PUSH_HOSTS.some(r => r.test(u.hostname)); } catch { return false; }
};
const str = (v, n) => typeof v === 'string' && v.length > 0 && v.length <= n;

// 한국 날짜 (예: 2026-12-17)
export const kstDay = (t = Date.now()) => new Date(t + 9 * 3600e3).toISOString().slice(0, 10);

// 이용자 수 저장소 (Cloudflare Durable Object, SQLite). 한곳에서 차례로 더하므로 동시에 열어도 숫자가 빠지지 않음
//   d: 날짜·화면별 오늘 수, t: 화면별 누적 수(날마다 센 수를 더한 값)
//   (알림 보내기 send.mjs 가 이 파일을 Node 에서 읽으므로 Cloudflare 전용 모듈은 가져오지 않음)
export class Visits {
  constructor(state) {
    this.sql = state.storage.sql;
    this.sql.exec('CREATE TABLE IF NOT EXISTS d(day TEXT NOT NULL, page TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, page))');
    this.sql.exec('CREATE TABLE IF NOT EXISTS t(page TEXT PRIMARY KEY, n INTEGER NOT NULL DEFAULT 0)');
  }
  counts(day) {
    const o = { day };
    for (const p of PAGES) o[p] = { today: 0, total: 0 };
    for (const r of this.sql.exec('SELECT page, n FROM d WHERE day = ?', day)) if (o[r.page]) o[r.page].today = r.n;
    for (const r of this.sql.exec('SELECT page, n FROM t')) if (o[r.page]) o[r.page].total = r.n;
    return o;
  }
  async fetch(req) {
    const u = new URL(req.url), day = kstDay(), page = u.searchParams.get('page');
    if (u.pathname === '/hit' && PAGES.includes(page)) {
      this.sql.exec('INSERT INTO d(day, page, n) VALUES(?, ?, 1) ON CONFLICT(day, page) DO UPDATE SET n = n + 1', day, page);
      this.sql.exec('INSERT INTO t(page, n) VALUES(?, 1) ON CONFLICT(page) DO UPDATE SET n = n + 1', page);
    }
    return new Response(JSON.stringify(this.counts(day)), { headers: { 'Content-Type': 'application/json' } });
  }
}
// 저장소가 아직 없으면(배포 전·기능 없는 계정) null → 화면은 숫자를 숨김
async function visits(env, path) {
  if (!env.VISITS) return null;
  const r = await env.VISITS.get(env.VISITS.idFromName('all')).fetch('https://visits' + path);
  if (!r.ok) throw new Error('visits ' + r.status);
  return r.json();
}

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
      if (url.pathname === '/count') {   // 이용자 수 보기 (세지 않음). 1분 동안은 같은 답을 다시 씀
        let c;
        try { c = await visits(env, '/count'); } catch { return J({ error: 'count' }, 503); }
        if (!c) return J({ error: 'not ready' }, 503);
        return new Response(JSON.stringify(c), { headers: { ...cors, 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'public, max-age=60' } });
      }
      return J({ ok: true, service: '기상 신호등 알림 서버' });
    }
    if (req.method !== 'POST') return J({ error: 'method' }, 405);
    if (!ORIGINS.includes(origin)) return J({ error: 'origin' }, 403);
    if (+(req.headers.get('Content-Length') || 0) > 8000) return J({ error: 'size' }, 413);
    // 너무 잦은 요청 막기 (같은 곳에서 1분에 20번 넘으면 잠시 거절)
    if (env.LIMIT) {
      const ip = req.headers.get('CF-Connecting-IP') || 'x';
      try { const { success } = await env.LIMIT.limit({ key: ip }); if (!success) return J({ error: 'busy' }, 429); } catch {}
    }
    let b, t;
    try { t = await req.text(); } catch { return J({ error: 'read' }, 400); }
    if (t.length > 8000) return J({ error: 'size' }, 413);              // 길이 표시 없이 보낸 큰 요청도 막음
    try { b = JSON.parse(t); } catch { return J({ error: 'json' }, 400); }
    if (url.pathname === '/visit') {     // 이용자 1명 더하기 (화면을 열 때마다 보냄)
      if (!b || !PAGES.includes(b.page)) return J({ error: 'page' }, 400);
      let c;
      try { c = await visits(env, '/hit?page=' + b.page); } catch { return J({ error: 'count' }, 503); }
      return c ? J(c) : J({ error: 'not ready' }, 503);
    }
    const sub = b && b.sub, page = b && b.page;
    const all = url.pathname === '/unsub' && page === 'all'; // 이 기기의 가축·농작물 알림 모두 끄기
    if (!sub || !okEndpoint(sub.endpoint) || !(all || PAGES.includes(page))) return J({ error: 'sub' }, 400);
    const h = await hash(sub.endpoint), key = `s:${page}:${h}`;

    if (all) { await Promise.all(PAGES.map(p => env.SUBS.delete(`s:${p}:${h}`))); return J({ ok: true }); }
    if (url.pathname === '/unsub') { await env.SUBS.delete(key); return J({ ok: true }); }
    if (url.pathname !== '/sub') return J({ error: 'path' }, 404);

    const k = sub.keys || {};
    if (!Array.isArray(b.items) || b.items.length > 80 || !b.items.every(okItem)) return J({ error: 'data' }, 400);
    const items = b.items;
    if (!str(k.p256dh, 200) || !str(k.auth, 100) || !okRegion(b.sido, b.sgg) || !items.length || ![1, 2, 3].includes(b.lv))
      return J({ error: 'data' }, 400);
    const old = await env.SUBS.get(key, { type: 'json' });
    const same = old && old.sido === b.sido && old.sgg === b.sgg && old.lv === b.lv && old.items.join('|') === items.join('|');
    // 보낸 기록(환영 알림·보낸 위험)은 여기 말고 알림 보내기(send.mjs)가 한곳(state:send)에 모아 둠 → 기기가 많아져도 저장 횟수가 늘지 않게
    const rec = {
      sub: { endpoint: sub.endpoint, keys: { p256dh: k.p256dh, auth: k.auth } },
      page, sido: b.sido, sgg: b.sgg, items, lv: b.lv, quiet: b.quiet !== false, urg: b.urg === true,   // quiet: 밤 알림은 아침에 · urg: 그래도 심각은 밤에 바로
      freq: ['once', 'day', '3h'].includes(b.freq) ? b.freq : 'once',
      created: (old && old.created) || Date.now(), updated: Date.now()
    };
    // 바뀐 것이 없으면 저장하지 않음 (하루 1번 다시 등록할 때 저장 횟수 아끼기)
    if (old && same && old.quiet === rec.quiet && !!old.urg === rec.urg && (old.freq || 'once') === rec.freq &&
        old.sub && old.sub.keys && old.sub.keys.p256dh === k.p256dh && old.sub.keys.auth === k.auth) return J({ ok: true, same: true });
    // metadata.u: 목록만 보고도 바뀐 기기를 알 수 있게 (send.mjs 가 바뀐 것만 다시 읽음)
    await env.SUBS.put(key, JSON.stringify(rec), { metadata: { u: rec.updated } });
    return J({ ok: true });
  }
};
