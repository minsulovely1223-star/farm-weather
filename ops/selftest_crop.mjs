// 농작물 점수 계산 자체 시험: node ops/selftest_crop.mjs (화면 코드를 그대로 읽어 돌림)
import { loadCropCalc } from './crop_calc.mjs';
const C = loadCropCalc(), apple = C.CR.find(x => x.n === '사과');
const day = o => Object.assign({ date: '20270410', m: 4, dd: 10, tx: 15, tn: -1, thiMax: 60, rain: 0, rainMaxH: 0, snow: 0, wind: 2, src: 'fcst', ptype: '', pop: 0, sky: 1 }, o);
const one = (c, o) => C.scoreCrop(c, [day(o)])[0];
let bad = 0;
const t = (name, got, want) => { const ok = JSON.stringify(got) === JSON.stringify(want); console.log(ok ? 'OK  ' : 'FAIL', name, ok ? '' : `→ ${JSON.stringify(got)} (기대 ${JSON.stringify(want)})`); if (!ok) bad++; };
// 예전과 같아야 하는 것 (적산온도 정보 없으면 달력 기준)
t('적산온도 없으면 4월 −1℃ = 67점', one(apple, {}).s.low, 67);
t('8월 비 140mm·바람 13m/s = 종합 76점', one(apple, { date: '20270810', m: 8, tx: 27, tn: 22, rain: 140, rainMaxH: 20, wind: 13, ptype: '비' }).total, 76);
// 1번: 적산온도로 꽃 필 무렵 어림
t('싹 트기 전(적산 100): 서리 0점', one(apple, { gdd: 100 }).s.low, 0);
t('싹 트기 전 단계 이름', one(apple, { gdd: 100 }).stage, '싹 트기 전');
const mid = one(apple, { gdd: 180, tn: 0 }).s.low;
t('꽃 피기 전(적산 180) 0℃: 개화기(50점)보다 낮음', mid > 0 && mid < 50, true);
t('꽃 필 무렵(적산 230) −1℃ = 67점', one(apple, { gdd: 230 }).s.low, 67);
t('적산온도로 어림했다는 표시', one(apple, { gdd: 230 }).est, true);
// 2번: 맑고 바람 약한 새벽
t('맑은 새벽 −1℃ → −2℃로 계산 = 83점', one(apple, { gdd: 230, calm: 1 }).s.low, 83);
t('맑은 새벽 표시', one(apple, { gdd: 230, calm: 1 }).frost, true);
t('1월 동해엔 맑은 새벽 보정 안 함', one(apple, { date: '20270115', m: 1, tn: -21, calm: 1 }).frost, false);
// 관측 일자료 적산온도
const d = C.addGdd([{ date: '20270131', tx: 20, tn: 10 }, { date: '20270201', tx: 20, tn: 10 }, { date: '20270202', tx: 2, tn: -4 }]);
t('1월은 더하지 않음, 2/1부터 평균−5℃', d.map(x => x.gdd), [0, 10, 10]);
t('1월 1일 전부터 이어지지 않는 자료는 적산온도 없음', C.addGdd([{ date: '20270301', tx: 20, tn: 10 }])[0].gdd, undefined);
// 예보: 어제까지 관측 적산 + 예보 기온
const f = C.fcGdd({ acc: { to: '20270409', g: 200 }, days: [{ date: '20270410', tx: 20, tn: 10 }, { date: '20270411', tx: 16, tn: 4 }] });
t('예보 적산온도 이어 가기', f.map(x => x.gdd), [210, 215]);
// 관측이 며칠 비었을 때: 달력 기준으로 바뀌지 않고 이어 감 (3월 초 사과에 없는 서리 위험이 켜지던 문제)
const gap = C.fcGdd({ acc: { to: '20270305', g: 30 }, days: [{ date: '20270310', tx: 12, tn: 2 }, { date: '20270311', tx: 12, tn: 2 }] });
t('관측 4일 공백: 하루 평균 2씩 더해 이어 가기', gap.map(x => x.gdd), [40, 42]);
t('관측 4일 공백 뒤 3월 초 −4℃: 싹 트기 전이라 저온 0점', one(apple, { date: '20270310', m: 3, dd: 10, tn: -4, gdd: gap[0].gdd }).s.low, 0);
t('1월 공백은 더하지 않음', C.fcGdd({ acc: { to: '20270128', g: 0 }, days: [{ date: '20270203', tx: 12, tn: 2 }] })[0].gdd, 6);
t('한 달 넘게 비면 어림하지 않음', C.fcGdd({ acc: { to: '20270201', g: 5 }, days: [{ date: '20270310', tx: 12, tn: 2 }] })[0].gdd, undefined);
t('acc 없으면 그대로', C.fcGdd({ days: [{ date: '20270410' }] })[0].gdd, undefined);
// 하우스 시설물 (단동·연동)
const HK = '충청북도|청주시', H = C.CR.filter(x => x.house), hd = a => a.map((o, i) => day({ date: `202701${10 + i}`, m: 1, dd: 10 + i, tx: -1, tn: -8, rk: HK, ...o }));
const roof = (c, a) => C.scoreCrop(c, hd(a)).map(e => e.gh && e.gh.roof);
t('하우스 품목은 단동·연동 둘', H.map(x => x.n), ['단동하우스', '연동하우스']);
t('청주시 버티는 힘: 내재해형 34cm·28m/s, 일반 23cm·23m/s', [C.ghCap(1, HK), C.ghCap(0, HK)], [[34, 28], [23, 23]]);
t('눈 23cm면 일반 하우스는 심각 100점', C.scoreCrop(H[0], hd([{ snow: 23, wind: 1 }]))[0].total, 100);
t('눈·바람 예보가 없는 날은 자료 없음', C.scoreCrop(H[0], hd([{ src: 'mid', snow: null, wind: null }]))[0].na, 1);
t('하우스를 안 고르면 시설작물 점수는 그대로', C.ghLink(C.CR.filter(x => !x.house), hd([{ snow: 20 }])), null);
const sj = { sn: [['20270108', -1, 0, 20], ['20270109', -1, 0, 0]], days: hd([{ snow: 5, wind: 1 }, { snow: 0, wind: 1 }]) };
t('어제까지 쌓인 눈: 연동은 남은 눈까지, 단동은 어제·오늘 눈만', H.map(c => C.scoreCrop(c, C.snowPre(sj, sj.days))[0].gh.roof), [5, 21.2]);
t('전에 온 눈이 없으면 그대로', C.snowPre({ days: sj.days }, sj.days), sj.days);
t('시작일을 뒤로 골라도 그 전 예보의 눈을 이어 감', C.scoreCrop(H[1], C.snowPre({ days: hd([{ snow: 10 }, { snow: 0 }]) }, hd([{ snow: 10 }, { snow: 0 }]).slice(1)))[0].gh.roof, 9);
// 가뭄: 예보 첫날 전부터 이어진 마른 날 (지역 파일의 dr)
const AP = (m, n, o = {}) => Array.from({ length: n }, (_, i) => day({ date: `2027${String(m).padStart(2, '0')}${10 + i}`, m, dd: 10 + i, tx: 20, tn: 10, ...o }));
const dryOf = (j, days = j.days) => C.scoreCrop(apple, C.snowPre(j, days)).map(e => [e.dry, e.s.dry]);
t('dr 없으면 예전과 똑같음', JSON.stringify(C.scoreCrop(apple, AP(5, 7))) === JSON.stringify(C.scoreCrop(apple, C.snowPre({ days: AP(5, 7) }, AP(5, 7)))), true);
t('앞서 13일 가물었으면 첫날이 14일째 = 주의', dryOf({ dr: 13, days: AP(5, 7) })[0], [14, 25]);
t('앞서 29일이면 첫날이 30일째 = 심각', dryOf({ dr: 29, days: AP(5, 7) })[0], [30, 75]);
t('이어서 세어도 점수가 예전보다 낮아지지 않음', [1, 5, 9, 13, 20, 40].every(dr => dryOf({ dr, days: AP(5, 7) }).every((x, i) => x[1] >= C.scoreCrop(apple, AP(5, 7))[i].s.dry)), true);
{ const w = AP(5, 5); w[2] = { ...w[2], rain: 12 }; t('비가 오면 다시 처음부터', dryOf({ dr: 20, days: w }).map(x => x[0]), [21, 22, 0, 1, 2]);
  t('시작일을 뒤로 골라도 이어서 셈', dryOf({ dr: 20, days: AP(5, 5) }, AP(5, 5).slice(2))[0][0], 23); t('시작일 전에 비가 왔으면 그 뒤부터', dryOf({ dr: 20, days: w }, w.slice(4))[0][0], 2); }
// 글피: 등급의 가장 작은 값으로 계산 · 눈을 재지 않는 관측소(눈 없음)도 멈추지 않음
t('9m/s 이상 등급: 사과 강풍 주의부터', one(apple, { date: '20270810', m: 8, tx: 27, tn: 22, wind: 9, q: { r: 0, s: 0, w: 3 } }).s.wind >= 25, true);
t('눈 자료 없음: 하우스는 바람만으로 계산', C.scoreCrop(H[0], hd([{ src: 'obs', snow: null, wind: 13 }]))[0].gh.roof, 0);
// 피해일: 실제 최대순간풍속이 있으면 어림값 대신 그 값으로
t('실제 돌풍이 있으면 그 값으로', C.scoreCrop(H[0], hd([{ src: 'obs', snow: 0, wind: 5, gust: 20.5 }]))[0].gh.gust, 20.5);
t('실제 돌풍이 없으면 어림값으로', C.scoreCrop(H[0], hd([{ src: 'obs', snow: 0, wind: 5, gust: null }]))[0].gh.gust > 5, true);
console.log(bad ? `실패 ${bad}개` : '모두 통과');
process.exitCode = bad ? 1 : 0;
