// 알림 서버 준비
//   node setup.mjs prepare : workers.dev 주소·저장소(KV)·알림 열쇠(VAPID)를 없으면 만들고 wrangler.toml 작성 (배포 전에)
//                            옵션: --no-limit (요청 제한 빼기) · --no-count (이용자 수 빼기)
//   node setup.mjs site    : 알림 서버가 준비됐으면 site/push.json (서버 주소 + 공개 열쇠) 작성 (사이트 만들 때)
// 비밀 열쇠(VAPID 개인키)는 Cloudflare 저장소에만 두고, 화면·파일·저장소(GitHub)에는 남기지 않음.
import { writeFileSync } from 'node:fs';
import webpush from 'web-push';
import { accountId, kvId, kvGet, kvPut, subdomain, workerExists, WORKER } from './cf.mjs';

const mode = process.argv[2];
const here = new URL('.', import.meta.url).pathname;

if (mode === 'prepare') {
  const a = await accountId();
  const sd = await subdomain(true);
  const ns = await kvId(true);
  if (!(await kvGet(ns, 'vapid'))) {
    const k = webpush.generateVAPIDKeys();
    await kvPut(ns, 'vapid', { publicKey: k.publicKey, privateKey: k.privateKey, created: Date.now() });
    console.log('알림 열쇠를 새로 만들었어요');
  }
  writeFileSync(here + 'wrangler.toml', [
    `name = "${WORKER}"`, 'main = "worker.js"', 'compatibility_date = "2025-06-01"', 'workers_dev = true', 'preview_urls = false',
    `account_id = "${a}"`, '', '[[kv_namespaces]]', 'binding = "SUBS"', `id = "${ns}"`, '',
    // 너무 잦은 요청 막기 (같은 곳에서 1분에 20번). 이 기능이 안 되는 계정이면 --no-limit 으로 빼고 배포
    ...(process.argv.includes('--no-limit') ? [] : ['[[ratelimits]]', 'name = "LIMIT"', 'namespace_id = "1001"', 'simple = { limit = 20, period = 60 }', '']),
    // 이용자 수 저장소 (Durable Object, SQLite · 무료 요금제 가능). 이 기능이 안 되는 계정이면 --no-count 로 빼고 배포 (화면은 숫자를 숨김)
    ...(process.argv.includes('--no-count') ? [] : ['[[durable_objects.bindings]]', 'name = "VISITS"', 'class_name = "Visits"', '',
      '[[migrations]]', 'tag = "v1"', 'new_sqlite_classes = ["Visits"]', ''])
  ].join('\n'));
  console.log(`준비 완료: https://${WORKER}.${sd}.workers.dev`);
} else if (mode === 'site') {
  const out = process.argv[3] || here + '../site/push.json';
  const ns = await kvId(false), sd = await subdomain(false);
  const v = ns && (await kvGet(ns, 'vapid'));
  const w = sd && v ? await workerExists() : false;
  if (!sd || !v || !w) {
    console.log(`알림 서버가 아직 준비되지 않아 push.json 을 만들지 않았어요 (주소 이름 ${sd ? '있음' : '없음'} · 알림 열쇠 ${v ? '있음' : '없음'} · 서버 ${w ? '있음' : '없음'})`);
    process.exit(0);
  }
  writeFileSync(out, JSON.stringify({ url: `https://${WORKER}.${sd}.workers.dev`, key: v.publicKey }));
  console.log(`push.json 작성: https://${WORKER}.${sd}.workers.dev`);
} else {
  console.log('사용법: node setup.mjs prepare|site'); process.exit(1);
}
