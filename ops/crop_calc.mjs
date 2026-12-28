// 농작물 화면(site/crop.html)의 점수 계산을 그대로 꺼내 쓰는 도구 (시험·성적표·기준값 보정용)
// 화면 코드의 '점수 계산 시작' ~ '점수 계산 끝' 사이를 읽어 격리된 실행 공간에서 돌림 → 화면과 계산이 항상 같음
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

export function loadCropCalc(html = new URL('../site/crop.html', import.meta.url)) {
  const src = readFileSync(html, 'utf8');
  const a = src.indexOf('// ── 점수 계산 시작'), b = src.indexOf('// ── 점수 계산 끝 ──');
  if (a < 0 || b < a) throw new Error('crop.html 에서 점수 계산 부분을 못 찾았어요');
  const ctx = vm.createContext({ REGIONS: {}, console });
  return vm.runInContext(src.slice(a, b) + '\n;({CR,PH,PT,scoreCrop,addGdd,fcGdd,lowRule,lv,LV,HN,ghCap,ghLink,snowPre})', ctx, { timeout: 5000 });
}

// 관측 일자료 → 계산용 날짜 정보(m, dd)를 붙임 (화면 prepApi 와 같은 기본값)
export const prep = days => days.map(o => ({ ...o, rainMaxH: o.rainMaxH || 0, sky: o.sky || 1, ptype: o.ptype || '',
  m: +o.date.slice(4, 6), dd: +o.date.slice(6, 8) }));
