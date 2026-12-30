# 기상 신호등 (가축 · 농작물 날씨 위험 예보)

재해보험에 든 농가가 우리 지역의 날씨 위험을 미리 보도록 만든 무료 웹 화면입니다.
기상청 예보(오늘~10일 뒤)를 가축 8종·농작물 12품목별 위험 4단계(관심·주의·경계·심각)로 보여 줍니다.

- 농작물: https://minsulovely1223-star.github.io/farm-weather/crop.html (사이트 첫 주소로 들어와도 이 화면)
- 가축: https://minsulovely1223-star.github.io/farm-weather/index.html

> 참고용 화면입니다. 공식 예보·특보는 기상청 날씨누리에서 확인하고, 보험 가입·보상은 농축협·농협손해보험(가축재해보험은 다른 손해보험사도 있음)에 문의합니다.

**고장 났을 때는 [docs/고장났을때.md](docs/고장났을때.md) 를 먼저 보세요.**

---

## 무엇을 보여 주나

| 화면 | 내용 |
|---|---|
| 우리 농장 | 고른 지역·가축(품목)의 날짜별 위험 단계와 이유 |
| 전국 | 시·도와 시군구별 위험 지도·순위 |
| 피해일 조회 | 지난 날짜의 실제 관측값 (최근 5년, 인쇄 가능) |
| 최근 5년 기록 | 같은 때 며칠이나 위험했나, 조심할 달, 생육 단계별 수확 영향 |
| 알림 | 위험이 새로 생기면 휴대폰으로 알림 (이름·전화번호는 받지 않음) |

자료: 기상청 단기·중기예보, 지상관측(ASOS) 일자료, 태풍정보, 기상특보 (모두 공공데이터포털)

## 어떻게 돌아가나

```
GitHub Actions (3시간마다 47분 + 아침 7시 한 번 더)
  1. build_data.py   기상청에서 전국 229개 시군구 예보·관측 자료를 받아 site/data/ 에 저장
  2. 웹 배포         site/ 폴더를 GitHub Pages 에 올림
  3. push/send.mjs   알림 켠 기기에 새 위험만 알림 (Cloudflare 저장소의 목록 사용)
  4. 점검            숨은 실패를 찾아 한글 요약표(Summary)를 남기고, 문제면 빨간불 + 바깥 감시에 알림
```

- 기상청이 계속 응답하지 않으면(20곳 연속 실패) 스스로 멈추고 **지난 화면을 그대로 둡니다.**
- 예보 만들기는 50분, 전체 실행은 75분이 넘으면 멈춥니다. 평소에는 15~35분 걸립니다.
- 개인정보 안내는 `site/privacy.html` 에 있습니다. 알림 서버가 저장하는 항목·보관 기간·맡긴 회사가 바뀌면 이 문서도 같이 고칩니다. 운영자·문의처·시행일은 정해지면 노란 칸에 적습니다.
- 알림 서버(Cloudflare Worker, `push/worker.js`)는 기기 등록·해지만 받습니다. `push/` 가 바뀌어 main 에 올라가면 '알림 서버 배포' 가 자동으로 돕니다.

## 폴더

```
farm-weather/
├─ site/                   웹에 공개되는 화면 (index.html 가축 · crop.html 농작물 · regions.js 시군구 좌표)
├─ build_data.py           전국 예보·관측 파일 만들기 (app.py · stations.py 의 기상청 호출 함수 사용)
├─ agri_stations.json      농업기상 관측지점 목록 (농촌진흥청, 농장 가까운 날씨용)
├─ ops/check_run.py        실행 점검 (한글 요약표·연속 실패 세기)
├─ ops/archive.sh          예보 보관 (fc-archive 가지, 성적표용)
├─ ops/calibrate.mjs       피해 기록으로 기준값 맞춰 보기 (서식 ops/damage_template.csv)
├─ ops/selftest_crop.mjs   농작물 점수 계산 자체 시험
├─ push/                   알림: worker.js(알림 서버) · send.mjs(보내기) · setup.mjs(준비) · cf.mjs(Cloudflare 도우미)
├─ docs/고장났을때.md       고장 대응 순서
├─ docs/작업기록.md         지금까지 만든 내용과 위험 계산 기준
├─ docs/정밀도_높이기.md    적산온도·맑은 새벽·예보 보관·성적표·기준값 보정·농업기상 관측
└─ .github/workflows/      pages.yml(예보 갱신 및 웹 배포) · push-server.yml(알림 서버 배포)
```

## 비밀값 (Settings → Secrets and variables → Actions)

값은 저장소·기록 어디에도 적지 않습니다. 이름만 적어 둡니다.

| 이름 | 쓰는 곳 | 없으면 |
|---|---|---|
| `DATA_GO_KR_KEY` | 공공데이터포털 인증키 (Decoding 키). 농업기상 관측(15078057)도 같은 키로 부름 (활용신청 필요) | 예보를 못 만듦 (빨간불) |
| `CLOUDFLARE_API_TOKEN` | 알림 서버·알림 보내기 | 알림 기능만 꺼짐 |
| `CLOUDFLARE_ACCOUNT_ID` | (선택) Cloudflare 계정 번호 | 토큰으로 자동으로 찾음 |
| `HEALTHCHECK_URL` | (선택) 바깥 감시 Healthchecks 주소 | 실행 자체가 멈춰도 메일이 안 옴 |

## 날짜 챙기기

- **2028-11-30** 공공데이터포털 활용 기간 끝 → 그 전에 연장 신청 (마이페이지 → 활용신청 현황)
- Cloudflare API 토큰 만료일 (토큰을 만들 때 정한 날짜) → 그 전에 새 토큰으로 바꾸기

## 내 컴퓨터에서 보기 (개발용)

1. 이 폴더에 `.env` 파일을 만들고 `DATA_GO_KR_KEY=인증키` 한 줄 입력 (`.env` 는 절대 올리지 않음)
2. `python app.py --check` → 정상인지 확인
3. `python app.py` 실행 후 브라우저에서 http://localhost:8000

키 없이 화면만 보기: `python app.py --mock` · 예보 파일만 시험으로 만들기: `python build_data.py --mock`

## 참고

- 중기예보(4~10일 뒤)는 기온·날씨·강수확률만 있어서 강수량·적설·풍속은 '자료 없음'으로 보입니다.
- 단기예보는 가장 새로 나온 발표를 씁니다(하루 8번 발표). 오늘의 지난 시간과 최고·최저기온은 02시 발표로 채웁니다. 화면 위쪽에 실제 발표 시각과 받은 시각이 나옵니다.
- 위치는 시군구청 부근 좌표 기준입니다 (`site/regions.js`).
- 위험 기준값은 `site/index.html`(가축), `site/crop.html`(농작물) 안의 표에 있습니다. 자세한 기준은 `docs/작업기록.md`.
