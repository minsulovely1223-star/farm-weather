"""농업기상 관측(공공데이터포털 15078057) 연결 시험: python ops/agri_check.py
GitHub 비밀값 DATA_GO_KR_KEY 로 관측소 몇 곳의 최근 7일 일자료를 불러 봄.
실행 기록은 공개라 인증키·요청 주소는 찍지 않고, 받은 날 수와 마지막 날 값(공개 관측값)만 찍음."""
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app  # noqa: E402
import build_data as B  # noqa: E402

TEST = ["760380A001", "441707D001", "520821F001", "232803A001"]  # 안동 송천동 · 수원 서둔동 · 나주 금천면 · 평창 여만리

key = os.environ.get("DATA_GO_KR_KEY", "").strip()
if not key:
    print("::error::이 실행에 인증키(DATA_GO_KR_KEY)가 없어요")
    sys.exit(1)
st = {s[0]: s for s in json.load(open(os.path.join(B.ROOT, "agri_stations.json"), encoding="utf-8"))["stations"]}
today = datetime.now(app.KST).date()
a, b = today - timedelta(days=7), today - timedelta(days=1)

# 1) 응답 모양 (XML 인지 JSON 인지) 한 번 보기 — 응답에는 인증키가 들어 있지 않음
q = urllib.parse.urlencode({"serviceKey": urllib.parse.unquote(key), "Page_No": 1, "Page_Size": 2, "begin_Date": b.isoformat(),
                            "end_Date": b.isoformat(), "obsr_Spot_Cd": TEST[0]})
try:
    with urllib.request.urlopen(f"{B.AGRI_URL}?{q}", timeout=20) as r:
        raw = r.read().decode("utf-8", "replace")
except urllib.error.HTTPError as e:
    raw = f"(HTTP {e.code}) " + e.read().decode("utf-8", "replace")
except Exception as e:
    raw = f"(연결 오류) {str(e)[:100]}"
print("응답 앞부분:", " ".join(raw.split())[:500].replace(key, "***"))

# 2) 화면에 쓰는 것과 같은 함수로 불러 보기
ok = 0
for cd in TEST:
    name = st[cd][1] if cd in st else cd
    try:
        days = B.agri_call(cd, a, b)
        print(f"{name}({cd}): {a}~{b} 중 {len(days)}일 받음 · 마지막 {days[-1] if days else '없음'}")
        ok += 1 if days else 0
    except B.AgriStop as e:
        print(f"::error::{name}: 멈춤 · {e}")
        break
    except Exception as e:
        print(f"::error::{name}: {str(e)[:150]}")
print(f"결과: {ok}/{len(TEST)}곳 받음")
sys.exit(0 if ok else 1)
