"""실행 점검: 예보 갱신 워크플로 마지막에 실행 (실패해도 계속 진행하는 단계들의 '숨은 실패'를 찾아냄)

- 예보 만들기(build_data.py)가 남긴 숫자, 알림 보내기(send.mjs)가 남긴 숫자, 각 단계 결과를 모아
  한글 요약표를 실행 화면(Summary)에 남깁니다. 개수만 적고, 구독자 지역·기기 주소는 적지 않습니다 (공개 기록).
- 잠깐 생겼다 사라지는 오류로 빨간불이 자주 켜지지 않게, 항목마다 '연속 몇 번'이 되면 문제로 봅니다.
  (지난 실행의 연속 횟수는 GitHub Actions 캐시에 저장)
- 문제가 있으면 마지막 '점검 결과' 단계가 실패(빨간불) → GitHub 가 실패 메일을 보냄. 바깥 감시(Healthchecks)에도 알림.

환경변수: BUILD_STATUS, SEND_STATUS, STATE(연속 횟수 파일), O_BUILD/O_ARCHIVE/O_NPM/O_PUSHSITE/O_PUSHFB/O_DEPLOY/O_DEPLOY2/O_SEND(단계 결과),
         HAS_CF, GITHUB_STEP_SUMMARY, GITHUB_OUTPUT, REPORT(바깥 감시로 보낼 짧은 글 파일)
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

RUNBOOK = "docs/고장났을때.md"


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def check(env=os.environ):
    o = lambda k: env.get(k, "") or ""
    b = load(env.get("BUILD_STATUS", "")) or {}
    s = load(env.get("SEND_STATUS", ""))
    cf = o("HAS_CF") == "true"
    rows = []  # (키, 항목, 내용, 이상 여부, 바로 문제, 연속 몇 번이면 문제)

    def add(key, name, text, bad=False, hard=False, need=2):
        rows.append({"key": key, "name": name, "text": text, "bad": bad or hard, "hard": hard, "need": need})

    # 1) 예보 만들기
    mn = b.get("min", {})
    stop, err = b.get("stop"), b.get("firstError")
    if o("O_BUILD") == "success":
        add("build", "예보 만들기", f"{mn.get('total', '?')}분 걸림 (예보 {mn.get('forecast', '?')}분 · 관측 {mn.get('obs', '?')}분)")
    else:
        why = {"forecast": "기상청 예보가 계속 응답하지 않아 중간에 멈췄어요",
               "half": "절반 넘는 지역의 예보를 못 받았어요",
               "key": "인증키(DATA_GO_KR_KEY) 비밀값이 없어요"}.get(stop, "도중에 멈췄어요 (시간 초과 또는 오류 · 실행 기록 확인)")
        add("build", "예보 만들기", f"{why} → 새 화면을 올리지 않고 지난 화면을 그대로 둠" + (f" · 첫 오류: {err}" if err else ""), hard=True)
    ok_build = o("O_BUILD") == "success"

    # 2) 지역 예보·중기예보·관측·태풍·특보 (예보 만들기가 끝까지 갔을 때만)
    r = b.get("regions") or {}
    if ok_build and r:
        add("regions", "지역 예보", f"{r.get('ok')}/{r.get('total')}곳 성공" + (f" · {r.get('fail')}곳 실패" if r.get("fail") else ""), bad=bool(r.get("fail")))
        if r.get("issue"):  # 02시 발표 뒤에 새로 나온 발표를 썼는지 (못 받은 곳은 02시 발표로 보여 줌)
            old = r.get("old", 0)
            add("issue", "새로 나온 예보", f"{r['issue'][9:11]}시 발표" + (f" · {old}곳은 못 받아 앞 발표만 씀" if old else " · 모두 받음"), bad=old > max(10, r.get("total", 0) // 10), need=3)
        m = (b.get("mid") or {}).get("fail", 0)
        add("mid", "중기예보(3~10일 뒤)", f"{m}곳 못 받음 (단기예보만 보임)" if m else "모두 받음", bad=m > max(10, r.get("total", 0) // 10))
    ob = b.get("obs") or {}
    if ok_build and ob:
        t = f"{ob.get('ok')}/{ob.get('total')}곳 성공" + (f" · {ob['fail']}곳 실패" if ob.get("fail") else "") + f" · 기상청 호출 {ob.get('calls')}번"
        if ob.get("down"):
            t += " · 관측 서비스가 응답하지 않아 지난 자료 유지"
        if ob.get("late"):
            t += f" · 시간이 모자라 {ob['late']}곳은 다음 실행에 이어서 받음"
        # 관측소 1~2곳이 잠깐 끊기는 일은 흔함(그곳은 지난 자료 유지, 다음 실행에 최근 45일을 다시 받음) → 3곳 이상일 때만 주의
        add("obs", "관측 자료(5년 기록)", t, bad=ob.get("fail", 0) >= 3 or bool(ob.get("down")), need=3)
        if ob.get("snowMissing"):
            add("snow", "관측 눈 항목(ddMefs)", f"{ob['snowMissing']}줄에 없음 → 눈 온 날이 빠질 수 있어요 (기상청 규격 바뀜?)", bad=True)
    sn = b.get("snow")
    if ok_build and sn is not None:
        add("roof", "쌓인 눈·가뭄 이어 세기", f"못 넣음: {sn['error'][:80]} → 오늘부터 올 눈·비로만 계산" if sn.get("error") else "넣음", bad=bool(sn.get("error")), need=2)
    ag = b.get("agri")
    if ok_build and ag is not None:
        if ag.get("error"):
            add("agri", "농업기상 관측(농장 가까운 날씨)", f"못 받음: {ag['error'][:80]}", bad=True, need=3)
        elif ag.get("skip"):
            add("agri", "농업기상 관측(농장 가까운 날씨)", f"건너뜀 · {ag['skip']}")
        else:
            t = f"관측소 {ag.get('ok', 0)}/{ag.get('total', 0)}곳 · 지역 {ag.get('regions', 0)}곳 연결 · 새로 받음 {ag.get('new', 0)}곳 · 호출 {ag.get('calls', 0)}번"
            old, tot = ag.get("old", 0), ag.get("total", 0)
            if old:  # 화면에는 지난 자료가 보임 → '정상'으로 숨기지 않고 몇 곳인지 적음
                t += f" · 새로 못 받아 지난 자료로 보여 주는 곳 {old}곳"
            if ag.get("fail"):
                t += f" · 자료가 전혀 없는 곳 {ag['fail']}곳"
            if ag.get("stop"):
                t += f" · 멈춤: {ag['stop']}"
            if ag.get("sus"):
                t += f" · 기기 이상으로 보여 뺀 값 {ag['sus']}개(작년 1월부터)"
            if ag.get("late"):
                t += f" · 시간·호출 수가 모자라 {ag['late']}곳은 다음 실행에"
            add("agri", "농업기상 관측(농장 가까운 날씨)", t, bad=bool(ag.get("fail")) or bool(ag.get("stop")) or old >= max(3, tot // 10), need=3)
    ar = b.get("archive")
    if ok_build and ar is not None:
        if ar.get("error"):
            add("archive", "예보 보관·성적표", f"못 만듦: {ar['error'][:80]}", bad=True, need=3)
        else:
            t = f"보관 {ar.get('files', 0)}일치" + (f" (시작 {ar['since']})" if ar.get("since") else "") + f" · 성적표 짝 {ar.get('pairs', 0)}개"
            if ar.get("saved"):
                t += " · 오늘 예보 사본 만듦" + (" → 올리지 못함" if o("O_ARCHIVE") == "failure" else "")
            add("archive", "예보 보관·성적표", t, bad=o("O_ARCHIVE") == "failure", need=3)
    for key, name in (("typhoon", "태풍 정보"), ("warn", "기상특보")):
        v = b.get(key)
        if ok_build and v is not None:
            e = v.get("error")
            add(key, name, f"못 받음: {e[:80]}" if e else ("받음" + (f" · 활동 태풍 {v['active']}개" if key == "typhoon" else "")), bad=bool(e), need=3)

    # 3) 알림 서버 주소·배포·알림 보내기
    if cf and ok_build:
        if o("O_NPM") == "failure":
            add("npm", "알림 도구 설치", "실패 (npm ci)", bad=True)
        if o("O_PUSHFB") == "failure":
            add("pushsite", "알림 서버 주소(push.json)", "새로 못 만들고 지난 것도 못 가져옴 → 화면에서 알림 켜기가 안 돼요", hard=True)
        elif o("O_PUSHSITE") == "failure":
            add("pushsite", "알림 서버 주소(push.json)", "새로 못 만들어 지난번 것을 다시 씀 (Cloudflare 토큰 확인)", bad=True)
        else:
            add("pushsite", "알림 서버 주소(push.json)", "새로 만듦")
    dep, dep2 = o("O_DEPLOY"), o("O_DEPLOY2")
    if not ok_build:
        add("deploy", "웹 배포", "건너뜀 (지난 화면 유지)")
    elif dep == "success":
        add("deploy", "웹 배포", "새 화면 올림")
    elif dep2 == "success":
        add("deploy", "웹 배포", "첫 번째는 실패, 다시 해서 성공", bad=True, need=3)
    else:
        add("deploy", "웹 배포", f"실패 ({dep or '안 함'}/{dep2 or '안 함'}) → 지난 화면 유지", hard=True)
    if not cf:
        add("send", "위험 알림 보내기", "설정 안 됨 (CLOUDFLARE_API_TOKEN 비밀값 없음)")
    elif not ok_build:
        add("send", "위험 알림 보내기", "건너뜀 (새 예보가 없어서)")
    elif o("O_SEND") != "success":
        why = f" · {s['fatal'][:80]}" if s and s.get("fatal") else ""
        add("send", "위험 알림 보내기", f"실패 ({o('O_SEND') or '안 함'}){why} · Cloudflare 토큰·알림 서버 확인", bad=True)
    elif not s:
        add("send", "위험 알림 보내기", "결과 기록 없음", bad=True)
    elif s.get("note"):
        add("send", "위험 알림 보내기", s["note"])
    else:
        n = s.get("subs", 0)
        sent = s.get("welcome", 0) + s.get("alert", 0) + s.get("again", 0)
        bad_n = s.get("fail", 0) + s.get("err", 0)
        t = f"기기 {n}대 · 보냄 {sent}건 (새 위험 {s.get('alert', 0)} · 다시 {s.get('again', 0)} · 연결 확인 {s.get('welcome', 0)})"
        t += f" · 밤이라 미룸 {s.get('quiet', 0)} · 끊긴 기기 정리 {s.get('gone', 0)}"
        if bad_n:
            t += f" · 실패 {s.get('fail', 0)} · 계산 오류 {s.get('err', 0)}"
        if s.get("ops"):
            t += f" · 저장소 읽기 {s['ops'].get('get', 0)}·쓰기 {s['ops'].get('put', 0)}·지우기 {s['ops'].get('del', 0)}"
        add("send", "위험 알림 보내기", t, bad=bad_n > max(2, n // 10))
    return rows


def judge(rows, prev):
    cnt, red = dict(prev), False  # 이번에 보지 못한 항목(예: 예보 만들기가 멈춰 관측을 못 본 경우)은 지난 횟수 유지
    for x in rows:
        c = (prev.get(x["key"], 0) + 1) if x["bad"] else 0
        cnt[x["key"]] = c
        x["count"] = c
        x["red"] = x["hard"] or (x["bad"] and c >= x["need"])
        red = red or x["red"]
    return red, cnt


def render(rows, red, now):
    warn = [x for x in rows if x["bad"] and not x["red"]]
    bad = [x for x in rows if x["red"]]
    head = "❌ 문제 있음" if red else ("⚠️ 정상 (지켜볼 것 있음)" if warn else "✅ 정상")
    md = [f"## 🚦 실행 점검: {head}", "", f"{now:%Y-%m-%d %H:%M} (한국 시간)", "", "| 항목 | 결과 | 내용 |", "|---|---|---|"]
    for x in rows:
        st = "❌ 문제" if x["red"] else (f"⚠️ 주의 (연속 {x['count']}번 · {x['need']}번이면 문제)" if x["bad"] else "✅ 정상")
        md.append(f"| {x['name']} | {st} | {x['text'].replace('|', '/')} |")
    md += ["", f"문제가 있으면 저장소의 `{RUNBOOK}` 를 보세요. "
               "다시 돌릴 때는 실패한 실행의 'Re-run' 말고, Actions → 예보 갱신 및 웹 배포 → **Run workflow** 를 누르세요."]
    txt = [f"실행 점검: {head}"] + [f"- {x['name']}: {'문제' if x['red'] else '주의' if x['bad'] else '정상'} · {x['text']}" for x in rows]
    return "\n".join(md) + "\n", "\n".join(txt) + "\n", bad


def main():
    env = os.environ
    state_path = env.get("STATE", ".ops-state/state.json")
    prev = (load(state_path) or {}).get("count", {})
    rows = check(env)
    red, cnt = judge(rows, prev)
    now = datetime.now(timezone(timedelta(hours=9)))
    md, txt, bad = render(rows, red, now)
    os.makedirs(os.path.dirname(state_path) or ".", exist_ok=True)
    with open(state_path, "w", encoding="utf-8") as f:
        json.dump({"v": 1, "count": cnt, "at": int(now.timestamp())}, f)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(md)
    if env.get("REPORT"):
        with open(env["REPORT"], "w", encoding="utf-8") as f:
            f.write(txt)
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"red={'true' if red else 'false'}\n")
    print(txt)
    for x in bad:
        print(f"::error::{x['name']}: {x['text']}")
    for x in rows:
        if x["bad"] and not x["red"]:
            print(f"::warning::{x['name']}: {x['text']} (연속 {x['count']}번)")


if __name__ == "__main__":
    sys.exit(main())
