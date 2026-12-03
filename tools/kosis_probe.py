# 임시 점검 2: 농림어업총조사 2025 작물 표 목록 + 시군구 작물 표 자료 범위 (키는 출력하지 않음)
import os, json, time, urllib.request, urllib.parse
KEY = os.environ["KOSIS_KEY"].strip()
def get(path, **q):
    q["apiKey"] = KEY; q.setdefault("format", "json"); q.setdefault("jsonVD", "Y")
    url = "https://kosis.kr/openapi/" + path + "?" + urllib.parse.urlencode(q)
    err = ""
    for i in range(3):
        try:
            with urllib.request.urlopen(url, timeout=90) as r: t = r.read().decode("utf-8", "replace")
            try: return json.loads(t)
            except Exception: return {"raw": t[:300]}
        except Exception as e: err = str(e); time.sleep(3)
    return {"error": err}
r = get("statisticsSearch.do", method="getList", searchNm="시군구 작물의 재배 면적", orgId="101", resultCount="5")
for x in (r if isinstance(r, list) else []):
    if x.get("TBL_ID") == "DT_1AG25413": print("PATH", x.get("FULL_PATH_ID"), "|", x.get("VW_CD"), x.get("LIST_ID"))
def walk(vw, pid, depth=0, maxd=3):
    r = get("statisticsList.do", method="getList", vwCd=vw, parentListId=pid)
    if not isinstance(r, list): print("  " * depth + "LIST", pid, str(r)[:120]); return
    for x in r:
        if x.get("TBL_ID"): print("  " * depth + f"T {x['TBL_ID']} | {x.get('TBL_NM')}")
        else:
            print("  " * depth + f"F {x.get('LIST_ID')} | {x.get('LIST_NM')}")
            if depth < maxd: walk(vw, x.get("LIST_ID"), depth + 1, maxd); time.sleep(0.3)
print("== 2025 census agriculture folder")
walk("MT_CTITLE", "MT_CTITLE_m_2025", 0, 2)
for kw in ["재배 농가 및 면적", "작물별 재배 농가", "과수 품목별", "채소 품목별", "판매목적 작물"]:
    r = get("statisticsSearch.do", method="getList", searchNm=kw, orgId="101", resultCount="40")
    print("SEARCH", kw, len(r) if isinstance(r, list) else str(r)[:100])
    for x in (r if isinstance(r, list) else []):
        if "2025" in (x.get("END_PRD_DE") or "") or "2026" in (x.get("END_PRD_DE") or "") or "2024" in (x.get("END_PRD_DE") or ""):
            print(f"  {x['TBL_ID']} | {x.get('TBL_NM')} | {x.get('STAT_NM')} | {x.get('STRT_PRD_DE')}-{x.get('END_PRD_DE')}")
    time.sleep(0.5)
print("== DT_1AG25413 coverage")
for code, nm in [("04040069", "사과(노지)"), ("04040102", "양파(노지)"), ("04040002", "감귤(노지)"), ("04040010", "고추(노지)")]:
    for prd in [dict(prdSe="F", newEstPrdCnt="1"), dict(prdSe="Y", startPrdDe="2025", endPrdDe="2025")]:
        d = get("statisticsParameterData.do", method="getList", orgId="101", tblId="DT_1AG25413", itmId="T10", objL1="ALL", objL2=code, **prd)
        if isinstance(d, list): break
    if not isinstance(d, list): print(nm, str(d)[:200]); continue
    top = [x for x in d if len(x.get("C1", "")) == 5]
    vals = sorted([(float(x["DT"]) if x.get("DT") not in (None, "", "-", "X") else -1, x["C1_NM"]) for x in top], reverse=True)
    print(nm, "rows", len(d), "sigungu", len(top), "unit", d[0].get("UNIT_NM"), "prd", d[0].get("PRD_DE"), "| top:", vals[:12])
    time.sleep(0.5)
