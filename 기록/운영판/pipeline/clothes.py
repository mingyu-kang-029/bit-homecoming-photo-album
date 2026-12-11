"""얼굴 아래 상의의 색 분포를 저장한다. 그날은 모두 같은 옷을 입었으므로 얼굴이 부실할 때 보조 근거가 된다."""
import numpy as np, cv2
from PIL import Image, ImageOps
from common import *
Image.MAX_IMAGE_PIXELS = None


def hist_of(img, f, W, H):
    fw, fh = (f["x2"] - f["x1"]) * W, (f["y2"] - f["y1"]) * H
    cx = (f["x1"] + f["x2"]) / 2 * W
    y0, y1 = int(f["y2"] * H + 0.35 * fh), int(f["y2"] * H + 1.9 * fh)
    x0, x1 = int(cx - 0.8 * fw), int(cx + 0.8 * fw)
    roi = img[max(0, y0):min(H, y1), max(0, x0):min(W, x1)]
    if roi.size == 0 or roi.shape[0] < 6 or roi.shape[1] < 6:
        return None
    hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
    h = cv2.calcHist([hsv], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).astype(np.float32).ravel()
    return h / (h.sum() + 1e-6)


def run():
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS clothes(key TEXT PRIMARY KEY, hist BLOB)")
    photos = con.execute("SELECT id,work_path FROM photos").fetchall()
    for n, p in enumerate(photos, 1):
        fs = con.execute("SELECT * FROM faces WHERE photo=? AND key NOT IN (SELECT key FROM clothes)", (p["id"],)).fetchall()
        if not fs:
            continue
        im = Image.open(p["work_path"])
        im.draft("RGB", (1500, 1500))
        img = np.asarray(ImageOps.exif_transpose(im).convert("RGB"))
        H, W = img.shape[:2]
        for f in fs:
            h = hist_of(img, f, W, H)
            if h is not None:
                con.execute("INSERT OR REPLACE INTO clothes VALUES(?,?)", (f["key"], h.tobytes()))
        con.commit()
        if n % 200 == 0:
            print(" ", n, flush=True)
