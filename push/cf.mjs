// Cloudflare API 도우미 (토큰은 GitHub 비밀값 CLOUDFLARE_API_TOKEN 에서만 읽음, 화면에 찍지 않음)
const API = 'https://api.cloudflare.com/client/v4';
export const WORKER = 'farm-weather-alert';
export const KV_TITLE = 'farm-weather-subs';

const token = () => {
  const t = process.env.CLOUDFLARE_API_TOKEN;
  if (!t) throw new Error('CLOUDFLARE_API_TOKEN 비밀값이 없어요');
  return t;
};

const wait = ms => new Promise(r => setTimeout(r, ms));
export async function cf(path, { method = 'GET', body, raw = false, ok404 = false, type } = {}) {
  const headers = { Authorization: `Bearer ${token()}` };
  if (body !== undefined) headers['Content-Type'] = type || 'application/json';
  const init = { method, headers, body: body === undefined ? undefined : (typeof body === 'string' ? body : JSON.stringify(body)) };
  // 요청이 많아 잠시 막히거나(429) Cloudflare 가 잠깐 응답하지 않으면 조금 쉬었다가 다시 (읽기·쓰기·지우기만. 같은 요청을 다시 해도 결과가 같은 것)
  const again = method !== 'POST';
  let res;
  for (let i = 0; ; i++) {
    try { res = await fetch(API + path, init); } catch (e) { if (!again || i >= 3) throw e; await wait(2000 * (i + 1)); continue; }
    if (again && i < 3 && (res.status === 429 || res.status >= 500)) { await wait(res.status === 429 ? 20000 * (i + 1) : 3000 * (i + 1)); continue; }
    break;
  }
  if (ok404 && res.status === 404) return null;
  if (raw) {
    if (!res.ok) throw new Error(`${method} ${path.replace(/accounts\/[^/]+/, 'accounts/…')} → ${res.status}`);
    return res.text();
  }
  const j = await res.json().catch(() => ({}));
  if (!res.ok || j.success === false) {
    const e = new Error(`${method} ${path.replace(/accounts\/[^/]+/, 'accounts/…')} → ${res.status} ${(j.errors || []).map(x => `${x.code} ${x.message}`).join('; ')}`);
    e.status = res.status; e.codes = (j.errors || []).map(x => x.code);
    throw e;
  }
  return j;
}

let ACC = null;
export async function accountId() {
  if (ACC) return ACC;
  if (process.env.CLOUDFLARE_ACCOUNT_ID) return (ACC = process.env.CLOUDFLARE_ACCOUNT_ID.trim());
  const j = await cf('/accounts?per_page=50');
  if (!j.result.length) throw new Error('토큰으로 볼 수 있는 Cloudflare 계정이 없어요');
  return (ACC = j.result[0].id);
}

export async function kvId(create = false) {
  const a = await accountId();
  const j = await cf(`/accounts/${a}/storage/kv/namespaces?per_page=100`);
  const f = j.result.find(x => x.title === KV_TITLE);
  if (f) return f.id;
  if (!create) return null;
  return (await cf(`/accounts/${a}/storage/kv/namespaces`, { method: 'POST', body: { title: KV_TITLE } })).result.id;
}

const kvPath = async (ns, key) => `/accounts/${await accountId()}/storage/kv/namespaces/${ns}/values/${encodeURIComponent(key)}`;
export async function kvGet(ns, key) {
  const t = await cf(await kvPath(ns, key), { raw: true, ok404: true });
  if (t == null) return null;
  try { return JSON.parse(t); } catch { return null; }
}
export const kvPut = async (ns, key, val) => cf(await kvPath(ns, key), { method: 'PUT', body: JSON.stringify(val), type: 'text/plain' });
export const kvDel = async (ns, key) => cf(await kvPath(ns, key), { method: 'DELETE', ok404: true });
// 열쇠 목록: [{ name, metadata }] (metadata: 알림 서버가 저장할 때 붙인 { u: 마지막 변경 시각 } → 바뀐 것만 다시 읽음)
export async function kvKeys(ns, prefix) {
  const a = await accountId(), out = [];
  let cursor = '';
  do {
    const j = await cf(`/accounts/${a}/storage/kv/namespaces/${ns}/keys?limit=1000&prefix=${encodeURIComponent(prefix)}${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`);
    out.push(...j.result.map(x => ({ name: x.name, metadata: x.metadata || null })));
    cursor = (j.result_info && j.result_info.cursor) || '';
  } while (cursor);
  return out;
}

// workers.dev 주소 이름 (없으면 만들기)
export async function subdomain(create = false) {
  const a = await accountId();
  try {
    const j = await cf(`/accounts/${a}/workers/subdomain`);
    if (j.result && j.result.subdomain) return j.result.subdomain;
  } catch (e) { if (!create) return null; }
  if (!create) return null;
  const rnd = () => Math.random().toString(36).slice(2, 7);
  for (const name of ['farmweather', 'farm-weather', `farmweather-${rnd()}`, `farm-weather-${rnd()}`]) {
    try {
      const j = await cf(`/accounts/${a}/workers/subdomain`, { method: 'PUT', body: { subdomain: name } });
      return j.result.subdomain || name;
    } catch (e) { console.log(`주소 이름 ${name} 사용 불가: ${e.message}`); }
  }
  throw new Error('workers.dev 주소 이름을 만들지 못했어요');
}

export async function workerExists() {
  const a = await accountId();
  const j = await cf(`/accounts/${a}/workers/scripts`);
  return (j.result || []).some(x => x.id === WORKER);
}
