"""경로, 판정 기준값, DB, 명단·결정 파일. 모든 입출력은 DATA 폴더 안에서만 일어난다."""
import csv, json, os, re, sqlite3, unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 사진·명단·얼굴 정보는 모두 data/에만 둔다(.gitignore로 커밋 제외)
DATA = Path(os.environ.get("BIT_DATA", HERE.parent / "data"))
SRC = DATA / "원본"
DB = DATA / "index.sqlite"
FACES = DATA / "faces"            # 검수용 얼굴 썸네일
CACHE = DATA / "cache"            # 검수용 사진·확대 판독 조각
DECISIONS = DATA / "decisions.json"
CLUSTERS = DATA / "clusters.json"
HINTS = DATA / "hints.json"
DIST = DATA / "dist"
MODELS = DATA / "models"          # InsightFace buffalo_l, 첫 실행 때 내려받는다
WEB = HERE.parent / "web"
SERVER = HERE.parent / "server"

# 판정 기준값. 샘플 사진으로 정했고 근거는 분류_방법과_결과.md에 있다
MAX_SIDE = 4000        # 얼굴을 찾을 때 쓰는 긴 변 픽셀(특징은 원본 해상도에서 뽑는다)
CORE_MIN_PX = 48       # 묶음의 뼈대가 될 수 있는 최소 얼굴 크기
OCR_MIN_PX = 28        # 이보다 작은 얼굴의 명찰은 읽지 않는다
REVIEW_MIN_PX = 24     # 이보다 작은 얼굴은 배경 인물로 본다
T_LINK = 0.50          # 얼굴 두 장을 바로 연결하는 유사도
T_GUARD = 0.36         # 연결할 때 두 묶음 중심이 최소한 이만큼 닮아야 함
T_MERGE = 0.45         # 묶음 중심끼리 합치는 유사도
T_OVERRIDE = 0.60      # 명찰 이름이 달라도 이만큼 닮으면 합치고 '이름 충돌'로 검수에 올린다
T_EX_ASSIGN = 0.40     # 사람의 가장 닮은 사진 3장과 비교한 유사도
T_EX_MARGIN = 0.08     # 2등 후보와의 최소 차이
MIN_FRONTAL_FACES = 3  # 정면 얼굴이 이만큼 없는 묶음은 사람으로 보지 않는다
T_PROFILE = 0.50       # 옆모습은 더 엄격한 유사도
M_PROFILE = 0.10       # 옆모습의 최소 차이
T_CLOTHES = 0.20       # 옆모습을 붙일 때 요구하는 옷 색 유사도
T_BURST_BONUS = 0.06   # 20초 안에 연달아 찍은 사진에서 같은 자리에 있던 사람에게 주는 가점
T_SAME_NAME = 0.28     # 명찰 이름이 같은 묶음을 합치는 최소 유사도
AUTO_MIN_READS = 2     # 자동 확정에 필요한 명찰 판독 사진 수
AUTO_MIN_SHARE = 0.7   # 자동 확정에 필요한 1등 이름 득표율
GROUP_MIN_FACES = 10   # 단체사진으로 보고 검수에 올리는 얼굴 수

STOPWORDS = {"연세대", "연세대학교", "경영혁신", "경영혁신학회", "학회", "홈커밍", "주년", "명찰", "이름",
             "교수", "교수님", "알럼나이", "논액팁", "액팁", "캐비닛", "운영진", "회장", "부회장", "트라디노이", "감사합니다", "환영합니다"}
SURNAMES = set("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉사부가복태목형계피두감음빈동온호범좌팽승간상갈")


def nfc(s):
    return unicodedata.normalize("NFC", s or "").strip()


def clean_name(s):
    return re.sub(r"\s+", "", nfc(s))


def pretty(label):
    return label.replace("|", " ")


def db():
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS photos(id TEXT PRIMARY KEY, path TEXT, w INT, h INT, taken TEXT, n_faces INT);
    CREATE TABLE IF NOT EXISTS faces(key TEXT PRIMARY KEY, photo TEXT, x1 REAL, y1 REAL, x2 REAL, y2 REAL,
      px REAL, score REAL, frontal REAL, emb BLOB, clothes BLOB);
    CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo);
    CREATE TABLE IF NOT EXISTS ocr_raw(key TEXT PRIMARY KEY, lines TEXT);
    CREATE TABLE IF NOT EXISTS tag_crops(file TEXT PRIMARY KEY, key TEXT, lines TEXT);
    CREATE TABLE IF NOT EXISTS tags(key TEXT PRIMARY KEY, cohort TEXT, name TEXT, conf REAL, raw TEXT);
    """)
    return con


def load_decisions():
    d = {"assign": {}, "ignore": [], "detached": [], "proposals": [], "absent": [], "hold": [], "verified": {}}
    if DECISIONS.exists():
        d.update(json.loads(DECISIONS.read_text("utf-8")))
    return d


def save_decisions(d):
    tmp = DECISIONS.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(DECISIONS)   # 쓰는 도중 꺼져도 이전 결정이 남는다


def read_csv(name):
    p = DATA / name
    return [[nfc(x) for x in r] for r in csv.reader(open(p, encoding="utf-8-sig")) if r] if p.exists() else []


def load_roster():
    """roster.csv: 기수,이름 (예: 12기,홍길동)"""
    return sorted({(c, clean_name(n)) for c, n, *_ in read_csv("roster.csv") if n and n != "이름"})


def load_seats():
    """seats.csv: 기수,이름,(아무 값),테이블번호"""
    return {f"{r[0]}|{r[1]}": int(r[3]) for r in read_csv("seats.csv")}


def load_phones():
    """phones.csv: 기수,이름,뒷4자리 (첫 줄은 제목)"""
    return {(r[0], r[1]): r[2] for r in read_csv("phones.csv")[1:]}
