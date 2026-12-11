"""이름 없는 묶음에 '이 사람인 것 같다' 후보를 만든다. 외모로 추정하지 않고 자료만 쓴다.
 - 명찰 조각: 그 사람 가슴에서 읽힌 글자와 아직 못 찾은 명단의 대조
 - 탁상 카드: 그 사람 바로 앞에 놓인 이름 카드
 - 좌석: 자주 붙어 찍힌 확정 인물의 테이블(명단 PDF의 좌석 배치)"""
import collections, csv, json, re
import numpy as np
from scipy.optimize import linear_sum_assignment
from common import *
from tags import chest_roi, edit, jamo, owner_filter, tag_fit, WIDTH_RATIO

SEATS = WORK / "seats.csv"
SUGGEST = WORK / "suggestions.json"
HANGUL = re.compile(r"[가-힣]{2,4}")
W_WORN, W_CARD, W_SEAT = 3.0, 1.2, 2.0


def load_seats():
    if not SEATS.exists():
        return {}
    with open(SEATS, encoding="utf-8") as f:
        return {label_of(r[0], r[1]): int(r[3]) for r in csv.reader(f)}


def match_strength(text, name):
    """1.0 정확, 0.6 비슷함, 0 무관."""
    best = 0.0
    for run in HANGUL.findall(re.sub(r"\s+", "", nfc(text))):
        if run in STOPWORDS:
            continue
        if run == name or name in run:
            return 1.0
        if len(run) == len(name) and edit(jamo(run), jamo(name)) <= 2 and run[0] == name[0]:
            best = max(best, 0.6)
    return best


class Data:
    def __init__(self):
        self.con = db()
        self.clusters = json.loads(CLUSTERS.read_text("utf-8"))
        self.people = self.clusters["people"]
        self.seats = load_seats()
        self.roster = [label_of(c, n) for c, n in load_roster()]
        self.photo = {r["id"]: r for r in self.con.execute("SELECT id,w,h,n_faces FROM photos")}
        self.face = {r["key"]: r for r in self.con.execute("SELECT key,photo,x1,y1,x2,y2,px FROM faces")}
        self.lines = {r["key"]: json.loads(r["lines"]) for r in self.con.execute("SELECT key,lines FROM ocr_raw")}
        self.crops = collections.defaultdict(list)
        if self.con.execute("SELECT 1 FROM sqlite_master WHERE name='tag_crops'").fetchone():
            for r in self.con.execute("SELECT key,file,lines FROM tag_crops"):
                self.crops[r["key"]].append((r["file"], json.loads(r["lines"])))
        self.by_photo = collections.defaultdict(list)
        for k, f in self.face.items():
            self.by_photo[f["photo"]].append(f)
        self.owner = {f["key"]: p["cid"] for p in self.people for f in p["faces"]}
        self._adjacency()
        self._evidence()

    def _adjacency(self):
        """가까이 앉아 함께 찍힌 횟수. 단체사진은 좌석과 무관하므로 뺀다."""
        adj = collections.defaultdict(lambda: collections.Counter())
        for pid, fs in self.by_photo.items():
            ph = self.photo[pid]
            if ph["n_faces"] > 25:
                continue
            W, H = ph["w"], ph["h"]
            seen = {}
            mine = [f for f in fs if f["key"] in self.owner]
            for i, a in enumerate(mine):
                for b in mine[i + 1:]:
                    ca, cb = self.owner[a["key"]], self.owner[b["key"]]
                    if ca == cb:
                        continue
                    ha, hb = (a["y2"] - a["y1"]) * H, (b["y2"] - b["y1"]) * H
                    if max(ha, hb) / max(min(ha, hb), 1) > 1.7:
                        continue
                    d = np.hypot(((a["x1"] + a["x2"]) - (b["x1"] + b["x2"])) / 2 * W, ((a["y1"] + a["y2"]) - (b["y1"] + b["y2"])) / 2 * H) / ((ha + hb) / 2)
                    if d <= 4:
                        w = 1.0 if d <= 2.5 else 0.5
                        pair = (min(ca, cb), max(ca, cb))
                        seen[pair] = max(seen.get(pair, 0), w)
            for (x, y), w in seen.items():
                adj[x][y] += w
                adj[y][x] += w
        self.adj = adj
        self.total = {c: sum(v.values()) or 1 for c, v in adj.items()}

    def _evidence(self):
        """묶음별로 어떤 이름이 어디서 읽혔는지 모은다."""
        names = sorted({l.partition("|")[2] for l in self.roster})
        ev = collections.defaultdict(lambda: collections.defaultdict(lambda: {"worn": {}, "card": {}}))
        for key, lines in self.lines.items():
            cid = self.owner.get(key)
            if cid is None or not lines:
                continue
            f = self.face[key]
            ph = self.photo[f["photo"]]
            others = [o for o in self.by_photo[f["photo"]] if o["key"] != key]
            roi = chest_roi(f)
            worn = {id(l) for l in owner_filter(lines, roi, f, others, ph["w"], ph["h"])}
            rx, ry, rw, rh = roi
            for l in lines:
                hit = [(n, s) for n in names if (s := match_strength(l["text"], n)) > 0]
                if not hit:
                    continue
                if any(s == 1.0 for _, s in hit):      # 명단의 다른 이름과 정확히 맞으면 비슷한 이름은 근거로 치지 않는다
                    hit = [h for h in hit if h[1] == 1.0]
                cx, cy = rx + (l["x"] + l["w"] / 2) * rw, ry + (l["y"] + l["h"] / 2) * rh
                if id(l) in worn:
                    kind = "worn"
                else:
                    # 카드는 수평으로 가장 가까운 사람의 앞에 있다고 본다
                    near = min([f] + others, key=lambda o: abs(cx - (o["x1"] + o["x2"]) / 2) if o["y2"] < cy else 9)
                    if near["key"] != key:
                        continue
                    kind = "card"
                for n, s in hit:
                    slot = ev[cid][n][kind]
                    if s > slot.get(f["photo"], (0,))[0]:
                        slot[f["photo"]] = (s, key, round(cx, 4), round(cy, 4), l["text"])
            for name, lines2 in self.crops.get(key, []):
                for l in lines2:
                    for n in names:
                        s = match_strength(l["text"], n)
                        if s:
                            slot = ev[cid][n]["worn"]
                            if s * 0.7 > slot.get(f["photo"], (0,))[0]:
                                slot[f["photo"]] = (s * 0.7, key, None, None, l["text"])
        self.ev = ev

    def table_scores(self, cid, known):
        """known: {cid: 테이블}. 함께 찍힌 사람들의 테이블 분포."""
        sc = collections.Counter()
        for other, w in self.adj.get(cid, {}).items():
            t = known.get(other)
            if t:
                sc[t] += w / self.total.get(other, 1) ** 0.5
        tot = sum(sc.values())
        return {t: v / tot for t, v in sc.items()} if tot else {}

    def score(self, cid, label, known, use_worn=True):
        name = label.partition("|")[2]
        t = self.seats.get(label)
        seat = self.table_scores(cid, known).get(t, 0) if t else 0
        e = self.ev.get(cid, {}).get(name, {"worn": {}, "card": {}})
        worn = min(sum(v[0] for v in e["worn"].values()), 3) if use_worn else 0
        card = min(sum(v[0] for v in e["card"].values()), 3)
        return W_WORN * worn + W_CARD * card + W_SEAT * seat, seat, worn, card


def rank_all(data, cids, pool, known, use_worn=True):
    """묶음×이름 점수표와, 이름은 한 사람에게만이라는 제약을 둔 최적 배정."""
    M = np.zeros((len(cids), len(pool)))
    parts = {}
    for i, c in enumerate(cids):
        for j, l in enumerate(pool):
            s = data.score(c, l, known, use_worn)
            M[i, j] = s[0]
            parts[(c, l)] = s
    rr, cc = linear_sum_assignment(-M)
    best = {cids[i]: pool[j] for i, j in zip(rr, cc) if M[i, j] > 0}
    return M, parts, best


def confidence(sc, second, seat, worn, card, n_card=0):
    """확정된 사람을 숨기고 맞혀본 시험 결과로 나눈 구간. 정답 비율은 suggest_eval.py로 잰다."""
    margin = sc - second
    if worn >= 2 or (margin >= 0.5 and (seat >= 0.3 or n_card >= 2)):
        return "유력"
    if worn >= 1 or seat >= 0.3 or n_card >= 1:
        return "가능성"
    return "참고"


def known_tables(data):
    return {p["cid"]: data.seats[p["label"]] for p in data.people
            if p["status"] in ("auto", "locked") and p["label"] in data.seats}


def run():
    data = Data()
    known = known_tables(data)
    done = {p["label"] for p in data.people if p["status"] in ("auto", "locked")}
    dec = load_decisions()
    pool = [l for l in data.roster if l not in done and l not in dec.get("absent", [])]
    rejects = dec.get("suggest_reject", [])
    todo = [p for p in data.people if p["status"] in ("weak", "unnamed", "conflict")]
    out = {}
    if todo and pool:
        cids = [p["cid"] for p in todo]
        M, parts, best = rank_all(data, cids, pool, known)
        for i, p in enumerate(todo):
            keys = {f["key"] for f in p["faces"]}
            blocked = {r["label"] for r in rejects if len(keys & set(r["faces"])) >= 3}
            order = [j for j in np.argsort(-M[i]) if M[i, j] > 0 and pool[j] not in blocked][:3]
            cands = []
            for rank, j in enumerate(order):
                l = pool[j]
                sc, seat, worn, card = parts[(p["cid"], l)]
                second = float(np.delete(M[i], j).max()) if M.shape[1] > 1 else 0   # 동점 후보가 있으면 차이는 0이다
                e = data.ev.get(p["cid"], {}).get(l.partition("|")[2], {"worn": {}, "card": {}})
                proof = [{"kind": k, "key": v[1], "x": v[2], "y": v[3], "text": v[4]}
                         for k in ("worn", "card") for v in sorted(e[k].values(), key=lambda v: -v[0])[:2]]
                t = data.seats.get(l)
                friends = sorted(((w, o) for o, w in data.adj.get(p["cid"], {}).items() if known.get(o) == t), reverse=True)[:3] if t else []
                why = []
                if e["worn"]:
                    why.append(f"가슴 쪽에서 '{next(iter(e['worn'].values()))[4]}' 글자가 {len(e['worn'])}장에서 읽힘")
                if e["card"]:
                    why.append(f"바로 앞 탁상 카드에서 {len(e['card'])}장 읽힘")
                if friends and seat >= 0.1:
                    why.append(f"{t}테이블 좌석인데, 같은 테이블의 " + ", ".join(pretty(data.people[o]["label"]) for _, o in friends) + " 님과 자주 함께 찍힘")
                if not why:
                    continue
                cands.append({"label": l, "score": round(float(sc), 2), "level": confidence(sc, second, seat, worn, card, len(e["card"])),
                              "why": why, "proof": proof, "table": t, "assigned": best.get(p["cid"]) == l})
            cands.sort(key=lambda c: (not c["assigned"], -c["score"]))
            # Claude가 사진을 직접 보고 남긴 판독을 맨 앞에 둔다
            for h in dec.get("claude_hints", []):
                if len(keys & set(h["faces"])) >= 3 and h["label"] in pool and h["label"] not in blocked:
                    cands = [c for c in cands if c["label"] != h["label"]]
                    cands.insert(0, {"label": h["label"], "score": 9, "level": "유력", "why": [h["why"]], "table": data.seats.get(h["label"]), "assigned": True,
                                     "proof": [{"kind": "worn", "key": k, "x": None, "y": None, "text": ""} for k in h.get("proof", [])]})
            out[str(p["cid"])] = {"cands": cands}
    SUGGEST.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    print(f"제안 생성: 묶음 {len(out)}개, 후보 있는 묶음 {sum(bool(v['cands']) for v in out.values())}개, 남은 명단 {len(pool)}명")
    return out
