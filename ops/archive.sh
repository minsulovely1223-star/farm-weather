#!/usr/bin/env bash
# 예보 보관 가지(fc-archive) 다루기. 워크플로에서만 씀 (actions/checkout 이 남긴 인증으로 올림)
#   bash ops/archive.sh pull 폴더          지난 보관 예보를 폴더에 꺼냄 (가지가 아직 없으면 빈 폴더)
#   bash ops/archive.sh push 폴더 새파일폴더  새 예보 사본(날짜.json.gz)을 fc/연도/ 에 넣고, 없던 파일만 올림 (하루 한 번)
# 보관 가지는 main 과 따로 쌓이는 기록이라 사이트·main 기록에는 영향이 없음. 예보값만 있고 개인 정보는 없음.
set -euo pipefail
mode="${1:?pull 또는 push}"
dir="${2:?폴더}"
branch=fc-archive

if [ "$mode" = pull ]; then
  if git fetch --quiet --depth=1 origin "$branch" 2>/dev/null; then
    git worktree add --quiet --force "$dir" FETCH_HEAD
    echo "보관 예보 꺼냄: $(find "$dir/fc" -name '*.json*' 2>/dev/null | wc -l)일치"
  else
    mkdir -p "$dir"
    echo "보관 가지가 아직 없어요 (첫 보관 때 만들어짐)"
  fi
  exit 0
fi

src="${3:?새파일폴더}"
shopt -s nullglob
new=("$src"/*.json.gz)
if [ ${#new[@]} -eq 0 ]; then echo "보관할 새 예보 없음 (23시 발표로 만든 실행이거나 예보 만들기 실패)"; exit 0; fi
git config --global user.name "github-actions[bot]"
git config --global user.email "41898282+github-actions[bot]@users.noreply.github.com"
if [ ! -d "$dir/.git" ] && [ ! -f "$dir/.git" ]; then
  # 가지가 아직 없음: 빈 기록으로 새로 시작
  git worktree add --quiet --force --detach "$dir"
  git -C "$dir" switch --quiet --orphan "$branch"
  printf '%s\n' "# 예보 보관" "" "기상 신호등이 날마다 02시 발표 예보 사본을 쌓는 곳이에요 (fc/연도/날짜.json.gz, gzip 압축 JSON)." \
    "실제 관측과 비교해 '신호등 성적표'를 만들 때 씁니다. 사이트 코드는 main 가지에 있어요." > "$dir/README.md"
  git -C "$dir" add README.md
else
  git -C "$dir" switch --quiet -C "$branch"
fi
added=0
for f in "${new[@]}"; do
  b=$(basename "$f"); y=${b:0:4}
  mkdir -p "$dir/fc/$y"
  if [ ! -e "$dir/fc/$y/$b" ]; then cp "$f" "$dir/fc/$y/$b"; git -C "$dir" add "fc/$y/$b"; added=$((added + 1)); fi
done
if [ "$added" -eq 0 ]; then echo "오늘 예보는 이미 보관돼 있어요"; exit 0; fi
git -C "$dir" commit --quiet -m "예보 보관 ${b%%.*}"
for i in 1 2 3; do
  if git -C "$dir" push --quiet origin "HEAD:refs/heads/$branch"; then echo "예보 보관 올림: ${b%%.*}"; exit 0; fi
  sleep $((i * 5))
done
echo "::warning::예보 보관을 올리지 못했어요"; exit 1
