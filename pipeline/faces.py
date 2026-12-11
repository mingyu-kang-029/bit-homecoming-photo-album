"""1단계: 사진마다 얼굴을 찾고 얼굴 특징(ArcFace)과 상의 색 분포를 저장한다. 중단해도 이어서 돌아간다."""
import hashlib, sys, time
import cv2
import numpy as np
from PIL import Image, ImageOps
from settings import *

Image.MAX_IMAGE_PIXELS = None
SMALL_PX = 110     # 이보다 작은 얼굴은 원본 해상도에서 다시 찾아 특징을 뽑는다


def photo_id(path):
    return hashlib.sha1(path.read_bytes()).hexdigest()[:14]


def taken_time(im):
    ex = im.getexif()
    v = ex.get_ifd(0x8769).get(36867) or ex.get(306)      # 촬영 일시, 없으면 파일 일시
    return str(v).replace(":", "-", 2) if v else None


def model():
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(name="buffalo_l", root=str(MODELS), allowed_modules=["detection", "recognition"],
                       providers=["CPUExecutionProvider"])
    app.prepare(ctx_id=-1, det_size=(1280, 1280), det_thresh=0.5)
    return app


def iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0


def detect(det, img):
    """사진 전체에서 찾고, 작은 얼굴이 많은 단체사진은 4조각으로 나눠 한 번 더 찾는다."""
    bb, kp = det.detect(img, max_num=0, metric="default")
    found = [(bb[i, :4], float(bb[i, 4]), kp[i]) for i in range(len(bb))]
    h, w = img.shape[:2]
    sizes = [min(b[2] - b[0], b[3] - b[1]) for b, _, _ in found]
    if len(found) >= 5 and np.median(sizes) < max(h, w) * 0.05:
        tw, th = int(w * 0.6), int(h * 0.6)
        for ox, oy in [(0, 0), (w - tw, 0), (0, h - th), (w - tw, h - th)]:
            bb, kp = det.detect(img[oy:oy + th, ox:ox + tw], max_num=0, metric="default")
            for i in range(len(bb)):
                box = bb[i, :4] + [ox, oy, ox, oy]
                if all(iou(box, b) < 0.35 for b, _, _ in found):
                    found.append((box, float(bb[i, 4]), kp[i] + [ox, oy]))
    return found


def frontal_score(kps):
    """두 눈 가운데와 코가 얼마나 일직선인지로 정면 정도를 0~1로 어림한다."""
    left, right, nose = kps[0], kps[1], kps[2]
    eye = np.linalg.norm(right - left) + 1e-6
    return float(max(0.0, 1.0 - abs(nose[0] - (left[0] + right[0]) / 2) / (eye * 0.6)))


def embed_full(app, full, box, fallback):
    """작은 얼굴은 원본 해상도에서 주변을 잘라 다시 찾은 뒤 특징을 뽑는다. 못 찾으면 fallback."""
    from insightface.app.common import Face
    x1, y1, x2, y2 = box
    pad = 0.6 * max(x2 - x1, y2 - y1)
    H, W = full.shape[:2]
    ox, oy = max(0, int(x1 - pad)), max(0, int(y1 - pad))
    crop = full[oy:min(H, int(y2 + pad)), ox:min(W, int(x2 + pad))].copy()
    if not crop.size:
        return fallback
    for size in ((320, 320), (224, 224), (480, 480)):
        bb, kp = app.det_model.detect(crop, input_size=size, max_num=0, metric="default")
        if len(bb):
            break
    else:
        return fallback
    cx, cy = (x1 + x2) / 2 - ox, (y1 + y2) / 2 - oy
    i = int(np.argmin(((bb[:, 0] + bb[:, 2]) / 2 - cx) ** 2 + ((bb[:, 1] + bb[:, 3]) / 2 - cy) ** 2))
    b = bb[i, :4]
    # 옆 사람 얼굴을 잡지 않도록 중심이 원래 상자 안에 있을 때만 쓴다
    if abs((b[0] + b[2]) / 2 - cx) >= (x2 - x1) / 2 or abs((b[1] + b[3]) / 2 - cy) >= (y2 - y1) / 2:
        return fallback
    face = Face(bbox=b, kps=kp[i], det_score=float(bb[i, 4]))
    app.models["recognition"].get(crop, face)
    return face.normed_embedding


def clothes_hist(rgb, box):
    """턱 아래 상의의 색 분포. 그날은 모두 같은 옷이라 옆모습을 붙일 때 보조 근거가 된다."""
    H, W = rgb.shape[:2]
    x1, y1, x2, y2 = box
    fw, fh, cx = x2 - x1, y2 - y1, (x1 + x2) / 2
    roi = rgb[max(0, int(y2 + 0.35 * fh)):min(H, int(y2 + 1.9 * fh)), max(0, int(cx - 0.8 * fw)):min(W, int(cx + 0.8 * fw))]
    if roi.shape[0] < 6 or roi.shape[1] < 6:
        return None
    h = cv2.calcHist([cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
    return (h / (h.sum() + 1e-6)).astype(np.float32).tobytes()


def analyze(app, con, path):
    from insightface.app.common import Face
    pid = photo_id(path)
    if con.execute("SELECT 1 FROM photos WHERE id=?", (pid,)).fetchone():
        return 0
    im = Image.open(path)
    taken = taken_time(im)
    im = ImageOps.exif_transpose(im).convert("RGB")
    rgb = np.asarray(im)
    full = np.ascontiguousarray(rgb[:, :, ::-1])
    H, W = full.shape[:2]
    im.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)   # 얼굴 번호(=검수 결정의 열쇠)가 바뀌지 않도록 기존과 같은 방식으로 줄인다
    small = np.ascontiguousarray(np.asarray(im)[:, :, ::-1])
    sh, sw = small.shape[:2]
    scale = W / sw
    FACES.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, (box, score, kps) in enumerate(detect(app.det_model, small)):
        x1, y1, x2, y2 = [float(v) for v in box]
        px = min(x2 - x1, y2 - y1)
        thumb = small[max(0, int(y1 - 0.25 * (x2 - x1))):int(y2 + 0.25 * (x2 - x1)), max(0, int(x1 - 0.25 * (x2 - x1))):int(x2 + 0.25 * (x2 - x1))]
        if not thumb.size:
            continue
        face = Face(bbox=box, kps=kps, det_score=score)
        app.models["recognition"].get(small, face)
        full_box = [v * scale for v in (x1, y1, x2, y2)]
        emb = embed_full(app, full, full_box, face.normed_embedding) if px < SMALL_PX and scale > 1 else face.normed_embedding
        key = f"{pid}_{i}"
        cv2.imwrite(str(FACES / f"{key}.jpg"), cv2.resize(thumb, (200, round(200 * thumb.shape[0] / thumb.shape[1])), interpolation=cv2.INTER_AREA),
                    [cv2.IMWRITE_JPEG_QUALITY, 85])
        rows.append((key, pid, x1 / sw, y1 / sh, x2 / sw, y2 / sh, px, score, frontal_score(kps),
                     np.asarray(emb, dtype=np.float32).tobytes(), clothes_hist(rgb, full_box)))
    con.executemany("INSERT OR REPLACE INTO faces VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
    con.execute("INSERT INTO photos VALUES(?,?,?,?,?,?)", (pid, str(path), W, H, taken, len(rows)))
    con.commit()   # 사진 한 장 단위로 저장해서 중간에 꺼져도 다음 실행이 이어서 한다
    return len(rows)


def run():
    files = sorted(p for p in SRC.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg") and not p.name.startswith("."))
    print(f"원본 {len(files)}장 ({SRC})")
    if not files:
        return
    con, app, t0 = db(), model(), time.time()
    for n, p in enumerate(files, 1):
        try:
            analyze(app, con, p)
        except Exception as e:
            print(f"  ! 실패 {p.name}: {e}", file=sys.stderr)
        if n % 20 == 0 or n == len(files):
            print(f"  {n}/{len(files)}  {(time.time() - t0) / 60:.1f}분", flush=True)
