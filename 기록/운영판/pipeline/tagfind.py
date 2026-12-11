"""OCR이 명찰의 조각(BIT 로고, 20, 기수, 이름 일부)만 읽은 자리를 크게 확대해 다시 읽는다."""
import json, re, subprocess, time
import cv2
import numpy as np
from PIL import Image, ImageOps
from common import *
from tags import chest_roi, tag_fit, WIDTH_RATIO, BIN

Image.MAX_IMAGE_PIXELS = None
OUT = WORK / "tagcrops"
MARKER = re.compile(r"^(B[I1l|iT7!]?[T7]?|8[T7]|BT|ET|B|2[0o]|[0-9OoIl|]{1,2}\s*기|\d{1,2}|기|[가-힣]{1,4}\??|.*nniv.*|.*Homec.*)$")
NOISE = re.compile(r"LOEWE|DIPTY|PARIS|LUCKY|DRAW|amie|식품|과일|카이볼", re.I)


def markers(lines):
    return [l for l in lines if l.get("rot", 0) == 0 and MARKER.match(l["text"].strip()) and not NOISE.search(l["text"])]


def run():
    con = db()
    con.execute("DROP TABLE IF EXISTS tag_crops")
    con.execute("CREATE TABLE tag_crops(file TEXT PRIMARY KEY, key TEXT, lines TEXT)")
    con.execute("DROP TABLE IF EXISTS tagfind_done")
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = []
    t0 = time.time()
    photos = con.execute("SELECT id,work_path FROM photos").fetchall()
    for n, p in enumerate(photos, 1):
        todo = []
        fs = con.execute("SELECT * FROM faces WHERE photo=?", (p["id"],)).fetchall()
        for f in fs:
            if con.execute("SELECT 1 FROM tags WHERE key=?", (f["key"],)).fetchone():
                continue
            r = con.execute("SELECT lines FROM ocr_raw WHERE key=?", (f["key"],)).fetchone()
            ms = markers(json.loads(r["lines"])) if r else []
            if ms:
                todo.append((f, ms))
        if todo:
            img = np.asarray(ImageOps.exif_transpose(Image.open(p["work_path"])).convert("RGB"))[:, :, ::-1]
            H, W = img.shape[:2]
            WIDTH_RATIO[0] = W
            for f, ms in todo:
                rx, ry, rw, rh = chest_roi(f)
                fh = (f["y2"] - f["y1"]) * H
                seen = []
                for m in ms:
                    cx, cy = (rx + (m["x"] + m["w"] / 2) * rw) * W, (ry + (m["y"] + m["h"] / 2) * rh) * H
                    if any(np.hypot(cx - a, cy - b) < 0.5 * fh for a, b in seen):
                        continue
                    # 다른 사람 가슴에 더 가까운 조각은 건너뛴다
                    mine = tag_fit(cx / W, cy / H, 0.1 * fh / H, f, H)
                    if mine is None or any((v := tag_fit(cx / W, cy / H, 0.1 * fh / H, o, H)) is not None and v < mine for o in fs if o["key"] != f["key"]):
                        continue
                    seen.append((cx, cy))
                    half = int(0.75 * fh)
                    crop = img[max(0, int(cy) - half):int(cy) + half, max(0, int(cx) - half):int(cx) + half]
                    if crop.size == 0:
                        continue
                    crop = cv2.resize(crop, (1000, int(1000 * crop.shape[0] / crop.shape[1])), interpolation=cv2.INTER_CUBIC)
                    name = f"{f['key']}_{len(seen)}.jpg"
                    cv2.imwrite(str(OUT / name), crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
                    jobs.append({"photo_id": name, "path": str(OUT / name), "rois": [{"key": f"{f['key']}|{name}", "x": 0, "y": 0, "w": 1, "h": 1}]})
        if n % 100 == 0 or n == len(photos):
            print(f"  사진 {n}/{len(photos)}, 후보 {len(jobs)}개, {(time.time() - t0) / 60:.1f}분", flush=True)
    jf, of = WORK / "tagfind_jobs.jsonl", WORK / "tagfind_out.jsonl"
    jf.write_text("\n".join(json.dumps(j, ensure_ascii=False) for j in jobs), "utf-8")
    subprocess.run([str(BIN), str(jf), str(of)], check=True, stdout=subprocess.DEVNULL)
    for line in open(of, encoding="utf-8"):
        o = json.loads(line)
        key, _, name = o["key"].partition("|")
        con.execute("INSERT OR REPLACE INTO tag_crops VALUES(?,?,?)", (name, key, json.dumps(o["lines"], ensure_ascii=False)))
    con.commit()
    print("확대 판독 완료", len(jobs))
