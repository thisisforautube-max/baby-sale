# 👶 아기옷 세일 80·90

10곳 아기옷 브랜드/몰의 **세일 상품을 사이즈 80·90 재고 기준으로 통합**해 보여주는 PWA입니다.

- 라이브: https://thisisforautube-max.github.io/baby-sale/
- 저장소: https://github.com/thisisforautube-max/baby-sale
- 매일 **10:00 KST** 자동 수집(`.github/workflows/update.yml`) → `data.json`·`thumbs/`·`prev_day_snapshot.json` 갱신

## 한눈에

| 항목 | 값 (2026-12-23 11:25 KST 수집 기준) |
|---|---|
| 전체 상품 | **1,497개** |
| 80 보유 | 952개 · 90 보유 1,123개 · 둘 다 578개 |
| 썸네일 | 1,497/1,497장 (`thumbs/`, 160×160 JPEG) |
| 특이사항 | 첫 기준 스냅샷 저장(다음 갱신부터 신규/추가 인하/품절 비교) |

## 수집 기준

**공통(선웅님 확정)**
- 사이즈 **80 · 90** — 호환 표기: `80`, `080`, `BABY 80`, `80-90`(둘 다), `12M`/`12개월`→80, `18개월`→80·90, `24M`/`24개월`→90, `80(12-18개월)` 등
- 해당 사이즈 **재고 1개 이상**인 상품만 수록 (재고 수량 숫자는 표시하지 않음 · 구매 가능한 사이즈 칩만 표시)
- 카드 전체가 상품 링크 · 기본 정렬 **할인율 높은순** → 가격 낮은순 → 가격 높은순
- 필터: 브랜드/몰 드롭박스(몰별 개수), 사이즈 칩 `전체·80·90`, `할인 30%↑` 토글, 상품명·브랜드 검색, 초기화(제목 클릭도 동일)

**몰별 수집 범위와 상한** (사이트 부하·Cafe24 일시 접속제한 방지를 위한 상한 포함)

| # | 몰/브랜드 | 수집 경로 | 상한·기준 | 수록 |
|---|---|---|---|---|
| 1 | 유니클로 베이비 | 공홈 API v5 `flagCodes=discount,limitedOffer` → `l2s` 재고 | BABY 세일 전수(28개) 중 80·90 재고 | **22** |
| 2 | 무인양품 베이비 | `mujikorea.co.kr` BFF JSON (아동 44·45 카테고리 126개) | 세일(정가>판매가) & BABY 80·90 재고 | **4** |
| 3 | 탑텐키즈 베이비 | `topten10.goodwearmall.com` 가격인하(SSMA46A18)·아울렛(outlet/SSMA46)·베이비 전체(SSMA46) 목록 + `view.json` | 후보 256개 중 206개 상세 확인 → 80·90 재고 | **174** |
| 4 | 아가방몰 (아가방·디즈니베이비 등) | `agabangmall.com` Cafe24 OUTLET `cate_no=71` 목록 + 상세 `option_stock_data` | OUTLET 436개 중 **최신순 상위 285개** 상세 확인(상한) → 80·90 재고 | **184** |
| 5 | 코니 | `konny.co.kr` 가격인하 `cate_no=233` 전수(106개) + 상세 재고 | 전수 확인 → 80·90 재고 | **47** |
| 6 | 모이몰른 | `style24.com` 아울렛 JSON(brandGroupNo=950, formalGb=G009_20, 1,164품목) + `option1/list`·`option2/list` POST 재고 재확인 | 080/090 목록 후보 403개 전수 확인 → 80·90 재고 | **403** |
| 7 | 해피랜드·압소바(비키즈 포함) | `happylandmall.com` 이벤트세일 11건(631개) + `layer_option.php` 옵션·재고 | 전수 확인 · 할인 상품만(정상가 컬렉션 제외) → 80·90 재고 | **343** |
| 8 | 오르시떼 | `orcite.co.kr` 특가 `cate_no=297`(1,463개) 중 아동 763개 + 상세 `option_stock_data` (아동 사이즈 60~85, 90 없음) | **최신순 상위 120개** 상세 확인(상한) → 80 재고 | **56** |
| 9 | 룩스루 (블루독 베이비·밍크뮤·알로봇) | `looxloo.com` Cafe24 카테고리 27 블루독 베이비 · 26 밍크뮤 · 48 아울렛(브랜드 BLUEDOG baby·minkmui·R.ROBOT) | 아울렛몰 특성상 전 품목 할인 → **할인율 40%↑**(381개) 중 **할인율 높은순 상위 200개** 상세 확인(상한) → 12개월(80)·24개월(90) 재고 | **133** |
| 10 | 무신사 베이비 | `api.musinsa.com` PLP v4 + `curl_cffi(chrome110)` 옵션·`prioritized-inventories` | 베이비패션(106001) 세일 **할인율 40%↑**(299개) + 블루독베이비·밍크뮤 브랜드관 세일 전수(886개) = 1,185 후보 → 옵션 80·90계열(12개월→80, 18개월→80·90, 24개월→90) 실재고 750개 → 최종 **할인율 40%↑**만 수록 | **131** |

> 상한은 사이트의 Cafe24 일시 접속제한(봇 확인)에 걸리지 않게 하기 위한 것입니다. 수집 스크립트는 요청 간격을 조절하며, 걸리면 그 호스트를 이번 실행에서 건너뛰고 캐시로 재개합니다.

### 무신사 기준 보충
- `category=106001&isSale=true&sortCode=DISCOUNT_RATE`를 할인율순으로 40% 아래가 나올 때까지(5페이지, 299개 ≥40%).
- 106001에는 '12개월 이하'가 빠져 있어 `brand=bluedogbaby`(533개)·`brand=minkmui`(353개) 세일관을 추가로 후보에 넣고, 옵션 사이즈에 80·90 계열이 있고 실재고가 있는 상품만 남긴 뒤(750개) 최종 할인율 40%↑(131개)만 수록합니다.

## 파일 구조

```
baby-sale-pwa/
├── index.html              # 모바일 우선 라이트/다크 UI (필터·정렬·검색·특이사항·더 보기)
├── data.json               # 수록 상품 1,497개 + 수집 기준(criteria)·경고(warnings)
├── prev_day_snapshot.json  # 전일 최종 스냅샷(특이사항 비교 기준)
├── thumbs/                 # 160×160 JPEG 썸네일 1,497장
├── sw.js                   # Service Worker (CACHE_NAME='baby-sale-pwa-v1')
├── manifest.json · icon-192.png · icon-512.png · .nojekyll
├── scrape.py               # 통합 수집 오케스트레이터 (브랜드별 try/except, warnings 기록)
├── scrapers/               # 브랜드별 독립 모듈 10개 + common.py
│   ├── common.py           # 캐시·HTTP(재시도·간격제한)·사이즈 매칭·썸네일·스냅샷/특이사항
│   ├── uniqlo.py  muji.py  topten.py  agabang.py  konny.py
│   ├── moimoln.py happyland.py  orcite.py  looxloo.py  musinsa.py
├── requirements.txt        # requests, Pillow, curl_cffi
└── .github/workflows/update.yml   # 매일 10:00 KST 수집 + Pages 배포 (저장소에는 권한 제한으로 미푸시)
```

## 로컬 실행 / 갱신

```bash
cd baby-sale-pwa
pip install -r requirements.txt

python3 scrape.py                  # data.json 갱신 (prev_day_snapshot 유지)
python3 scrape.py --finalize-day   # + prev_day_snapshot.json 갱신 (매일 1회 실행용)
python3 scrape.py --only uniqlo,muji   # 특정 브랜드만 (개발용)
```

- 수집이 중단돼도 `.cache/`(원본 응답, 3시간 TTL) 덕분에 재실행 시 빠르게 이어집니다.
- 특이사항: 전일 최종 스냅샷 대비 **신규 / 추가 인하 / 품절(내려감)** 계산. 첫 기준 스냅샷만 있는 상태에서는 "특이사항 없음"으로 표시됩니다.
- 실패한 몰은 `data.json`의 `warnings`와 `brand_stats`에 남고, 앱의 `📋 수집 기준` 박스에도 경고로 표시됩니다.

## 검증 (2026-12-23, 헤드리스 Chromium 430×932)

- 브랜드 드롭박스(10곳 개수), 사이즈 칩 `80`/`90`, 정렬 3단계(할인율→가격 낮은순→가격 높은순), 제목 클릭 초기화+맨 위 스크롤, 검색, `할인 30%↑` 토글
- 사이즈 칩에 **재고 수량 숫자 0건** 표기
- 이미지 1,497장 썸네일 로드(외부 URL 대체 로직 포함), 다크 모드, 콘솔·페이지 에러 0
- 스크린샷·결과: `/workspace/proofs/baby-sale-pwa/`
