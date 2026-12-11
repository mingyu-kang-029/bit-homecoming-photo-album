"""4단계: 이 Mac에서만 열리는 검수 도구(127.0.0.1). 모든 결정은 decisions.json에 저장되고 다시 돌려도 유지된다."""
import json, mimetypes, threading, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from PIL import Image, ImageOps
from settings import *
import hints, people
from nametags import chest_roi

LOCK = threading.Lock()
HTML = HERE / "review.html"


def state():
    data = json.loads(CLUSTERS.read_text("utf-8"))
    dec = load_decisions()
    roster = [f"{c}|{n}" for c, n in load_roster()]
    done = {p["label"] for p in data["people"] if p["status"] in ("auto", "locked")}
    return {**data, "roster": roster, "seats": load_seats(), "absent": dec["absent"],
            "claude_read": dec.get("claude_read", {}), "verified": dec["verified"],
            "suggestions": json.loads(HINTS.read_text("utf-8")) if HINTS.exists() else {},
            "missing": [l for l in roster if l not in done and l not in dec["absent"]],
            "proposals": [dict(p, faces=[{"key": k, "photo": k.rsplit("_", 1)[0], "sim": 0, "tag": None} for k in p["faces"]])
                          for p in dec["proposals"] if p.get("state") == "pending"]}


def photo_faces(pid):
    owner = {f["key"]: {"cid": p["cid"], "label": p["label"], "status": p["status"]}
             for p in json.loads(CLUSTERS.read_text("utf-8"))["people"] for f in p["faces"]}
    return [{**dict(f), **owner.get(f["key"], {})} for f in db().execute("SELECT key,x1,y1,x2,y2 FROM faces WHERE photo=?", (pid,))]


def cropped(name, photo, box, size):
    """사진의 box(0~1 비율) 부분을 잘라 캐시에 저장한다."""
    out = CACHE / f"{name}.jpg"
    if not out.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        im = ImageOps.exif_transpose(Image.open(db().execute("SELECT path FROM photos WHERE id=?", (photo,)).fetchone()["path"])).convert("RGB")
        W, H = im.size
        x1, y1, x2, y2 = box
        im = im.crop((int(max(0, x1) * W), int(max(0, y1) * H), int(min(1, x2) * W), int(min(1, y2) * H)))
        im.thumbnail((size, size), Image.LANCZOS)
        im.save(out, quality=85)
    return out


def face_image(kind, key):
    f = db().execute("SELECT * FROM faces WHERE key=?", (key,)).fetchone()
    if kind == "tag":          # 명찰을 읽은 가슴 영역
        x, y, w, h = chest_roi(f)
        return cropped(f"tag_{key}", f["photo"], (x, y, x + w, y + h), 420)
    fw, fh, cx = f["x2"] - f["x1"], f["y2"] - f["y1"], (f["x1"] + f["x2"]) / 2   # 얼굴과 상반신
    return cropped(f"ctx_{key}", f["photo"], (cx - 1.6 * fw, f["y1"] - 0.3 * fh, cx + 1.6 * fw, f["y2"] + 2.6 * fh), 640)


def assign(d, faces, label):
    for k in faces:
        d["assign"][k] = label
        for lst in (d["detached"], d["ignore"]):
            if k in lst:
                lst.remove(k)


def mark(d, faces, into):
    for k in faces:
        d["assign"].pop(k, None)
        if k not in d[into]:
            d[into].append(k)


def apply(action, b):
    label = lambda: f"{b['cohort']}|{clean_name(b['name'])}"
    with LOCK:
        d = load_decisions()
        if action == "assign":          # 이 얼굴들은 이 사람
            assign(d, b["faces"], label())
        elif action == "detach":        # 이 사람이 아님 → 애매한 얼굴로
            mark(d, b["faces"], "detached")
        elif action == "ignore":        # 참석자가 아님(직원·행인) → 분류하지 않음
            mark(d, b["faces"], "ignore")
        elif action == "proposal":      # 찾은 후보 묶음을 확정하거나 버린다
            prop = next(p for p in d["proposals"] if p["id"] == b["id"])
            prop["state"] = "accepted" if b["accept"] else "rejected"
            if b["accept"]:
                assign(d, [k for k in prop["faces"] if k not in set(b.get("drop", []))], prop["label"])
        elif action == "verify":        # 최종 확인 표시. 분류는 바꾸지 않는다
            if b["on"]:
                d["verified"][b["label"]] = sorted(b.get("faces", []))
            else:
                d["verified"].pop(b["label"], None)
        elif action == "reject":        # 이 후보는 아니다
            d.setdefault("suggest_reject", []).append({"label": label(), "faces": b["faces"][:40]})
        else:
            raise ValueError(f"모르는 동작: {action}")
        save_decisions(d)
        regroup = action in ("assign", "detach", "ignore") or (action == "proposal" and b["accept"])
        if regroup:
            people.run()
        if regroup or action == "reject":
            hints.run()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, ctype="application/json; charset=utf-8", code=200):
        if isinstance(body, Path):
            body, ctype = body.read_bytes(), mimetypes.guess_type(body.name)[0]
        elif not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        name = Path(path).stem      # 경로에서 이름만 써서 폴더 밖 파일을 열 수 없게 한다
        routes = {"/": lambda: HTML, "/logo.png": lambda: WEB / "assets" / "bit-logo.png", "/api/state": state}
        prefix = {"/api/photo/": photo_faces, "/face/": lambda k: FACES / f"{k}.jpg",
                  "/context/": lambda k: face_image("ctx", k), "/tag/": lambda k: face_image("tag", k),
                  "/photo/": lambda p: cropped(f"{p}_1800", p, (0, 0, 1, 1), 1800)}
        try:
            fn = routes.get(path) or next((lambda f=f: f(name) for p, f in prefix.items() if path.startswith(p)), None)
            body = fn() if fn else None
            if body is None or (isinstance(body, Path) and not body.exists()):
                return self.send(b"not found", "text/plain", 404)
            self.send(body)
        except Exception as e:
            self.send(str(e).encode(), "text/plain", 500)

    def do_POST(self):
        try:
            apply(self.path.rsplit("/", 1)[1], json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}"))
            self.send(state())
        except Exception as e:
            self.send({"error": str(e)}, code=500)


def run(port=8765, open_browser=True):
    if not CLUSTERS.exists():
        people.run()
    hints.run()
    url = f"http://127.0.0.1:{port}/"
    print("검수 도구:", url, "(끝내려면 Ctrl+C)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
