"""기상특보 조회서비스 응답 형태 확인용 (샘플 브랜치 전용, 확인 후 삭제)"""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
key = urllib.parse.unquote(os.environ.get("DATA_GO_KR_KEY", "").strip().strip('"').strip("'"))
now = datetime.now(timezone(timedelta(hours=9)))
base = "https://apis.data.go.kr/1360000/WthrWrnInfoService/"
for op, extra in [("getPwnStatus", {}), ("getWthrWrnList", {"fromTmFc": (now - timedelta(days=3)).strftime("%Y%m%d"), "toTmFc": now.strftime("%Y%m%d")}),
                  ("getPwnCd", {"fromTmFc": (now - timedelta(days=3)).strftime("%Y%m%d"), "toTmFc": now.strftime("%Y%m%d")})]:
    q = urllib.parse.urlencode({"serviceKey": key, "pageNo": 1, "numOfRows": 5, "dataType": "JSON", **extra})
    try:
        raw = urllib.request.urlopen(f"{base}{op}?{q}", timeout=30).read().decode("utf-8")
        try:
            j = json.loads(raw); h = j["response"]["header"]
            items = (((j["response"].get("body") or {}).get("items") or {}) or {}).get("item") if h["resultCode"] == "00" else None
            print(op, h["resultCode"], h["resultMsg"])
            if items:
                it = items[0] if isinstance(items, list) else items
                print("  keys:", list(it.keys()))
                for k, v in it.items():
                    print(f"  {k} = {str(v)[:400]!r}")
        except json.JSONDecodeError:
            print(op, "NOT JSON:", raw[:200].replace(key, "***"))
    except Exception as e:
        print(op, "ERROR", str(e)[:200])
