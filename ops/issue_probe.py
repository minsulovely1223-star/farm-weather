"""시험용: 단기예보 발표 시각마다 무엇이 들어 있는지 보기 (사이트와 무관, 반영하지 않음). 날씨 값만 출력."""
import os, sys, time
from collections import defaultdict
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app
now = datetime.now(app.KST)
print("지금", now.strftime("%m/%d %H:%M"))
issues = [(now - timedelta(days=1), h) for h in ("2000", "2300")] + [(now, h) for h in ("0200", "0500", "0800", "1100", "1400", "1700", "2000")]
for name, nx, ny in (("청주", 69, 107), ("연천", 61, 138)):
    for d, h in issues:
        if d.date() == now.date() and int(h) > now.hour * 100 + now.minute - 12:
            continue
        for k in range(3):
            t = time.time()
            try:
                it = app.call_api(app.API, "단기예보", {"numOfRows": 1500, "base_date": d.strftime("%Y%m%d"), "base_time": h, "nx": nx, "ny": ny})
                break
            except Exception as e:
                it = None
                err = str(e)[:80]
                time.sleep(3)
        if it is None:
            print(name, d.strftime("%m/%d"), h, "못 받음", err)
            continue
        by, ex = defaultdict(dict), []
        for x in it:
            if x["category"] in ("TMX", "TMN"):
                ex.append(f'{x["fcstDate"][4:]} {x["fcstTime"][:2]}시 {x["category"]} {x["fcstValue"]}')
            else:
                by[x["fcstDate"]].setdefault(x["fcstTime"][:2], {})[x["category"]] = x["fcstValue"]
        print(f"\n[{name}] {d:%m/%d} {h} 발표 · {len(it)}줄 · {time.time() - t:.1f}초")
        print("  TMX/TMN:", " | ".join(ex))
        for day, hs in sorted(by.items()):
            ks = sorted(hs)
            g = lambda c: ",".join(hs[a].get(c, "-") for a in (ks if len(ks) <= 9 else ks[::6]))
            print(f"  {day[4:]} {len(ks)}칸 {ks[0]}~{ks[-1]}시 · 바람 {g('WSD')} · 비 {g('PCP')} · 눈 {g('SNO')} · 기온 {g('TMP')}")
