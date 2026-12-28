"""시험용: 기상청 일자료에서 일 최대순간풍속(maxInsWs)과 쌓인 눈 깊이(ddMes)를 받아 요약과 압축 자료를 찍음 (사이트와 무관)."""
import base64, json, os, sys, time, zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import app
from stations import STATIONS

end = datetime.now(app.KST) - timedelta(days=1)
SP = [("20210101", "20221231"), ("20230101", "20241231"), ("20250101", end.strftime("%Y%m%d"))]


def g(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def one(job):
    sid, (a, b) = job
    for i in range(4):
        try:
            r = app.call_api(app.ASOS, "일자료", {"numOfRows": 999, "dataCd": "ASOS", "dateCd": "DAY", "stnIds": sid, "startDt": a, "endDt": b})
            return sid, [[x["tm"].replace("-", ""), g(x.get("maxWs")), g(x.get("maxInsWs")), g(x.get("ddMes")), g(x.get("ddMefs")), g(x.get("sumRn")), g(x.get("maxTa")), g(x.get("minTa"))] for x in r]
        except Exception as e:  # noqa: BLE001
            err = type(e).__name__
            time.sleep(2 + 2 * i)
    return sid, err


ids = [s[0] if isinstance(s, (list, tuple)) else s["id"] for s in STATIONS]
out, bad = {}, []
with ThreadPoolExecutor(6) as ex:
    for sid, r in ex.map(one, [(i, p) for i in ids for p in SP]):
        if isinstance(r, str):
            bad.append((sid, r))
        else:
            out.setdefault(str(sid), []).extend(r)
print("관측소", len(out), "줄", sum(map(len, out.values())), "실패", bad)
b = base64.b64encode(zlib.compress(json.dumps(out, separators=(",", ":")).encode(), 9)).decode()
print("크기", len(b))
for i in range(0, len(b), 6000):
    print(f"@@{i // 6000:04d}:{b[i:i + 6000]}")
