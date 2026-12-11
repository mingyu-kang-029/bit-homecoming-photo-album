"""2단계: 얼굴 아래 가슴에서 명찰을 읽고 '기수+이름'으로 해석한다.
read()   가슴 영역을 Apple Vision으로 읽는다(사진당 한 번).
reread() 명찰 조각만 읽힌 자리를 크게 확대해 다시 읽는다.
parse()  읽은 글자를 해석한다. 규칙이나 명단을 바꾸면 이것만 다시 돌리면 된다."""
import json, math, re, subprocess
import cv2
import numpy as np
from PIL import Image, ImageOps
from settings import *

Image.MAX_IMAGE_PIXELS = None
SWIFT = HERE / "ocr.swift"
BIN = DATA / "ocr_bin"
ROI_W, ROI_TOP, ROI_H = 3.2, 0.15, 3.4      # 가슴 영역: 얼굴 폭의 3.2배, 턱 아래 0.15~3.4배
COHORT_RE = re.compile(r"([0-9OoIl|]{1,2})\s*기")
COHORT_LINE = re.compile(r"(?:제)?([0-9OoIl|]{1,2})기")
NAME_LINE = re.compile(r"[가-힣]{2,4}")
# 확대해서 다시 읽을 만한 명찰 조각: BIT 로고, 20, 기수, 이름 일부
MARKER = re.compile(r"^(B[I1l|iT7!]?[T7]?|8[T7]|BT|ET|B|2[0o]|[0-9OoIl|]{1,2}\s*기|\d{1,2}|기|[가-힣]{1,4}\??|.*nniv.*|.*Homec.*)$")
NOISE = re.compile(r"LOEWE|DIPTY|PARIS|LUCKY|DRAW|amie|식품|과일|카이볼", re.I)


def compact(text):
    return re.sub(r"\s+", "", nfc(text))


def chest_roi(f):
    fw, fh, cx = f["x2"] - f["x1"], f["y2"] - f["y1"], (f["x1"] + f["x2"]) / 2
    x1, x2 = max(0.0, cx - fw * ROI_W / 2), min(1.0, cx + fw * ROI_W / 2)
    y1, y2 = min(1.0, f["y2"] + fh * ROI_TOP), min(1.0, f["y2"] + fh * ROI_H)
    return x1, y1, x2 - x1, y2 - y1


def norm_cohort(tok):
    d = tok.translate(str.maketrans("OoIl|", "00111"))
    return f"{int(d)}기" if d.isdigit() and int(d) <= 40 else None


def jamo(s):
    out = []
    for ch in s:
        c = ord(ch) - 0xAC00
        out += [(c // 588, "c"), ((c % 588) // 28, "v"), (c % 28, "t")] if 0 <= c < 11172 else [(ch, "x")]
    return out


def edit(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[-1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def jamo_dist(a, b):
    return edit(jamo(a), jamo(b))


def fix_with_roster(cohort, name, roster):
    """명단 이름으로 교정한다. 한 글자 차이 이름이 많아 같은 기수부터 보고, 애매하면 None."""
    if cohort and len(name) >= 2:
        part = [n for c, n in roster if c == cohort and name in n]     # 손가락·옷에 가려 잘린 이름
        if len(part) == 1:
            return cohort, part[0]
    if cohort:
        same = sorted((jamo_dist(name, n), n) for c, n in roster if c == cohort)
        if same and same[0][0] <= 2 and (len(same) == 1 or same[1][0] > same[0][0]):
            return cohort, same[0][1]
    scored = sorted((jamo_dist(name, n), c, n) for c, n in roster)
    exact = [s for s in scored if s[0] == 0]
    if exact:
        return (exact[0][1], exact[0][2]) if len(exact) == 1 else None   # 이름이 정확하면 기수 오독보다 이름을 믿는다
    if len(scored) > 1 and scored[0][0] == 1 and scored[1][0] > 1:
        return scored[0][1], scored[0][2]
    return None


def read_line_pair(lines):
    """기수와 이름이 다른 줄에 있을 때: 기수 줄과 높이가 가장 가까운 이름 줄을 짝짓는다."""
    cohort_ln = None
    for ln in lines:
        t = compact(ln["text"])
        m = COHORT_LINE.fullmatch(t)
        if m and norm_cohort(m.group(1)):
            cohort_ln = (norm_cohort(m.group(1)), ln)
        elif t.upper() == "PEB":
            cohort_ln = ("PEB", ln)
    names = [ln for ln in lines if NAME_LINE.fullmatch(compact(ln["text"])) and compact(ln["text"]) not in STOPWORDS]
    if cohort_ln and names:
        ln = min(names, key=lambda l: abs(l["y"] - cohort_ln[1]["y"]))
        if abs(ln["y"] - cohort_ln[1]["y"]) <= 0.25:
            return cohort_ln[0], compact(ln["text"]), min(ln["conf"], cohort_ln[1]["conf"])
    if names:     # 기수 없이 이름만 보이면 가장 큰 글자를 낮은 신뢰도로
        ln = max(names, key=lambda l: l["h"])
        return None, compact(ln["text"]), ln["conf"] * 0.6
    return None


def parse_lines(lines, roster):
    """글자 줄들에서 (기수, 이름, 신뢰도)를 고른다. 명찰이 아니면 None."""
    best = None
    for ln in lines:
        for variant in [ln["text"], *ln.get("alts", [])]:
            txt = nfc(variant)
            m = re.search(r"PEB|교수", txt, re.I)
            cohort = ("교수님" if "교수" in m.group(0) else "PEB") if m else \
                next((c for c in (norm_cohort(x.group(1)) for x in COHORT_RE.finditer(txt)) if c), None)
            names = [n for n in NAME_LINE.findall(re.sub(r"\d+\s*기|교수님?", " ", compact(txt))) if n not in STOPWORDS]
            conf = ln["conf"] * (1.0 if variant == ln["text"] else 0.8)
            if names and cohort and (not best or conf > best[2]):
                best = (cohort, names[0], conf)
    best = best or read_line_pair(lines)
    if not best:
        return None
    cohort, name, conf = best
    fixed = fix_with_roster(cohort, name, roster) if roster else None
    if fixed:
        return fixed[0], fixed[1], conf
    if roster:
        conf *= 0.4        # 명단 밖 참석자일 수 있어 버리지 않고 낮은 점수로 검수에 넘긴다
    return (cohort, name, conf) if name[0] in SURNAMES else None


def is_table_card(lines):
    """탁상 이름 카드는 기수와 이름이 가운데 정렬, 명찰은 왼쪽 정렬이다."""
    cohorts = [l for l in lines if COHORT_LINE.fullmatch(compact(l["text"]))]
    names = [l for l in lines if NAME_LINE.fullmatch(compact(l["text"]))]
    for c in cohorts:
        for n in names:
            if 0 < n["y"] - c["y"] < 3 * max(c["h"], n["h"]):
                left = abs(c["x"] - n["x"])
                center = abs(c["x"] + c["w"] / 2 - n["x"] - n["w"] / 2)
                if center < left and left > 0.25 * n["w"]:
                    return True
    return False


def tag_fit(cx, cy, text_h, f, W, H):
    """글자의 위치·크기가 이 얼굴의 명찰로 얼마나 그럴듯한가. 작을수록 좋고 None이면 불가능."""
    fh = (f["y2"] - f["y1"]) * H
    dy = (cy - f["y2"]) * H / fh
    dx = abs(cx - (f["x1"] + f["x2"]) / 2) * W / fh
    size = text_h * H / fh
    if not (0.2 <= dy <= 1.75 and dx <= 1.3 and 0.03 <= size <= 0.32):   # 탁상 카드는 대개 이보다 아래에 있다
        return None
    return dx ** 2 + ((dy - 1.1) / 0.9) ** 2 + (math.log(size / 0.1) / math.log(2.2)) ** 2


def owner_filter(lines, roi, me, others, W, H):
    """글자마다 사진 속 모든 얼굴과 비교해, 이 얼굴의 명찰로 가장 그럴듯한 글자만 남긴다."""
    rx, ry, rw, rh = roi
    keep = []
    for ln in lines:
        cx, cy, th = rx + (ln["x"] + ln["w"] / 2) * rw, ry + (ln["y"] + ln["h"] / 2) * rh, ln["h"] * rh
        mine = tag_fit(cx, cy, th, me, W, H)
        rivals = [v for v in (tag_fit(cx, cy, th, o, W, H) for o in others) if v is not None]
        if mine is not None and all(mine + 0.15 < v for v in rivals):   # 두 사람 사이에서 애매하면 어느 쪽에도 붙이지 않는다
            keep.append(ln)
    return keep


def vision(jobs, name):
    """jobs를 Apple Vision 도구로 읽어 {key: lines}로 돌려준다."""
    if not BIN.exists() or BIN.stat().st_mtime < SWIFT.stat().st_mtime:
        subprocess.run(["swiftc", "-O", str(SWIFT), "-o", str(BIN)], check=True)
    jf, of = DATA / f"{name}_jobs.jsonl", DATA / f"{name}_out.jsonl"
    jf.write_text("\n".join(json.dumps(j, ensure_ascii=False) for j in jobs), "utf-8")
    subprocess.run([str(BIN), str(jf), str(of)], check=True, stdout=subprocess.DEVNULL)
    return [json.loads(l) for l in open(of, encoding="utf-8")]


def read():
    con = db()
    jobs = []
    for p in con.execute("SELECT id,path FROM photos WHERE id NOT IN (SELECT substr(key,1,14) FROM ocr_raw)"):
        fs = con.execute("SELECT * FROM faces WHERE photo=? AND px>=?", (p["id"], OCR_MIN_PX)).fetchall()
        rois = [dict(zip("xywh", chest_roi(f)), key=f["key"]) for f in fs]
        jobs.append({"photo_id": p["id"], "path": p["path"], "rois": [r for r in rois if r["w"] > 0 and r["h"] > 0]})
    if jobs:
        print(f"명찰 판독: 사진 {len(jobs)}장")
        for o in vision(jobs, "ocr"):
            con.execute("INSERT OR REPLACE INTO ocr_raw VALUES(?,?)", (o["key"], json.dumps(o["lines"], ensure_ascii=False)))
        con.commit()


def reread():
    con = db()
    CACHE.mkdir(parents=True, exist_ok=True)
    found = {r["key"] for r in con.execute("SELECT key FROM tags")}
    jobs = []
    for p in con.execute("SELECT id,path FROM photos").fetchall():
        fs = con.execute("SELECT * FROM faces WHERE photo=?", (p["id"],)).fetchall()
        todo = []
        for f in fs:
            r = con.execute("SELECT lines FROM ocr_raw WHERE key=?", (f["key"],)).fetchone()
            ms = [l for l in json.loads(r["lines"]) if l.get("rot", 0) == 0 and MARKER.match(l["text"].strip()) and not NOISE.search(l["text"])] if r else []
            if ms and f["key"] not in found:
                todo.append((f, ms))
        if not todo:
            continue
        img = np.asarray(ImageOps.exif_transpose(Image.open(p["path"])).convert("RGB"))[:, :, ::-1]
        H, W = img.shape[:2]
        for f, ms in todo:
            rx, ry, rw, rh = chest_roi(f)
            fh = (f["y2"] - f["y1"]) * H
            seen = []
            for m in ms:
                cx, cy = rx + (m["x"] + m["w"] / 2) * rw, ry + (m["y"] + m["h"] / 2) * rh
                if any(np.hypot((cx - a) * W, (cy - b) * H) < 0.5 * fh for a, b in seen):
                    continue
                fit = lambda o: tag_fit(cx, cy, 0.1 * fh / H, o, W, H)
                mine = fit(f)
                if mine is None or any((v := fit(o)) is not None and v < mine for o in fs if o["key"] != f["key"]):
                    continue      # 다른 사람 가슴에 더 가까운 조각
                seen.append((cx, cy))
                half, x, y = int(0.75 * fh), int(cx * W), int(cy * H)
                crop = img[max(0, y - half):y + half, max(0, x - half):x + half]
                if crop.size:
                    name = f"{f['key']}_{len(seen)}.jpg"
                    cv2.imwrite(str(CACHE / name), cv2.resize(crop, (1000, round(1000 * crop.shape[0] / crop.shape[1])), interpolation=cv2.INTER_CUBIC),
                                [cv2.IMWRITE_JPEG_QUALITY, 92])
                    jobs.append({"photo_id": name, "path": str(CACHE / name), "rois": [{"key": f"{f['key']}|{name}", "x": 0, "y": 0, "w": 1, "h": 1}]})
    con.execute("DELETE FROM tag_crops")
    for o in vision(jobs, "reread") if jobs else []:
        key, _, name = o["key"].partition("|")
        con.execute("INSERT INTO tag_crops VALUES(?,?,?)", (name, key, json.dumps(o["lines"], ensure_ascii=False)))
    con.commit()
    print(f"확대 판독 {len(jobs)}곳")


def parse():
    con = db()
    roster = load_roster()
    by_cohort = {}
    for c, n in roster:
        by_cohort.setdefault(c, []).append(n)
    con.execute("DELETE FROM tags")
    found = cards = 0
    put = lambda key, res, raw: con.execute("INSERT OR REPLACE INTO tags VALUES(?,?,?,?,?)", (key, res[0], res[1], res[2], raw))
    for p in con.execute("SELECT id,w,h FROM photos").fetchall():
        fs = con.execute("SELECT * FROM faces WHERE photo=?", (p["id"],)).fetchall()
        for f in fs:
            r = con.execute("SELECT lines FROM ocr_raw WHERE key=?", (f["key"],)).fetchone()
            if not r:
                continue
            by_rot = {}
            for l in json.loads(r["lines"]):
                by_rot.setdefault(l.get("rot", 0), []).append(l)
            best = None
            for lines in by_rot.values():      # 기울어진 명찰은 ±20° 돌려 읽은 결과도 있다
                mine = owner_filter(lines, chest_roi(f), f, [o for o in fs if o["key"] != f["key"]], p["w"], p["h"])
                if is_table_card(mine):
                    cards += 1
                    continue
                res = parse_lines(mine, roster)
                if not res:    # 기수만 읽혔는데 그 기수 참석자가 한 명뿐이면 그 사람이다
                    for l in mine:
                        m = re.fullmatch(r"(\S{1,2})\s*기", nfc(l["text"]))
                        c = m and norm_cohort(m.group(1))
                        if c and len(by_cohort.get(c, [])) == 1:
                            res = (c, by_cohort[c][0], l["conf"] * 0.5)
                if res and (not best or res[2] > best[0][2]):
                    best = (res, mine)
            if best:
                put(f["key"], best[0], " / ".join(l["text"] for l in best[1]))
                found += 1
    extra = 0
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
            put(r["key"], res, "확대판독: " + " / ".join(l["text"] for l in lines))
            extra += 1
    con.commit()
    print(f"명찰로 해석된 얼굴 {found + extra}개(확대판독 {extra}), 탁상 카드로 제외 {cards}개")
