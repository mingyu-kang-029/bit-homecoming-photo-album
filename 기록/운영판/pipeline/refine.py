"""작은 얼굴을 축소 전 원본 해상도에서 다시 찾아 ArcFace 벡터를 새로 뽑는다. 중단해도 이어서 진행한다."""
import time
import numpy as np
from PIL import Image, ImageOps
from common import *
from analyze import make_app

LIMIT_PX = 110       # 분석본 기준 이보다 작은 얼굴만 다시 뽑는다
Image.MAX_IMAGE_PIXELS = None


def run():
    from insightface.app.common import Face
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS refined(key TEXT PRIMARY KEY, ok INT)")
    app = make_app()
    rec = app.models["recognition"]
    photos = con.execute("SELECT id,work_path FROM photos WHERE analyzed=1 AND max(w,h)>?", (MAX_SIDE,)).fetchall()
    t0 = time.time(); done = better = 0
    for n, p in enumerate(photos, 1):
        fs = con.execute("SELECT * FROM faces WHERE photo=? AND px<? AND key NOT IN (SELECT key FROM refined)", (p["id"], LIMIT_PX)).fetchall()
        if not fs:
            continue
        rgb = np.asarray(ImageOps.exif_transpose(Image.open(p["work_path"])).convert("RGB"))
        img = rgb[:, :, ::-1]
        H, W = img.shape[:2]
        for f in fs:
            x1, y1, x2, y2 = f["x1"] * W, f["y1"] * H, f["x2"] * W, f["y2"] * H
            pad = 0.6 * max(x2 - x1, y2 - y1)
            ox, oy = max(0, int(x1 - pad)), max(0, int(y1 - pad))
            crop = img[oy:min(H, int(y2 + pad)), ox:min(W, int(x2 + pad))].copy()
            ok = 0
            if crop.size:
                for size in ((320, 320), (224, 224), (480, 480)):
                    bb, kp = app.det_model.detect(crop, input_size=size, max_num=0, metric="default")
                    if len(bb):
                        break
                if len(bb):
                    cx, cy = (x1 + x2) / 2 - ox, (y1 + y2) / 2 - oy
                    i = int(np.argmin(((bb[:, 0] + bb[:, 2]) / 2 - cx) ** 2 + ((bb[:, 1] + bb[:, 3]) / 2 - cy) ** 2))
                    box = bb[i, :4]
                    # 다른 얼굴을 잡지 않도록 중심이 원래 상자 안에 있을 때만 쓴다
                    if abs((box[0] + box[2]) / 2 - cx) < (x2 - x1) / 2 and abs((box[1] + box[3]) / 2 - cy) < (y2 - y1) / 2:
                        face = Face(bbox=box, kps=kp[i], det_score=float(bb[i, 4]))
                        rec.get(crop, face)
                        con.execute("UPDATE faces SET emb=? WHERE key=?", (np.asarray(face.normed_embedding, dtype=np.float32).tobytes(), f["key"]))
                        ok = 1
            con.execute("INSERT OR REPLACE INTO refined VALUES(?,?)", (f["key"], ok))
            done += 1; better += ok
        con.commit()
        if n % 25 == 0 or n == len(photos):
            print(f"  사진 {n}/{len(photos)}  얼굴 {done}개 중 {better}개 갱신  {(time.time() - t0) / 60:.1f}분", flush=True)
