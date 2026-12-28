// 3시간마다 알림 보내기 (GitHub Actions 에서 사이트를 만든 뒤 실행)
// 1) 알림 받을 기기 목록을 Cloudflare 저장소에서 읽음 (바뀐 기기만 다시 읽고 나머지는 지난번 사본 cache:subs 사용)
// 2) 사이트 화면을 보이지 않는 브라우저로 열어, 화면과 똑같은 계산(ntfScore)으로 지역·품목별 위험을 구함
// 3) 새로 생겼거나 더 높아진 위험만 알림으로 보냄 (같은 위험은 다시 보내지 않음). 여러 기기에 동시에 보냄
// 4) 보낸 기록은 기기마다 저장하지 않고 한곳(state:send)에 한 번만 저장 → 무료 한도(하루 쓰기 1,000번) 안에서 기기 수천 대까지
// 공개 기록(Actions 로그)에는 지역·기기 주소를 남기지 않고 개수만 남김.
//
// 옵션: --dry (보내지 않고 계산만, 저장도 안 함) · --kv-file 파일 (시험용 저장소) · --mock-send (시험용 저장소에서 보낸 셈 치기)
//       --site 폴더 · --fake (시험용 가상 구독자 추가) · --hour 시 (시험용 한국 시각) · --status 파일 (점검용 숫자 저장)
import { createServer } from 'node:http';
import { readFileSync, writeFileSync, existsSync, statSync } from 'node:fs';
import { join, extname, resolve } from 'node:path';
import webpush from 'web-push';
import { chromium } from 'playwright-core';
import { okEndpoint } from './worker.js';

const args = process.argv.slice(2), opt = n => args.includes(n), val = n => { const i = args.indexOf(n); return i >= 0 ? args[i + 1] : null; };
const DRY = opt('--dry'), KVFILE = val('--kv-file'), FAKE = opt('--fake'), MOCK = opt('--mock-send') && !!KVFILE, STATUS = val('--status');
const SITE = resolve(val('--site') || new URL('../site', import.meta.url).pathname);
const SUBJECT = 'https://minsulovely1223-star.github.io/farm-weather/';
const LV = ['관심', '주의', '경계', '심각'];
const PAGE = { live: 'index.html', crop: 'crop.html' };
const CACHE_KEY = 'cache:subs', STATE_KEY = 'state:send';
const MAXKEYS = 20000;      // 한 번에 다루는 기기 수 상한
const MAXGET = 900;         // 한 번에 새로 읽는 기기 수 상한 (Cloudflare 요청 한도 5분 1,200번 안쪽). 남으면 다음 실행에
const DEADLINE = Date.now() + 7 * 60e3;   // 7분 안에 끝내고 기록 저장 (단계 시간 제한 10분)

const stat = { subs: 0, fetched: 0, cached: 0, later: 0, welcome: 0, alert: 0, again: 0, night: 0, quiet: 0, same: 0, none: 0, gone: 0, fail: 0, err: 0, late: 0, ops: { list: 0, get: 0, put: 0, del: 0 } };
const saveStatus = extra => { if (STATUS) try { writeFileSync(STATUS, JSON.stringify({ ...stat, ...extra })); } catch {} };
const pool = async (list, n, fn) => {      // n 개씩 동시에
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(n, list.length) }, async () => { while (i < list.length) await fn(list[i++]); }));
};

// ── 저장소: Cloudflare KV 또는 시험용 파일 (시험 파일의 __meta 는 KV 의 metadata 대신)
let kv;
if (KVFILE) {
  const db = existsSync(KVFILE) ? JSON.parse(readFileSync(KVFILE, 'utf8')) : {};
  const save = () => writeFileSync(KVFILE, JSON.stringify(db, null, 1));
  const meta = db.__meta || (db.__meta = {});
  kv = {
    get: async k => { stat.ops.get++; return db[k] ?? null; },
    put: async (k, v) => { stat.ops.put++; db[k] = v; save(); },
    del: async k => { stat.ops.del++; delete db[k]; delete meta[k]; save(); },
    list: async p => { stat.ops.list++; return Object.keys(db).filter(k => k.startsWith(p)).map(name => ({ name, metadata: meta[name] || null })); }
  };
} else {
  const c = await import('./cf.mjs');
  let ns;
  try { ns = await c.kvId(false); } catch (e) { console.log(`알림 저장소를 못 읽었어요: ${e.message}`); saveStatus({ fatal: '저장소 읽기 실패' }); process.exit(1); }
  if (!ns) { console.log('알림 저장소가 아직 없어요 (알림 서버 배포 전) · 건너뜀'); saveStatus({ note: '알림 저장소가 아직 없어요 (알림 서버 배포 전)' }); process.exit(0); }
  kv = {
    get: k => (stat.ops.get++, c.kvGet(ns, k)), put: (k, v) => (stat.ops.put++, c.kvPut(ns, k, v)),
    del: k => (stat.ops.del++, c.kvDel(ns, k)), list: p => (stat.ops.list++, c.kvKeys(ns, p))
  };
}

let browser, server;

async function main() {
  const vapid = await kv.get('vapid');
  if (!vapid && !DRY) { console.log('알림 열쇠가 없어요 · 건너뜀'); saveStatus({ note: '알림 열쇠가 아직 없어요 (알림 서버 배포 전)' }); return; }
  if (vapid) webpush.setVapidDetails(SUBJECT, vapid.publicKey, vapid.privateKey);

  // ── 기기 목록: 목록의 metadata.u(마지막 변경 시각)가 지난번 사본과 같으면 다시 읽지 않음
  const list = (await kv.list('s:')).slice(0, MAXKEYS);
  const c0 = await kv.get(CACHE_KEY), s0 = await kv.get(STATE_KEY);
  const oldCache = c0 && c0.v === 1 ? c0.r : {}, oldState = s0 && s0.v === 1 ? s0.s : {};
  const cache = {}, need = [];
  for (const { name: k, metadata: m } of list) {
    const c = oldCache[k];
    if (c && m && m.u != null && c.u === m.u) { cache[k] = c; stat.cached++; }
    else need.push([k, m, c]);
  }
  stat.later = Math.max(0, need.length - MAXGET);
  for (const [k, , c] of need.slice(MAXGET)) if (c) cache[k] = { u: null, rec: c.rec };   // 다음 실행에 읽을 것: 지난 사본으로 일단 처리
  await pool(need.slice(0, MAXGET), 6, async ([k, m]) => {
    const r = await kv.get(k);
    stat.fetched++;
    if (r) cache[k] = { u: m && m.u != null ? m.u : null, rec: r };
  });
  // 잘못된 기록은 지움
  const recs = [];
  for (const [k, { rec: r }] of Object.entries(cache)) {
    if (r && r.sub && okEndpoint(r.sub.endpoint) && PAGE[r.page] && Array.isArray(r.items)) recs.push([k, r]);
    else { delete cache[k]; if (!DRY) await kv.del(k); }
  }
  stat.subs = recs.length;
  if (FAKE) {
    recs.push(['fake:live', { page: 'live', sido: '충청북도', sgg: '청주시', items: ['돼지', '한우·육우', '산란계'], lv: 1, quiet: false, welcomed: true, sub: { endpoint: 'https://fcm.googleapis.com/fcm/send/fake' } }]);
    recs.push(['fake:crop', { page: 'crop', sido: '경상북도', sgg: '안동시', items: ['사과', '양파', '마늘', '배추'], lv: 1, quiet: false, welcomed: true, sub: { endpoint: 'https://fcm.googleapis.com/fcm/send/fake' } }]);
  }
  console.log(`알림 받는 기기: ${stat.subs}곳 (새로 읽음 ${stat.fetched} · 지난 사본 ${stat.cached}${stat.later ? ` · 다음에 읽을 것 ${stat.later}` : ''})`);

  const state = {};
  if (recs.length) {
    await startSite();
    await pool(recs, 8, async ([k, r]) => {
      if (Date.now() > DEADLINE) { stat.late++; if (oldState[k]) state[k] = oldState[k]; return; }   // 시간이 모자라면 다음 실행에
      const s = stateFor(k, r, oldState[k]);
      try {
        if (await handle(k, r, s) === 'gone') { delete cache[k]; return; }
      } catch (e) { stat.err++; console.log(`처리 오류: ${String(e && e.message || e).slice(0, 80)}`); }   // 한 사람 오류로 전체가 멈추지 않게
      if (!k.startsWith('fake:')) state[k] = s;
    });
  }

  // ── 한 번에 저장 (바뀐 것이 있을 때만). 해지된 기기의 기록은 여기서 빠짐
  if (!DRY) {
    const sorted = o => Object.fromEntries(Object.keys(o).sort().map(k => [k, o[k]]));   // 처리 순서와 상관없이 같은 내용이면 같은 글이 되게
    const cNew = { v: 1, r: sorted(cache) }, sNew = { v: 1, s: sorted(state) };
    if (JSON.stringify(cNew) !== JSON.stringify(c0)) await kv.put(CACHE_KEY, cNew);
    if (JSON.stringify(sNew) !== JSON.stringify(s0)) await kv.put(STATE_KEY, sNew);
  }
  console.log(`결과: 연결 확인 ${stat.welcome} · 위험 알림 ${stat.alert} · 다시 알림 ${stat.again} · 밤에 바로 보낸 심각 ${stat.night} · 밤이라 미룸 ${stat.quiet} · 이미 보냄 ${stat.same} · 위험 없음 ${stat.none} · 끊긴 기기 정리 ${stat.gone} · 실패 ${stat.fail} · 계산 오류 ${stat.err}${stat.late ? ` · 시간이 모자라 다음에 ${stat.late}` : ''}`);
  console.log(`저장소 사용: 목록 ${stat.ops.list} · 읽기 ${stat.ops.get} · 쓰기 ${stat.ops.put} · 지우기 ${stat.ops.del}`);
  if (stat.err || stat.fail) console.log(`::warning::알림 계산 오류 ${stat.err}건 · 보내기 실패 ${stat.fail}건 (다른 사람 알림은 정상 처리)`);
  saveStatus();
}

// ── 기기별 보낸 기록 (state:send). c: 등록 시각(해지 후 다시 켜면 바뀜) · g: 지역·품목·단계 · w: 연결 확인 알림 보냄 · sent: 보낸 위험
function sig(r) { return [r.sido, r.sgg, r.lv, r.items.join('|')].join('#'); }
function stateFor(k, r, old) {
  const c = r.created || 0;
  let s = old && old.c === c ? { ...old } : null;
  if (!s) s = { c, g: sig(r), w: !!r.welcomed, sent: r.sent || null };   // 처음 보거나 다시 등록함 (예전 방식 기록이면 그대로 옮겨 옴)
  if (s.g !== sig(r)) { s.g = sig(r); s.sent = null; }                   // 지역·품목·단계가 바뀌면 보낸 위험 기록은 새로
  return s;
}

// ── 사이트를 이 컴퓨터 안에서만 열기
let ctx;
async function startSite() {
  const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
  server = createServer((req, res) => {
    const p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    const f = join(SITE, p.endsWith('/') ? p + 'index.html' : p);
    if (!f.startsWith(SITE) || !existsSync(f) || !statSync(f).isFile()) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { 'Content-Type': MIME[extname(f)] || 'application/octet-stream' }); res.end(readFileSync(f));
  });
  await new Promise(r => server.listen(0, '127.0.0.1', r));
  const exe = process.env.CHROME_PATH;
  browser = await chromium.launch(exe ? { executablePath: exe } : { channel: 'chrome' });
  ctx = await browser.newContext({ timezoneId: 'Asia/Seoul' });
  await ctx.route(/^https?:\/\/(?!127\.0\.0\.1)/, r => r.abort());   // 바깥 주소(글꼴 등)는 열지 않음
}
const pages = {};
function pageFor(p) {
  return pages[p] || (pages[p] = (async () => {
    const pg = await ctx.newPage();
    await pg.goto(`http://127.0.0.1:${server.address().port}/${PAGE[p]}`, { waitUntil: 'load' });
    await pg.waitForFunction(() => window.FW_NTF && document.readyState === 'complete', null, { timeout: 30000 });
    await pg.waitForTimeout(1500);
    const st = await pg.evaluate(() => { const d = window.FW_NTF.data(); return d ? d.updatedText || d.updated || 'ok' : null; });
    if (!st && !DRY) throw new Error('예보 파일(data/meta.json)을 못 읽었어요 · 예시 날씨로는 알림을 보내지 않음');
    console.log(`${PAGE[p]} 예보: ${st || '없음(시험: 예시 날씨)'}`);
    return pg;
  })());
}
// 위험 계산은 화면 하나에서 차례로 (같은 지역·품목·단계는 한 번만 계산)
const riskMemo = new Map();
let lock = Promise.resolve();
function risks(r) {
  const key = [r.page, r.sido, r.sgg, r.lv, r.items.join('|')].join('#');
  if (!riskMemo.has(key)) {
    const run = lock.then(async () => {
      const pg = await pageFor(r.page);
      // 한 지역 파일이 없거나 계산이 틀어져도 다른 사람 알림은 계속 보내도록 오류를 여기서 막음
      return pg.evaluate(async ({ sido, sgg, items, lv }) => {
        const list = REGIONS[sido], g = list && list.find(x => x[0] === sgg);
        if (!g) return { err: 'region' };
        const N = window.FW_NTF, days = await N.days(sido, g, N.today(), 7);
        if (!days || !days.length) return { err: 'days' };
        return { out: N.score(days, lv, items, sido).sort((a, b) => b.t - a.t) };
      }, { sido: r.sido, sgg: r.sgg, items: r.items, lv: r.lv }).catch(() => ({ err: 'calc' }));
    });
    lock = run.catch(() => {});
    riskMemo.set(key, run);
  }
  return riskMemo.get(key);
}

// ── 보내기
let kstHour = new Date(Date.now() + 9 * 3600e3).getUTCHours();
let night = kstHour >= 22 || kstHour < 7;
// 시험용: --hour 9 처럼 한국 시각을 정해 돌리기
if (val('--hour') && (KVFILE || DRY)) { kstHour = +val('--hour'); night = kstHour >= 22 || kstHour < 7; }
const link = r => `${r.page === 'crop' ? 'crop.html' : 'index.html'}?sido=${encodeURIComponent(r.sido)}&sgg=${encodeURIComponent(r.sgg)}&tab=farm`;
const nm = x => x.k ? `${x.n} ${x.why}` : x.n;                  // 하우스는 눈·바람을 따로 알리므로 재해 이름까지 (k: snow·wind)
const ek = x => x.k ? `${x.n}·${x.k}` : x.n;                     // 보낸 기록의 이름
// 이어지는 날은 처음~끝으로 (sp), 가장 심한 날은 첫날보다 심해질 때만 (pk), 떨어져 있는 날은 수만 (ex). when은 보낸 기록의 기준일이라 글에는 안 씀
const span = x => x.sp || x.when;
const line = x => `${span(x)} ${x.why} 위험${x.pk ? ` · 가장 심한 날 ${x.pk}` : ''}${x.ex ? ` · 그 밖에 ${x.ex}일 더` : ''}`;
const kday = t => t ? new Date(t + 9 * 3600e3).toISOString().slice(0, 10) : '';

async function push(k, r, msg) {
  // 공개 기록에는 실제 구독자의 지역을 남기지 않음 (가상 구독자·시험 파일만 내용 표시)
  if (DRY || MOCK) { console.log(k.startsWith('fake:') || KVFILE ? `[시험] ${msg.title} | ${msg.body.replace(/\n/g, ' / ')}` : '[시험] 알림 1건'); return true; }
  try {
    await webpush.sendNotification(r.sub, JSON.stringify(msg), { TTL: 12 * 3600, urgency: 'high', topic: r.page === 'crop' ? 'crop' : 'live', timeout: 15000 });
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
function events(sent, out) {
  const old = (sent && sent.ev) || {}, lvOld = (sent && sent.lv) || {}, ev = {}, fresh = [];
  for (const [n, e] of Object.entries(old)) if (e && e.d != null && e.d >= today - 1) ev[n] = e;   // 지난 사건은 지움
  for (const x of out) if (x.k && ev[x.n]) { ev[ek(x)] = ev[x.n]; delete ev[x.n]; }   // 하우스를 하나로 보내던 때의 기록 → 더 큰 위험(앞에 있는 것)으로 이어 씀
  const was = { ...ev };
  for (const x of out) {
    const d = evDay(x.when), k = ek(x), p = ev[k];
    if (p && d != null && Math.abs(d - p.d) <= 2) {           // 같은 사건
      if (x.l > p.l) fresh.push(x);
      ev[k] = { d, l: Math.max(p.l, x.l) };
    } else if (!p && !(sent && sent.ev) && (lvOld[k] ?? -1) >= x.l) {   // 예전 방식 기록: 같은 단계면 이미 보낸 것으로
      ev[k] = { d, l: x.l };
    } else { fresh.push(x); ev[k] = { d, l: x.l }; }
  }
  return { fresh, ev, was };
}

async function handle(k, r, s) {
  const res = await risks(r);
  if (res.err === 'region') {                               // 없어진 지역: 기록을 지움 (다시 켜면 새로 등록됨)
    if (!DRY && !k.startsWith('fake:')) await kv.del(k);
    stat.err++; return 'gone';
  }
  if (!s.w && !(r.quiet && night)) {
    const ok = await push(k, r, { title: '🔔 알림 연결 완료', body: `${r.sgg} ${r.items.includes('전체') ? (r.page === 'crop' ? '전체 품목' : '전체 가축') : r.items.slice(0, 3).join(', ') + (r.items.length > 3 ? ' 등' : '')} · ${LV[r.lv]} 이상이면 알려 드려요.`, url: link(r), tag: 'ntf-on' });
    if (ok === null) return 'gone';
    if (ok) { s.w = true; stat.welcome++; }          // 아래에서 실패해도 이 기록은 저장됨 (환영 알림 반복 방지)
  }
  if (res.err) { stat.err++; return; }
  const { fresh, ev, was } = events(s.sent, res.out);
  // 알림 간격: once(새 위험만) · day(위험이 이어지면 매일 아침 1번) · 3h(이어지는 동안 확인할 때마다, 2시간 반 이상 간격)
  const freq = r.freq || 'once', last = (s.sent && s.sent.at) || 0;
  const again = !fresh.length && res.out.length > 0 && (
    (freq === '3h' && Date.now() - last >= 2.5 * 3600e3) ||
    (freq === 'day' && kstHour >= 7 && kday(last) !== kday(Date.now())));
  let due = fresh.length ? fresh : again ? res.out : [];
  if (!res.out.length) stat.none++;
  if (due.length) {
    if (r.quiet && night) {                           // 밤에는 보내지 않고 아침에 보냄 (urg: 새로 켜지거나 높아진 심각만 바로)
      const sv = r.urg ? fresh.filter(x => x.l === 3) : [];
      if (!sv.length) { stat.quiet++; return; }
      for (const x of fresh) if (x.l !== 3) { const k0 = ek(x); if (was[k0]) ev[k0] = was[k0]; else delete ev[k0]; }   // 안 보낸 것은 보낸 기록에서 빼 아침에 보냄
      due = sv; stat.night++;
    }
    const f = due[0], more = due.slice(1, 3).map(x => `${nm(x)} ${LV[x.l]} ${span(x)}`).join(' · '), etc = new Set(due.map(x => x.n)).size - 1;
    const ok = await push(k, r, {
      title: `⚠️ ${r.sgg} ${f.n}${etc > 0 ? ` 외 ${etc}` : ''} · ${LV[f.l]}`,
      body: (again ? '계속 · ' : '') + line(f) + (more ? `\n${more}` : ''), url: link(r), tag: `risk-${r.page}`
    });
    if (ok === null) return 'gone';
    if (!ok) return;
    if (again) stat.again++; else stat.alert++;
    s.sent = { ev, at: Date.now() };
  } else {
    if (res.out.length) stat.same++;
    s.sent = { ev, at: last || null };
  }
}

// ── 실행 (위의 설정·함수가 모두 준비된 뒤)
try {
  await main();
} catch (e) {
  console.log(`알림 보내기 중단: ${String(e && e.message || e).slice(0, 120)}`);
  saveStatus({ fatal: String(e && e.message || e).slice(0, 120) });
  process.exitCode = 1;
} finally {
  if (browser) await browser.close().catch(() => {});
  if (server) server.close();
}
