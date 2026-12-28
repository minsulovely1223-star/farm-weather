"""시험용: 저녁 발표(17·20·23시)의 글피 비·눈 값이 번호인지 양인지 보기 (사이트와 무관, 반영하지 않음). 날씨 값만 출력."""
import os, sys, time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
now = datetime.now(app.KST)
T = now.strftime("%Y%m%d"); Y = (now - timedelta(days=1)).strftime("%Y%m%d")
P = [("청주", 69, 107), ("강릉", 92, 131), ("대관령", 89, 130), ("군산", 56, 92), ("목포", 50, 67), ("제주", 52, 38), ("울릉", 127, 127), ("춘천", 73, 134), ("철원", 65, 139), ("광주", 58, 74)]
def get(a):
    n, x, y, d, h = a
    for k in range(4):
        try:
            return a, app.call_api(app.API, "단기예보", {"numOfRows": 1500, "base_date": d, "base_time": h, "nx": x, "ny": y})
        except Exception:
            time.sleep(3)
    return a, []
jobs = [(n, x, y, d, h) for n, x, y in P for d, h in ((Y, "2000"), (T, "1400"), (T, "1700"))]
t0 = time.time()
with ThreadPoolExecutor(4) as ex:
    res = list(ex.map(get, jobs))
print(f"{len(jobs)}번 부름 · {time.time() - t0:.0f}초")
for (n, x, y, d, h), it in res:
    by = defaultdict(dict)
    for i in it:
        by[i["fcstDate"]].setdefault(i["fcstTime"][:2], {})[i["category"]] = i["fcstValue"]
    print(f"\n[{n}] {d[4:]} {h} 발표 {len(it)}줄")
    b0 = datetime.strptime(d, "%Y%m%d")
    for dd in (2, 3, 4):
        day = (b0 + timedelta(days=dd)).strftime("%Y%m%d"); hs = by.get(day)
        if not hs: continue
        for c in ("PCP", "SNO", "WSD"):
            print(f"  +{dd}일 {day[4:]} {len(hs):2d}칸 {c}:", " ".join(f"{v}×{k}" if k > 1 else v for v, k in Counter(hs[a].get(c, "-") for a in sorted(hs)).items())[:230])
