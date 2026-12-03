"""과거 태풍 경로(2000년~) 중 한반도 300km 이내 접근 태풍만 골라 site/typhoon-history.json 생성.
자료: NOAA IBTrACS v04r01 (서태평양, 공개 자료). 위치·기압은 도쿄 RSMC(일본기상청) 값 우선."""
import csv, io, json, math, os, urllib.request
URL = "https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/v04r01/access/csv/ibtracs.WP.list.v04r01.csv"
REF = [("서울", 37.57, 126.98), ("강릉", 37.75, 128.89), ("대전", 36.35, 127.38), ("광주", 35.16, 126.85),
       ("부산", 35.18, 129.08), ("대구", 35.87, 128.60), ("목포", 34.81, 126.39), ("제주", 33.50, 126.53), ("포항", 36.02, 129.34)]
KO = {"KHANUN": "카눈", "HINNAMNOR": "힌남노", "MAYSAK": "마이삭", "HAISHEN": "하이선", "LINGLING": "링링", "MITAG": "미탁",
      "TAPAH": "타파", "DANAS": "다나스", "FRANCISCO": "프란시스코", "SOULIK": "솔릭", "KONG-REY": "콩레이", "CHABA": "차바",
      "GONI": "고니", "CHAN-HOM": "찬홈", "BAVI": "바비", "JANGMI": "장미", "OMAIS": "오마이스", "CHANTHU": "찬투", "SONGDA": "송다",
      "MUIFA": "무이파", "NANMADOL": "난마돌", "BOLAVEN": "볼라벤", "SANBA": "산바", "TEMBIN": "덴빈", "NEOGURI": "너구리",
      "NAKRI": "나크리", "HALONG": "할롱", "MEARI": "메아리", "KOMPASU": "곤파스", "MALOU": "말로", "DIANMU": "뎬무",
      "JONGDARI": "종다리", "RUMBIA": "룸비아", "PRAPIROON": "쁘라삐룬", "MAEMI": "매미", "RUSA": "루사", "NARI": "나리",
      "EWINIAR": "에위니아", "SHANSHAN": "산산", "NABI": "나비", "MEGI": "메기", "DOKSURI": "독수리", "KHANUN ": "카눈"}
def hav(a, b, c, d):
    r = math.pi / 180
    x = math.sin((c - a) * r / 2) ** 2 + math.cos(a * r) * math.cos(c * r) * math.sin((d - b) * r / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(x))
def num(v):
    try: return float(v)
    except: return None
import time, zipfile
UA = {"User-Agent": "farm-weather-dashboard/1.0 (public data use)"}
def get(url, tries=4):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300).read()
        except Exception as e:
            print("  받기 재시도", i + 1, url.split("/")[2], e); time.sleep(10 + 20 * i)
    return None
storms = {}
SRC = "NOAA IBTrACS v04r01 (WP) · 위치·기압·풍속은 도쿄 RSMC(일본기상청) 값 우선"
data = get(URL)
def jma():
    """일본기상청 RSMC 도쿄 best track (bst_all) 형식 해석"""
    z = get("https://www.jma.go.jp/jma/jma-eng/jma-center/rsmc-hp-pub-eg/Besttracks/bst_all.zip")
    if not z: raise SystemExit("두 자료원 모두 받기 실패")
    txt = zipfile.ZipFile(io.BytesIO(z)).read("bst_all.txt").decode("ascii", "replace").splitlines()
    cur = None
    for ln in txt:
        if ln.startswith("66666"):
            f = ln.split(); name = ln[30:50].strip() or "UNNAMED"
            cur = None
            continue
        f = ln.split()
        if len(f) < 6: continue
        yy, mm, dd, hh = int(ln[0:2]), ln[2:4], ln[4:6], ln[6:8]
        year = 2000 + yy if yy < 50 else 1900 + yy
        if year < 2000 or hh not in ("00", "06", "12", "18"): continue
        if cur is None:
            cur = storms.setdefault(f"{year}-{name}-{mm}{dd}", {"name": name, "year": year, "pts": []})
        lat, lon = int(f[3]) / 10, int(f[4]) / 10
        ws = int(f[6]) if len(f) > 6 and f[6].isdigit() and int(f[6]) > 0 else None
        cur["pts"].append({"t": f"{year}-{mm}-{dd}T{hh}", "lat": lat, "lon": lon, "ps": num(f[5]), "ws": ws})
if data is None:
    SRC = "일본기상청 RSMC 도쿄 best track"
    jma()
    rows = []
else:
    raw = data.decode("utf-8", "replace")
    rd = csv.reader(io.StringIO(raw)); head = next(rd); next(rd)
    ix = {k: i for i, k in enumerate(head)}
    rows = rd
for row in rows:
    if int(row[ix["SEASON"]]) < 2000: continue
    t = row[ix["ISO_TIME"]]
    if t[11:13] not in ("00", "06", "12", "18"): continue
    lat = num(row[ix["TOKYO_LAT"]]) or num(row[ix["LAT"]]); lon = num(row[ix["TOKYO_LON"]]) or num(row[ix["LON"]])
    if lat is None or lon is None: continue
    s = storms.setdefault(row[ix["SID"]], {"name": row[ix["NAME"]].strip(), "year": int(row[ix["SEASON"]]), "pts": []})
    s["pts"].append({"t": t[:13].replace(" ", "T"), "lat": round(lat, 1), "lon": round(lon, 1),
                     "ps": num(row[ix["TOKYO_PRES"]]) or num(row[ix["WMO_PRES"]]), "ws": num(row[ix["TOKYO_WIND"]]) or num(row[ix["WMO_WIND"]])})
out = []
for sid, s in storms.items():
    best = None
    for p in s["pts"]:
        for nm, a, b in REF:
            km = hav(a, b, p["lat"], p["lon"])
            if best is None or km < best[0]: best = (km, nm, p)
    if not best or best[0] > 300: continue
    km, nm, p = best
    pts = [q for q in s["pts"] if 15 <= q["lat"] <= 50 and 110 <= q["lon"] <= 150]
    for q in pts:
        if q["ws"] is not None: q["ws"] = round(q["ws"] * 0.514)  # knot → m/s
        if q["ps"] is not None: q["ps"] = int(q["ps"])
    out.append({"sid": sid, "year": s["year"], "name": s["name"].title(), "ko": KO.get(s["name"], ""),
                "first": pts[0]["t"][:10] if pts else "", "last": pts[-1]["t"][:10] if pts else "",
                "near": {"t": p["t"], "km": round(km), "ref": nm, "ps": p["ps"], "ws": round(p["ws"] * 0.514) if p["ws"] else None},
                "pts": [[q["t"][5:13], q["lat"], q["lon"], q["ps"], q["ws"]] for q in pts]})
out.sort(key=lambda x: x["near"]["t"], reverse=True)
os.makedirs("site", exist_ok=True)
json.dump({"source": SRC, "radiusKm": 300, "list": out},
          open("site/typhoon-history.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("과거 태풍:", len(out), "개, 파일 크기", os.path.getsize("site/typhoon-history.json"), "bytes")
for x in out[:12]: print(" ", x["year"], x["name"], x["ko"], x["near"]["t"], x["near"]["ref"], x["near"]["km"], "km", x["near"]["ps"], "hPa")
