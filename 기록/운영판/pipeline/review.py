"""4단계: 이 Mac에서만 열리는 검수 도구(127.0.0.1). 모든 결정은 검수/decisions.json에 저장된다."""
import csv, io, json, mimetypes, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from PIL import Image, ImageOps
from common import *
import cluster as cl
import suggest as sg
from tags import chest_roi

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

LOCK = threading.Lock()
HTML = Path(__file__).parent / "review.html"
CACHE = WORK / "review_cache"


def state():
    con = db()
    data = json.loads(CLUSTERS.read_text("utf-8")) if CLUSTERS.exists() else {"people": [], "uncertain": [], "groups": [], "stats": {}}
    dec = load_decisions()
    data["excluded"] = dec["excluded_photos"]
    data["photo_tags"] = dec["photo_tags"]
    data["roster"] = [label_of(c, n) for c, n in load_roster()]
    data["claude_read"] = dec.get("claude_read", {})
    data["verified"] = dec.get("verified", {})
    data["seats"] = {f"{r[0]}|{r[1]}": r[3] for r in csv.reader(open(WORK / "seats.csv", encoding="utf-8"))} if (WORK / "seats.csv").exists() else {}
    data["suggestions"] = json.loads(sg.SUGGEST.read_text("utf-8")) if sg.SUGGEST.exists() else {}
    done = {p["label"] for p in data["people"] if p["status"] in ("auto", "locked")}
    data["absent"] = dec.get("absent", [])
    data["missing"] = [l for l in data["roster"] if l not in done and l not in data["absent"]]
    data["proposals"] = [dict(p, faces=[{"key": k, "photo": k.rsplit("_", 1)[0], "sim": 0, "tag": None} for k in p["faces"]])
                         for p in dec.get("proposals", []) if p.get("state") == "pending"]
    return data


def photo_faces(pid):
    con = db()
    data = json.loads(CLUSTERS.read_text("utf-8"))
    owner = {}
    for p in data["people"]:
        for f in p["faces"]:
            owner[f["key"]] = {"cid": p["cid"], "label": p["label"], "status": p["status"]}
    return [{"key": f["key"], "x1": f["x1"], "y1": f["y1"], "x2": f["x2"], "y2": f["y2"], **owner.get(f["key"], {})}
            for f in con.execute("SELECT key,x1,y1,x2,y2 FROM faces WHERE photo=?", (pid,))]


def photo_jpeg(pid, size=1800):
    out = CACHE / f"{pid}_{size}.jpg"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        r = db().execute("SELECT work_path FROM photos WHERE id=?", (pid,)).fetchone()
        im = ImageOps.exif_transpose(Image.open(r["work_path"])).convert("RGB")
        im.thumbnail((size, size), Image.LANCZOS)
        im.save(out, quality=85)
    return out


def context_jpeg(key):
    """얼굴과 상반신이 함께 보이는 사진. 누구인지 판단할 때 쓴다."""
    out = CACHE / f"ctx_{key}.jpg"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        con = db()
        f = con.execute("SELECT * FROM faces WHERE key=?", (key,)).fetchone()
        r = con.execute("SELECT work_path FROM photos WHERE id=?", (f["photo"],)).fetchone()
        im = ImageOps.exif_transpose(Image.open(r["work_path"])).convert("RGB")
        W, H = im.size
        fw, fh = f["x2"] - f["x1"], f["y2"] - f["y1"]
        cx = (f["x1"] + f["x2"]) / 2
        c = im.crop((max(0, int((cx - 1.6 * fw) * W)), max(0, int((f["y1"] - 0.3 * fh) * H)),
                     min(W, int((cx + 1.6 * fw) * W)), min(H, int((f["y2"] + 2.6 * fh) * H))))
        c.thumbnail((640, 640), Image.LANCZOS)
        c.save(out, quality=86)
    return out


def tag_jpeg(key):
    """명찰 판독에 쓴 가슴 영역."""
    out = CACHE / f"tag_{key}.jpg"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        con = db()
        f = con.execute("SELECT * FROM faces WHERE key=?", (key,)).fetchone()
        r = con.execute("SELECT work_path FROM photos WHERE id=?", (f["photo"],)).fetchone()
        im = ImageOps.exif_transpose(Image.open(r["work_path"])).convert("RGB")
        x, y, w, h = chest_roi(f)
        W, H = im.size
        c = im.crop((int(x * W), int(y * H), int((x + w) * W), int((y + h) * H)))
        c.thumbnail((420, 420), Image.LANCZOS)
        c.save(out, quality=85)
    return out


def apply(action, b):
    with LOCK:
        d = load_decisions()
        if action == "assign":        # 얼굴들 → 이 사람
            label = f"{b['cohort']}|{clean_name(b['name'])}"
            for k in b["faces"]:
                d["assign"][k] = label
                if k in d["detached"]:
                    d["detached"].remove(k)
                if k in d["ignore"]:
                    d["ignore"].remove(k)
        elif action == "detach":      # 이 사람이 아님 → 애매한 얼굴로
            for k in b["faces"]:
                d["assign"].pop(k, None)
                if k not in d["detached"]:
                    d["detached"].append(k)
        elif action == "ignore":      # 모르는 사람(직원·행인 등) → 분류하지 않음
            for k in b["faces"]:
                d["assign"].pop(k, None)
                if k not in d["ignore"]:
                    d["ignore"].append(k)
        elif action == "photo_tag":   # 얼굴이 안 보여도 이 사진에 나온 사람으로 표시
            label = f"{b['cohort']}|{clean_name(b['name'])}"
            cur = d["photo_tags"].setdefault(b["photo"], [])
            if label not in cur:
                cur.append(label)
        elif action == "exclude":     # 사이트에서 사진 제외/복구
            if b["photo"] in d["excluded_photos"]:
                d["excluded_photos"].remove(b["photo"])
            else:
                d["excluded_photos"].append(b["photo"])
        elif action == "proposal":    # 찾은 후보 묶음을 확정하거나 버린다
            prop = next(p for p in d.get("proposals", []) if p["id"] == b["id"])
            prop["state"] = "accepted" if b["accept"] else "rejected"
            if b["accept"]:
                drop = set(b.get("drop", []))
                for k in prop["faces"]:
                    if k in drop:
                        continue
                    d["assign"][k] = prop["label"]
                    if k in d["detached"]:
                        d["detached"].remove(k)
                    if k in d["ignore"]:
                        d["ignore"].remove(k)
        elif action == "verify":      # 최종 확인 표시(사진 분류는 바꾸지 않는다)
            v = d.setdefault("verified", {})
            if b["on"]:
                v[b["label"]] = sorted(b.get("faces", []))
            else:
                v.pop(b["label"], None)
        elif action == "reject":      # 이 후보는 아니다
            d.setdefault("suggest_reject", []).append({"label": f"{b['cohort']}|{clean_name(b['name'])}", "faces": b["faces"][:40]})
        save_decisions(d)
        if action == "reject":
            sg.run()
        elif action == "verify" or (action == "proposal" and not b["accept"]):
            pass
        elif action not in ("exclude", "photo_tag"):
            cl.run()
            sg.run()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json; charset=utf-8", code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def file(self, p):
        if p.exists():
            self.send(p.read_bytes(), mimetypes.guess_type(p.name)[0] or "application/octet-stream")
        else:
            self.send(b"not found", "text/plain", 404)

    def do_GET(self):
        path = self.path.split("?")[0]
        try:
            if path == "/":
                self.send(HTML.read_bytes(), "text/html; charset=utf-8")
            elif path == "/logo.png":
                self.file(WEB / "assets" / "bit-logo.png")
            elif path == "/api/state":
                self.send(json.dumps(state(), ensure_ascii=False).encode())
            elif path.startswith("/api/photo/"):
                self.send(json.dumps(photo_faces(path.rsplit("/", 1)[1]), ensure_ascii=False).encode())
            elif path.startswith("/face/"):
                self.file(WORK / "faces" / Path(path).name)
            elif path.startswith("/context/"):
                self.file(context_jpeg(Path(path).stem))
            elif path.startswith("/tag/"):
                self.file(tag_jpeg(Path(path).stem))
            elif path.startswith("/photo/"):
                self.file(photo_jpeg(Path(path).stem))
            else:
                self.send(b"not found", "text/plain", 404)
        except Exception as e:
            self.send(str(e).encode(), "text/plain", 500)

    def do_POST(self):
        action = self.path.rsplit("/", 1)[1]
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        try:
            apply(action, body)
            self.send(json.dumps(state(), ensure_ascii=False).encode())
        except Exception as e:
            self.send(json.dumps({"error": str(e)}).encode(), code=500)


def run(port=8765, open_browser=True):
    if not CLUSTERS.exists():
        cl.run()
    sg.run()
    url = f"http://127.0.0.1:{port}/"
    print("검수 도구:", url, "(끝내려면 Ctrl+C)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
