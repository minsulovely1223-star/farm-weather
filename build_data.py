"""전국 시군구 예보 파일 만들기 (GitHub Actions 가 3시간마다 실행)

  python build_data.py          → site/data/ 에 지역별 예보 JSON 생성 (DATA_GO_KR_KEY 필요)
  python build_data.py --mock   → 키 없이 예시 데이터로 생성 (시험용)
"""
import gzip
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import app  # 기상청 API 호출·가공 함수 재사용
import stations

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "site", "data")
T0 = time.monotonic()
OBS_BUDGET = 35 * 60  # 관측 자료의 예전 기간은 시작 35분까지만 받음 (남은 것은 다음 실행에 이어서) → 실행이 시간 제한에 걸리지 않게
# 실행 점검용 숫자 (개수만. 공개 기록에 남아도 되는 것만 넣음). 환경변수 BUILD_STATUS 경로에 저장 → 워크플로 '점검' 단계가 읽음
STATUS = {"regions": {}, "mid": {}, "obs": {}, "typhoon": None, "warn": None, "stop": None, "firstError": None, "min": {}}


class Down(Exception):
    """기상청이 계속 응답하지 않아 더 묻지 않고 멈춤."""


class Breaker:
    """연속 n번 실패하면(중간에 성공이 한 번도 없으면) '기상청 응답 없음'으로 보고 그 뒤 호출을 바로 멈춤.
    기상청 장애 때 지역마다 다섯 번씩 다시 묻느라 몇 시간씩 붙잡히는 것을 막음."""

    def __init__(self, n):
        self.n, self.lock = n, threading.Lock()
        self.reset()

    def reset(self):
        self.run, self.down = 0, False

    def done(self, good, err=None):
        with self.lock:
            self.run = 0 if good else self.run + 1
            if self.run >= self.n:
                self.down = True
            if err is not None and not STATUS["firstError"]:
                STATUS["firstError"] = str(err)[:120]


REG_BRK = Breaker(20)  # 예보: 20곳 연속 실패
OBS_BRK = Breaker(10)  # 관측: 관측소 10곳 연속 실패
NEW_BRK = Breaker(10)  # 새 발표: 10곳 연속 못 받으면 나머지는 02시 발표만 씀
KEEP_FIRST = False     # 이번 실행에서 02시 발표 사본을 만들지 (set_issues 가 정함)
ISSUES = None          # (02시 발표, 가장 새 발표). 한 번 정해 모든 지역이 같은 발표를 쓰게 함
FIRST = {}             # 예보 보관용: 지역 → 02시 발표만으로 낸 날짜별 값 (오늘 사본이 아직 없을 때만 채움)


def save_status():
    path = os.environ.get("BUILD_STATUS")
    STATUS["min"]["total"] = round((time.monotonic() - T0) / 60, 1)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(STATUS, f, ensure_ascii=False)


def load_regions():
    src = open(os.path.join(ROOT, "site", "regions.js"), encoding="utf-8").read()
    body = src[src.index("{", src.index("const REGIONS")):src.index("};") + 1]
    body = re.sub(r"\[\"([^\"]+)\",", r'["\1",', body)
    return json.loads(body)


def to_grid(lat, lon):
    """기상청 단기예보 격자 변환 (regions.js 의 toGrid 와 같은 식)."""
    RE, D = 6371.00877 / 5.0, math.pi / 180
    s1, s2, olon, olat = 30 * D, 60 * D, 126 * D, 38 * D
    sn = math.log(math.cos(s1) / math.cos(s2)) / math.log(math.tan(math.pi / 4 + s2 / 2) / math.tan(math.pi / 4 + s1 / 2))
    sf = math.tan(math.pi / 4 + s1 / 2) ** sn * math.cos(s1) / sn
    ro = RE * sf / math.tan(math.pi / 4 + olat / 2) ** sn
    ra = RE * sf / math.tan(math.pi / 4 + lat * D / 2) ** sn
    th = lon * D - olon
    th = th - 2 * math.pi if th > math.pi else th + 2 * math.pi if th < -math.pi else th
    th *= sn
    return math.floor(ra * math.sin(th) + 43 + 0.5), math.floor(ro - ra * math.cos(th) + 136 + 0.5)


# 기상청 서버는 평소에도 4번 중 1번쯤 답 없이 10초 뒤에 끊음 (2026-12-28 재 봄: 하나씩 불러도 같고, 여덟씩 불러도 늘지 않음)
#  → 처음 끊긴 것은 바로 다시 부르고, 거듭 끊기면 쉬었다가 부름. 지역 예보는 여덟 곳씩 함께 받음
WAIT = (0.5, 3, 8, 15)
REG_WORKERS = 8


def retry(fn, *a, brk=None):
    for i in range(5):
        if brk and brk.down:
            raise Down("기상청 응답 없음으로 멈춤")
        try:
            return fn(*a)
        except Exception:
            if i == 4:
                raise
            time.sleep(WAIT[i])


def newest(nx, ny, issue):
    """새 발표 받기 (네 번까지). 못 받으면 None → 그 지역은 02시 발표만 씀."""
    for i in range(4):
        if NEW_BRK.down or REG_BRK.down:
            return None
        try:
            items = app.newest_issue(nx, ny, issue)
        except Exception:
            if i < 3:
                time.sleep(WAIT[i])
            continue
        NEW_BRK.done(bool(items))
        return items
    NEW_BRK.done(False)
    return None


def set_issues(now=None):
    """이번 실행에서 쓸 발표를 정함. 돌려주는 값: 오늘 02시 발표 사본을 아직 보관하지 않았으면 True."""
    global ISSUES
    ISSUES = (app.base_datetime(now), app.latest_issue(now))
    day, hh = ISSUES[0]
    FIRST.clear()
    NEW_BRK.reset()
    return bool(ARCH_OUT) and hh == "0200" and not (ARCH_IN and os.path.exists(os.path.join(ARCH_IN, "fc", day[:4], day + ".json.gz")))


def build_one(sido, sgg, lat, lon):
    nx, ny = to_grid(lat, lon)
    out = {"sido": sido, "sgg": sgg, "nx": nx, "ny": ny}
    fc = app.fetch_forecast(nx, ny, ISSUES, KEEP_FIRST, ask=lambda fn, *a: retry(fn, *a, brk=REG_BRK), newest=newest)
    days = [dict(d, src="fcst") for d in fc["days"]]
    out["base"] = fc["base"]
    have, mid_days = {d["date"] for d in days}, []
    try:
        mid = retry(app.fetch_mid, sido, sgg, lat, lon)
        mid_days = mid["days"]
        days += [d for d in mid["days"] if d["date"] not in have]
        out["mid"] = {"tmFc": mid["tmFc"], "temp": mid["temp"]["name"]}
    except Exception as e:  # 중기예보가 실패해도 단기예보는 저장
        out["midError"] = str(e)[:200]
    out["days"] = sorted(days, key=lambda d: d["date"])
    if "first" in fc:
        f0 = [dict(d, src="fcst") for d in fc["first"]]
        got = {d["date"] for d in f0}
        FIRST[f"{sido}|{sgg}"] = sorted(f0 + [d for d in mid_days if d["date"] not in got], key=lambda d: d["date"])
    path = os.path.join(OUT, sido)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, f"{sgg}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    return out


def build_region(*r):
    """한 지역 예보 + 연속 실패 세기 (기상청 장애 감지)."""
    if REG_BRK.down:
        raise Down("기상청 응답 없음으로 멈춤")
    try:
        out = build_one(*r)
    except Down:
        raise
    except Exception as e:
        REG_BRK.done(False, e)
        raise
    REG_BRK.done(True)
    return out


def again_new(done, rounds=2):
    """새 발표나 중기예보를 못 받은 지역을 끝에 다시 받음 (두 번까지). done 과 지역 파일을 바꾸고, 다 채워진 곳 수를 돌려줌.
    새 발표가 아직 없거나(NEW_BRK), 중기예보가 통째로 안 되거나(40곳 넘게 실패), 이미 25분 넘게 걸렸으면 묻지 않음.
    이미 받은 것은 CACHE 에 있어 다시 묻지 않음. 실패하면 앞에서 받은 것을 그대로 둠."""
    last = f"{ISSUES[1][0]} {ISSUES[1][1][:2]}:{ISSUES[1][1][2:]}"
    mid_ok = sum("midError" in j for j in done.values()) <= 40
    got = 0

    def lacks(j):
        return (j.get("base") != last and not NEW_BRK.down) or ("midError" in j and mid_ok)

    def one(r):
        try:
            return r, build_region(*r)
        except Exception:
            return r, None

    for _ in range(rounds):
        rest = [r for r, j in done.items() if lacks(j)]
        if not rest or REG_BRK.down or time.monotonic() - T0 > 25 * 60:
            break
        time.sleep(5)
        with ThreadPoolExecutor(max_workers=REG_WORKERS) as ex:
            for r, j in ex.map(one, rest):
                if j:
                    done[r] = j
                    got += j.get("base") == last and "midError" not in j
    return got


OBS_PREV = "https://minsulovely1223-star.github.io/farm-weather/data/obs"
OBS_RECENT = 45  # 최근 며칠은 매번 다시 받음 (기상청이 나중에 값을 고치는 경우 대비)
OBS_V = 2  # 관측 파일 형식 번호. 2: 관측소별 폴더에 연도별 파일 + meta.json, 눈은 신적설(ddMefs). 번호가 다르면 지난 파일을 쓰지 않고 새로 받음.


def _ymd(d):
    return d.strftime("%Y%m%d")


def _date(s):
    from datetime import date
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def _get_json(url):
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def obs_prev(sid, a, b):
    """지난번 배포한 관측 파일 중 a~b 해의 자료 (있으면 이어 붙여서 API 호출을 줄임).
    형식이 다르거나 하나라도 못 읽으면 None → 처음부터 새로 받음. 시험할 때는 OBS_PREV_URL 로 바꿀 수 있음."""
    base = os.environ.get("OBS_PREV_URL") or ("" if app.MOCK else OBS_PREV)
    if not base:
        return None
    try:
        m = _get_json(f"{base}/{sid}/meta.json")
        cov, years = m.get("cov"), m.get("years")
        if m.get("v") != OBS_V or not (isinstance(cov, list) and len(cov) == 2 and all(re.fullmatch(r"\d{8}", str(x)) for x in cov)):
            return None
        if not (isinstance(years, list) and all(isinstance(y, int) for y in years)):
            return None
        days = []
        for y in years:
            if a.year <= y <= b.year:
                j = _get_json(f"{base}/{sid}/{y}.json")
                if j.get("v") != OBS_V:
                    return None
                days += [d for d in j.get("days") or [] if isinstance(d, dict) and re.fullmatch(rf"{y}\d{{4}}", str(d.get("date", "")))]
        g = str(m.get("g") or "")   # 이날부터는 최대순간풍속(gust)도 들어 있음 (2026-12 전에 만든 파일에는 없음)
        return {"days": days, "cov": cov, "g": g if re.fullmatch(r"\d{8}", g) else None} if days else None
    except Exception:
        return None


def obs_chunks(a, b):
    """API 한 번에 1년(366일) 이하로 나눔."""
    from datetime import timedelta
    out = []
    while a <= b:
        z = min(b, a + timedelta(days=365))
        out.append((a, z))
        a = z + timedelta(days=1)
    return out


def build_obs(regions):
    """피해일 조회·5년 기록용: 시군구별 가장 가까운 ASOS 관측소의 일자료 (5년 전 1월 1일 ~ 어제).
    지난번 파일에 이어 붙이고, 최근 45일과 빠진 기간만 새로 받음 (최대순간풍속이 없는 예전 기간도 빠진 것으로 보고 채움)."""
    from datetime import date, timedelta
    from stations import STATIONS, nearest
    today = datetime.now(app.KST).date()
    start, end = date(today.year - 5, 1, 1), today - timedelta(days=1)
    recent = max(start, end - timedelta(days=OBS_RECENT - 1))
    mp, need = {}, {}
    for sido, sgg, lat, lon in regions:
        st = nearest(lat, lon)
        mp[f"{sido}|{sgg}"] = st
        need[st["id"]] = st
    pos = {s[0]: (s[2], s[3]) for s in STATIONS}
    out = os.path.join(OUT, "obs")
    os.makedirs(out, exist_ok=True)
    calls, late = [0], [0]
    OBS_BRK.reset()

    def write(sid, st, days, cov, g):
        """관측소 폴더에 연도별 파일과 meta.json (화면은 필요한 해만 받음). h: 파일 내용 표시값 → 바뀐 해만 새로 받게."""
        days = sorted((d for d in days.values() if start <= _date(d["date"]) <= end), key=lambda d: d["date"])
        if sid not in app.SNOW_STN:  # 눈을 재지 않는 관측소: 예전에 0으로 저장한 값도 '자료 없음'으로
            days = [d if d.get("snow") else {**d, "snow": None} for d in days]
        dd = os.path.join(out, str(sid))
        os.makedirs(dd, exist_ok=True)
        by = {}
        for d in days:
            by.setdefault(int(d["date"][:4]), []).append(d)
        h = {}
        for y, lst in by.items():
            txt = json.dumps({"v": OBS_V, "days": lst}, ensure_ascii=False, separators=(",", ":"))
            with open(os.path.join(dd, f"{y}.json"), "w", encoding="utf-8") as f:
                f.write(txt)
            h[str(y)] = hashlib.sha1(txt.encode("utf-8")).hexdigest()[:8]
        with open(os.path.join(dd, "meta.json"), "w", encoding="utf-8") as f:
            json.dump({"v": OBS_V, "station": st, "cov": cov, "g": g, "years": sorted(by), "h": h}, f, ensure_ascii=False, separators=(",", ":"))
        return len(days)

    def one(sid):
        lat, lon = pos[sid]
        pv = obs_prev(sid, start, recent - timedelta(days=1))
        days, have, hg = {}, [], []  # have: 자료를 확실히 가진 기간들 [(시작, 끝)] · hg: 그중 최대순간풍속까지 가진 기간들
        if pv:
            c0, c1 = max(start, _date(pv["cov"][0])), min(recent - timedelta(days=1), _date(pv["cov"][1]))
            if c0 <= c1:
                have.append((c0, c1))
                if pv["g"] and _date(pv["g"]) <= c1:
                    hg.append((max(c0, _date(pv["g"])), c1))
                for d in pv["days"]:
                    if c0 <= _date(d["date"]) <= c1:
                        days[d["date"]] = d
        old = (hg[0][0] if hg else recent) - timedelta(days=1)
        todo = [(recent, end)]  # 최근 45일 먼저
        if hg and hg[0][1] + timedelta(days=1) < recent:
            todo += list(reversed(obs_chunks(hg[0][1] + timedelta(days=1), recent - timedelta(days=1))))
        todo += list(reversed(obs_chunks(start, old))) if old >= start else []
        st, err = dict(need[sid]), None
        if OBS_BRK.down:  # 관측 서비스 장애: 묻지 않고 지난 파일 그대로 (실패로 셈)
            if pv:
                write(sid, st, {d["date"]: d for d in pv["days"]}, pv["cov"], pv["g"])
            raise Down("기상청 관측 응답 없음 · 지난 자료 유지")
        for i, (a, b) in enumerate(todo):
            if i and time.monotonic() - T0 > OBS_BUDGET:  # 시간이 모자라면 예전 기간은 다음 실행에 이어서
                late[0] += 1
                break
            try:
                got, st2 = retry(app.fetch_obs, lat, lon, a, b, 400, brk=OBS_BRK)
                calls[0] += 1
                if i == 0:
                    OBS_BRK.done(True)
            except Exception as e:
                if i == 0:  # 최근 자료를 못 받으면 지난 파일이라도 그대로 둠 (실패로 셈)
                    if not isinstance(e, Down):
                        OBS_BRK.done(False, e)
                    if pv:
                        write(sid, st, {d["date"]: d for d in pv["days"]}, pv["cov"], pv["g"])
                    raise
                err = e
                break
            st = st2
            for d in got:
                days[d["date"]] = d
            have.append((a, b))
            hg.append((a, b))
        # 어제부터 거꾸로 이어진 기간만 '확실한 기간'으로 기록 → 다음번에 빠진 앞부분만 받음
        def since(ps):
            c = end
            for a, b in sorted(ps, reverse=True):
                if b + timedelta(days=1) >= c:
                    c = min(c, a)
            return _ymd(c)
        c0 = since(have)
        n = write(sid, st, days, [c0, _ymd(end)], since(hg))
        if err:
            raise RuntimeError(f"일부 기간만 받음 ({c0}~, {n}일): {str(err)[:60]}")
        return n

    ok, fail = 0, []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(one, sid): sid for sid in need}
        for fu, sid in futs.items():
            try:
                fu.result()
                ok += 1
            except Exception as e:
                fail.append(f"{sid}: {str(e)[:100]}")
    with open(os.path.join(OUT, "obs-map.json"), "w", encoding="utf-8") as f:
        json.dump(mp, f, ensure_ascii=False, separators=(",", ":"))
    size = sum(os.path.getsize(os.path.join(r, x)) for r, _, fs in os.walk(out) for x in fs)
    print(f"관측 자료: 관측소 {ok}곳 성공, {len(fail)}곳 실패 ({start}~{end}) · 기상청 호출 {calls[0]}번 · 파일 {size // 1024}KB")
    if late[0]:
        print(f"  시간이 모자라 관측소 {late[0]}곳의 예전 기간은 다음 실행에 이어서 받음")
    if OBS_BRK.down:
        print("::warning::기상청 관측 자료가 계속 응답하지 않아 중간에 멈췄어요 (지난 자료 유지)")
    st = app.OBS_STAT
    snow_miss = st["rows"] - st["snowkey"] if st["rows"] else 0
    if snow_miss:
        print(f"  주의: 새로 받은 {st['rows']}줄 중 {snow_miss}줄에 '새로 쌓인 눈(ddMefs)' 항목이 없음 → 눈 온 날이 빠질 수 있음")
    for x in fail[:5]:
        print("  관측 실패:", x)
    STATUS["obs"] = {"total": len(need), "ok": ok, "fail": len(fail), "calls": calls[0], "late": late[0], "down": OBS_BRK.down,
                     "snowMissing": snow_miss, "kb": size // 1024}
    return ok, len(fail)


# ── 6번: 농장 가까운 날씨 = 농촌진흥청 국립농업과학원 농업기상 관측 (농업날씨365, 공공데이터포털 15078057) ──
# 지역마다 가장 가까운 농업기상 관측소의 일자료(작년 1월 1일 ~ 어제)를 data/agri/<지점코드>.json 에 둠.
# 이용 조건(공공누리 제4유형: 출처표시·상업적 이용금지·변경금지) 때문에 화면은 관측값을 그대로 보여 주기만 하고 점수 계산에는 쓰지 않음.
# 같은 인증키(DATA_GO_KR_KEY)로 부르며, 활용신청 전이면 조용히 건너뜀. 하루 한도 1,000번 → 관측소마다 하루 1번만 새로 받음.
AGRI_URL = "https://apis.data.go.kr/1390802/AgriWeather/WeatherObsrInfo/V3/GnrlWeather/getWeatherTermDayList3"
AGRI_PREV = "https://minsulovely1223-star.github.io/farm-weather/data/agri"
AGRI_V = 1
AGRI_KM = 20          # 이보다 먼 관측소는 쓰지 않음
AGRI_RECENT = 7       # 새로 받을 때 최근 며칠은 다시 받음 (나중에 고쳐지는 값 대비)
AGRI_MAX_CALLS = 400  # 한 번 실행에 부를 수 있는 최대 횟수 (하루 한도 1,000번 안에서 다시 실행해도 넉넉하게)
AGRI_BUDGET = 8 * 60  # 농업기상은 8분까지만 (남은 관측소는 다음 실행에) → 예보 배포가 늦어지지 않게
AGRI_WORKERS = 2      # 동시에 부르는 수 (서버가 연결을 자주 끊어서 적게)
AGRI_FIELDS = {"tx": "hghst_Artmp", "tn": "lowst_Artmp", "rain": "rn", "wind": "max_Wind"}
AGRI_NOTEMP = 0.1     # 기온이 있는 날이 이보다 적은 관측소는 '기온을 재지 않는 곳'으로 보고 다음으로 가까운 곳을 찾음
AGRI_KEYS = ["date", *AGRI_FIELDS]  # 파일에는 [날짜, 최고, 최저, 강수, 최대풍속] 줄로 저장 (크기 절반)


class AgriStop(Exception):
    """활용신청 전·인증키 문제·하루 한도 초과처럼 더 불러도 소용없는 경우"""


def agri_parse(raw):
    """응답(XML 또는 JSON) → ([{date, tx, tn, rain, wind}], 전체 개수). 자료 없음은 빈 목록."""
    import xml.etree.ElementTree as ET
    for code, why in (("SERVICE_KEY_IS_NOT_REGISTERED", "활용신청 전 (공공데이터포털에서 15078057 활용신청)"),
                      ("SERVICE_ACCESS_DENIED", "서비스 접근 거부 (활용신청 상태 확인)"),
                      ("LIMITED_NUMBER_OF_SERVICE_REQUESTS", "하루 호출 한도 초과"),
                      ("DEADLINE_HAS_EXPIRED", "활용 기간 만료 (공공데이터포털에서 연장)"),
                      ("NO_OPENAPI_SERVICE", "서비스 주소가 바뀌었거나 없어짐")):
        if code in raw:
            raise AgriStop(why)
    rows, total, msg, code = [], None, "", ""
    txt = raw.lstrip()
    if txt.startswith("{"):
        def walk(o):
            nonlocal total, msg, code
            if isinstance(o, dict):
                for k, v in o.items():
                    lk = k.lower()
                    if lk == "item":
                        rows.extend(v if isinstance(v, list) else [v])
                    elif lk in ("total_count", "totalcount"):
                        total = v
                    elif lk in ("result_msg", "resultmsg"):
                        msg = str(v)
                    elif lk in ("result_code", "resultcode"):
                        code = str(v)
                    else:
                        walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(json.loads(txt))
    else:
        root = ET.fromstring(txt)
        rows = [{c.tag: (c.text or "").strip() for c in it} for it in root.iter("item")]
        total, msg, code = root.findtext(".//total_Count"), root.findtext(".//result_Msg") or "", root.findtext(".//result_Code") or ""

    def num(v):
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        return None if x <= -90 or x >= 900 else round(x, 1)  # -99 같은 빈 값 표시는 버림
    out = []
    for it in rows:
        if not isinstance(it, dict):
            continue
        d = re.sub(r"\D", "", str(it.get("date", "")))[:8]
        if len(d) != 8:
            continue
        out.append({"date": d, **{k: num(it.get(f)) for k, f in AGRI_FIELDS.items()}})
    try:
        total = int(total)
    except (TypeError, ValueError):
        total = len(out)
    if not out and total and not re.search(r"정상|NORMAL|SUCCESS|없", msg, re.I):
        raise RuntimeError(f"농업기상 응답 오류 {code}: {msg[:80]}")
    return out, total


def agri_call(cd, a, b):
    """한 관측소의 a~b 일자료 (최대 365일)."""
    if app.MOCK:  # 시험용 가짜 자료
        from datetime import timedelta
        out, d = [], a
        while d <= b:
            k = d.timetuple().tm_yday
            t = 12 - 13 * math.cos((k - 15) / 365 * 2 * math.pi)
            out.append({"date": _ymd(d), "tx": round(t + 5, 1), "tn": round(t - 6, 1), "rain": 0.0, "wind": 3.0})
            d += timedelta(days=1)
        return out
    key = urllib.parse.unquote(os.environ.get("DATA_GO_KR_KEY", "").strip().strip('"').strip("'"))
    out, page = [], 1
    while True:
        q = urllib.parse.urlencode({"serviceKey": key, "Page_No": page, "Page_Size": 400, "begin_Date": a.isoformat(),
                                    "end_Date": b.isoformat(), "obsr_Spot_Cd": cd})
        for i in range(4):  # 서버가 연결을 끊는 일이 잦음 → 3·8·15초 쉬고 다시 (활용신청·한도 문제는 바로 멈춤)
            try:
                try:
                    with urllib.request.urlopen(f"{AGRI_URL}?{q}", timeout=20) as r:
                        raw = r.read().decode("utf-8", "replace")
                except urllib.error.HTTPError as e:  # 인증 오류도 4xx 로 옴 → 내용으로 이유를 가림
                    raw = e.read().decode("utf-8", "replace")
                    if "<" not in raw and "{" not in raw:
                        raise RuntimeError(f"농업기상 HTTP {e.code}")
                items, total = agri_parse(raw)
                break
            except AgriStop:
                raise
            except Exception:
                if i == 3:
                    raise
                time.sleep((3, 8, 15)[i])
        out += items
        if len(items) < 400 or len(out) >= total or page >= 3:
            return out
        page += 1


def agri_prev(cd):
    base = os.environ.get("AGRI_PREV_URL") or ("" if app.MOCK else AGRI_PREV)
    if not base:
        return None
    try:
        j = _get_json(f"{base}/{cd}.json")
        if j.get("v") != AGRI_V or j.get("keys") != AGRI_KEYS or not re.fullmatch(r"\d{8}", str(j.get("upd", ""))) \
                or not re.fullmatch(r"\d{8}", str(j.get("from", ""))):
            return None
        j["days"] = [dict(zip(AGRI_KEYS, r)) for r in j.get("rows") or [] if isinstance(r, list) and len(r) == len(AGRI_KEYS)
                     and re.fullmatch(r"\d{8}", str(r[0]))]
        return j
    except Exception:
        return None


def agri_suspect(lat, lon, days):
    """관측기기 이상으로 보이는 값 찾기 → {날짜: [항목]}. 값은 고치지 않고 표시만 함 (화면에서 그 값을 빼고 보여 줌).
    가까운 기상청 관측소와 견줌. 기온은 두 곳의 '평소 차이'(가운데값)를 뺀 뒤 봄 → 원래 추운 산지는 걸리지 않음.
    기준은 2025~2026년 관측소 133곳 자료로 정함 (정상 값은 거의 모두 9℃ 안, 고장 값은 10℃ 넘게 떨어져 있음)."""
    import statistics
    root, near = os.path.join(OUT, "obs"), None
    for s in sorted(stations.STATIONS, key=lambda s: math.hypot((s[2] - lat) * 111.0, (s[3] - lon) * 111.0 * math.cos(math.radians(lat)))):
        if os.path.isdir(os.path.join(root, str(s[0]))):
            near = os.path.join(root, str(s[0]))
            break
    ob = {}
    for y in sorted({d["date"][:4] for d in days}) if near else ():
        try:
            ob.update({r["date"]: r for r in json.load(open(os.path.join(near, f"{y}.json"), encoding="utf-8"))["days"]})
        except Exception:
            pass
    usual = {}
    for k in ("tx", "tn"):
        v = [d[k] - ob[d["date"]][k] for d in days if d.get(k) is not None and ob.get(d["date"], {}).get(k) is not None]
        usual[k] = statistics.median(v) if len(v) >= 20 else None
    bad = {}
    for d in days:
        o, hit = ob.get(d["date"], {}), []
        for k in ("tx", "tn"):
            v = d.get(k)
            if v is None:
                continue
            off = abs(v - o[k] - (usual[k] or 0)) if o.get(k) is not None else 0
            if v < -35 or v > 45 or off >= (10 if usual[k] is not None else 15) or (v == 0 and off >= 5):  # 한여름에 딱 0.0 = 빈 값
                hit.append(k)
        r, w, m = d.get("rain"), d.get("wind"), d["date"][4:6]
        if r is not None and o.get("rain") is not None and o["rain"] < 5 and r >= (50 if m in ("12", "01", "02") else 150):
            hit.append("rain")
        if w is not None and (w >= 60 or (w >= 25 and o.get("wind") is not None and w >= 3 * o["wind"])):
            hit.append("wind")
        if hit:
            bad[d["date"]] = hit
    return bad


def build_agri(regions):
    """지역 → 가장 가까운 농업기상 관측소(20km 안) 짝(agri-map.json)과 관측소별 일자료."""
    from datetime import date, timedelta
    try:
        allst = json.load(open(os.path.join(ROOT, "agri_stations.json"), encoding="utf-8"))["stations"]
    except Exception as e:
        print("농업기상: 관측소 목록 없음 ·", e)
        STATUS["agri"] = {"error": "관측소 목록(agri_stations.json) 없음"}
        return
    now = datetime.now(app.KST)
    today = now.date()
    # 어제 자료는 아침 6시 뒤에 받음 (자정 직후엔 하루치가 덜 모였을 수 있음) → 관측소마다 하루 한 번
    start, end = date(today.year - 1, 1, 1), today - timedelta(days=1 if now.hour >= 6 else 2)
    usable = [s for s in allst if s[5] <= _ymd(end - timedelta(days=30))]  # 새로 생긴 지 한 달 안 된 곳은 아직 안 씀

    def km(lat, lon, s):
        dy = (s[2] - lat) * 111.0
        dx = (s[3] - lon) * 111.0 * math.cos(math.radians(lat))
        return math.hypot(dx, dy)
    out = os.path.join(OUT, "agri")
    os.makedirs(out, exist_ok=True)
    calls, stop, late, need = [0], [None], [0], {}
    lock, t_start = threading.Lock(), time.monotonic()

    def call(cd, a, b):
        with lock:
            if stop[0]:
                raise AgriStop(stop[0])
            if calls[0] >= AGRI_MAX_CALLS or time.monotonic() - t_start > AGRI_BUDGET:
                late[0] += 1
                raise AgriStop("이번 실행 몫을 다 씀")
            calls[0] += 1
        try:
            return agri_call(cd, a, b)
        except AgriStop as e:
            if "몫" not in str(e):
                stop[0] = str(e)
            raise

    def one(cd):
        """→ (결과 "new"·"same"·"old"(새로 못 받아 지난 자료), 기온 있는 날의 비율, 이상값 수). 자료가 전혀 없으면 None."""
        s = need[cd]
        s0 = max(start, _date(s[5]))
        pv = agri_prev(cd)
        days = {d["date"]: d for d in (pv or {}).get("days", []) if isinstance(d, dict) and start <= _date(d["date"]) <= end}
        frm, upd = (_date(pv["from"]), _date(pv["upd"])) if pv else (None, None)
        fresh = pv and upd >= end and frm <= s0
        how = "same" if fresh else "new"
        if not fresh:
            try:
                if pv and frm <= s0:  # 이어 받기: 마지막으로 받은 날 다음(최소 최근 7일)부터
                    rng = obs_chunks(max(s0, min(upd + timedelta(days=1), end - timedelta(days=AGRI_RECENT - 1))), end)
                else:  # 처음: 작년 1월 1일(또는 관측 시작일)부터
                    rng = obs_chunks(s0, end)
                for a, b in reversed(rng):  # 최근 것부터
                    for d in call(cd, a, b):
                        days[d["date"]] = d
                frm, upd = (min(frm, s0) if frm else s0), end
            except Exception as e:
                if not days:
                    raise
                how = "late" if isinstance(e, AgriStop) and "몫" in str(e) else "old"  # 지난 자료로 보여 주되, 점검표에는 '새로 못 받음'으로 셈
                errs.append(f"{cd}: {str(e)[:80]}")
                if not (pv and frm <= s0):  # 처음 받다가 끊김: 받은 날부터만 적어 둠 → 다음 실행이 처음부터 다시 받음
                    frm, upd = _date(min(days)), _date(max(days))
        lst = sorted(days.values(), key=lambda d: d["date"])
        if not lst:
            return None
        sus = agri_suspect(s[2], s[3], lst)
        with open(os.path.join(out, f"{cd}.json"), "w", encoding="utf-8") as f:
            json.dump({"v": AGRI_V, "st": {"cd": cd, "name": s[1], "alt": s[4]}, "from": _ymd(frm or s0), "upd": _ymd(upd or end),
                       "keys": AGRI_KEYS, "sus": sus, "rows": [[d.get(k) for k in AGRI_KEYS] for d in lst]},
                      f, ensure_ascii=False, separators=(",", ":"))
        return how, sum(d.get("tx") is not None and d.get("tn") is not None for d in lst) / len(lst), sum(map(len, sus.values()))

    fail, errs, res = [], [], {}

    def fetch(cds):
        with ThreadPoolExecutor(max_workers=AGRI_WORKERS) as ex:
            futs = {ex.submit(one, cd): cd for cd in cds}
            for fu, cd in futs.items():
                try:
                    r = fu.result()
                    if r:
                        res[cd] = r
                except AgriStop as e:  # 시간·호출 몫을 다 쓴 곳, 활용신청 전 → 실패로 세지 않음 (다음 실행에 이어서)
                    if "몫" not in str(e) and not str(e).startswith("활용신청"):
                        fail.append(f"{cd}: {str(e)[:80]}")
                except Exception as e:
                    fail.append(f"{cd}: {str(e)[:80]}")

    # 지역마다 20km 안 관측소를 가까운 순으로. 가장 가까운 곳이 기온을 재지 않으면 다음 곳으로 (모두 그러면 가장 가까운 곳 그대로)
    cand = {}
    for sido, sgg, lat, lon in regions:
        c = sorted((round(km(lat, lon, s), 1), s[0], s) for s in usable if km(lat, lon, s) <= AGRI_KM)
        if c:
            cand[f"{sido}|{sgg}"] = c
    pos = {k: 0 for k in cand}
    for _ in range(4):
        todo = {c[pos[k]][1]: c[pos[k]][2] for k, c in cand.items() if pos[k] < len(c)}
        fresh_cds = [cd for cd in todo if cd not in need]
        if not fresh_cds:
            break
        need.update(todo)
        fetch(fresh_cds)
        for k, c in cand.items():
            while pos[k] < len(c) and (res.get(c[pos[k]][1]) or (0, 1))[1] < AGRI_NOTEMP:
                pos[k] += 1
    mp = {}
    for k, c in cand.items():
        i = pos[k] if pos[k] < len(c) and c[pos[k]][1] in res else 0
        d, cd, s = c[i]
        if cd in res:  # 자료 있는 관측소만 화면에 알림
            mp[k] = {"cd": cd, "name": s[1], "km": d, "alt": s[4]}
    ok, how = len(res), Counter(r[0] for r in res.values())
    with open(os.path.join(OUT, "agri-map.json"), "w", encoding="utf-8") as f:
        json.dump(mp, f, ensure_ascii=False, separators=(",", ":"))
    STATUS["agri"] = {"total": len(need), "ok": ok, "fail": len(fail), "new": how["new"], "old": how["old"], "sus": sum(r[2] for r in res.values()), "calls": calls[0], "regions": len(mp),
                      "skip": stop[0] if stop[0] and stop[0].startswith("활용신청") else None,
                      "stop": stop[0] if stop[0] and not stop[0].startswith("활용신청") else None, "late": late[0]}
    print(f"농업기상: 관측소 {len(need)}곳 중 {ok}곳 자료 있음 (새로 받음 {how['new']} · 새로 못 받아 지난 자료 {how['old']}) · 기기 이상으로 뺀 값 {sum(r[2] for r in res.values())}개 · 호출 {calls[0]}번 · 지역 {len(mp)}곳에 연결"
          + (f" · 멈춤: {stop[0]}" if stop[0] else ""))
    for x in (fail + errs)[:3]:
        print("  농업기상 실패:", x)


def gdd_series(days, year):
    """그해 2월 1일부터 하루 평균기온이 5℃를 넘는 만큼을 더한 적산온도 {MMDD: 값} (화면 crop.html 의 addGdd 와 같은 계산)."""
    g, out = 0.0, {}
    for d in sorted((d for d in days if d["date"][:4] == str(year)), key=lambda d: d["date"]):
        md = d["date"][4:]
        if md >= "0201" and d.get("tx") is not None and d.get("tn") is not None:
            g += max(0.0, (d["tx"] + d["tn"]) / 2 - 5)
        out[md] = g
    return out


def build_acc(done):
    """지역 예보 파일에 acc 를 넣음: 어제까지 가까운 관측소의 올해 적산온도(to·g)와 평년보다 며칠 빠른지(ahead, 봄에만).
    화면은 여기에 예보 기온을 더해 꽃 필 무렵을 어림함. 관측 파일이 없으면 넣지 않음(달력 기준으로 계산)."""
    try:
        mp = json.load(open(os.path.join(OUT, "obs-map.json"), encoding="utf-8"))
    except Exception as e:
        print("적산온도: 관측소 목록 없음 ·", e)
        return 0
    today = datetime.now(app.KST).date()
    y = today.year
    memo, n = {}, 0

    def station(sid):
        if sid in memo:
            return memo[sid]
        res = None
        try:
            dd = os.path.join(OUT, "obs", str(sid))
            cur = json.load(open(os.path.join(dd, f"{y}.json"), encoding="utf-8"))["days"]
            cur = [d for d in cur if d.get("tx") is not None and d.get("tn") is not None]
            if cur:
                last = max(d["date"] for d in cur)
                ser = gdd_series(cur, y)
                g = ser.get(last[4:], 0.0) if last[4:] >= "0201" else 0.0
                res = {"to": last, "g": round(g, 1), "ahead": None}
                if "0215" <= last[4:] <= "0531" and g > 0:  # 봄에만: 지난 해들은 이 적산온도에 며칠에 닿았나
                    t0 = datetime.strptime(last, "%Y%m%d").timetuple().tm_yday
                    diffs = []
                    for py in range(y - 5, y):
                        f = os.path.join(dd, f"{py}.json")
                        if not os.path.exists(f):
                            continue
                        ps = gdd_series(json.load(open(f, encoding="utf-8"))["days"], py)
                        hit = next((md for md in sorted(ps) if ps[md] >= g), None)
                        if hit and md_ok(hit):
                            diffs.append(datetime.strptime(f"{py}{hit}", "%Y%m%d").timetuple().tm_yday - t0)
                    if len(diffs) >= 3:
                        res["ahead"] = round(sum(diffs) / len(diffs))   # +: 평년보다 빠름
        except Exception:
            res = None
        memo[sid] = res
        return res

    def md_ok(md):
        return "0201" <= md <= "0731"

    for (sido, sgg, *_), j in done.items():
        st = mp.get(f"{sido}|{sgg}")
        acc = station(st["id"]) if st else None
        if not acc:
            continue
        j["acc"] = dict(acc, st=st["id"])
        with open(os.path.join(OUT, sido, f"{sgg}.json"), "w", encoding="utf-8") as f:
            json.dump(j, f, ensure_ascii=False, separators=(",", ":"))
        n += 1
    print(f"적산온도: {n}개 지역에 넣음")
    return n


SNOW_DAYS = 10  # 하우스 지붕 눈: 예보 첫날 전 며칠까지 거슬러 보나
DRY_DAYS = 90   # 가뭄: 비 안 온 날이 며칠째 이어졌는지 거슬러 세는 한도


def build_snow(done):
    """예보 첫날 전 날씨를 지역 예보 파일에 넣어, 화면이 첫날부터 이어서 계산하게 함.
    sn: 내린 눈 [[날짜, 최고기온, 비, 새로 쌓인 눈], …] (눈이 온 적 없으면 안 넣음) → 하우스 지붕에 남은 눈
    dr: 예보 첫날 전날까지 비 1mm 미만인 날이 며칠째 이어졌나 → 가뭄
    어제 관측은 오늘 오전 늦게야 나오고 눈을 재지 않는 관측소도 많아, 없는 값은 그날 보관한 예보로 메움."""
    import glob
    try:
        mp = json.load(open(os.path.join(OUT, "obs-map.json"), encoding="utf-8"))
    except Exception:
        mp = {}
    obs, arch, n, filled, dry = {}, {}, 0, 0, []

    def obs_of(sid, years):
        if sid not in obs:
            obs[sid] = {}
            for y in years:
                try:
                    lst = json.load(open(os.path.join(OUT, "obs", str(sid), f"{y}.json"), encoding="utf-8"))["days"]
                except Exception:
                    continue
                obs[sid].update({d["date"]: d for d in lst})
        return obs[sid]

    def arch_of(iss):
        if iss not in arch:
            arch[iss] = None
            for f in glob.glob(os.path.join(ARCH_IN, "fc", "*", iss + ".json*")) if ARCH_IN else []:
                try:
                    with (gzip.open(f, "rt", encoding="utf-8") if f.endswith(".gz") else open(f, encoding="utf-8")) as fh:
                        arch[iss] = json.load(fh)
                except Exception as e:
                    print("  보관 예보 읽기 실패:", os.path.basename(f), str(e)[:60])
        return arch[iss]

    for (sido, sgg, *_), j in done.items():
        if not j.get("days"):
            continue
        key, d0 = f"{sido}|{sgg}", datetime.strptime(j["days"][0]["date"], "%Y%m%d").date()
        want = [d0 - timedelta(days=k) for k in range(SNOW_DAYS, 0, -1)]
        st, rows = mp.get(key), []
        od = obs_of(st["id"], {(d0 - timedelta(days=DRY_DAYS)).year, want[-1].year}) if st else {}

        def saved(t, k):
            """그날 발표한 예보(없으면 하루·이틀 전 발표분)에서 그날 값. k 항목이 있어야 함."""
            ds = t.strftime("%Y%m%d")
            for back in range(3):
                a = arch_of((t - timedelta(days=back)).strftime("%Y%m%d"))
                o = next((d for d in (dict(zip(a["keys"], r)) for r in a["r"].get(key, [])) if d["date"] == ds), None) if a else None
                if o and o.get(k) is not None:
                    return o
            return None

        run = gap = 0
        for k in range(1, DRY_DAYS + 1):
            t = d0 - timedelta(days=k)
            o = od.get(t.strftime("%Y%m%d")) or saved(t, "rain")
            if not o or o.get("rain") is None:
                gap += 1
                if gap > 2:  # 자료 없는 날이 사흘이 되면 그 앞은 모르는 것으로
                    break
                continue
            if o["rain"] >= 1:
                break
            run += 1
        if run:
            j["dr"] = run
            dry.append(run)
        for t in want:
            ds = t.strftime("%Y%m%d")
            o = od.get(ds)
            if not o or o.get("snow") is None:
                a = saved(t, "snow")
                filled += bool(a)
                o = {**a, **{k: v for k, v in (o or {}).items() if v is not None}} if a else o
            if o:
                rows.append([ds, o.get("tx"), o.get("rain"), o.get("snow")])
        while rows and not rows[0][3]:
            rows.pop(0)
        if rows:
            j["sn"] = rows
            n += 1
        if not rows and not run:
            continue
        with open(os.path.join(OUT, sido, f"{sgg}.json"), "w", encoding="utf-8") as f:
            json.dump(j, f, ensure_ascii=False, separators=(",", ":"))
    print(f"쌓인 눈: 최근 {SNOW_DAYS}일에 눈 온 {n}개 지역에 넣음 (눈 관측이 없어 보관 예보로 메운 날 {filled}개)")
    print(f"가뭄: 비 안 온 날이 14일 넘게 이어진 지역 {sum(x >= 14 for x in dry)}개 · 가장 길게 {max(dry, default=0)}일")
    return n


# ── 예보 보관·성적표: 날마다 02시 발표 예보의 사본을 fc-archive 가지에 쌓고(워크플로가 올림),
#    쌓인 예보와 실제 관측을 짝지어 지역마다 verify/<시도>/<시군구>.json 을 만듦 → 화면이 같은 계산으로 성적표를 냄
ARCH_IN = os.environ.get("FC_ARCHIVE_DIR")   # fc-archive 가지를 꺼내 둔 폴더 (없으면 성적표 건너뜀)
ARCH_OUT = os.environ.get("FC_ARCHIVE_OUT")  # 오늘 예보 사본을 쓸 폴더 (없으면 보관 건너뜀)
FC_KEYS = ("tx", "tn", "rain", "rainMaxH", "snow", "wind", "pop", "sky", "ptype", "calm")
OB_KEYS = ("tx", "tn", "rain", "rainMaxH", "snow", "wind")
VERIFY_DAYS = 90          # 최근 며칠을 성적표에 쓰나
VERIFY_LEADS = (1, 3, 6)  # 며칠 전 예보를 보나 (02시 발표 기준. 1: 단기예보, 3: 단기예보지만 비·눈·바람은 등급뿐, 6: 중기예보)


def save_archive(done):
    """오늘 02시 발표 예보 사본 (지역마다 날짜별 값). 그 뒤 새 발표를 쓴 실행에서도 02시 발표만으로 낸 값을 보관해 날마다 같은 조건으로 견줌.
    23시 발표로 만든 실행(자정~02시)과, 오늘 사본이 이미 있는 실행은 건너뜀 → 하루 한 장."""
    if not ARCH_OUT or not FIRST:
        return None
    issued = f"{ISSUES[0][0]} {ISSUES[0][1][:2]}:{ISSUES[0][1][2:]}"
    amt = ("rain", "rainMaxH", "snow", "wind")   # 등급(q)으로 온 날은 양을 모르므로 비움
    r = {k: [[d["date"], d["src"]] + [None if d.get("q") and c in amt else d.get(c) for c in FC_KEYS] for d in days] for k, days in FIRST.items()}
    os.makedirs(ARCH_OUT, exist_ok=True)
    name = issued[:8] + ".json.gz"   # 압축 (하루 약 30KB → 보관 가지가 해마다 10MB 남짓)
    with gzip.open(os.path.join(ARCH_OUT, name), "wt", encoding="utf-8") as f:
        json.dump({"v": 1, "issued": issued, "mid": Counter(j["mid"]["tmFc"] for j in done.values() if j.get("mid")).most_common(1)[0][0] if any(j.get("mid") for j in done.values()) else None,
                   "keys": ["date", "src", *FC_KEYS], "r": r}, f, ensure_ascii=False, separators=(",", ":"))
    print(f"예보 보관: {name} ({len(r)}개 지역)")
    return name


def build_verify(done):
    """쌓인 예보 × 실제 관측 짝. 지역 파일: {"since": 보관 시작일, "pairs": [[날짜, 며칠 전, 예보값…, 관측값…, 관측 적산온도]]}"""
    import glob
    out = os.path.join(OUT, "verify")
    os.makedirs(out, exist_ok=True)
    files = sorted(glob.glob(os.path.join(ARCH_IN, "fc", "*", "*.json*")), key=os.path.basename) if ARCH_IN and os.path.isdir(ARCH_IN) else []
    since = os.path.basename(files[0])[:8] if files else None
    today = datetime.now(app.KST).date()
    first = (today - timedelta(days=VERIFY_DAYS + max(VERIFY_LEADS))).strftime("%Y%m%d")
    yday = (today - timedelta(days=1)).strftime("%Y%m%d")
    arch = []
    for f in files:
        if os.path.basename(f)[:8] < first:
            continue
        try:
            with (gzip.open(f, "rt", encoding="utf-8") if f.endswith(".gz") else open(f, encoding="utf-8")) as fh:
                a = json.load(fh)
            arch.append((a["issued"][:8], a["keys"], a["r"]))
        except Exception as e:
            print("  보관 예보 읽기 실패:", os.path.basename(f), str(e)[:60])
    try:
        mp = json.load(open(os.path.join(OUT, "obs-map.json"), encoding="utf-8"))
    except Exception:
        mp = {}
    obs_memo, n_pairs = {}, 0

    def obs_of(sid):
        if sid not in obs_memo:
            days, gd = {}, {}
            for y in {today.year - 1, today.year}:
                try:
                    lst = json.load(open(os.path.join(OUT, "obs", str(sid), f"{y}.json"), encoding="utf-8"))["days"]
                except Exception:
                    continue
                ser = gdd_series(lst, y)
                for d in lst:
                    days[d["date"]] = d
                    gd[d["date"]] = round(ser.get(d["date"][4:], 0.0), 1) if d["date"][4:] >= "0201" else 0.0
            obs_memo[sid] = (days, gd)
        return obs_memo[sid]

    for (sido, sgg, *_), j in done.items():
        key, pairs = f"{sido}|{sgg}", []
        st = mp.get(key)
        if st and arch:
            od, gd = obs_of(st["id"])
            for iss, keys, r in arch:
                i0 = datetime.strptime(iss, "%Y%m%d").date()
                for row in r.get(key, []):
                    d = dict(zip(keys, row))
                    t = d["date"]
                    lead = (datetime.strptime(t, "%Y%m%d").date() - i0).days
                    if lead not in VERIFY_LEADS or t > yday or t < first or t not in od:
                        continue
                    o = od[t]
                    if lead >= 3:  # 3일 뒤부터는 비·눈·바람 양이 없음 (2026-12-28까지 보관한 사본에는 등급 번호가 양처럼 들어 있어 여기서 뺌)
                        d.update(src="mid", rain=None, rainMaxH=None, snow=None, wind=None)
                    pairs.append([t, lead, d["src"]] + [d.get(k) for k in FC_KEYS] + [o.get(k) for k in OB_KEYS] + [gd.get(t)])
        pairs.sort()
        n_pairs += len(pairs)
        path = os.path.join(out, sido)
        os.makedirs(path, exist_ok=True)
        with open(os.path.join(path, f"{sgg}.json"), "w", encoding="utf-8") as f:
            json.dump({"v": 1, "since": since, "keys": ["date", "lead", "src", *["f_" + k for k in FC_KEYS], *["o_" + k for k in OB_KEYS], "gdd"],
                       "pairs": pairs}, f, ensure_ascii=False, separators=(",", ":"))
    STATUS.setdefault("archive", {}).update({"files": len(files), "since": since, "pairs": n_pairs})
    print(f"성적표: 보관 예보 {len(files)}일치 (시작 {since or '없음'}) · 짝 {n_pairs}개")
    return n_pairs


TY_URL = "https://apis.data.go.kr/1360000/TyphoonInfoService/getTyphoonInfo"


def build_typhoon():
    """현재 태풍: 최근 3일 발표분(이 서비스는 3일 전까지만 조회됨). 필드 이름은 기상청 규격(typLat 등) 기준, 없으면 비슷한 이름을 찾음."""
    from datetime import timedelta
    now = datetime.now(app.KST)
    res = {"active": [], "tmFc": f"{now.month}월 {now.day}일 {now:%H:%M} 확인"}
    try:
        items = [] if app.MOCK else retry(app.call_api, TY_URL, "기상청_태풍정보 조회서비스", {"numOfRows": 300, "fromTmFc": (now - timedelta(days=2)).strftime("%Y%m%d"), "toTmFc": now.strftime("%Y%m%d")})
    except Exception as e:
        res["error"] = str(e)[:200]
        items = []
    def pick(it, *names):
        for n in names:
            if it.get(n) not in (None, ""):
                return it[n]
        for k, v in it.items():
            if any(n.lower() in k.lower() for n in names) and v not in (None, ""):
                return v
        return None
    groups = {}
    for it in items:
        key = pick(it, "typSeq", "typName") or "태풍"
        groups.setdefault(str(key), []).append(it)
    for key, its in groups.items():
        its.sort(key=lambda it: str(pick(it, "typTm", "tmFc") or ""))
        track = []
        for it in its:
            lat, lon = app.f(pick(it, "typLat", "lat"), None), app.f(pick(it, "typLon", "lon"), None)
            if lat is None or lon is None:
                continue
            tm = str(pick(it, "typTm", "tmFc") or "")
            label = f"{int(tm[4:6])}/{int(tm[6:8])} {tm[8:10]}시" if len(tm) >= 10 and tm[:8].isdigit() else tm
            track.append({"t": label, "lat": lat, "lon": lon, "ps": app.f(pick(it, "typPs"), None), "ws": app.f(pick(it, "typWs"), None),
                          "r15": app.f(pick(it, "typ15"), None)})
        if track:
            last = its[-1]
            res["active"].append({"name": f"제{pick(last, 'typSeq') or ''}호 태풍 {pick(last, 'typName') or ''}".strip(), "en": pick(last, "typEn") or "",
                                  "track": track, "fcst": [], "rem": pick(last, "rem") or ""})
    if items:
        res["fieldsSeen"] = sorted(items[0].keys())
    with open(os.path.join(OUT, "typhoon.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    print(f"태풍 정보: 활동 태풍 {len(res['active'])}개" + (f", 오류: {res['error']}" if res.get("error") else "") + (f", 필드: {res.get('fieldsSeen')}" if items else ""))
    STATUS["typhoon"] = {"active": len(res["active"]), "error": res.get("error")}


WARN_URL = "https://apis.data.go.kr/1360000/WthrWrnInfoService/getPwnStatus"


def build_warn():
    """기상특보 발효 현황(t6)과 예비특보(t7) 글을 그대로 저장. 화면에서 시군 이름으로 찾아 보여줌."""
    now = datetime.now(app.KST)
    res = {"checked": f"{now.month}월 {now.day}일 {now:%H:%M} 확인"}
    try:
        items = [] if app.MOCK else retry(app.call_api, WARN_URL, "기상청_기상특보 조회서비스", {"numOfRows": 10})
        it = (items[0] if isinstance(items, list) else items) if items else {}
        tm = str(it.get("tmFc") or "")
        res["tmFc"] = f"{int(tm[4:6])}/{int(tm[6:8])} {tm[8:10]}:{tm[10:12]} 발표" if len(tm) >= 12 and tm.isdigit() else res["checked"]
        res["t6"] = str(it.get("t6") or "")
        res["t7"] = str(it.get("t7") or "")
        if it:
            res["fieldsSeen"] = sorted(it.keys())
    except Exception as e:
        res["error"] = str(e)[:200]
    with open(os.path.join(OUT, "warn.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    print("기상특보: " + (f"오류 {res['error']}" if res.get("error") else f"{res.get('tmFc')} · 발효 {res['t6'].count('o ')}건 · 필드 {res.get('fieldsSeen')}"))
    STATUS["warn"] = {"error": res.get("error")}


def main():
    app.load_env()
    if not app.MOCK and not os.environ.get("DATA_GO_KR_KEY"):
        STATUS["stop"] = "key"
        sys.exit("DATA_GO_KR_KEY 가 없습니다. 저장소 Settings > Secrets and variables > Actions > "
                 "Repository secrets 에 이름 DATA_GO_KR_KEY 로 인증키를 등록한 뒤 다시 실행하세요.")
    regions = [(s, g[0], g[1], g[2]) for s, lst in load_regions().items() for g in lst]
    global KEEP_FIRST
    REG_BRK.reset()
    KEEP_FIRST = set_issues()
    done, fail = {}, []
    with ThreadPoolExecutor(max_workers=REG_WORKERS) as ex:
        futs = {ex.submit(build_region, *r): r for r in regions}
        for f, r in futs.items():
            try:
                done[r] = f.result()
            except Exception as e:
                fail.append((r, e))
    if REG_BRK.down:  # 기상청 장애: 더 묻지 않고 멈춤 → 배포하지 않아 지난 화면이 그대로 보임
        STATUS["stop"] = "forecast"
        STATUS["regions"] = {"total": len(regions), "ok": len(done), "fail": len(regions) - len(done)}
        print(f"::error::기상청 예보가 {REG_BRK.n}곳 연속으로 응답하지 않아 멈췄어요 (성공 {len(done)}곳). 지난 화면을 그대로 둡니다. 첫 오류: {STATUS['firstError']}")
        sys.exit(1)
    if 0 < len(fail) <= 20:  # 일시적 실패 지역(20곳 이하)은 잠시 쉬었다가 한 번 더 (순서대로)
        time.sleep(10)
        again, fail = [r for r, _ in fail], []
        for r in again:
            try:
                done[r] = build_region(*r)
            except Exception as e:
                fail.append((r, e))
        print(f"재시도: {len(again)}개 중 {len(again) - len(fail)}개 성공")
    got = again_new(done)
    if got:
        print(f"예보를 덜 받았던 {got}곳을 끝에 다시 받아 채움")
    ok = len(done)
    STATUS["min"]["forecast"] = round((time.monotonic() - T0) / 60, 1)
    mid_err = {}
    for r, j in done.items():
        if j.get("midError"):
            mid_err.setdefault(j["midError"][:80], []).append(f"{r[0]} {r[1]}")
    # 실제 발표 시각 (지역마다 같음. 드물게 섞이면 가장 많은 것)
    fc_base = Counter(j["base"] for j in done.values() if j.get("base")).most_common(1)
    mid_tm = Counter(j["mid"]["tmFc"] for j in done.values() if j.get("mid")).most_common(1)
    last = f"{ISSUES[1][0]} {ISSUES[1][1][:2]}:{ISSUES[1][1][2:]}"
    STATUS["regions"] = {"total": len(regions), "ok": ok, "fail": len(fail), "issue": last, "old": sum(j.get("base") != last for j in done.values())}
    STATUS["mid"] = {"fail": sum(len(v) for v in mid_err.values())}
    t1 = time.monotonic()
    obs_ok, obs_fail = build_obs(regions)
    STATUS["min"]["obs"] = round((time.monotonic() - t1) / 60, 1)
    t2 = time.monotonic()
    try:
        build_agri(regions)
    except Exception as e:  # 농장 가까운 관측을 못 받아도 예보 화면은 그대로 배포
        STATUS["agri"] = {"error": str(e)[:120]}
        print("::warning::농업기상 관측을 받지 못했어요:", str(e)[:120])
    STATUS["min"]["agri"] = round((time.monotonic() - t2) / 60, 1)
    try:
        build_acc(done)
    except Exception as e:  # 적산온도를 못 넣어도 화면은 달력 기준으로 계산
        print("::warning::적산온도를 넣지 못했어요:", str(e)[:120])
    try:
        build_snow(done)
        STATUS["snow"] = {"error": None}
    except Exception as e:  # 못 넣어도 화면은 오늘부터 올 눈만으로 계산
        STATUS["snow"] = {"error": str(e)[:120]}
        print("::warning::쌓인 눈을 넣지 못했어요:", str(e)[:120])
    try:
        STATUS["archive"] = {"saved": save_archive(done)}
        build_verify(done)
    except Exception as e:  # 보관·성적표가 실패해도 예보 화면은 그대로 배포
        STATUS["archive"] = {"error": str(e)[:120]}
        print("::warning::예보 보관·성적표를 만들지 못했어요:", str(e)[:120])
    build_typhoon()
    build_warn()
    now = datetime.now(app.KST)
    meta = {"obsStations": obs_ok, "obsFailed": obs_fail, "updated": int(now.timestamp()), "updatedText": f"{now.month}월 {now.day}일 {now:%H:%M}",
            "regions": ok, "failed": len(fail),
            "fcBase": fc_base[0][0] if fc_base else None,   # 단기예보 발표 시각 "YYYYMMDD HH:MM"
            "midTmFc": mid_tm[0][0] if mid_tm else None}    # 중기예보 발표 시각
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)
    print(f"완료: {ok}개 지역 성공, {len(fail)}개 실패 · 단기예보 {meta['fcBase']} 발표 · 중기예보 {meta['midTmFc']} 발표")
    for r, e in fail[:10]:
        print("  실패:", f"{r[0]} {r[1]}: {e}"[:200])
    if ok < len(regions) * 0.5:  # 절반 이상 실패하면 배포하지 않음(기존 화면 유지)
        STATUS["stop"] = "half"
        sys.exit(1)
    print(f"중기예보 오류 지역: {STATUS['mid']['fail']}개")
    for k, v in mid_err.items():
        print(f"  {k} → {len(v)}개 (예: {', '.join(v[:3])})")
    try:  # 표본 지역 요약 (실행 기록에서 확인용)
        j = json.load(open(os.path.join(OUT, "충청북도", "청주시.json"), encoding="utf-8"))
        print("표본 충청북도 청주시:", j.get("base"), j.get("mid"))
        for x in j["days"]:
            print(f"  {x['date']} {x['src']:4} 최고 {x['tx']} 최저 {x['tn']} 강수 {x.get('rain')} 적설 {x.get('snow')} 풍속 {x.get('wind')} 확률 {x.get('pop')} {x.get('ptype')}")
    except Exception as e:
        print("표본 요약 실패:", e)


if __name__ == "__main__":
    try:
        main()
    finally:
        save_status()
