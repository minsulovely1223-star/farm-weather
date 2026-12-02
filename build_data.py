"""전국 시군구 예보 파일 만들기 (GitHub Actions 가 3시간마다 실행)

  python build_data.py          → site/data/ 에 지역별 예보 JSON 생성 (DATA_GO_KR_KEY 필요)
  python build_data.py --mock   → 키 없이 예시 데이터로 생성 (시험용)
"""
import json
import math
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import app  # 기상청 API 호출·가공 함수 재사용

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "site", "data")


def load_regions():
    src = open(os.path.join(ROOT, "site", "regions.js"), encoding="utf-8").read()
    body = src[src.index("{", src.index("const REGIONS")):src.index("};") + 1]
    body = re.sub(r"\[\"([^\"]+)\",", r'["\1",', body)
    return json.loads(body)


def to_grid(lat, lon):
    """기상청 단기예보 격자 변환 (regions.js 의 toGrid 와 같은 식)."""
    RE, D = 6371.00877 / 5.0, math.pi / 180
    s1, s2, olon, olat = 30 * D, 60 * D, 126 * D, 38 * D
    sn = math.log(math.cos(s1) / math.cos(s2)) / math.log(math.tan(math.pi / 4 + s2 / 2) / math.tan(math.pi / 4 + s1 / 2))
    sf = math.tan(math.pi / 4 + s1 / 2) ** sn * math.cos(s1) / sn
    ro = RE * sf / math.tan(math.pi / 4 + olat / 2) ** sn
    ra = RE * sf / math.tan(math.pi / 4 + lat * D / 2) ** sn
    th = lon * D - olon
    th = th - 2 * math.pi if th > math.pi else th + 2 * math.pi if th < -math.pi else th
    th *= sn
    return math.floor(ra * math.sin(th) + 43 + 0.5), math.floor(ro - ra * math.cos(th) + 136 + 0.5)


def retry(fn, *a):
    for i in range(3):
        try:
            return fn(*a)
        except Exception:
            if i == 2:
                raise
            time.sleep(2 + i * 3)


def build_one(sido, sgg, lat, lon):
    nx, ny = to_grid(lat, lon)
    out = {"sido": sido, "sgg": sgg, "nx": nx, "ny": ny}
    fc = retry(app.fetch_forecast, nx, ny)
    days = [dict(d, src="fcst") for d in fc["days"]]
    out["base"] = fc["base"]
    have = {d["date"] for d in days}
    try:
        mid = retry(app.fetch_mid, sido, sgg, lat, lon)
        days += [d for d in mid["days"] if d["date"] not in have]
        out["mid"] = {"tmFc": mid["tmFc"], "temp": mid["temp"]["name"]}
    except Exception as e:  # 중기예보가 실패해도 단기예보는 저장
        out["midError"] = str(e)[:200]
    out["days"] = sorted(days, key=lambda d: d["date"])
    path = os.path.join(OUT, sido)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, f"{sgg}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    return out


def main():
    app.load_env()
    if not app.MOCK and not os.environ.get("DATA_GO_KR_KEY"):
        sys.exit("DATA_GO_KR_KEY 가 없습니다. 저장소 Settings > Secrets and variables > Actions > "
                 "Repository secrets 에 이름 DATA_GO_KR_KEY 로 인증키를 등록한 뒤 다시 실행하세요.")
    regions = [(s, g[0], g[1], g[2]) for s, lst in load_regions().items() for g in lst]
    ok, fail = 0, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(build_one, *r): r for r in regions}
        for f, r in futs.items():
            try:
                f.result()
                ok += 1
            except Exception as e:
                fail.append(f"{r[0]} {r[1]}: {e}")
    now = datetime.now(app.KST)
    meta = {"updated": int(now.timestamp()), "updatedText": f"{now.month}월 {now.day}일 {now:%H:%M}",
            "regions": ok, "failed": len(fail)}
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    print(f"완료: {ok}개 지역 성공, {len(fail)}개 실패")
    mid_err = {}
    for sido in os.listdir(OUT):
        d = os.path.join(OUT, sido)
        if os.path.isdir(d):
            for fn in os.listdir(d):
                j = json.load(open(os.path.join(d, fn), encoding="utf-8"))
                if j.get("midError"):
                    mid_err.setdefault(j["midError"][:80], []).append(f"{sido} {fn[:-5]}")
    print(f"중기예보 오류 지역: {sum(len(v) for v in mid_err.values())}개")
    for k, v in mid_err.items():
        print(f"  {k} → {len(v)}개 (예: {', '.join(v[:3])})")
    try:  # 표본 지역 요약 (실행 기록에서 확인용)
        j = json.load(open(os.path.join(OUT, "충청북도", "청주시.json"), encoding="utf-8"))
        print("표본 충청북도 청주시:", j.get("base"), j.get("mid"))
        for x in j["days"]:
            print(f"  {x['date']} {x['src']:4} 최고 {x['tx']} 최저 {x['tn']} 강수 {x.get('rain')} 적설 {x.get('snow')} 풍속 {x.get('wind')} 확률 {x.get('pop')} {x.get('ptype')}")
    except Exception as e:
        print("표본 요약 실패:", e)
    if not app.MOCK:  # 중기예보 원본 응답 형태 점검 (키 값은 출력하지 않음)
        tmfc = app.mid_tmfc()
        for url, reg in ((app.MID_TA, "11C10301"), (app.MID_LAND, "11C10000")):
            try:
                items = app.call_api(url, "중기예보 점검", {"numOfRows": 10, "regId": reg, "tmFc": tmfc})
                print(f"중기 점검 {url.rsplit('/', 1)[1]} {reg} tmFc={tmfc}: {len(items)}건")
                if items:
                    print("   ", {k: v for k, v in list(items[0].items())[:14]})
            except Exception as e:
                print(f"중기 점검 {url.rsplit('/', 1)[1]} 실패: {e}")
    for x in fail[:10]:
        print("  실패:", x)
    if ok < len(regions) * 0.5:  # 절반 이상 실패하면 배포하지 않음(기존 화면 유지)
        sys.exit(1)


if __name__ == "__main__":
    main()
