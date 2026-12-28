#!/usr/bin/env node
// 피해 기록으로 신호등 기준값 맞춰 보기 (5번). 화면(site/crop.html)과 똑같은 점수 계산을 씀.
//
// 쓰는 법:
//   node ops/calibrate.mjs 피해기록.csv [--obs 관측폴더] [--map obs-map.json] [--out 결과.md]
//   · 피해기록.csv: ops/damage_template.csv 와 같은 칸 (날짜, 시도, 시군구, 품목, 재해)
//     재해: 저온 / 폭염 / 호우 / 강풍 / 대설 / 가뭄 (서리·동상해는 저온, 일소는 폭염, 태풍은 강풍으로 써도 됨)
//   · 관측: 지정 안 하면 공개 사이트(OBS_URL, 기본 https://minsulovely1223-star.github.io/farm-weather/data)에서
//     지역별 가까운 관측소의 일자료를 받아 씀. 개인 정보는 받지도 보내지도 않음.
//
// 결과 (화면에 표 + --out 파일):
//   1) 피해 날마다 그날(앞뒤 1일 포함) 신호가 몇 점이었나 → 지금 기준으로 몇 건을 미리 알렸을지(맞힘)
//   2) 같은 품목·지역·재해에서 피해 기록이 없는데 경계 이상이 켜진 날 수(헛경보 후보, 해마다)
//   3) 기준값을 −2℃ ~ +2℃ 옮기면 1)·2)가 어떻게 바뀌나 (저온·폭염만) → 어느 쪽으로 옮길지 판단 자료
// 주의: 피해 기록이 수십 건은 있어야 믿을 만해요. 몇 건으로 기준을 바꾸지 마세요.
//       관측소는 시·군청 부근 한 곳이라 골짜기·하우스 안과 다를 수 있어요.
import { readFileSync, writeFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import { loadCropCalc, prep } from './crop_calc.mjs';

const args = process.argv.slice(2), opt = k => { const i = args.indexOf(k); return i >= 0 ? args[i + 1] : null; };
const csvPath = args.find(a => !a.startsWith('--') && !['--obs', '--map', '--out'].includes(args[args.indexOf(a) - 1]));
if (!csvPath) { console.error('사용법: node ops/calibrate.mjs 피해기록.csv [--obs 관측폴더] [--map obs-map.json] [--out 결과.md]'); process.exit(2); }
const OBS_URL = (process.env.OBS_URL || 'https://minsulovely1223-star.github.io/farm-weather/data').replace(/\/$/, '');
const obsDir = opt('--obs'), mapPath = opt('--map'), outPath = opt('--out');
const C = loadCropCalc();
const HZ = { 저온: 'low', 서리: 'low', 동상해: 'low', 냉해: 'low', 동해: 'low', 폭염: 'heat', 일소: 'heat', 고온: 'heat', 호우: 'rain', 집중호우: 'rain', 침수: 'rain',
  강풍: 'wind', 태풍: 'wind', 대설: 'snow', 가뭄: 'dry' };
const HN = { low: '저온', heat: '폭염', rain: '호우', wind: '강풍', snow: '대설', dry: '가뭄' };

// CSV 읽기 (머리줄: 날짜,시도,시군구,품목,재해 · '#' 로 시작하는 줄은 설명)
const rows = readFileSync(csvPath, 'utf8').replace(/^\uFEFF/, '').split(/\r?\n/).filter(l => l.trim() && !l.startsWith('#'));
const head = rows.shift().split(',').map(s => s.trim());
const col = n => { const i = head.indexOf(n); if (i < 0) throw new Error(`CSV 머리줄에 '${n}' 칸이 없어요 (필요: 날짜,시도,시군구,품목,재해)`); return i; };
const [iD, iS, iG, iC, iH] = ['날짜', '시도', '시군구', '품목', '재해'].map(col);
const recs = [], skipped = [];
for (const [n, l] of rows.entries()) {
  const f = l.split(',').map(s => s.trim()), date = f[iD].replace(/[^0-9]/g, ''), hz = HZ[f[iH]], crop = C.CR.find(c => c.n === f[iC]);
  if (date.length !== 8 || !hz || !crop) { skipped.push(`${n + 2}줄 (${!crop ? '품목 이름' : !hz ? '재해 이름' : '날짜'} 확인)`); continue; }
  recs.push({ date, sido: f[iS], sgg: f[iG], crop, hz });
}
if (!recs.length) { console.error('쓸 수 있는 피해 기록이 없어요.', skipped.join(', ')); process.exit(1); }

const getJson = async rel => {
  if (obsDir) { const p = path.join(obsDir, rel); return existsSync(p) ? JSON.parse(readFileSync(p, 'utf8')) : null; }
  const r = await fetch(`${OBS_URL}/${rel.split('/').map(encodeURIComponent).join('/')}`); return r.ok ? r.json() : null;
};
const map = mapPath ? JSON.parse(readFileSync(mapPath, 'utf8')) : await getJson('obs-map.json');
if (!map) throw new Error('관측소 목록(obs-map.json)을 못 읽었어요');
const memo = new Map();
async function series(sid) {  // 관측소 일자료 전체 (연도 파일 이어 붙이고 적산온도 붙임)
  if (!memo.has(sid)) {
    const meta = await getJson(`obs/${sid}/meta.json`), years = meta?.years || [];
    const days = [];
    for (const y of years) { const j = await getJson(`obs/${sid}/${y}.json`); if (j) days.push(...j.days); }
    days.sort((a, b) => a.date < b.date ? -1 : 1);
    memo.set(sid, C.addGdd(prep(days)));
  }
  return memo.get(sid);
}
// 한 품목의 날짜별 점수 (shift: 저온·폭염 기준을 몇 ℃ 옮기나, + 는 더 따뜻한 쪽 = 더 자주 켜짐)
function scores(crop, days, shift) {
  const c = shift ? { ...crop, low: crop.low.map(r => [r[0], r[1].map(x => x + shift), r[2]]), heat: [crop.heat[0], crop.heat[1].map(x => x - shift)] } : crop;
  return C.scoreCrop(c, days);
}

const groups = new Map();  // 품목·지역·재해별
for (const r of recs) { const k = `${r.crop.n}|${r.sido}|${r.sgg}|${r.hz}`; if (!groups.has(k)) groups.set(k, []); groups.get(k).push(r); }
const SHIFTS = [-2, -1, 0, 1, 2], out = [], detail = [];
let hitAll = 0, nAll = 0;
const sumBy = Object.fromEntries(SHIFTS.map(s => [s, { hit: 0, n: 0, fa: 0 }]));  // 저온·폭염 기록만 모음
for (const [k, list] of groups) {
  const [cn, sido, sgg, hz] = k.split('|'), st = map[`${sido}|${sgg}`];
  if (!st) { skipped.push(`${sido} ${sgg} (지역 이름 확인)`); continue; }
  const days = await series(st.id);
  if (!days.length) { skipped.push(`${sido} ${sgg} (관측 자료 없음)`); continue; }
  const idx = new Map(days.map((d, i) => [d.date, i])), dmg = new Set();
  for (const r of list) for (let o = -1; o <= 1; o++) { const i = idx.get(r.date); if (i != null && days[i + o]) dmg.add(i + o); }
  const years = new Set(days.map(d => d.date.slice(0, 4))).size;
  for (const sh of SHIFTS) {
    if (sh && !(hz === 'low' || hz === 'heat')) continue;
    const sc = scores(list[0].crop, list[0].crop.house ? days.map(d => ({ ...d, rk: `${sido}|${sgg}` })) : days, sh);   // 하우스는 시군별 기준이 있어 지역을 붙임
    let hit = 0, n = 0;
    for (const r of list) {
      const i = idx.get(r.date); if (i == null) continue; n++;
      const best = Math.max(...[-1, 0, 1].map(o => sc[i + o]?.s[hz] ?? 0));
      if (best >= 50) hit++;
      if (sh === 0) detail.push(`| ${r.date.slice(0, 4)}-${r.date.slice(4, 6)}-${r.date.slice(6)} | ${sido} ${sgg} | ${cn} | ${HN[hz]} | ${Math.round(best)}점 ${best >= 75 ? '심각' : best >= 50 ? '경계' : best >= 25 ? '주의' : '관심'} | ${st.name} |`);
    }
    const fa = sc.filter((e, i) => e.s[hz] >= 50 && !dmg.has(i)).length;
    if (hz === 'low' || hz === 'heat') Object.assign(sumBy[sh], { hit: sumBy[sh].hit + hit, n: sumBy[sh].n + n, fa: sumBy[sh].fa + fa / years });
    if (sh === 0) { hitAll += hit; nAll += n; out.push(`| ${cn} | ${sido} ${sgg} | ${HN[hz]} | ${hit}/${n}건 | ${(fa / years).toFixed(1)}일 |`); }
  }
}
const md = ['# 피해 기록으로 본 신호등 기준값', '', `피해 기록 ${recs.length}건 · 계산: site/crop.html 과 같은 점수 · 관측: 가까운 기상청 관측소(ASOS) 일자료`, '',
  `**지금 기준으로 피해 날(앞뒤 1일 포함)에 경계 이상을 켠 비율: ${hitAll}/${nAll}건**`, '',
  '## 품목·지역·재해별', '', '| 품목 | 지역 | 재해 | 미리 알림(경계 이상) | 피해 기록 없이 경계 이상(해마다) |', '|---|---|---|---|---|', ...out, '',
  '## 기준을 옮기면 (저온·폭염 기록만)', '', '+는 기준을 따뜻한 쪽으로 옮김 = 신호가 더 자주 켜짐', '', '| 옮김 | 미리 알림 | 피해 없이 켜진 날(해마다, 합계) |', '|---|---|---|',
  ...SHIFTS.filter(s => sumBy[s].n).map(s => `| ${s > 0 ? '+' : ''}${s}℃ | ${sumBy[s].hit}/${sumBy[s].n}건 | ${sumBy[s].fa.toFixed(1)}일 |`), '',
  '## 피해 날마다', '', '| 날짜 | 지역 | 품목 | 재해 | 그날 신호(앞뒤 1일 중 최고) | 관측소 |', '|---|---|---|---|---|---|', ...detail, '',
  skipped.length ? `못 쓴 줄: ${skipped.join(', ')}` : '', '',
  '읽는 법: 미리 알림이 낮으면 기준이 너무 엄격(놓침), 피해 없이 켜진 날이 많으면 너무 느슨(헛경보)한 거예요. ',
  '기록이 수십 건 넘게 쌓였을 때 표를 보고 site/crop.html 의 품목 기준값을 사람이 고치세요. 몇 건으로는 바꾸지 마세요.'];
const text = md.join('\n');
if (outPath) writeFileSync(outPath, text + '\n');
console.log(text);
