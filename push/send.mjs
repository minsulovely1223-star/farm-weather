// 3시간마다 알림 보내기 (GitHub Actions 에서 사이트를 만든 뒤 실행)
// 1) 알림 받을 사람 목록을 Cloudflare 저장소에서 읽음
// 2) 사이트 화면을 보이지 않는 브라우저로 열어, 화면과 똑같은 계산(ntfScore)으로 지역·품목별 위험을 구함
// 3) 새로 생겼거나 더 높아진 위험만 알림으로 보냄 (같은 위험은 다시 보내지 않음)
// 공개 기록(Actions 로그)에는 지역·기기 주소를 남기지 않고 개수만 남김.
//
// 옵션: --dry (보내지 않고 계산만) · --kv-file 파일 (시험용 저장소) · --mock-send (시험용 저장소에서 보낸 셈 치기) · --site 폴더 · --fake (시험용 가상 구독자 추가)
import { createServer } from 'node:http';
import { readFileSync, writeFileSync, existsSync, statSync } from 'node:fs';
import { join, extname, resolve } from 'node:path';
import webpush from 'web-push';
import { chromium } from 'playwright-core';
import { okEndpoint } from './worker.js';

const args = process.argv.slice(2), opt = n => args.includes(n), val = n => { const i = args.indexOf(n); return i >= 0 ? args[i + 1] : null; };
const DRY = opt('--dry'), KVFILE = val('--kv-file'), FAKE = opt('--fake'), MOCK = opt('--mock-send') && !!KVFILE;
const SITE = resolve(val('--site') || new URL('../site', import.meta.url).pathname);
const SUBJECT = 'https://minsulovely1223-star.github.io/farm-weather/';
const LV = ['관심', '주의', '경계', '심각'];
const PAGE = { live: 'index.html', crop: 'crop.html' };

// ── 저장소: Cloudflare KV 또는 시험용 파일
let kv;
if (KVFILE) {
  const db = existsSync(KVFILE) ? JSON.parse(readFileSync(KVFILE, 'utf8')) : {};
  const save = () => writeFileSync(KVFILE, JSON.stringify(db, null, 1));
  kv = { get: async k => db[k] ?? null, put: async (k, v) => { db[k] = v; save(); }, del: async k => { delete db[k]; save(); }, keys: async p => Object.keys(db).filter(k => k.startsWith(p)) };
} else {
  const c = await import('./cf.mjs');
  const ns = await c.kvId(false);
  if (!ns) { console.log('알림 저장소가 아직 없어요 (알림 서버 배포 전) · 건너뜀'); process.exit(0); }
  kv = { get: k => c.kvGet(ns, k), put: (k, v) => c.kvPut(ns, k, v), del: k => c.kvDel(ns, k), keys: p => c.kvKeys(ns, p) };
}

const vapid = await kv.get('vapid');
if (!vapid && !DRY) { console.log('알림 열쇠가 없어요 · 건너뜀'); process.exit(0); }
if (vapid) webpush.setVapidDetails(SUBJECT, vapid.publicKey, vapid.privateKey);

const keys = (await kv.keys('s:')).slice(0, 5000);
const recs = [];
for (const k of keys) { const r = await kv.get(k); if (r && r.sub && okEndpoint(r.sub.endpoint) && PAGE[r.page]) recs.push([k, r]); else if (!DRY) await kv.del(k); }
if (FAKE) {
  recs.push(['fake:live', { page: 'live', sido: '충청북도', sgg: '청주시', items: ['돼지', '한우·육우', '산란계'], lv: 1, quiet: false, welcomed: true, sub: { endpoint: 'https://fcm.googleapis.com/fcm/send/fake' } }]);
  recs.push(['fake:crop', { page: 'crop', sido: '경상북도', sgg: '안동시', items: ['사과', '양파', '마늘', '배추'], lv: 1, quiet: false, welcomed: true, sub: { endpoint: 'https://fcm.googleapis.com/fcm/send/fake' } }]);
}
console.log(`알림 받는 기기: ${recs.length}곳`);
if (!recs.length) process.exit(0);

// ── 사이트를 이 컴퓨터 안에서만 열기
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
const server = createServer((req, res) => {
  const p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
  const f = join(SITE, p.endsWith('/') ? p + 'index.html' : p);
  if (!f.startsWith(SITE) || !existsSync(f) || !statSync(f).isFile()) { res.writeHead(404); return res.end(); }
  res.writeHead(200, { 'Content-Type': MIME[extname(f)] || 'application/octet-stream' }); res.end(readFileSync(f));
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const port = server.address().port;
const exe = process.env.CHROME_PATH;
const browser = await chromium.launch(exe ? { executablePath: exe } : { channel: 'chrome' });
const ctx = await browser.newContext({ timezoneId: 'Asia/Seoul' });
await ctx.route(/^https?:\/\/(?!127\.0\.0\.1)/, r => r.abort());   // 바깥 주소(글꼴 등)는 열지 않음
const pages = {};
async function pageFor(p) {
  if (pages[p]) return pages[p];
  const pg = await ctx.newPage();
  await pg.goto(`http://127.0.0.1:${port}/${PAGE[p]}`, { waitUntil: 'load' });
  await pg.waitForFunction(() => window.FW_NTF && document.readyState === 'complete', null, { timeout: 30000 });
  await pg.waitForTimeout(1500);
  const st = await pg.evaluate(() => { const d = window.FW_NTF.data(); return d ? d.updatedText || d.updated || 'ok' : null; });
  if (!st && !DRY) throw new Error('예보 파일(data/meta.json)을 못 읽었어요 · 예시 날씨로는 알림을 보내지 않음');
  console.log(`${PAGE[p]} 예보: ${st || '없음(시험: 예시 날씨)'}`);
  return (pages[p] = pg);
}
const cache = new Map();
async function risks(r) {
  const key = [r.page, r.sido, r.sgg, r.lv, r.items.join('|')].join('#');
  if (!cache.has(key)) {
    const pg = await pageFor(r.page);
    // 한 지역 파일이 없거나 계산이 틀어져도 다른 사람 알림은 계속 보내도록 오류를 여기서 막음
    cache.set(key, await pg.evaluate(async ({ sido, sgg, items, lv }) => {
      const list = REGIONS[sido], g = list && list.find(x => x[0] === sgg);
      if (!g) return { err: 'region' };
      const N = window.FW_NTF, days = await N.days(sido, g, N.today(), 7);
      if (!days || !days.length) return { err: 'days' };
      return { out: N.score(days, lv, items, sido).sort((a, b) => b.t - a.t) };
    }, { sido: r.sido, sgg: r.sgg, items: r.items, lv: r.lv }).catch(() => ({ err: 'calc' })));
  }
  return cache.get(key);
}

// ── 보내기
let kstHour = new Date(Date.now() + 9 * 3600e3).getUTCHours();
let night = kstHour >= 22 || kstHour < 7;
// 시험용: --hour 9 처럼 한국 시각을 정해 돌리기
if (val('--hour') && (KVFILE || DRY)) { kstHour = +val('--hour'); night = kstHour >= 22 || kstHour < 7; }
const link = r => `${r.page === 'crop' ? 'crop.html' : './'}?sido=${encodeURIComponent(r.sido)}&sgg=${encodeURIComponent(r.sgg)}&tab=farm`;
const line = x => `${x.when} ${x.why} 위험${x.cnt > 1 ? ` · ${x.cnt}일간` : ''}`;
const stat = { welcome: 0, alert: 0, again: 0, quiet: 0, same: 0, none: 0, gone: 0, fail: 0, err: 0 };
const kday = t => t ? new Date(t + 9 * 3600e3).toISOString().slice(0, 10) : '';

async function push(k, r, msg) {
  // 공개 기록에는 실제 구독자의 지역을 남기지 않음 (가상 구독자·시험 파일만 내용 표시)
  if (DRY || MOCK) { console.log(k.startsWith('fake:') || KVFILE ? `[시험] ${msg.title} | ${msg.body.replace(/\n/g, ' / ')}` : '[시험] 알림 1건'); return true; }
  try {
    await webpush.sendNotification(r.sub, JSON.stringify(msg), { TTL: 12 * 3600, urgency: 'high', topic: r.page === 'crop' ? 'crop' : 'live' });
    return true;
  } catch (e) {
    if (e.statusCode === 404 || e.statusCode === 410) { await kv.del(k); stat.gone++; return null; }
    stat.fail++; console.log(`보내기 실패: ${e.statusCode || e.message}`); return false;
  }
}

// 「새 위험만」: 품목마다 위험이 가장 큰 날(사건)을 기억해서,
//  같은 사건은 단계가 더 높아질 때만, 날짜가 다른 새 사건은 같은 단계라도 다시 알림.
//  잠깐 기준 아래로 내려갔다 돌아와도 같은 사건이면 다시 보내지 않음 (기록은 그날이 지나면 지움).
const DAY = 864e5, today = Math.floor((Date.now() + 9 * 3600e3) / DAY);
function evDay(when) {           // "12/13(일)" → 날짜 번호 (한국 날짜 기준)
  const m = /^(\d+)\/(\d+)/.exec(when || ''); if (!m) return null;
  const now = new Date(Date.now() + 9 * 3600e3); let y = now.getUTCFullYear();
  if (+m[1] < now.getUTCMonth() + 1 - 6) y++; else if (+m[1] > now.getUTCMonth() + 1 + 6) y--;
  return Math.floor(Date.UTC(y, m[1] - 1, +m[2]) / DAY);
}
function events(r, out) {
  const old = (r.sent && r.sent.ev) || {}, lvOld = (r.sent && r.sent.lv) || {}, ev = {}, fresh = [];
  for (const [n, e] of Object.entries(old)) if (e && e.d != null && e.d >= today - 1) ev[n] = e;   // 지난 사건은 지움
  for (const x of out) {
    const d = evDay(x.when), p = ev[x.n];
    if (p && d != null && Math.abs(d - p.d) <= 2) {           // 같은 사건
      if (x.l > p.l) fresh.push(x);
      ev[x.n] = { d, l: Math.max(p.l, x.l) };
    } else if (!p && !(r.sent && r.sent.ev) && (lvOld[x.n] ?? -1) >= x.l) {   // 예전 방식 기록: 같은 단계면 이미 보낸 것으로
      ev[x.n] = { d, l: x.l };
    } else { fresh.push(x); ev[x.n] = { d, l: x.l }; }
  }
  return { fresh, ev };
}

async function handle(k, r) {
  if (!r.welcomed && !(r.quiet && night)) {
    const ok = await push(k, r, { title: '🔔 알림 연결 완료', body: `${r.sgg} ${r.items.includes('전체') ? (r.page === 'crop' ? '전체 품목' : '전체 가축') : r.items.slice(0, 3).join(', ') + (r.items.length > 3 ? ' 등' : '')} · ${LV[r.lv]} 이상이면 알려 드려요.`, url: link(r), tag: 'ntf-on' });
    if (ok === null) return 'gone';
    if (ok) { r.welcomed = true; stat.welcome++; }          // 아래에서 실패해도 이 기록은 저장됨 (환영 알림 반복 방지)
  }
  const res = await risks(r);
  if (res.err === 'region') {                               // 없어진 지역: 기록을 지움 (다시 켜면 새로 등록됨)
    if (!DRY && !k.startsWith('fake:')) await kv.del(k);
    stat.err++; return 'gone';
  }
  if (res.err) { stat.err++; return; }
  const { fresh, ev } = events(r, res.out);
  // 알림 간격: once(새 위험만) · day(위험이 이어지면 매일 아침 1번) · 3h(이어지는 동안 확인할 때마다, 2시간 반 이상 간격)
  const freq = r.freq || 'once', last = (r.sent && r.sent.at) || 0;
  const again = !fresh.length && res.out.length > 0 && (
    (freq === '3h' && Date.now() - last >= 2.5 * 3600e3) ||
    (freq === 'day' && kstHour >= 7 && kday(last) !== kday(Date.now())));
  const due = fresh.length ? fresh : again ? res.out : [];
  if (!res.out.length) stat.none++;
  if (due.length) {
    if (r.quiet && night) { stat.quiet++; return; }   // 밤에는 보내지 않고 아침에 보냄
    const f = due[0], more = due.slice(1, 3).map(x => `${x.n} ${LV[x.l]} ${x.when}`).join(' · ');
    const ok = await push(k, r, {
      title: `⚠️ ${r.sgg} ${f.n}${due.length > 1 ? ` 외 ${due.length - 1}` : ''} · ${LV[f.l]}`,
      body: (again ? '계속 · ' : '') + line(f) + (more ? `\n${more}` : ''), url: link(r), tag: `risk-${r.page}`
    });
    if (ok === null) return 'gone';
    if (!ok) return;
    if (again) stat.again++; else stat.alert++;
    r.sent = { ev, at: Date.now() };
  } else {
    if (res.out.length) stat.same++;
    r.sent = { ev, at: last || null };
  }
}

for (const [k, r0] of recs) {
  const was = JSON.stringify(r0), r = JSON.parse(was);
  try {
    if (await handle(k, r) === 'gone') continue;
    if (!DRY && !k.startsWith('fake:') && JSON.stringify(r) !== was) await kv.put(k, r);
  } catch (e) { stat.err++; console.log(`처리 오류: ${String(e && e.message || e).slice(0, 80)}`); }   // 한 사람 오류로 전체가 멈추지 않게
}
console.log(`결과: 연결 확인 ${stat.welcome} · 위험 알림 ${stat.alert} · 다시 알림 ${stat.again} · 밤이라 미룸 ${stat.quiet} · 이미 보냄 ${stat.same} · 위험 없음 ${stat.none} · 끊긴 기기 정리 ${stat.gone} · 실패 ${stat.fail} · 계산 오류 ${stat.err}`);
if (stat.err || stat.fail) console.log(`::warning::알림 계산 오류 ${stat.err}건 · 보내기 실패 ${stat.fail}건 (다른 사람 알림은 정상 처리)`);
await browser.close(); server.close();
