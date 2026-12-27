#!/usr/bin/env bash
# 실행 시작 때 공공데이터포털(기상청 자료 주소)에 닿는지 확인. 결과를 NET 환경값으로 남김 (ok / moved)
# GitHub 이 빌려 주는 컴퓨터 중 일부(다른 회사 클라우드)는 자료 서버가 접속을 막아, 그대로 두면 16분쯤 헛돌다 실패함.
# → 못 닿으면 이 실행은 여기서 끝내고(NET=moved) 새 컴퓨터에서 한 번만 다시 실행. 두 번째도 못 닿으면 평소처럼 진행해서 실패를 알림.
# 쓰는 값: RETRY(이미 다시 실행한 것이면 true), GH_TOKEN, GITHUB_REPOSITORY, GITHUB_REF_NAME, NET_URL·NET_WAIT(시험용)
set -u
url="${NET_URL:-https://apis.data.go.kr/}"
net=blocked
for i in 1 2 3 4; do
  code=$(curl -s -o /dev/null -m 12 -w '%{http_code}' "$url") || true
  echo "접속 확인 $i: HTTP ${code:-000}"
  if [ "${code:-000}" != "000" ]; then net=ok; break; fi   # 어떤 응답이든 오면 닿는 것
  [ "$i" = 4 ] || sleep "${NET_WAIT:-6}"
done
if [ "$net" = blocked ]; then
  if [ "${RETRY:-false}" = "true" ]; then
    echo "::warning::다시 실행한 컴퓨터에서도 자료 서버에 닿지 않아요. 평소처럼 진행해 봅니다."
    net=ok
  elif gh workflow run pages.yml --repo "$GITHUB_REPOSITORY" --ref "$GITHUB_REF_NAME" -f retry=true; then
    net=moved
    echo "::notice::이 컴퓨터에서는 자료 서버에 닿지 않아, 새 컴퓨터에서 다시 실행했어요."
    [ -z "${GITHUB_STEP_SUMMARY:-}" ] || printf '## 🚦 실행 점검: ↪️ 새 컴퓨터로 넘김\n\n이 컴퓨터에서는 자료 서버에 닿지 않아 아무것도 바꾸지 않고 끝냈어요. 바로 다음 실행이 이어서 합니다 (지난 화면 유지).\n' >> "$GITHUB_STEP_SUMMARY"
  else
    echo "::warning::새 컴퓨터로 넘기지 못했어요. 평소처럼 진행해 봅니다."
    net=ok
  fi
fi
[ -z "${GITHUB_ENV:-}" ] || echo "NET=$net" >> "$GITHUB_ENV"
echo "결과: $net"
