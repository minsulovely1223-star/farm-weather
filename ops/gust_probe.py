"""시험용: 기상청 일자료에서 일 최대순간풍속(maxInsWs)과 쌓인 눈 깊이(ddMes)를 받아 요약과 압축 자료를 찍음 (사이트와 무관)."""
import base64, json, os, sys, time, zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import app
from stations import STATIONS

end = datetime.now(app.KST) - timedelta(days=1)
SP = [("20230101", "20241231"), ("20250101", end.strftime("%Y%m%d"))]
SH = int(os.environ.get("SHARD", "0"))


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


ids = [s[0] for s in STATIONS][SH::4]
n = 0
with ThreadPoolExecutor(2) as ex:
    for sid, r in ex.map(one, [(i, p) for i in ids for p in SP]):
        if isinstance(r, str):
            print("실패", sid, r, flush=True)
            continue
        n += len(r)
        b = base64.b64encode(zlib.compress(json.dumps(r, separators=(",", ":")).encode(), 9)).decode()
        for i in range(0, len(b), 6000):
            print(f"@@{sid}:{r[0][0]}:{i // 6000:03d}:{b[i:i + 6000]}", flush=True)
print("끝", SH, "줄", n)
