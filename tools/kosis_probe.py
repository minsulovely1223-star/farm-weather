# 임시 점검 3: 농림어업총조사 2025 작물 표 목록과 사과 표 자료 모양 (키는 출력하지 않음)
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
TABLES = []
def walk(pid, depth=0, maxd=3):
    r = get("statisticsList.do", method="getList", vwCd="MT_ZTITLE", parentListId=pid)
    if not isinstance(r, list): print("  " * depth + "XLIST", pid, str(r)[:150]); return
    for x in r:
        if x.get("TBL_ID"):
            print("  " * depth + f"T {x['TBL_ID']} | {x.get('TBL_NM')}"); TABLES.append((x["TBL_ID"], x.get("TBL_NM")))
        else:
            print("  " * depth + f"F {x.get('LIST_ID')} | {x.get('LIST_NM')}")
            if depth < maxd: walk(x.get("LIST_ID"), depth + 1, maxd); time.sleep(0.3)
print("== WALK MT_CTITLE_m_2025")
walk("MT_CTITLE_m_2025", 0, 3)
print("== META of crop area tables")
for tid, nm in TABLES:
    if "재배" not in (nm or "") and "면적" not in (nm or ""): continue
    m = get("statisticsData.do", method="getMeta", type="ITM", orgId="101", tblId=tid)
    if not isinstance(m, list): print("XMETA", tid, str(m)[:150]); continue
    objs = {}
    for it in m: objs.setdefault((it.get("OBJ_ID"), it.get("OBJ_NM")), []).append((it.get("ITM_ID"), it.get("ITM_NM")))
    print("MT", tid, nm, "||", " ## ".join(f"{oid} {on} ({len(v)}): " + ", ".join(f"{a}:{b}" for a, b in v[:14]) for (oid, on), v in objs.items()))
    time.sleep(0.3)
print("== DATA sample DT_1AG2541101")
for prd in [dict(prdSe="F", newEstPrdCnt="1"), dict(prdSe="Y", newEstPrdCnt="1"), dict(prdSe="F", startPrdDe="2025", endPrdDe="2025")]:
    d = get("Param/statisticsParameterData.do", method="getList", orgId="101", tblId="DT_1AG2541101", itmId="ALL", objL1="ALL", objL2="ALL", **prd)
    print("try", prd, type(d).__name__, (len(d) if isinstance(d, list) else str(d)[:200]))
    if isinstance(d, list):
        for x in d[:6]: print("  ", {k: v for k, v in x.items() if k in ("C1", "C1_NM", "C2", "C2_NM", "ITM_ID", "ITM_NM", "DT", "UNIT_NM", "PRD_DE", "PRD_SE")})
        break
