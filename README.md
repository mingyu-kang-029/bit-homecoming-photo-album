# BIT 20주년 홈커밍 포토앨범

행사 사진 651장에서 참석자 얼굴과 가슴 명찰을 읽어, 각자 기수·이름·전화번호 뒷 4자리로 자기 사진만 찾아 내려받게 한 사이트의 코드다.
2026-10-30 행사 후 약 한 달 운영하고 내렸다.

- 방법·가설·정확도·결과: [분류_방법과_결과.md](분류_방법과_결과.md)
- 실제로 운영했던 코드 그대로: [기록/운영판/](기록/운영판/README.md)
- 이 폴더의 코드는 운영판을 [ponytail](https://github.com/DietrichGebert/ponytail) 원칙(가장 적은 코드, 더하기보다 지우기, 위험한 로직엔 작은 점검)으로 다시 쓴 판이다. 운영 데이터로 돌려 같은 결과를 확인했다(아래 '운영판과 같은지').

> **개인정보 삭제 기록 (2026-12-11)**
> 사진 원본, 얼굴 벡터·묶음, 명찰 판독 결과, 검수 기록, 참가자 명단·전화번호, 서버용 검색 표,
> 배포된 사이트(Worker)와 R2 사진을 모두 지웠다. 이 저장소에는 코드와 방법 기록만 있다.
> 사진·명단은 `data/`에만 두며 `.gitignore`로 커밋되지 않는다.

## 구조

```
pipeline/            사진 → 사람 판정 (Python, 이 Mac에서만 돌린다)
  bit.py             단계 실행
  settings.py        경로·판정 기준값·DB·명단/좌석/전화번호/결정 파일 읽기
  faces.py           1 얼굴 찾기 + 작은 얼굴은 원본 해상도로 특징 + 상의 색
  nametags.py        2 명찰 읽기(ocr.swift, Apple Vision) → 확대 재판독 → 명단으로 교정
  people.py          3 얼굴 묶기와 이름 판정
  hints.py             이름 없는 묶음에 좌석·명찰 조각으로 후보 제안
  review.py/.html    4 검수 도구(127.0.0.1:8765)
  website.py         5 사이트 파일 + 서버용 검색 표(해시) 만들기
  requirements.txt   실제로 쓴 패키지 버전
web/                 휴대폰 사이트(내 사진·전체 사진·확대·체크·저장)
server/              Cloudflare Worker(비밀번호·세션·내 사진 찾기), R2 업로드
tests/               명찰 규칙·서버 자체 점검
data/                (커밋 안 됨) 사진·명단·얼굴 DB·사이트 결과물
기록/운영판/          실제 운영했던 코드(정리 전)
```

## 준비 (macOS, Apple Silicon)

```
python3.12 -m venv .venv && .venv/bin/pip install -r pipeline/requirements.txt
npm install
```

- 얼굴 모델 InsightFace `buffalo_l`은 첫 실행 때 `data/models/`에 내려받는다.
- 명찰 판독기는 첫 실행 때 `swiftc`로 `data/ocr_bin`에 컴파일한다(Xcode 명령줄 도구 필요).

`data/`에 넣을 것:
- `원본/`: 사진
- `roster.csv`: `기수,이름`
- `seats.csv`: `기수,이름,(아무 값),테이블번호` (후보 제안용, 없어도 됨)
- `phones.csv`: 첫 줄 제목, 그다음 `기수,이름,뒷4자리`

## 실행

```
.venv/bin/python pipeline/bit.py all      # 얼굴 → 명찰 → 묶기 (중단해도 이어서)
.venv/bin/python pipeline/bit.py review   # 검수
.venv/bin/python pipeline/bit.py site     # data/dist 와 data/people.gen.js 만들기
```

점검:

```
.venv/bin/python tests/test_nametags.py
node tests/test_worker.mjs
```

## 배포 (Cloudflare Workers + R2)

```
npx wrangler login
npx wrangler r2 bucket create bit-homecoming-photos
node server/upload.mjs bit-homecoming-photos   # 중단해도 이어서 올린다
npx wrangler deploy
npx wrangler secret put SITE_PASSWORD          # 이 전에는 사이트가 503으로 닫혀 있다
```

- 모든 요청은 `server/worker.js`가 먼저 받는다. 로그인 전에는 로고와 스타일시트만 열린다.
- 로그인은 브라우저를 닫거나 3시간이 지나면 풀린다. 로그인·내 사진 찾기 시도는 IP당 1분 10회.
- 검색 표(`data/people.gen.js`)는 서버 코드 안에만 들어가고 사이트 파일로는 내려가지 않는다.
- 공유가 끝나면 `npx wrangler delete`와 버킷 삭제로 사진을 내린다.

## 운영판에서 지운 것과 이유

| 지운 것 | 이유 |
|---|---|
| `refine.py`, `clothes.py` | 얼굴 찾기와 같은 사진을 다시 여는 별도 단계였다. `faces.py` 한 번에 합쳤다. |
| `tagfind.py` | `nametags.reread()`로 합쳤다. |
| `evaluate.py`, `suggest_eval.py` | 기준을 정할 때 한 번 쓴 실험 코드다. 결과 수치는 `분류_방법과_결과.md`에 있다. |
| RAW·HEIC·PNG 변환 | 실제 사진은 모두 Canon JPEG였다. |
| 기준값을 바꾸는 환경변수, 쓰지 않는 기준값 | 튜닝이 끝났다. |
| 검수 도구의 사진 제외, 얼굴 없이 이름 넣기 | 한 번도 쓰이지 않았다. |
| 이름 검색용 공개 파일(`data/p`, `data/n`) | 전화번호 확인을 서버로 옮긴 뒤 남은 흔적이다. |
| `cluster.py`의 중복 코드 | 한 곳으로 모았다. |

파이썬은 13개 1,781줄에서 8개 1,336줄로 줄었다(-25%). 사이트와 서버 코드는 거의 그대로다.

## 운영판과 같은지 (2026-11-09 확인)

실제 데이터의 임시 복사본으로 돌려 비교했다.

| 단계 | 결과 |
|---|---|
| 명찰 해석 | 해석된 얼굴 566개, 기수·이름·신뢰도·원문까지 동일 |
| 사람 묶기 | 87명, 사람마다 얼굴 목록과 순서, 검수 대상 509개, 통계 동일 |
| 후보 제안 | 확정된 15명을 숨기고 비교, 후보 44개 동일 |
| 사이트 데이터 | 사진 목록(651장)과 검색 표(87명) 동일 |
| 얼굴 찾기 | 사진 3장(75명 단체사진 포함)으로 비교, 위치 동일, 특징 유사도 0.984 이상 |
| 사이트·서버 | 아이폰·갤럭시 자동 테스트 통과 |

651장 전체 얼굴 찾기를 처음부터 다시 돌려 비교하지는 않았다(몇 시간 걸림).
