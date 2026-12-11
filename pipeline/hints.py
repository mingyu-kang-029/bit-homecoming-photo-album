"""이름 없는 묶음에 '이 사람인 것 같다' 후보를 만든다. 외모로 추정하지 않고 자료만 쓴다. 확정은 사람이 한다.
 - 명찰 조각: 그 사람 가슴에서 읽힌 글자 중 아직 못 찾은 명단 이름과 맞는 것
 - 탁상 카드: 그 사람 바로 앞에 놓인 이름 카드
 - 좌석: 가까이 함께 찍힌 확정 인물들의 테이블(좌석표)"""
import collections
import numpy as np
from scipy.optimize import linear_sum_assignment
from settings import *
from nametags import chest_roi, compact, jamo_dist, owner_filter, NAME_LINE

W_WORN, W_CARD, W_SEAT = 3.0, 1.2, 2.0


def match_strength(text, name):
    """1.0 정확, 0.6 비슷함, 0 무관."""
    best = 0.0
    for run in NAME_LINE.findall(compact(text)):
        if run in STOPWORDS:
            continue
        if name in run:
            return 1.0
        if len(run) == len(name) and run[0] == name[0] and jamo_dist(run, name) <= 2:
            best = 0.6
    return best


def seat_neighbors(people, photo, by_photo):
    """사람(cid) 쌍마다 가까이 함께 찍힌 정도. 단체사진은 좌석과 무관해서 뺀다."""
    owner = {f["key"]: p["cid"] for p in people for f in p["faces"]}
    adj = collections.defaultdict(collections.Counter)
    for pid, fs in by_photo.items():
        ph = photo[pid]
        if ph["n_faces"] > 25:
            continue
        W, H = ph["w"], ph["h"]
        pairs = {}
        mine = [f for f in fs if f["key"] in owner]
        for n, a in enumerate(mine):
            for b in mine[n + 1:]:
                ca, cb = owner[a["key"]], owner[b["key"]]
                ha, hb = (a["y2"] - a["y1"]) * H, (b["y2"] - b["y1"]) * H
                if ca == cb or max(ha, hb) / max(min(ha, hb), 1) > 1.7:    # 얼굴 크기가 크게 다르면 앞뒤로 떨어져 있다
                    continue
                d = np.hypot((a["x1"] + a["x2"] - b["x1"] - b["x2"]) / 2 * W, (a["y1"] + a["y2"] - b["y1"] - b["y2"]) / 2 * H) / ((ha + hb) / 2)
                if d <= 4:
                    pair = (min(ca, cb), max(ca, cb))
                    pairs[pair] = max(pairs.get(pair, 0), 1.0 if d <= 2.5 else 0.5)
        for (x, y), w in pairs.items():
            adj[x][y] += w
            adj[y][x] += w
    return adj


def evidence(con, people, names, photo, by_photo):
    """묶음별로, 명단 이름이 가슴(worn)이나 앞의 카드(card)에서 어느 사진에서 읽혔는지."""
    owner = {f["key"]: p["cid"] for p in people for f in p["faces"]}
    face = {f["key"]: f for fs in by_photo.values() for f in fs}
    ev = collections.defaultdict(lambda: collections.defaultdict(lambda: {"worn": {}, "card": {}}))

    def note(cid, n, kind, photo_id, s, proof):
        slot = ev[cid][n][kind]
        if s > slot.get(photo_id, (0,))[0]:
            slot[photo_id] = (s, *proof)

    for r in con.execute("SELECT key,lines FROM ocr_raw"):
        cid, lines = owner.get(r["key"]), json.loads(r["lines"])
        if cid is None or not lines:
            continue
        f = face[r["key"]]
        ph = photo[f["photo"]]
        others = [o for o in by_photo[f["photo"]] if o["key"] != f["key"]]
        roi = chest_roi(f)
        worn = {id(l) for l in owner_filter(lines, roi, f, others, ph["w"], ph["h"])}
        rx, ry, rw, rh = roi
        for l in lines:
            hit = [(n, s) for n in names if (s := match_strength(l["text"], n))]
            if any(s == 1.0 for _, s in hit):      # 다른 명단 이름과 정확히 맞으면 비슷한 이름은 근거로 치지 않는다
                hit = [h for h in hit if h[1] == 1.0]
            if not hit:
                continue
            cx, cy = rx + (l["x"] + l["w"] / 2) * rw, ry + (l["y"] + l["h"] / 2) * rh
            if id(l) in worn:
                kind = "worn"
            else:      # 카드는 수평으로 가장 가까운 사람의 앞에 있다고 본다
                near = min([f] + others, key=lambda o: abs(cx - (o["x1"] + o["x2"]) / 2) if o["y2"] < cy else 9)
                if near["key"] != f["key"]:
                    continue
                kind = "card"
            for n, s in hit:
                note(cid, n, kind, f["photo"], s, (f["key"], round(cx, 4), round(cy, 4), l["text"]))
    for r in con.execute("SELECT key,lines FROM tag_crops"):
        cid = owner.get(r["key"])
        if cid is None:
            continue
        for l in json.loads(r["lines"]):
            for n in names:
                if s := match_strength(l["text"], n):
                    note(cid, n, "worn", face[r["key"]]["photo"], s * 0.7, (r["key"], None, None, l["text"]))
    return ev


def confidence(margin, seat, worn, n_card):
    """확정된 사람을 숨기고 맞혀본 시험으로 나눈 구간(유력 약 65%, 가능성 약 38%, 참고 약 17% 적중)."""
    if worn >= 2 or (margin >= 0.5 and (seat >= 0.3 or n_card >= 2)):
        return "유력"
    if worn >= 1 or seat >= 0.3 or n_card >= 1:
        return "가능성"
    return "참고"


def run():
    con, dec = db(), load_decisions()
    people = json.loads(CLUSTERS.read_text("utf-8"))["people"]
    seats = load_seats()
    roster = [f"{c}|{n}" for c, n in load_roster()]
    photo = {r["id"]: r for r in con.execute("SELECT id,w,h,n_faces FROM photos")}
    by_photo = collections.defaultdict(list)
    for r in con.execute("SELECT key,photo,x1,y1,x2,y2 FROM faces"):
        by_photo[r["photo"]].append(r)
    adj = seat_neighbors(people, photo, by_photo)
    total = {c: sum(v.values()) or 1 for c, v in adj.items()}
    ev = evidence(con, people, sorted({l.partition("|")[2] for l in roster}), photo, by_photo)
    done = [p for p in people if p["status"] in ("auto", "locked")]
    table_of = {p["cid"]: seats[p["label"]] for p in done if p["label"] in seats}
    pool = [l for l in roster if l not in {p["label"] for p in done} and l not in dec["absent"]]
    todo = [p for p in people if p["status"] in ("weak", "unnamed", "conflict")]
    out = {}
    if todo and pool:
        def score(cid, label):
            tables = collections.Counter()
            for other, w in adj.get(cid, {}).items():
                if other in table_of:
                    tables[table_of[other]] += w / total.get(other, 1) ** 0.5
            seat = tables[seats[label]] / sum(tables.values()) if label in seats and tables else 0
            e = ev.get(cid, {}).get(label.partition("|")[2], {"worn": {}, "card": {}})
            worn = min(sum(v[0] for v in e["worn"].values()), 3)
            card = min(sum(v[0] for v in e["card"].values()), 3)
            return W_WORN * worn + W_CARD * card + W_SEAT * seat, seat, worn, e
        parts = {(p["cid"], l): score(p["cid"], l) for p in todo for l in pool}
        M = np.array([[parts[(p["cid"], l)][0] for l in pool] for p in todo])
        rr, cc = linear_sum_assignment(-M)      # 한 이름은 한 묶음에만
        best = {todo[i]["cid"]: pool[j] for i, j in zip(rr, cc) if M[i, j] > 0}
        rejects = dec.get("suggest_reject", [])
        for i, p in enumerate(todo):
            keys = {f["key"] for f in p["faces"]}
            blocked = {r["label"] for r in rejects if len(keys & set(r["faces"])) >= 3}
            cands = []
            for j in [j for j in np.argsort(-M[i]) if M[i, j] > 0 and pool[j] not in blocked][:3]:
                l = pool[j]
                sc, seat, worn, e = parts[(p["cid"], l)]
                second = float(np.delete(M[i], j).max()) if len(pool) > 1 else 0
                t = seats.get(l)
                friends = sorted(((w, o) for o, w in adj.get(p["cid"], {}).items() if t and table_of.get(o) == t), reverse=True)[:3]
                why = []
                if e["worn"]:
                    why.append(f"가슴 쪽에서 '{next(iter(e['worn'].values()))[4]}' 글자가 {len(e['worn'])}장에서 읽힘")
                if e["card"]:
                    why.append(f"바로 앞 탁상 카드에서 {len(e['card'])}장 읽힘")
                if friends and seat >= 0.1:
                    why.append(f"{t}테이블 좌석인데, 같은 테이블의 " + ", ".join(pretty(people[o]["label"]) for _, o in friends) + " 님과 자주 함께 찍힘")
                if why:
                    proof = [{"kind": k, "key": v[1], "x": v[2], "y": v[3], "text": v[4]}
                             for k in ("worn", "card") for v in sorted(e[k].values(), key=lambda v: -v[0])[:2]]
                    cands.append({"label": l, "score": round(float(sc), 2), "level": confidence(sc - second, seat, worn, len(e["card"])),
                                  "why": why, "proof": proof, "table": t, "assigned": best.get(p["cid"]) == l})
            cands.sort(key=lambda c: (not c["assigned"], -c["score"]))
            for h in dec.get("claude_hints", []):      # Claude가 사진을 직접 보고 남긴 판독을 맨 앞에 둔다
                if len(keys & set(h["faces"])) >= 3 and h["label"] in pool and h["label"] not in blocked:
                    cands = [{"label": h["label"], "score": 9, "level": "유력", "why": [h["why"]], "table": seats.get(h["label"]), "assigned": True,
                              "proof": [{"kind": "worn", "key": k, "x": None, "y": None, "text": ""} for k in h.get("proof", [])]}] + \
                            [c for c in cands if c["label"] != h["label"]]
            out[str(p["cid"])] = {"cands": cands}
    HINTS.write_text(json.dumps(out, ensure_ascii=False), "utf-8")
    print(f"후보: 묶음 {len(out)}개 중 {sum(bool(v['cands']) for v in out.values())}개, 남은 명단 {len(pool)}명")
    return out
