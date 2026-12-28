"""시험용: 고친 새 발표 쓰기를 실제 기상청 자료로 돌려 봄 (사이트와 무관, 반영하지 않음). 날씨 값·걸린 시간만 출력."""
import base64, json, os, sys, time, zlib
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app, build_data as B
B.OUT = "/tmp/out"; B.ARCH_OUT = "/tmp/new"; B.ARCH_IN = "/tmp/none"
R = [(s, g[0], g[1], g[2]) for s, l in B.load_regions().items() for g in l]
B.set_issues()
print("발표", B.ISSUES, "동시", B.REG_WORKERS, "쉼", B.WAIT, flush=True)
def run(name, P, keep=False):
    B.KEEP_FIRST = keep; app.CACHE.clear(); B.NEW_BRK.reset(); B.REG_BRK.reset(); t = time.time(); out = {}
    def one(r):
        try: return r, B.build_region(*r)
        except Exception as e: return r, str(e)[:80]
    with ThreadPoolExecutor(B.REG_WORKERS) as ex:
        for r, j in ex.map(one, P): out[r] = j
    d = time.time() - t; ok = [j for j in out.values() if not isinstance(j, str)]
    print(f"{name}: {len(P)}곳 {d:.0f}초 → 229곳이면 {d / len(P) * 229 / 60:.1f}분 · 실패 {len(P) - len(ok)} · 새 발표 못 받음 {sum(j['base'] != ok[0]['base'] and j['base'].endswith('02:00') for j in ok) if ok else '-'} · 중기 오류 {sum('midError' in j for j in ok)}", flush=True)
    return out
P = R[::6]
new = B.newest
A = run("새 방식", P)
B.newest = lambda *a: None; run("02시 발표만", P); B.newest = new
F = run("새 방식 + 보관", P, True)
print("300줄만 받아도 같은 결과:", sum(1 for r in P if not isinstance(A[r], str) and not isinstance(F[r], str) and A[r]["days"] == F[r]["days"]), "/", len(P), "· 보관할 사본", len(B.FIRST), "곳", flush=True)
pack = {"days": {f"{r[0]}|{r[1]}": j for r, j in F.items() if not isinstance(j, str)}, "first": B.FIRST}
b = base64.b64encode(zlib.compress(json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode(), 9)).decode()
for i in range(0, len(b), 6000): print(f"@@{i // 6000:03d}:{b[i:i + 6000]}")
