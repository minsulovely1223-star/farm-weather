"""태풍정보 API 응답 형태 점검 (키 값은 출력하지 않음). 샘플 브랜치 점검용."""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
KST = timezone(timedelta(hours=9))
key = urllib.parse.unquote(os.environ.get("DATA_GO_KR_KEY", "").strip())
base = "https://apis.data.go.kr/1360000/TyphoonInfoService/"
now = datetime.now(KST)
ranges = [((now - timedelta(days=2)).strftime("%Y%m%d"), now.strftime("%Y%m%d")),
          ("20250901", "20250930"), ("20250701", "20250731"), ("20240815", "20240831")]
for op in ["getTyphoonInfo", "getTyphoonInfoList", "getTyphoonFcst"]:
    for fr, to in ranges:
        q = urllib.parse.urlencode({"serviceKey": key, "pageNo": 1, "numOfRows": 50, "dataType": "JSON", "fromTmFc": fr, "toTmFc": to})
        try:
            raw = urllib.request.urlopen(base + op + "?" + q, timeout=30).read().decode("utf-8")
            try:
                js = json.loads(raw); h = js["response"]["header"]; body = js["response"].get("body", {})
                items = (body.get("items") or {}).get("item") if isinstance(body.get("items"), dict) else body.get("items")
                if isinstance(items, dict): items = [items]
                print(f"{op} {fr}~{to}: {h['resultCode']} {h['resultMsg']} total={body.get('totalCount')}")
                if items:
                    print("   키:", ", ".join(items[0].keys()))
                    print("   예1:", json.dumps({k: items[0][k] for k in list(items[0])[:30]}, ensure_ascii=False)[:900])
                    if len(items) > 1:
                        print("   예2:", json.dumps({k: items[-1][k] for k in list(items[-1])[:30]}, ensure_ascii=False)[:600])
                    break
            except Exception:
                print(f"{op} {fr}~{to}: JSON 아님 → {raw[:200]!r}")
        except Exception as e:
            print(f"{op} {fr}~{to}: 요청 실패 {e}")
