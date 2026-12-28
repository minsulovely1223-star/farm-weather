"""시험용: 기상청 서버가 답 없이 끊는 까닭 찾기 (사이트와 무관, 반영하지 않음). 걸린 시간과 성공 여부만 출력."""
import http.client, os, socket, sys, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, build_data as B
to_grid = B.to_grid
R = [(g[1], g[2]) for s, l in B.load_regions().items() for g in l]
KEY = app.SERVICE_KEY if hasattr(app, "SERVICE_KEY") else os.environ["DATA_GO_KR_KEY"]
H = "apis.data.go.kr"
print("주소", sorted({x[4][0] for x in socket.getaddrinfo(H, 443, proto=socket.IPPROTO_TCP)}))
import urllib.request
def one(a):
    i, rows, tmo = a
    nx, ny = to_grid(*R[i % len(R)])
    q = urllib.parse.urlencode({"serviceKey": urllib.parse.unquote(KEY.strip().strip('"').strip("'")), "pageNo": 1, "dataType": "JSON", "numOfRows": rows, "base_date": B.ISSUES[0][0], "base_time": "0200", "nx": nx, "ny": ny})
    t = time.time(); t1 = None
    try:
        with urllib.request.urlopen(app.API + "?" + q, timeout=tmo) as r: t1 = time.time() - t; b = r.read()
        ok = b'"item"' in b; e = "" if ok else "답 이상 " + b[:80].decode("utf-8", "replace").replace("\n", " ")
    except Exception as x: ok, e = False, type(x).__name__ + (str(getattr(x, "code", "")) or "")
    return ok, time.time() - t, t1 or 0, e, ""
def run(name, n, w, rows=300, tmo=30, off=0):
    t = time.time()
    with ThreadPoolExecutor(w) as ex: L = list(ex.map(one, [(off + i, rows, tmo) for i in range(n)]))
    if not any(x[0] for x in L): print(name, '모두 실패', L[0][3], flush=True); return
    g = sorted(x[1] for x in L if x[0]); f = sorted(x[2] for x in L if x[0]); bad = [x for x in L if not x[0]]
    errs = {}
    for x in bad: errs[x[3]] = errs.get(x[3], 0) + 1
    print(f"{name}: {n}번 · 실패 {len(bad)} ({len(bad) / n * 100:.0f}%) {errs} 실패까지 {sum(x[1] for x in bad) / max(1, len(bad)):.1f}초 · 성공: 가운데 {g[len(g) // 2]:.1f}초, 느린 5% {g[int(len(g) * .95) - 1]:.1f}초, 가장 느림 {g[-1]:.1f}초, 첫 응답 가장 느림 {f[-1]:.1f}초 · 전체 {time.time() - t:.0f}초", flush=True)
B.set_issues()
run("동시 1", 12, 1)
run("동시 2", 24, 2, off=20)
run("동시 4", 48, 4, off=50)
run("동시 8", 64, 8, off=100)
run("동시 4 · 전체 줄", 36, 4, rows=1500, off=170)
run("동시 8 · 전체 줄", 48, 8, rows=1500, off=0)
run("동시 4 · 5초면 포기", 48, 4, tmo=5, off=60)
