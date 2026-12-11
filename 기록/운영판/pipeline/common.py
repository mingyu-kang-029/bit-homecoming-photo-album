"""공통 경로·DB·이름 정규화. BIT_ROOT 환경변수로 테스트 폴더를 지정할 수 있다."""
import csv, json, os, re, sqlite3, unicodedata
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("BIT_ROOT", PROJECT))
SRC = ROOT / "원본"
WORK = ROOT / "work"
DIST = ROOT / "dist"
REVIEW_DIR = ROOT / "검수"
DECISIONS = REVIEW_DIR / "decisions.json"
ROSTER = ROOT / "roster.csv"
CLUSTERS = WORK / "clusters.json"
MODELS = PROJECT / "work" / "models"
WEB = PROJECT / "web"

# ── 판정 기준값. 실제 사진을 보고 조정한다 ─────────────────────
MAX_SIDE = 4000        # 분석에 쓰는 긴 변 픽셀
CORE_MIN_PX = 48       # 군집의 뼈대가 될 수 있는 최소 얼굴 크기
OCR_MIN_PX = 28        # 이보다 작은 얼굴의 명찰은 읽지 않는다
REVIEW_MIN_PX = 24     # 이보다 작은 얼굴은 배경 인물로 보고 검수에서도 뺀다
T_LINK = 0.50          # 얼굴 두 장을 바로 연결하는 유사도
T_GUARD = 0.36         # 합칠 때 두 군집 중심이 최소한 이 정도는 닮아야 함
T_MERGE = 0.45         # 군집 중심끼리 합치는 유사도
T_ASSIGN = 0.40        # 흐린·작은 얼굴을 기존 사람에게 붙이는 유사도
T_MARGIN = 0.07        # 1등 후보와 2등 후보의 최소 차이
T_EX_ASSIGN = float(os.environ.get("BIT_T_EX", 0.40))    # 사람의 가장 닮은 사진 3장과 비교한 유사도
T_EX_MARGIN = float(os.environ.get("BIT_M_EX", 0.08))    # 다른 후보와의 최소 차이
MIN_FRONTAL_FACES = 3  # 정면 얼굴이 이만큼 없는 묶음은 사람으로 인정하지 않는다(옆·뒷모습이 뭉친 묶음 방지)
T_PROFILE = float(os.environ.get("BIT_T_PROF", 0.50))    # 옆모습은 더 엄격한 유사도
M_PROFILE = 0.10       # 옆모습의 최소 차이
T_CLOTHES = 0.20       # 옆모습을 붙일 때 요구하는 옷 유사도
T_BURST_BONUS = 0.06   # 연속 촬영에서 같은 자리에 있던 사람에게 주는 가점
T_SAME_NAME = 0.28     # 명찰 이름이 같을 때 합치는 최소 유사도
AUTO_MIN_READS = 2     # 자동 확정에 필요한 명찰 판독 사진 수
AUTO_MIN_SHARE = 0.7   # 자동 확정에 필요한 1등 이름 득표율
GROUP_MIN_FACES = int(os.environ.get("BIT_GROUP_MIN", 10))   # 단체사진으로 보고 검수에 올리는 얼굴 수

STOPWORDS = {"연세대", "연세대학교", "경영혁신", "경영혁신학회", "학회", "홈커밍", "주년", "명찰", "이름",
             "교수", "교수님", "알럼나이", "논액팁", "액팁", "캐비닛", "운영진", "회장", "부회장", "트라디노이", "감사합니다", "환영합니다"}
SURNAMES = set("김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉사부가복태목형계피두감음빈동온호범좌팽승간상갈")


def nfc(s):
    return unicodedata.normalize("NFC", s or "").strip()


def clean_name(s):
    return re.sub(r"\s+", "", nfc(s))


def label_of(cohort, name):
    return f"{cohort}|{name}"


def pretty(label):
    c, _, n = label.partition("|")
    return f"{c} {n}".strip()


def db():
    WORK.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(WORK / "index.sqlite", timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS photos(
      id TEXT PRIMARY KEY, path TEXT, work_path TEXT, w INT, h INT, bytes INT,
      taken TEXT, n_faces INT, analyzed INT DEFAULT 0, ocr_done INT DEFAULT 0);
    CREATE TABLE IF NOT EXISTS faces(
      key TEXT PRIMARY KEY, photo TEXT, x1 REAL, y1 REAL, x2 REAL, y2 REAL,
      px REAL, score REAL, frontal REAL, blur REAL, emb BLOB);
    CREATE INDEX IF NOT EXISTS faces_photo ON faces(photo);
    CREATE TABLE IF NOT EXISTS tags(
      key TEXT PRIMARY KEY, cohort TEXT, name TEXT, conf REAL, raw TEXT);
    CREATE TABLE IF NOT EXISTS ocr_raw(key TEXT PRIMARY KEY, lines TEXT);
    """)
    return con


def load_decisions():
    base = {"assign": {}, "ignore": [], "detached": [], "photo_tags": {}, "excluded_photos": []}
    if DECISIONS.exists():
        base.update(json.loads(DECISIONS.read_text("utf-8")))
    return base


def save_decisions(d):
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    tmp = DECISIONS.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(DECISIONS)


def load_roster():
    """roster.csv(기수,이름)가 있으면 OCR 오탈자 교정에 쓴다."""
    if not ROSTER.exists():
        return []
    out = []
    with open(ROSTER, encoding="utf-8-sig") as f:
        for r in csv.reader(f):
            if len(r) < 2:
                continue
            c, n = nfc(r[0]), clean_name(r[1])
            if not n or n == "이름":
                continue
            m = re.fullmatch(r"(\d+)\s*기?", c)
            out.append((f"{int(m.group(1))}기" if m else c, n))
    return sorted(set(out))
