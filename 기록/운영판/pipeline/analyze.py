"""1단계: 원본을 읽어 얼굴을 찾고 ArcFace 벡터를 뽑는다. 중단해도 이어서 돌아간다."""
import hashlib, subprocess, sys, time
import numpy as np
from PIL import Image, ImageOps
from common import *

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff"}
RAW = {".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".orf", ".rw2"}
Image.MAX_IMAGE_PIXELS = None


def sha(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:14]


def iter_sources():
    for p in sorted(SRC.rglob("*")):
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in EXTS | RAW:
            yield p


def working_copy(path, pid):
    """RAW는 sips로 JPEG 변환, 나머지는 원본 그대로 사용한다."""
    if path.suffix.lower() not in RAW:
        return path
    out = WORK / "normalized" / f"{pid}.jpg"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "95", str(path), "--out", str(out)],
                       check=True, capture_output=True)
    return out


def taken_time(im):
    try:
        ex = im.getexif().get_ifd(0x8769)
        v = ex.get(36867) or im.getexif().get(306)
        return str(v).replace(":", "-", 2) if v else None
    except Exception:
        return None


def make_app():
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(name="buffalo_l", root=str(MODELS), allowed_modules=["detection", "recognition"],
                       providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=-1, det_size=(1280, 1280), det_thresh=0.5)
    return app


def iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0


def detect(app, img):
    """전체 → 작은 얼굴이 많으면(단체사진) 4분할 재탐지 후 중복 제거."""
    det = app.det_model
    bb, kp = det.detect(img, max_num=0, metric="default")
    dets = [(bb[i, :4], float(bb[i, 4]), kp[i]) for i in range(len(bb))]
    h, w = img.shape[:2]
    small = [min(d[0][2] - d[0][0], d[0][3] - d[0][1]) for d in dets]
    if max(h, w) > 1600 and len(dets) >= 5 and np.median(small) < max(h, w) * 0.05:
        tw, th = int(w * 0.6), int(h * 0.6)
        for ox, oy in [(0, 0), (w - tw, 0), (0, h - th), (w - tw, h - th)]:
            bb, kp = det.detect(img[oy:oy + th, ox:ox + tw], max_num=0, metric="default")
            for i in range(len(bb)):
                box = bb[i, :4] + [ox, oy, ox, oy]
                if all(iou(box, d[0]) < 0.35 for d in dets):
                    dets.append((box, float(bb[i, 4]), kp[i] + [ox, oy]))
    return dets


def frontal_score(kps):
    """눈·코 위치로 정면도를 0~1로 어림한다."""
    le, re_, nose = kps[0], kps[1], kps[2]
    eye = np.linalg.norm(re_ - le) + 1e-6
    mid = (le + re_) / 2
    return float(max(0.0, 1.0 - abs(nose[0] - mid[0]) / (eye * 0.6)))


def analyze_photo(app, con, path):
    import cv2
    from insightface.app.common import Face
    pid = sha(path)
    row = con.execute("SELECT analyzed FROM photos WHERE id=?", (pid,)).fetchone()
    if row and row["analyzed"]:
        return 0, False
    wp = working_copy(path, pid)
    im = Image.open(wp)
    taken = taken_time(im)
    im = ImageOps.exif_transpose(im).convert("RGB")
    W, H = im.size
    pw = im.copy()
    pw.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    img = np.asarray(pw)[:, :, ::-1].copy()
    ph, pw_w = img.shape[:2]
    rec = app.models["recognition"]
    thumbs = WORK / "faces"
    thumbs.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, (box, score, kps) in enumerate(detect(app, img)):
        f = Face(bbox=box, kps=kps, det_score=score)
        rec.get(img, f)
        x1, y1, x2, y2 = [float(v) for v in box]
        px = min(x2 - x1, y2 - y1)
        key = f"{pid}_{i}"
        pad = 0.25 * (x2 - x1)
        cx1, cy1, cx2, cy2 = max(0, int(x1 - pad)), max(0, int(y1 - pad)), min(pw_w, int(x2 + pad)), min(ph, int(y2 + pad))
        crop = img[cy1:cy2, cx1:cx2]
        if crop.size == 0:
            continue
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        blur = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        t = cv2.resize(crop, (200, int(200 * crop.shape[0] / crop.shape[1])), interpolation=cv2.INTER_AREA)
        cv2.imwrite(str(thumbs / f"{key}.jpg"), t, [cv2.IMWRITE_JPEG_QUALITY, 85])
        rows.append((key, pid, x1 / pw_w, y1 / ph, x2 / pw_w, y2 / ph, px, score, frontal_score(kps), blur,
                     np.asarray(f.normed_embedding, dtype=np.float32).tobytes()))
    con.execute("DELETE FROM faces WHERE photo=?", (pid,))
    con.executemany("INSERT INTO faces VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.execute("INSERT OR REPLACE INTO photos(id,path,work_path,w,h,bytes,taken,n_faces,analyzed,ocr_done) VALUES(?,?,?,?,?,?,?,?,1,0)",
                (pid, str(path), str(wp), W, H, path.stat().st_size, taken, len(rows)))
    con.commit()
    return len(rows), True


def run():
    files = list(iter_sources())
    print(f"원본 {len(files)}장 발견 ({SRC})")
    if not files:
        return
    con = db()
    app = make_app()
    t0 = time.time()
    done = faces = fails = 0
    for i, p in enumerate(files, 1):
        try:
            n, new = analyze_photo(app, con, p)
            done += new
            faces += n
        except Exception as e:
            fails += 1
            print(f"  ! 실패 {p.name}: {e}", file=sys.stderr)
        if i % 20 == 0 or i == len(files):
            rate = (time.time() - t0) / max(done, 1)
            print(f"  {i}/{len(files)}  신규 {done}장·얼굴 {faces}개  장당 {rate:.2f}초  남은 {rate * (len(files) - i) / 60:.0f}분  실패 {fails}", flush=True)
