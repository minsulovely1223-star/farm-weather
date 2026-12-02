# 농장 기상위험 예보판 (가축 · 농작물)

도·시군구와 기준일자를 고르면 기상청 예보(오늘~10일 뒤)를 가축·농작물별 위험 4단계(관심·주의·경계·심각)로 보여줍니다.

---

## A. 웹주소로 공개하기 (PC·휴대폰, 설치 없이) ← 추천

GitHub가 3시간마다 기상청 예보를 받아 전국 229개 시군구 위험도를 미리 만들어 두고,
`https://내아이디.github.io/farm-weather/` 주소로 보여줍니다. 무료입니다.

### 1. GitHub 가입
https://github.com 에서 무료 가입합니다.

### 2. 저장소 만들기
오른쪽 위 **+** → **New repository**
- Repository name: `farm-weather`
- **Public** 선택 (무료 계정에서 웹주소 공개는 Public만 가능. 키는 아래 3번처럼 따로 숨겨서 안전합니다)
- **Create repository** 클릭

### 3. 파일 올리기
1. 받은 zip을 **새 폴더에** 압축 풉니다. (기존 폴더의 `.env` 파일은 절대 올리지 마세요)
2. 저장소 화면에서 **uploading an existing file** 클릭
3. 압축 푼 `livestock-weather` 폴더 **안의 모든 것**(app.py, build_data.py, stations.py, site 폴더, .github 폴더 등)을 끌어다 놓기
4. 아래 **Commit changes** 클릭

> `.github` 폴더가 안 올라갔다면: **Add file → Create new file** → 파일 이름에 `.github/workflows/pages.yml` 입력
> → `.github/workflows/pages.yml` 파일 내용을 그대로 붙여넣기 → **Commit changes**

### 4. API 키 숨겨서 등록
저장소 **Settings → Secrets and variables → Actions → New repository secret**
- Name: `DATA_GO_KR_KEY`
- Secret: 공공데이터포털 인증키 (Decoding 키)
- **Add secret**

### 5. 웹주소 켜기
**Settings → Pages → Build and deployment → Source** 를 **GitHub Actions** 로 선택

### 6. 첫 실행
**Actions** 탭 → 왼쪽 **예보 갱신 및 웹 배포** → **Run workflow** → 초록 버튼
약 5분 뒤 초록 체크가 뜨면 완료. 주소: `https://내아이디.github.io/farm-weather/`
(농작물: 주소 뒤에 `crop.html`, 화면 위 '농작물' 메뉴로도 이동)

이후에는 3시간마다 자동으로 갱신됩니다. 휴대폰에서는 주소를 열고 **홈 화면에 추가**하면 앱처럼 쓸 수 있습니다.

**빨간 X가 뜨면**: 실패한 실행을 눌러 `전국 시군구 예보 만들기` 단계의 글자를 복사해 알려주세요.
(해외 서버에서 공공데이터포털 접속이 막히는 경우가 있어, 그때는 다른 방법으로 바꿔 드립니다)

---

## B. 내 컴퓨터에서만 보기

1. 이 폴더에 `.env` 파일을 만들고 `DATA_GO_KR_KEY=인증키` 한 줄 입력
2. `python app.py --check` → 3/3 정상인지 확인
3. `python app.py` 실행 후 브라우저에서 http://localhost:8000 (까만 창은 켜 두기)

키 없이 화면만 보기: `python app.py --mock`

---

## 참고
- 사용하는 공공데이터포털 서비스: 기상청 단기예보, 중기예보, 지상(ASOS) 일자료
- 중기예보(4~10일 뒤)는 기온·날씨·강수확률만 제공 → 강수량·적설·풍속은 '자료 없음'
- 위치는 시군구청 부근 좌표 기준 (site/regions.js 에서 수정 가능)
- 위험 기준값은 site/index.html(가축), site/crop.html(농작물) 안의 표에서 수정
