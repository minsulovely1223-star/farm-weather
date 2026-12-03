# 임시 점검: 통계청(KOSIS) 오픈API로 시군별 작물 재배면적 표 찾기 (키는 출력하지 않음)
import os, json, time, urllib.request, urllib.parse
KEY = os.environ["KOSIS_KEY"].strip()
def get(path, **q):
    q["apiKey"] = KEY; q.setdefault("format", "json"); q.setdefault("jsonVD", "Y")
    url = "https://kosis.kr/openapi/" + path + "?" + urllib.parse.urlencode(q)
    for i in range(3):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                t = r.read().decode("utf-8", "replace")
            try: return json.loads(t)
            except Exception: return {"raw": t[:300]}
        except Exception as e:
            err = str(e); time.sleep(3)
    return {"error": err}
seen = {}
for kw in ["시군 재배면적", "시군구 재배면적", "과수 재배면적 시군", "채소 재배면적 시군", "작물별 재배면적 시군구", "농림어업총조사 작물 시군구", "주산지"]:
    r = get("statisticsSearch.do", method="getList", searchNm=kw, orgId="101", sort="RANK", startCount="1", resultCount="60")
    if not isinstance(r, list):
        print("SEARCH", kw, "->", str(r)[:300]); continue
    print("SEARCH", kw, len(r))
    for x in r:
        tid = x.get("TBL_ID")
        if tid in seen: continue
        seen[tid] = x
        print(f"  {tid} | {x.get('TBL_NM')} | {x.get('STAT_NM')} | {x.get('STRT_PRD_DE')}-{x.get('END_PRD_DE')} | {(x.get('FULL_PATH_ID') or '')[:60]}")
    time.sleep(1)
cand = [t for t, x in seen.items() if ("시군" in (x.get("TBL_NM") or "")) and ("면적" in (x.get("TBL_NM") or "") or "재배" in (x.get("TBL_NM") or ""))]
print("CANDIDATES", len(cand))
for tid in cand[:25]:
    m = get("statisticsData.do", method="getMeta", type="ITM", orgId="101", tblId=tid)
    if not isinstance(m, list):
        print("META", tid, str(m)[:200]); continue
    objs = {}
    for it in m:
        objs.setdefault((it.get("OBJ_ID"), it.get("OBJ_NM")), []).append(it.get("ITM_NM"))
    print("META", tid, seen[tid].get("TBL_NM"))
    for (oid, on), names in objs.items():
        print(f"   {oid} {on} ({len(names)}): {', '.join(str(n) for n in names[:40])}")
    time.sleep(1)
