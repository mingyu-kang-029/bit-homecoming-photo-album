"""2단계: 얼굴 아래 가슴 영역에서 명찰을 읽고 '기수+이름'으로 해석한다."""
import json, math, re, subprocess
from common import *

BIN = WORK / "ocr_bin"
SWIFT = Path(__file__).parent / "ocr.swift"
# 얼굴 크기 기준 가슴 영역: 가로 3.2배, 턱 아래로 3.4배
ROI_W, ROI_TOP, ROI_H = 3.2, 0.15, 3.4
COHORT_RE = re.compile(r"([0-9OoIl|]{1,2})\s*기")
NAME_RE = re.compile(r"[가-힣]{2,4}")


def chest_roi(f):
    fw, fh = f["x2"] - f["x1"], f["y2"] - f["y1"]
    cx = (f["x1"] + f["x2"]) / 2
    x1, x2 = max(0.0, cx - fw * ROI_W / 2), min(1.0, cx + fw * ROI_W / 2)
    y1, y2 = min(1.0, f["y2"] + fh * ROI_TOP), min(1.0, f["y2"] + fh * ROI_H)
    return x1, y1, x2 - x1, y2 - y1


def norm_cohort(tok):
    d = tok.translate(str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"}))
    if d.isdigit() and 0 <= int(d) <= 40:
        return f"{int(d)}기"
    return None


def jamo(s):
    out = []
    for ch in s:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out += [("c", c // 588), ("v", (c % 588) // 28), ("t", c % 28)]
        else:
            out.append(("x", ch))
    return out


def edit(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def fix_with_roster(cohort, name, roster):
    """명단의 이름으로 교정한다. 한 글자 차이 이름이 많아 같은 기수를 먼저 보고, 애매하면 None."""
    ja = jamo(name)
    if cohort and len(name) >= 2:
        part = [n for c, n in roster if c == cohort and name in n]   # 손가락·옷에 가려 잘린 이름
        if len(part) == 1:
            return cohort, part[0]
    if cohort:
        same = sorted((edit(ja, jamo(n)), n) for c, n in roster if c == cohort)
        if same and same[0][0] <= 2 and (len(same) == 1 or same[1][0] > same[0][0]):
            return cohort, same[0][1]
    scored = sorted((edit(ja, jamo(n)), c, n) for c, n in roster)
    if scored and scored[0][0] == 0:
        exact = [x for x in scored if x[0] == 0]
        if len(exact) == 1:                     # 이름이 정확하면 기수 오독보다 이름을 믿는다
            return exact[0][1], exact[0][2]
        return None
    if scored and scored[0][0] == 1 and scored[1][0] > 1:
        return scored[0][1], scored[0][2]
    return None


def parse_lines(lines, roster=()):
    """OCR 줄들에서 (기수, 이름, 신뢰도)를 고른다. 명찰이 아니면 None."""
    best = None
    for ln in lines:
        for variant in [ln["text"], *ln.get("alts", [])]:
            txt = nfc(variant)
            compact = re.sub(r"\s+", "", txt)
            cohort = None
            m = re.search(r"PEB|교수", txt, re.I)
            if m:
                cohort = "교수님" if "교수" in m.group(0) else "PEB"
            else:
                for m in COHORT_RE.finditer(txt):
                    cohort = norm_cohort(m.group(1))
                    if cohort:
                        break
            names = [n for n in NAME_RE.findall(re.sub(r"\d+\s*기|교수님?", " ", compact)) if n not in STOPWORDS]
            if names and cohort:
                cand = (cohort, names[0], ln["conf"] * (1.0 if variant == ln["text"] else 0.8))
                if not best or cand[2] + 1 > best[2]:
                    best = (cand[0], cand[1], cand[2] + 1)
    if best:
        cohort, name, conf = best[0], best[1], best[2] - 1
    else:
        # 기수와 이름이 다른 줄에 있는 경우: 기수 줄과 그에 가장 가까운 이름 줄을 짝짓는다
        cohort_ln, name_ln = None, None
        for ln in lines:
            t = re.sub(r"\s+", "", nfc(ln["text"]))
            m = re.fullmatch(r"(?:제)?([0-9OoIl|]{1,2})기", t)
            if m and norm_cohort(m.group(1)):
                cohort_ln = (norm_cohort(m.group(1)), ln)
            elif re.fullmatch(r"PEB", t, re.I):
                cohort_ln = ("PEB", ln)
        cands = [ln for ln in lines if re.fullmatch(r"[가-힣]{2,4}", re.sub(r"\s+", "", nfc(ln["text"])))
                 and re.sub(r"\s+", "", nfc(ln["text"])) not in STOPWORDS]
        if cohort_ln and cands:
            name_ln = min(cands, key=lambda l: abs(l["y"] - cohort_ln[1]["y"]))
            if abs(name_ln["y"] - cohort_ln[1]["y"]) > 0.25:
                name_ln = None
        if name_ln is not None:
            cohort, name, conf = cohort_ln[0], re.sub(r"\s+", "", nfc(name_ln["text"])), min(name_ln["conf"], cohort_ln[1]["conf"])
        elif cands:
            # 기수 없이 이름만: 가장 큰 글자, 성씨로 시작하는 것만
            top = max(cands, key=lambda l: l["h"])
            cohort, name, conf = None, re.sub(r"\s+", "", nfc(top["text"])), top["conf"] * 0.6
        else:
            return None
    if roster:
        fixed = fix_with_roster(cohort, name, roster)
        if fixed:
            return fixed[0], fixed[1], conf
        conf *= 0.4        # 명단 밖 참석자일 수 있어 버리지 않고 낮은 점수로 검수에 넘긴다
    if name[0] not in SURNAMES:
        return None
    return cohort, name, conf


def is_table_card(lines):
    """탁상 카드는 기수·이름이 가운데 정렬, 명찰은 왼쪽 정렬이다."""
    cohorts = [l for l in lines if re.fullmatch(r"(제)?[0-9OoIl|]{1,2}기", re.sub(r"\s+", "", nfc(l["text"])))]
    names = [l for l in lines if re.fullmatch(r"[가-힣]{2,4}", re.sub(r"\s+", "", nfc(l["text"])))]
    for c in cohorts:
        below = [n for n in names if 0 < n["y"] - c["y"] < 3 * max(c["h"], n["h"])]
        for n in below:
            left = abs(c["x"] - n["x"])
            center = abs(c["x"] + c["w"] / 2 - n["x"] - n["w"] / 2)
            if center < left and left > 0.25 * n["w"]:
                return True
    return False


def tag_fit(cx, cy, text_h, f, H):
    """글자 위치·크기가 이 얼굴의 명찰로 얼마나 그럴듯한가. 작을수록 좋고 None이면 불가능."""
    fh = (f["y2"] - f["y1"]) * H
    fy = f["y2"] * H
    dy = (cy * H - fy) / fh
    dx = abs(cx - (f["x1"] + f["x2"]) / 2) * WIDTH_RATIO[0] / fh
    if dy < 0.2 or dy > 1.75 or dx > 1.3:   # 탁상 카드는 대개 이보다 아래에 있다
        return None
    size = (text_h * H) / fh
    if size < 0.03 or size > 0.32:
        return None
    return dx ** 2 + ((dy - 1.1) / 0.9) ** 2 + (math.log(size / 0.1) / math.log(2.2)) ** 2


WIDTH_RATIO = [1.0]


def owner_filter(lines, roi, me, others, W, H):
    """각 글자를 사진의 모든 얼굴과 비교해, 이 얼굴이 가장 그럴듯한 글자만 남긴다."""
    WIDTH_RATIO[0] = W
    keep = []
    rx, ry, rw, rh = roi
    for ln in lines:
        cx = rx + (ln["x"] + ln["w"] / 2) * rw
        cy = ry + (ln["y"] + ln["h"] / 2) * rh
        text_h = ln["h"] * rh
        mine = tag_fit(cx, cy, text_h, me, H)
        if mine is None:
            continue
        rivals = [v for v in (tag_fit(cx, cy, text_h, o, H) for o in others) if v is not None]
        if all(mine + 0.15 < v for v in rivals):   # 두 사람 사이에서 애매하면 어느 쪽에도 붙이지 않는다
            keep.append(ln)
    return keep


def run():
    con = db()
    if not BIN.exists() or BIN.stat().st_mtime < SWIFT.stat().st_mtime:
        print("OCR 도구 컴파일 중...")
        subprocess.run(["swiftc", "-O", str(SWIFT), "-o", str(BIN)], check=True)
    jobs = []
    for p in con.execute("SELECT id,work_path FROM photos WHERE analyzed=1 AND ocr_done=0"):
        fs = con.execute("SELECT * FROM faces WHERE photo=? AND px>=?", (p["id"], OCR_MIN_PX)).fetchall()
        rois = [dict(zip("xywh", chest_roi(f)), key=f["key"]) for f in fs]
        rois = [r for r in rois if r["w"] > 0 and r["h"] > 0]
        jobs.append({"photo_id": p["id"], "path": p["work_path"], "rois": rois})
    if jobs:
        jf, of = WORK / "ocr_jobs.jsonl", WORK / "ocr_out.jsonl"
        jf.write_text("\n".join(json.dumps(j, ensure_ascii=False) for j in jobs), "utf-8")
        print(f"명찰 판독: 사진 {len(jobs)}장, 가슴 영역 {sum(len(j['rois']) for j in jobs)}개")
        subprocess.run([str(BIN), str(jf), str(of)], check=True)
        with open(of, encoding="utf-8") as f:
            for line in f:
                o = json.loads(line)
                con.execute("INSERT OR REPLACE INTO ocr_raw VALUES(?,?)", (o["key"], json.dumps(o["lines"], ensure_ascii=False)))
        con.executemany("UPDATE photos SET ocr_done=1 WHERE id=?", [(j["photo_id"],) for j in jobs])
        con.commit()
    reparse(con)


def reparse(con=None):
    """OCR을 다시 하지 않고 해석만 다시 한다(명단 추가·규칙 수정 시)."""
    con = con or db()
    roster = load_roster()
    only = {}
    for c, n in roster:
        only.setdefault(c, []).append(n)
    con.execute("DELETE FROM tags")
    n = cards = 0
    for p in con.execute("SELECT id,w,h FROM photos").fetchall():
        fs = con.execute("SELECT * FROM faces WHERE photo=?", (p["id"],)).fetchall()
        for f in fs:
            r = con.execute("SELECT lines FROM ocr_raw WHERE key=?", (f["key"],)).fetchone()
            if not r:
                continue
            groups = {}
            for l in json.loads(r["lines"]):
                groups.setdefault(l.get("rot", 0), []).append(l)
            best = None
            for lines in groups.values():
                mine = owner_filter(lines, chest_roi(f), f, [o for o in fs if o["key"] != f["key"]], p["w"], p["h"])
                if is_table_card(mine):
                    cards += 1
                    continue
                res = parse_lines(mine, roster)
                if not res:
                    # 기수만 읽혔는데 그 기수의 참석자가 한 명뿐이면 그 사람이다
                    for l in mine:
                        c = norm_cohort(re.sub(r"\s*기$", "", re.sub(r"\s+", "", nfc(l["text"])))) if re.fullmatch(r"\S{1,2}\s*기", nfc(l["text"])) else None
                        if c and len(only.get(c, [])) == 1:
                            res = (c, only[c][0], l["conf"] * 0.5)
                if res and (not best or res[2] > best[0][2]):
                    best = (res, mine)
            if best:
                res, mine = best
                con.execute("INSERT OR REPLACE INTO tags VALUES(?,?,?,?,?)",
                            (f["key"], res[0], res[1], res[2], " / ".join(l["text"] for l in mine)))
                n += 1
    # 사각형을 찾아 확대해 다시 읽은 결과(tagfind)로 빈자리를 채운다
    extra = 0
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='tag_crops'").fetchone():
        for r in con.execute("SELECT key,lines FROM tag_crops").fetchall():
            if con.execute("SELECT 1 FROM tags WHERE key=?", (r["key"],)).fetchone():
                continue
            lines = json.loads(r["lines"])
            lines = [l for l in lines if l.get("rot", 0) == 0] or lines
            if is_table_card(lines):
                cards += 1
                continue
            res = parse_lines(lines, roster)
            if res:
                con.execute("INSERT OR REPLACE INTO tags VALUES(?,?,?,?,?)",
                            (r["key"], res[0], res[1], res[2], "확대판독: " + " / ".join(l["text"] for l in lines)))
                extra += 1
    con.commit()
    print(f"명찰로 해석된 얼굴 {n + extra}개(확대판독 {extra}), 탁상 카드로 제외 {cards}개 (명단 {'사용' if roster else '없음'})")
