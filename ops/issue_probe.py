"""시험용: 새 발표 쓰기 코드를 실제 기상청 자료로 돌려 봄 (사이트와 무관, 반영하지 않음). 날씨 값만 출력."""
import base64, json, os, sys, threading, time, zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, date
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, build_data as B
B.OUT = "/tmp/out"; B.ARCH_OUT = "/tmp/new"; B.ARCH_IN = "/tmp/none"
R = [(s, g[0], g[1], g[2]) for s, l in B.load_regions().items() for g in l]
P = R[::10]
T0 = time.time()
B.set_issues()
print("발표", B.ISSUES, "지역", len(P))
stat = {}
org = app.call_api
cnt = [0]
def call(url, name, p):
    t = time.time(); cnt[0] += 1; n = cnt[0]
    try:
        return call0(url, name, p)
    finally:
        if n <= 40 or time.time() - t > 12: print(f"  {time.time() - T0:5.0f}초 · {n}번째 {name[:12]} {p.get('base_time', '')} {p['numOfRows']}줄 → {time.time() - t:.1f}초", flush=True)
def call0(url, name, p):
    t = time.time()
    try:
        r = org(url, name, p); k = f"{name[:12]} {p.get('base_time', '')} {p['numOfRows']}"
        a = stat.setdefault(k, [0, 0.0, 0]); a[0] += 1; a[1] += time.time() - t; a[2] += len(r); return r
    except Exception as e:
        stat.setdefault("오류 " + type(e).__name__, [0, 0.0, 0])[0] += 1; raise
app.call_api = call
def run(keep):
    B.KEEP_FIRST = keep; app.CACHE.clear(); stat.clear(); t = time.time(); out = {}
    def one(r):
        try: return r, B.build_region(*r)
        except Exception as e: return r, str(e)[:80]
    with ThreadPoolExecutor(4) as ex:
        for r, j in ex.map(one, P): out[r] = j
    print(f"{'앞 발표 전부' if keep else '앞 발표 300줄'}: {time.time() - t:.0f}초 ({len(P)}곳) → 229곳이면 {(time.time() - t) / len(P) * 229 / 60:.1f}분")
    for k, (n, s, l) in sorted(stat.items()): print(f"   {k}: {n}번 · 평균 {s / max(n, 1):.1f}초 · 평균 {l / max(n, 1):.0f}줄")
    return out
org_new = B.newest
print("== 예전 방식 (02시 발표만)"); B.newest = lambda *a: None; run(False)
B.NEW_BRK.reset(); B.newest = org_new
print("== 새 방식"); A = run(False)
print("실패", sum(isinstance(j, str) for j in A.values()), [j for j in A.values() if isinstance(j, str)][:2])
print("쓴 발표", {b: sum(1 for j in A.values() if not isinstance(j, str) and j["base"] == b) for b in {j["base"] for j in A.values() if not isinstance(j, str)}}, flush=True)
if time.time() - T0 > 300: sys.exit()
print("== 새 방식 (보관도 함께)"); F = run(True)
print("300줄만 받아도 같은 결과:", sum(1 for r in P if not isinstance(A[r], str) and not isinstance(F[r], str) and A[r]["days"] == F[r]["days"]), "/", len(P), "· 보관할 사본", len(B.FIRST), "곳", flush=True)
pack = {"days": {f"{r[0]}|{r[1]}": j for r, j in F.items() if not isinstance(j, str)}, "first": B.FIRST}
b = base64.b64encode(zlib.compress(json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode(), 9)).decode()
for i in range(0, len(b), 6000): print(f"@@{i // 6000:03d}:{b[i:i + 6000]}")
