# 임시 점검 5: 무화과·유자·생강·녹차(시군구 작물 표), 오미자·표고·밤(임업 표) 시군구 재배면적 (키는 출력하지 않음)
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
def out(tag, obj): print(tag + "\t" + json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
def top(tid, itm, nm, **extra):
    d = get("Param/statisticsParameterData.do", method="getList", orgId="101", tblId=tid, itmId=itm, objL1="ALL", prdSe="F", newEstPrdCnt="1", **extra); time.sleep(0.4)
    if not isinstance(d, list): out("XDATA", {"t": tid, "i": itm, "nm": nm, "x": extra, "r": str(d)[:150]}); return
    rows = []
    for x in d:
        try: v = float(x.get("DT"))
        except Exception: continue
        rows.append((x.get("C1"), x.get("C1_NM"), v))
    rows.sort(key=lambda r: -r[2])
    out("TOP", {"t": tid, "i": itm, "nm": nm, "x": extra, "unit": d[0].get("UNIT_NM"), "prd": d[0].get("PRD_DE"), "n": len(rows), "top": rows[:40]})
for code, nm in [("04040047", "무화과(노지)"), ("04040048", "무화과(시설)"), ("04040117", "유자(노지)"), ("04040081", "생강(노지)"), ("04040020", "녹차(노지)")]:
    top("DT_1AG25413", "T10", nm, objL2=code)
m = get("statisticsData.do", method="getMeta", type="ITM", orgId="101", tblId="DT_1FO25401")
m = m if isinstance(m, list) else []
objs = {}
for it in m: objs.setdefault(it.get("OBJ_ID"), []).append((it.get("ITM_ID"), it.get("ITM_NM"), it.get("UP_ITM_ID"), it.get("UNIT_NM")))
out("FOMETA", {k: (v if k != "A" else v[:6] + [len(v)]) for k, v in objs.items()})
items = objs.get("ITEM", []); B = objs.get("B", [])
for want in ["밤", "오미자", "표고"]:
    hits = [i for i in items if want in i[1]] ; bh = [b for b in B if want in b[1]]
    out("FOHIT", {"want": want, "items": hits, "B": bh})
    for itm in hits[:4]:
        top("DT_1FO25401", itm[0], itm[1], **({"objL2": B[0][0]} if B else {}))
    for b in bh[:3]:
        for itm in items[:6]:
            top("DT_1FO25401", itm[0], b[1] + "|" + itm[1], objL2=b[0])
