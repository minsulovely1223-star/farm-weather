# 임시 점검 4: 2025 농림어업총조사 작물별 시군구 재배면적 받기 (키는 출력하지 않음)
import os, json, time, urllib.request, urllib.parse
KEY = os.environ["KOSIS_KEY"].strip()
def get(path, **q):
    q["apiKey"] = KEY; q.setdefault("format", "json"); q.setdefault("jsonVD", "Y")
    url = "https://kosis.kr/openapi/" + path + "?" + urllib.parse.urlencode(q)
    err = ""
    for i in range(3):
        try:
            with urllib.request.urlopen(url, timeout=120) as r: t = r.read().decode("utf-8", "replace")
            try: return json.loads(t)
            except Exception: return {"raw": t[:300]}
        except Exception as e: err = str(e); time.sleep(4)
    return {"error": err}
def meta(tid):
    m = get("statisticsData.do", method="getMeta", type="ITM", orgId="101", tblId=tid)
    return m if isinstance(m, list) else []
def out(tag, obj): print(tag + "\t" + json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
TABLES = ["DT_1AG25401", "DT_1AG25402", "DT_1AG25403", "DT_1AG25404", "DT_1AG25405", "DT_1AG25409", "DT_1AG25411"]
regions_done = False
for tid in TABLES:
    m = meta(tid); time.sleep(0.3)
    items = [(x["ITM_ID"], x["ITM_NM"], x.get("UNIT_NM")) for x in m if x.get("OBJ_ID") == "ITEM"]
    objs = sorted({x.get("OBJ_ID") for x in m})
    A = [(x["ITM_ID"], x["ITM_NM"], x.get("UP_ITM_ID")) for x in m if x.get("OBJ_ID") == "A"]
    B = [(x["ITM_ID"], x["ITM_NM"]) for x in m if x.get("OBJ_ID") == "B"]
    out("ITEMS", {"t": tid, "objs": objs, "nA": len(A), "B": B[:3], "items": items})
    if not regions_done and len(A) < 400:
        out("REGIONS", A); regions_done = True
    area = [i for i in items if ("면적" in i[1] or "규모" in i[1]) and "농가" not in i[1] and "계" != i[1][-1:]]
    if tid == "DT_1AG25401": area = [i for i in items if "면적" in i[1] and "농가" not in i[1]] or [items[-1]]
    if tid == "DT_1AG25409": area = [i for i in items if i[0] == "T00" or "재배 규모" == i[1]]
    for itm, nm, unit in area:
        q = dict(method="getList", orgId="101", tblId=tid, itmId=itm, objL1="ALL", prdSe="F", newEstPrdCnt="1")
        if "B" in objs: q["objL2"] = B[0][0] if B else "000"
        d = get("Param/statisticsParameterData.do", **q); time.sleep(0.4)
        if not isinstance(d, list): out("XDATA", {"t": tid, "i": itm, "nm": nm, "r": str(d)[:150]}); continue
        rows = []
        for x in d:
            c = x.get("C1", "")
            try: v = float(x.get("DT"))
            except Exception: continue
            if len(c) == 5 and c[2:] not in ("003", "004", "005"): rows.append((c, x.get("C1_NM"), v))
        rows.sort(key=lambda r: -r[2])
        tot = next((float(x["DT"]) for x in d if x.get("C1") == "00" and x.get("DT") not in (None, "", "-")), None)
        out("TOP", {"t": tid, "i": itm, "nm": nm, "unit": d[0].get("UNIT_NM"), "prd": d[0].get("PRD_DE"), "nat": tot, "n": len(rows), "top": rows[:25]})
# 밤·차 등 임업/기타: 표 찾기
for kw in ["밤 재배", "수실류", "녹차 재배", "차 재배 면적", "복분자", "오미자"]:
    r = get("statisticsSearch.do", method="getList", searchNm=kw, orgId="101", resultCount="15"); time.sleep(0.4)
    out("SEARCH", {"kw": kw, "r": [[x.get("TBL_ID"), x.get("TBL_NM"), x.get("STRT_PRD_DE"), x.get("END_PRD_DE")] for x in (r if isinstance(r, list) else [])]})
