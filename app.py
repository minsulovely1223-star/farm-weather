"""축산 기상위험 예보판 - 로컬 서버

실행:  python app.py          (실제 기상청 예보, .env 의 DATA_GO_KR_KEY 필요)
       python app.py --mock   (키 없이 예시 데이터로 화면 확인)
브라우저에서 http://localhost:8000 을 엽니다.
인증키는 이 컴퓨터의 .env 파일에만 저장되고, 브라우저로 전달되지 않습니다.
"""
import json
import math
import os
import random
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from stations import mid_codes, nearest

ROOT = os.path.dirname(os.path.abspath(__file__))
KST = timezone(timedelta(hours=9))
API = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst"
ASOS = "https://apis.data.go.kr/1360000/AsosDalyInfoService/getWthrDataList"
MID_TA = "https://apis.data.go.kr/1360000/MidFcstInfoService/getMidTa"
MID_LAND = "https://apis.data.go.kr/1360000/MidFcstInfoService/getMidLandFcst"
TIMEOUT = 30  # 답을 기다리는 시간(초)
NORMAL_RH = [60, 60, 58, 60, 65, 72, 80, 78, 72, 66, 64, 62]  # 월별 평년 상대습도(근사)
MOCK = "--mock" in sys.argv
PORT = int(os.environ.get("PORT", "8000"))
CACHE = {}  # (nx, ny, base) -> (저장시각, 결과)


def load_env():
    path = os.path.join(ROOT, ".env")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def base_datetime(now=None):
    """하루치 전체(TMX/TMN 포함)가 들어 있는 02시 발표를 사용. 02:15 전이면 전날 23시 발표."""
    now = now or datetime.now(KST)
    if now.hour > 2 or (now.hour == 2 and now.minute >= 15):
        return now.strftime("%Y%m%d"), "0200"
    return (now - timedelta(days=1)).strftime("%Y%m%d"), "2300"


def latest_issue(now=None):
    """가장 새로 나온 단기예보 발표 (02·05·08·11·14·17·20·23시, 발표 15분 뒤부터)."""
    t = (now or datetime.now(KST)) - timedelta(minutes=15)
    h = (t.hour + 1) // 3 * 3 - 1
    if h < 0:
        t, h = t - timedelta(days=1), 23
    return t.strftime("%Y%m%d"), f"{h:02d}00"


def num(text, none_words):
    """'강수없음', '1mm 미만', '30.0~50.0mm', '50.0mm 이상', '5.0cm' 같은 값을 숫자로."""
    t = str(text).strip()
    if not t or any(w in t for w in none_words):
        return 0.0
    if "미만" in t:
        return 0.5
    t = t.replace("mm", "").replace("cm", "").replace("이상", "").strip()
    if "~" in t:
        a, b = t.split("~")
        return (float(a) + float(b)) / 2
    try:
        return float(t)
    except ValueError:
        return 0.0


def thi(t, rh):
    return (1.8 * t + 32) - (0.55 - 0.0055 * rh) * (1.8 * t - 26)


# 단기예보 연장기간(02~14시 발표는 3일 뒤, 17~23시 발표는 4일 뒤)은 3시간 간격이고, 비·눈·바람을 양이 아니라 등급 번호로 줌 (기상청 「단기예보 서비스 개선에 따른 API 변경 알림」 2024.8.28.)
#   비 1: 시간당 3mm 미만, 2: 3~15mm, 3: 15mm 이상 · 눈 1: 시간당 1cm 미만, 2: 1cm 이상 · 바람 1: 4m/s 미만, 2: 4~9m/s, 3: 9m/s 이상
# 점수는 그 등급의 가장 작은 값으로 계산하고(적어도 이만큼), 화면에는 등급(q)을 글자로 보여 줌
GRADE = {"PCP": {1: 0.5, 2: 3.0, 3: 15.0}, "SNO": {1: 0.1, 2: 1.0}, "WSD": {1: 0.0, 2: 4.0, 3: 9.0}}


def grade_days(hours):
    """3시간 간격으로만 있는 날(등급으로 주는 날)의 날짜 모음."""
    by = {}
    for d, h in hours:
        by.setdefault(d, []).append(int(h[:2]))
    return {d for d, hs in by.items() if len(hs) >= 6 and all(h % 3 == 0 for h in hs)}


def grade(cat, text):
    """'2' 같은 등급 번호 → (번호, 가장 작은 값). 등급이 아니면(예: '강수없음', '1.0mm') None."""
    t = str(text).strip()
    return (int(t), GRADE[cat][int(t)]) if t.isdigit() and int(t) in GRADE[cat] else None


def to_grade(cat, x):
    """실제 양 → 등급 번호 (등급으로 주는 날의 0시 한 칸은 앞날에서 이어진 실제 값이라 번호로 바꿔 함께 셈)."""
    if cat != "WSD" and x <= 0:
        return 0
    return max([n for n, lo in GRADE[cat].items() if x >= lo], default=1)


def aggregate(items):
    """시간별 단기예보 항목 → 날짜별 요약."""
    hours = {}
    days = {}
    for it in items:
        d, h, c, v = it["fcstDate"], it["fcstTime"], it["category"], it["fcstValue"]
        hours.setdefault((d, h), {})[c] = v
        if c in ("TMX", "TMN"):
            days.setdefault(d, {})[c] = float(v)
    out = {}
    coarse = grade_days(hours)
    for (d, h), v in sorted(hours.items()):
        if "TMP" not in v:
            continue
        t = float(v["TMP"])
        rh = float(v.get("REH", 60))
        o = out.setdefault(d, {"date": d, "temps": [], "thiMax": -99, "rhAtThi": None,
                               "wind": 0.0, "rain": 0.0, "snow": 0.0, "pop": 0, "hours": 0,
                               "rhs": [], "sky": {}, "pty": set(), "rainMaxH": 0.0, "calmH": 0})
        o["temps"].append(t)
        o["hours"] += 1
        x = thi(t, rh)
        if x > o["thiMax"]:
            o["thiMax"], o["rhAtThi"] = round(x, 1), rh
        if d in coarse:
            q = o.setdefault("q", {"r": 0, "s": 0, "w": 0})
            if h == "0000":  # 0시 한 칸은 번호가 아니라 실제 값 (2026-12-28 발표 시각마다 받아 확인: 1.7m/s, 0.1, 강수없음 …)
                rn, sn = num(v.get("PCP", ""), ["강수없음"]), num(v.get("SNO", ""), ["적설없음"])
                ws = float(v.get("WSD", 0))
                g = {"r": to_grade("PCP", rn), "s": to_grade("SNO", sn), "w": to_grade("WSD", ws)}
            else:
                pcp, sno, wsd = (grade(c, v.get(c, "")) for c in ("PCP", "SNO", "WSD"))
                rn = pcp[1] if pcp else num(v.get("PCP", ""), ["강수없음"]) if "m" in str(v.get("PCP", "")) else 0.0
                sn = sno[1] if sno else num(v.get("SNO", ""), ["적설없음"]) if "m" in str(v.get("SNO", "")) else 0.0
                ws = wsd[1] if wsd else 0.0
                g = {k: x[0] if x else 0 for k, x in (("r", pcp), ("s", sno), ("w", wsd))}
            for k in q:
                q[k] = max(q[k], g[k])
        else:
            rn, sn = num(v.get("PCP", "강수없음"), ["강수없음"]), num(v.get("SNO", "적설없음"), ["적설없음"])
            ws = float(v.get("WSD", 0))
        o["wind"] = max(o["wind"], ws)
        o["rain"] += rn
        o["snow"] += sn
        o["pop"] = max(o["pop"], int(float(v.get("POP", 0))))
        o["rhs"].append(rh)
        sk = v.get("SKY", "1")
        o["sky"][sk] = o["sky"].get(sk, 0) + 1
        if v.get("PTY", "0") != "0":
            o["pty"].add(v["PTY"])
        o["rainMaxH"] = max(o["rainMaxH"], rn)
        # 서리 잘 생기는 새벽: 0~8시에 맑고(SKY 1) 바람 약한(2m/s 미만) 시간 수 (등급으로 주는 날은 2m/s 미만인지 알 수 없어 세지 않음)
        if d not in coarse and h < "0900" and v.get("SKY", "1") == "1" and float(v.get("WSD", 0)) < 2:
            o["calmH"] += 1
    res = []
    for d, o in sorted(out.items()):
        if o["hours"] < 6:  # 하루 중 일부 시간만 있는 날은 제외
            continue
        temps = o.pop("temps")
        o["tx"] = days.get(d, {}).get("TMX", max(temps))
        o["tn"] = days.get(d, {}).get("TMN", min(temps))
        o["rain"], o["snow"] = round(o["rain"], 1), round(o["snow"], 1)
        rhs = o.pop("rhs")
        o["rh"] = round(sum(rhs) / len(rhs))
        sky = o.pop("sky")
        o["sky"] = int(max(sky, key=sky.get))  # 1 맑음, 3 구름많음, 4 흐림
        pty = o.pop("pty")  # 1 비, 2 비/눈, 3 눈, 4 소나기
        o["ptype"] = "눈" if "3" in pty else "비/눈" if "2" in pty else "비" if pty else ""
        o["calm"] = 1 if o.pop("calmH") >= 3 else 0  # 1: 맑고 바람 약한 새벽이 3시간 이상 → 서리 잘 생김
        res.append(o)
    return res


def merge_issues(old, new):
    """앞 발표(02시)에 새 발표를 덮어씀: 새 발표가 시작하는 시각부터는 새 값, 이미 지난 시간은 앞 발표 값.
    하루 최고·최저(TMX·TMN)는 새 발표에 없으면 앞 발표 값을 쓰되, 오늘 남은 시간이 그보다 덥거나 추우면 그 기온으로."""
    first = min(i["fcstDate"] + i["fcstTime"] for i in new if i["category"] == "TMP")
    have = {(i["fcstDate"], i["category"]) for i in new}
    temps = {}
    for i in new:
        if i["category"] == "TMP":
            temps.setdefault(i["fcstDate"], []).append(float(i["fcstValue"]))
    keep = []
    for i in old:
        d, c = i["fcstDate"], i["category"]
        if c in ("TMX", "TMN"):
            if (d, c) not in have:
                pick = max if c == "TMX" else min
                keep.append({**i, "fcstValue": str(pick([float(i["fcstValue"]), *temps.get(d, [])]))})
        elif d + i["fcstTime"] < first:
            keep.append(i)
    return keep + new


def mock_items(nx, ny, base_date, base_time="0200"):
    """기상청 응답과 같은 형식의 예시 데이터 (계절은 현재 월 기준)."""
    rnd = random.Random(nx * 1000 + ny)
    month = int(base_date[4:6])
    mean = {1: -4, 2: -2, 3: 5, 4: 12, 5: 18, 6: 23, 7: 27, 8: 28, 9: 22, 10: 14, 11: 6, 12: -2}[month]
    start = datetime.strptime(base_date, "%Y%m%d")
    items, h0, last = [], int(base_time[:2]), 3 if base_time < "1700" else 4   # last: 등급으로 주는 날 (그다음 날은 0시 한 칸만)
    for dd in range(last + 2):
        shift = rnd.uniform(-4, 4) - (6 if month in (12, 1, 2) and dd == 2 else 0) + (4 if month in (7, 8) and dd == 1 else 0)
        for hh in range(24):
            if dd == 0 and hh <= h0 or dd == last and hh % 3 or dd > last and hh:
                continue
            t = mean + shift + 5 * math.sin((hh - 9) / 24 * 2 * math.pi)
            d = (start + timedelta(days=dd)).strftime("%Y%m%d")
            snowy = month in (12, 1, 2) and dd == 1 and 6 <= hh <= 14
            vals = {"TMP": round(t), "REH": rnd.randint(55, 90), "WSD": round(rnd.uniform(1, 9 if dd != 1 else 15), 1),
                    "PCP": "강수없음" if not (dd == 1 and 8 <= hh <= 12 and not snowy) else "5.0mm",
                    "SNO": "2.0cm" if snowy else "적설없음", "POP": 60 if dd == 1 else 20,
                    "SKY": 4 if dd == 1 else (3 if dd == 2 else 1),
                    "PTY": 3 if snowy else (1 if dd == 1 and 8 <= hh <= 12 else 0)}
            if dd == 3 and last == 4:  # 저녁 발표의 3일 뒤: 단위 없는 양
                vals.update(PCP="0" if hh < 12 else str(round(rnd.uniform(0, 2), 1)), SNO="0")
            if dd == last and hh:  # 비·눈·바람은 등급 번호 (0시 한 칸은 실제 값)
                vals.update(WSD=rnd.randint(1, 3), PCP="강수없음" if hh < 12 else str(rnd.randint(1, 2)), SNO="1" if month in (12, 1, 2) and hh >= 12 else "적설없음")
            for c, v in vals.items():
                items.append({"fcstDate": d, "fcstTime": f"{hh:02d}00", "category": c, "fcstValue": str(v)})
    return items


def call_api(url, service_name, params):
    service_key = os.environ.get("DATA_GO_KR_KEY", "").strip().strip('"').strip("'")
    if not service_key:
        raise RuntimeError(".env 파일에 DATA_GO_KR_KEY 가 없습니다. README 를 참고하세요.")
    service_key = urllib.parse.unquote(service_key)  # Encoding/Decoding 키 모두 허용
    q = urllib.parse.urlencode({"serviceKey": service_key, "pageNo": 1, "dataType": "JSON", **params})
    with urllib.request.urlopen(f"{url}?{q}", timeout=TIMEOUT) as r:
        raw = r.read().decode("utf-8")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        msg = f"인증키 오류 또는 '{service_name}' 활용신청 필요" if "SERVICE" in raw else raw[:200]
        raise RuntimeError(f"기상청 API 응답 오류: {msg}")
    head = data["response"]["header"]
    if head["resultCode"] == "03":  # NO_DATA
        return []
    if head["resultCode"] != "00":
        raise RuntimeError(f"{service_name} 오류 {head['resultCode']}: {head['resultMsg']}")
    return data["response"]["body"]["items"]["item"]


def f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def thi_obs(t, rh):
    return round(thi(t, rh), 1)


def mock_asos(stn, start, end):
    rnd = random.Random(stn)
    items, d = [], start
    while d <= end:
        m = d.month
        mean = {1: -4, 2: -2, 3: 5, 4: 12, 5: 18, 6: 23, 7: 27, 8: 28, 9: 22, 10: 14, 11: 6, 12: -2}[m] + rnd.uniform(-3, 3)
        ws = round(rnd.uniform(2, 10), 1)
        items.append({"tm": d.strftime("%Y-%m-%d"), "maxTa": round(mean + 5, 1), "minTa": round(mean - 5, 1),
                      "avgRhm": rnd.randint(50, 85), "minRhm": rnd.randint(30, 60), "sumRn": "" if rnd.random() < .6 else round(rnd.uniform(1, 40), 1),
                      "maxWs": ws, "maxInsWs": round(ws * 1.8, 1), "hr1MaxRn": "", "ddMefs": "", "avgTca": round(rnd.uniform(0, 10), 1)})
        d += timedelta(days=1)
    return items


# 새로 쌓인 눈(신적설)을 재는 관측소. 그 밖의 관측소는 이 값이 늘 비어 있어(2021~2026년 확인. 영월은 6년에 하루뿐이라 뺌) 0cm가 아니라 '자료 없음'으로 둠
SNOW_STN = {93, 108, 112, 115, 119, 131, 133, 136, 138, 143, 146, 152, 156, 159, 165, 168, 177, 184, 189}

OBS_STAT = {"rows": 0, "snowkey": 0}  # 빌드 기록용: 받은 줄 수, 그중 신적설(ddMefs) 항목이 있던 줄 수


def fetch_obs(lat, lon, start, end, rows=60):
    """과거 날짜: 가장 가까운 ASOS 지점의 일자료."""
    st = nearest(lat, lon)
    if MOCK:
        items = mock_asos(st["id"], start, end)
    else:
        items = call_api(ASOS, "기상청_지상(종관, ASOS) 일자료 조회서비스",
                         {"numOfRows": rows, "dataCd": "ASOS", "dateCd": "DAY", "stnIds": st["id"],
                          "startDt": start.strftime("%Y%m%d"), "endDt": end.strftime("%Y%m%d")})
    days = []
    for it in items:
        OBS_STAT["rows"] += 1
        OBS_STAT["snowkey"] += "ddMefs" in it
        tx, tn = f(it.get("maxTa"), None), f(it.get("minTa"), None)
        if tx is None or tn is None:
            continue
        # 눈: 그날 새로 쌓인 눈(일 최심신적설 ddMefs). 쌓여 있던 눈 깊이(ddMes)는 녹기 전까지 며칠씩 남아 '눈 온 날'이 부풀려짐.
        rain, snow, tca = f(it.get("sumRn")), f(it.get("ddMefs"), 0.0 if st["id"] in SNOW_STN else None), f(it.get("avgTca"))
        # gust: 일 최대순간풍속(잠깐 분 가장 센 바람), wind: 일 최대풍속(10분 평균)
        days.append({"date": it["tm"].replace("-", ""), "src": "obs", "tx": tx, "tn": tn,
                     "thiMax": thi_obs(tx, f(it.get("minRhm"), f(it.get("avgRhm"), 60))),
                     "rh": round(f(it.get("avgRhm"), 60)), "wind": f(it.get("maxWs")), "gust": f(it.get("maxInsWs"), None), "rain": rain,
                     "rainMaxH": f(it.get("hr1MaxRn")), "snow": snow, "pop": None,
                     "sky": 4 if tca >= 8 else 3 if tca >= 5 else 1,
                     "ptype": "눈" if (snow or 0) > 0 else "비" if rain > 0 else ""})
    return days, st


def mid_tmfc(now=None):
    """중기예보 발표시각: 2026.11.26 부터 하루 1번 18시 발표 (공공데이터포털 '기상청_중기예보 조회서비스' 안내).
    그 전에는 06·18시 두 번이었음. 발표 후 10분 여유를 두고, 그 전이면 전날 18시 발표분."""
    now = now or datetime.now(KST)
    if now.hour > 18 or (now.hour == 18 and now.minute >= 10):
        return now.strftime("%Y%m%d") + "1800"
    return (now - timedelta(days=1)).strftime("%Y%m%d") + "1800"


def mock_mid(tmfc):
    rnd = random.Random(int(tmfc))
    m = int(tmfc[4:6])
    mean = {1: -4, 2: -2, 3: 5, 4: 12, 5: 18, 6: 23, 7: 27, 8: 28, 9: 22, 10: 14, 11: 6, 12: -2}[m]
    ta, land = {}, {}
    for n in range(3, 11):
        sh = rnd.uniform(-5, 4) - (7 if n == 6 and m in (12, 1, 2) else 0)
        ta[f"taMin{n}"], ta[f"taMax{n}"] = round(mean - 5 + sh), round(mean + 5 + sh)
        wf = rnd.choice(["맑음", "구름많음", "흐림", "흐리고 비" if m not in (12, 1, 2) else "흐리고 눈"])
        if n <= 7:
            land[f"wf{n}Am"], land[f"wf{n}Pm"] = wf, wf
            land[f"rnSt{n}Am"] = land[f"rnSt{n}Pm"] = 70 if "비" in wf or "눈" in wf else rnd.randint(0, 30)
        else:
            land[f"wf{n}"], land[f"rnSt{n}"] = wf, 70 if "비" in wf or "눈" in wf else rnd.randint(0, 30)
    return [ta], [land]


def fetch_mid(sido, sgg, lat, lon):
    """중기예보: 발표일 기준 3~10일 뒤 최고/최저기온·날씨·강수확률. 강수량·적설·풍속은 제공되지 않음."""
    land_code, temp = mid_codes(sido, sgg, lat, lon)
    if not MOCK:  # 최신 발표분(18시)이 아직 없으면 하루 앞의 18시 발표분
        for back in range(2):
            tmfc = (datetime.strptime(mid_tmfc(), "%Y%m%d%H%M") - timedelta(days=back)).strftime("%Y%m%d%H%M")
            key = ("mid", land_code, temp["code"], tmfc)
            if key in CACHE and time.time() - CACHE[key][0] < 3600:
                return CACHE[key][1]
            try:
                ta = call_api(MID_TA, "기상청_중기예보 조회서비스", {"numOfRows": 10, "regId": temp["code"], "tmFc": tmfc})
            except RuntimeError as e:
                if "오류 99" in str(e):  # 조회 가능 기간(1일) 밖 → 다른 발표분 시도
                    ta = []
                else:
                    raise
            if ta:
                break
        else:
            raise RuntimeError("중기예보 자료 없음 (최근 2일 발표분)")
        ld = call_api(MID_LAND, "기상청_중기예보 조회서비스", {"numOfRows": 10, "regId": land_code, "tmFc": tmfc}) if land_code else []
        return _mid_result(tmfc, temp, land_code, ta, ld, key)
    tmfc = mid_tmfc()
    key = ("mid", land_code, temp["code"], tmfc)
    hit = CACHE.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    ta, ld = mock_mid(tmfc)
    return _mid_result(tmfc, temp, land_code, ta, ld, key)


def _mid_result(tmfc, temp, land_code, ta, ld, key):
    ta, ld = (ta[0] if ta else {}), (ld[0] if ld else {})
    base = datetime.strptime(tmfc[:8], "%Y%m%d")
    days = []
    for n in range(3, 11):
        if f"taMax{n}" not in ta or ta.get(f"taMax{n}") in ("", None):
            continue
        tx, tn = f(ta[f"taMax{n}"]), f(ta[f"taMin{n}"])
        d = base + timedelta(days=n)
        wf = " ".join(str(ld.get(k, "")) for k in (f"wf{n}Am", f"wf{n}Pm", f"wf{n}")).strip()
        pops = [int(f(ld.get(k), -1)) for k in (f"rnSt{n}Am", f"rnSt{n}Pm", f"rnSt{n}")]
        rh = NORMAL_RH[d.month - 1]
        days.append({"date": d.strftime("%Y%m%d"), "src": "mid", "tx": tx, "tn": tn,
                     "thiMax": round(thi(tx, max(30, rh - 15)), 1), "rh": None,
                     "wind": None, "rain": None, "rainMaxH": None, "snow": None,
                     "pop": max(pops) if max(pops) >= 0 else None, "wf": wf.split(" ")[-1] if wf else "",
                     "sky": 4 if "흐" in wf else 3 if "구름" in wf else 1,
                     "ptype": "비/눈" if "비/눈" in wf or "눈/비" in wf else "눈" if "눈" in wf else "비" if ("비" in wf or "소나기" in wf) else ""})
    res = {"tmFc": f"{tmfc[:8]} {tmfc[8:10]}:00", "temp": temp, "land": land_code, "days": days}
    CACHE[key] = (time.time(), res)
    return res


def fetch_range(nx, ny, lat, lon, start, ndays, sido="", sgg=""):
    today = datetime.now(KST).date()
    end = start + timedelta(days=ndays - 1)
    out, info = [], {"nx": nx, "ny": ny, "mock": MOCK}
    if start < today:
        o_end = min(end, today - timedelta(days=1))
        obs, st = fetch_obs(lat, lon, start, o_end)
        out += obs
        info["station"] = st
    if end >= today:
        fc = fetch_forecast(nx, ny)
        info["base"] = fc["base"]
        want = {(start + timedelta(days=i)).strftime("%Y%m%d") for i in range(ndays)}
        short = [dict(d, src="fcst") for d in fc["days"] if d["date"] in want]
        out += short
        have = {d["date"] for d in fc["days"]}
        if want - have - {d["date"] for d in out}:
            try:
                mid = fetch_mid(sido, sgg, lat, lon)
                info["mid"] = {k: mid[k] for k in ("tmFc", "temp", "land")}
                out += [d for d in mid["days"] if d["date"] in want and d["date"] not in have]
            except Exception as e:  # 중기예보 실패해도 단기예보는 보여줌
                info["midError"] = str(e)
    info["days"] = sorted(out, key=lambda d: d["date"])
    info["lastForecast"] = (today + timedelta(days=10)).strftime("%Y%m%d")
    return info


def call_issue(nx, ny, issue, rows=1500):
    """단기예보 한 발표분의 항목들 (날짜·시각 순서로 옴)."""
    if MOCK:
        return mock_items(nx, ny, *issue)[:rows]
    return call_api(API, "기상청_단기예보 조회서비스", {"numOfRows": rows, "base_date": issue[0], "base_time": issue[1], "nx": nx, "ny": ny})


def first_day(nx, ny, issue):
    """그 발표의 첫날 값만. 받는 시간이 줄 수에 비례해, 첫날이 다 들어가는 앞 300줄만 받음 (다 들어 있지 않으면 전부 받음)."""
    items = call_issue(nx, ny, issue, 300)
    ds = [i["fcstDate"] for i in items]
    if ds and ds == sorted(ds) and ds[-1] > ds[0]:
        return [i for i in items if i["fcstDate"] == ds[0]]
    return call_issue(nx, ny, issue)


def newest_issue(nx, ny, issue, call=call_issue):
    """새 발표의 항목들. 3일 뒤까지 다 오지 않았으면(덜 온 응답·아직 없음) None."""
    items = call(nx, ny, issue)
    end = (datetime.strptime(issue[0], "%Y%m%d") + timedelta(days=3)).strftime("%Y%m%d")
    return items if any(i["category"] == "TMP" and i["fcstDate"] >= end for i in items) else None


def fetch_forecast(nx, ny, issues=None, keep=False, ask=None, newest=None):
    """단기예보 날짜별 요약. 하루 전체가 든 02시 발표에, 그 뒤 새로 나온 발표가 있으면 덮어씀.
    issues: (02시 발표, 가장 새 발표) · keep: 02시 발표만으로 낸 값도 first 에 담음(예보 보관용)
    ask(함수, …): 꼭 필요한 호출을 하는 방법(다시 묻기 등) · newest(nx, ny, 발표): 새 발표 받기. 못 받으면 None → 02시 발표만 씀"""
    first, last = issues or (base_datetime(), latest_issue())
    key = (nx, ny, first, last, keep)
    hit = CACHE.get(key)
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    ask = ask or (lambda fn, *a: fn(*a))
    new = None
    if last != first:
        try:
            new = (newest or newest_issue)(nx, ny, last)
        except Exception as e:
            print("새 발표를 못 받아 앞 발표만 씀:", str(e)[:80])
    used = last if new else first
    if new:
        old = ask(call_issue, nx, ny, first) if keep else ask(first_day, nx, ny, first)
        days = aggregate(merge_issues(old, new))
    else:
        old = ask(call_issue, nx, ny, first)
        days = aggregate(old)
    result = {"nx": nx, "ny": ny, "base": f"{used[0]} {used[1][:2]}:{used[1][2:]}", "mock": MOCK, "days": days}
    if keep:
        result["first"] = aggregate(old) if new else days
    if used == last:  # 새 발표를 못 받은 것은 담아 두지 않음 → 다음에 다시 물음
        CACHE[key] = (time.time(), result)
    return result


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=os.path.join(ROOT, "site"), **kw)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/forecast":
            q = urllib.parse.parse_qs(u.query)
            try:
                nx, ny = int(q["nx"][0]), int(q["ny"][0])
                if not (1 <= nx <= 149 and 1 <= ny <= 253):
                    raise ValueError
            except (KeyError, ValueError):
                return self.send_json(400, {"error": "nx, ny 값이 올바르지 않습니다."})
            try:
                return self.send_json(200, fetch_forecast(nx, ny))
            except Exception as e:  # 화면에 원인을 보여주기 위해 메시지 전달
                return self.send_json(502, {"error": str(e)})
        if u.path == "/api/range":
            q = urllib.parse.parse_qs(u.query)
            try:
                nx, ny = int(q["nx"][0]), int(q["ny"][0])
                lat, lon = float(q["lat"][0]), float(q["lon"][0])
                start = datetime.strptime(q["start"][0], "%Y%m%d").date()
                ndays = max(1, min(11, int(q.get("days", ["5"])[0])))
                sido, sgg = q.get("sido", [""])[0], q.get("sgg", [""])[0]
                if not (1 <= nx <= 149 and 1 <= ny <= 253 and 32 < lat < 39.5 and 124 < lon < 132):
                    raise ValueError
            except (KeyError, ValueError):
                return self.send_json(400, {"error": "지역 또는 날짜 값이 올바르지 않습니다."})
            try:
                return self.send_json(200, fetch_range(nx, ny, lat, lon, start, ndays, sido, sgg))
            except Exception as e:
                return self.send_json(502, {"error": str(e)})
        if u.path in ("/", "/index.html", "/crop.html", "/regions.js") or u.path.startswith("/data/"):
            return super().do_GET()
        self.send_error(404)

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def self_check():
    """세 API를 청주 기준으로 한 번씩 불러 결과만 출력 (키 값은 출력하지 않음)."""
    k = os.environ.get("DATA_GO_KR_KEY", "")
    print(f".env 인증키: {'있음 (' + str(len(k)) + '자)' if k else '없음 - .env 파일 위치와 DATA_GO_KR_KEY= 줄을 확인하세요'}")
    if not k:
        return
    today = datetime.now(KST).date()
    tests = [
        ("단기예보", lambda: f"{len(fetch_forecast(69, 107)['days'])}일치 수신"),
        ("중기예보", lambda: (lambda m: f"{len(m['days'])}일치 수신 (발표 {m['tmFc']})")(fetch_mid("충청북도", "청주시", 36.6424, 127.489))),
        ("ASOS 일자료", lambda: (lambda r: f"{len(r[0])}일치 수신 ({r[1]['name']} 관측소)")(
            fetch_obs(36.6424, 127.489, today - timedelta(days=3), today - timedelta(days=1)))),
    ]
    ok = 0
    for name, fn in tests:
        try:
            print(f"[정상] {name}: {fn()}")
            ok += 1
        except Exception as e:
            print(f"[오류] {name}: {e}")
    print(f"\n{ok}/3 정상." + (" python app.py 로 대시보드를 실행하세요." if ok == 3 else " 오류 문구를 알려주세요."))


if __name__ == "__main__":
    load_env()
    if "--check" in sys.argv:
        self_check()
        sys.exit(0)
    print(f"축산 기상위험 예보판: http://localhost:{PORT}  ({'예시 데이터' if MOCK else '기상청 실데이터'})")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
