"""3단계: 얼굴을 사람별로 묶고(한 사진에 같은 사람은 둘일 수 없다는 제약 포함) 명찰 투표로 이름을 정한다.
결정 파일(검수/decisions.json)의 내용은 항상 자동 판정보다 우선한다."""
import collections
import datetime
import numpy as np
from scipy.optimize import linear_sum_assignment
from common import *
from tags import edit, jamo

T_OVERRIDE = 0.60      # 명찰 이름이 달라도 이 정도로 닮으면 합친 뒤 '이름 충돌'로 검수에 올린다


def topk_edges(E, thresh, k=40, chunk=2000):
    out = []
    for s in range(0, len(E), chunk):
        sim = E[s:s + chunk] @ E.T
        for i, row in enumerate(sim):
            idx = np.argpartition(-row, min(k, len(row) - 1))[:k + 1]
            for j in idx:
                a = s + i
                if j > a and row[j] >= thresh:
                    out.append((float(row[j]), a, int(j)))
    out.sort(reverse=True)
    return out


ROSTER_NAMES = set()


def name_differs(a, b):
    if a in ROSTER_NAMES and b in ROSTER_NAMES:   # 명단의 이름은 이미 교정된 값이므로 한 글자 차이도 다른 사람이다
        return a != b
    return edit(jamo(a), jamo(b)) > 2             # 한두 자모 차이는 OCR 오타로 본다


class Groups:
    def __init__(self, n, photos, emb, reads=None):
        self.reads = {i: collections.Counter(reads.get(i, ())) for i in range(n)} if reads else {i: collections.Counter() for i in range(n)}
        self.parent = list(range(n))
        self.members = {i: {i} for i in range(n)}
        self.photos = {i: {photos[i]} for i in range(n)}
        self.sum = {i: emb[i].astype(np.float64).copy() for i in range(n)}
        self.lock = {}
        self.no_grow = set()

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def cent(self, r):
        v = self.sum[r]
        return v / (np.linalg.norm(v) + 1e-9)

    def strong_name(self, r):
        """두 장 이상에서 읽힌 1등 명찰 이름."""
        if r in self.lock:
            return self.lock[r].partition("|")[2]
        top = self.reads[r].most_common(1)
        return top[0][0] if top and top[0][1] >= 2 else None

    def can(self, a, b):
        if self.photos[a] & self.photos[b]:
            return False
        la, lb = self.lock.get(a), self.lock.get(b)
        if la and lb and la != lb:
            return False
        if la in self.no_grow or lb in self.no_grow:     # 후보 묶음은 사람이 확인한 얼굴만 갖는다
            return False
        # 사람이 이름을 정한 묶음에는 명찰이 다르게 읽힌 얼굴을 한 장이라도 들이지 않는다
        if la and self.differs(la.partition("|")[2], b):
            return False
        if lb and self.differs(lb.partition("|")[2], a):
            return False
        na, nb = self.strong_name(a), self.strong_name(b)
        if na and nb and name_differs(na, nb) and float(self.cent(a) @ self.cent(b)) < T_OVERRIDE:
            return False
        return True

    def differs(self, name, r):
        top = self.reads[r].most_common(1)
        return bool(top) and name_differs(name, top[0][0])

    def union(self, a, b):
        if len(self.members[a]) < len(self.members[b]):
            a, b = b, a
        self.parent[b] = a
        self.members[a] |= self.members.pop(b)
        self.photos[a] |= self.photos.pop(b)
        self.sum[a] += self.sum.pop(b)
        self.reads[a] += self.reads.pop(b)
        if b in self.lock:
            self.lock[a] = self.lock.pop(b)
        return a


def exemplar_scores(E, pool, member_sets):
    """각 얼굴과 사람별로 가장 닮은 사진 3장의 평균 유사도. 옆모습은 옆모습끼리 맞는다."""
    Q = E[pool]
    out = np.zeros((len(pool), len(member_sets)), dtype=np.float32)
    for a, mem in enumerate(member_sets):
        m = np.fromiter(mem, dtype=int)
        sims = Q @ E[m].T
        k = min(3, sims.shape[1])
        out[:, a] = np.partition(sims, -k, axis=1)[:, -k:].mean(1)
    return out


def box_iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0


def burst_neighbors(con):
    """20초 안에 연달아 찍은 사진 쌍."""
    seq = []
    for r in con.execute("SELECT id,taken FROM photos WHERE taken IS NOT NULL ORDER BY taken"):
        try:
            seq.append((r["id"], datetime.datetime.fromisoformat(r["taken"].replace(" ", "T"))))
        except ValueError:
            pass
    out = collections.defaultdict(list)
    for (a, ta), (b, tb) in zip(seq, seq[1:]):
        if (tb - ta).total_seconds() <= 20:
            out[a].append(b)
            out[b].append(a)
    return out


def vote(keys, tags, roster):
    """이름별 득표(사진 단위 신뢰도 합)와 기수를 계산한다."""
    names = collections.defaultdict(lambda: {"score": 0.0, "photos": set(), "cohorts": collections.Counter(), "keys": []})
    for key in keys:
        t = tags.get(key)
        if not t:
            continue
        v = names[t["name"]]
        v["score"] += t["conf"]
        v["photos"].add(key.rsplit("_", 1)[0])
        v["keys"].append(key)
        if t["cohort"]:
            v["cohorts"][t["cohort"]] += t["conf"]
    # 흐리게 읽힌 명단 밖 이름이 묶음 안의 명단 이름과 비슷하면, 경쟁자가 아니라 지지표로 친다
    if roster:
        known = {n for c, n in roster}
        for name in [n for n in names if n not in known and not names[n]["cohorts"]]:
            near = sorted((edit(jamo(name), jamo(k)), k) for k in names if k in known)
            if near and near[0][0] <= 3:
                t, v = names[near[0][1]], names.pop(name)
                t["score"] += v["score"]
                t["photos"] |= v["photos"]
    out = []
    for name, v in names.items():
        cohort = v["cohorts"].most_common(1)[0][0] if v["cohorts"] else None
        if not cohort and roster:
            c = [r[0] for r in roster if r[1] == name]
            cohort = c[0] if len(c) == 1 else None
        out.append({"name": name, "cohort": cohort, "score": round(v["score"], 2), "reads": len(v["photos"]),
                    "keys": v["keys"][:8], "label": label_of(cohort, name) if cohort else None})
    return sorted(out, key=lambda x: -x["score"])


def run():
    con = db()
    dec = load_decisions()
    roster = load_roster()
    ROSTER_NAMES.clear()
    ROSTER_NAMES.update(n for _, n in roster)
    roster_labels = {label_of(c, n) for c, n in roster}
    ignore, detached = set(dec["ignore"]), set(dec["detached"])
    assign = dec["assign"]
    rows = [r for r in con.execute("SELECT key,photo,px,score,frontal,blur,emb,x1,y1,x2,y2 FROM faces") if r["key"] not in ignore]
    if not rows:
        print("얼굴 없음")
        return None
    keys = [r["key"] for r in rows]
    photos = [r["photo"] for r in rows]
    E = np.vstack([np.frombuffer(r["emb"], dtype=np.float32) for r in rows])
    idx = {k: i for i, k in enumerate(keys)}
    tags = {r["key"]: dict(r) for r in con.execute("SELECT * FROM tags")}
    is_core = np.array([(r["px"] >= CORE_MIN_PX and r["score"] >= 0.6 and r["frontal"] >= 0.25 and r["key"] not in detached)
                        or r["key"] in assign for r in rows])
    g = Groups(len(rows), photos, E, {idx[k]: [t["name"]] for k, t in tags.items() if k in idx})

    g.no_grow = {p["label"] for p in dec.get("proposals", [])}
    # ① 사람이 정해준 이름은 먼저 묶어 고정한다
    by_label = collections.defaultdict(list)
    for k, lab in assign.items():
        if k in idx:
            by_label[lab].append(idx[k])
    for lab, ids in by_label.items():
        r = ids[0]
        for j in ids[1:]:
            a, b = g.find(r), g.find(j)
            if a != b:
                # 사람의 판단이 우선이므로 같은 사진 제약도 넘어선다
                r = g.union(a, b)
        g.lock[g.find(ids[0])] = lab

    # ② 뼈대 얼굴을 유사도 높은 순서로 연결
    core_ids = np.where(is_core)[0]
    for s, a, b in topk_edges(E[core_ids], T_LINK):
        ra, rb = g.find(int(core_ids[a])), g.find(int(core_ids[b]))
        if ra != rb and g.can(ra, rb) and float(g.cent(ra) @ g.cent(rb)) >= T_GUARD:
            g.union(ra, rb)

    # ③ 중심끼리 합치기 반복
    for _ in range(6):
        roots = [r for r in g.members if is_core[list(g.members[r])].any()]
        C = np.vstack([g.cent(r) for r in roots])
        S = C @ C.T
        np.fill_diagonal(S, -1)
        pairs = sorted(((S[i, j], i, j) for i, j in zip(*np.where(np.triu(S, 1) >= T_MERGE))), reverse=True)
        merged = 0
        for s, i, j in pairs:
            a, b = g.find(roots[i]), g.find(roots[j])
            if a != b and g.can(a, b) and float(g.cent(a) @ g.cent(b)) >= T_MERGE:
                g.union(a, b)
                merged += 1
        if not merged:
            break

    # ④ 뼈대에 못 든 얼굴(옆모습·작은 얼굴)을 사람별 '가장 닮은 사진 3장'과 비교해 사진 단위 1:1로 배정한다
    frontal = np.array([r["frontal"] for r in rows])
    good = lambda r: sum(frontal[i] >= 0.4 for i in g.members[r]) >= MIN_FRONTAL_FACES
    anchors = [r for r in g.members if good(r) or r in g.lock]
    # 자격 없는 묶음은 풀어서 얼굴 하나하나 다시 판정한다
    for r in list(g.members):
        if r not in set(anchors) and len(g.members[r]) > 1:
            for i in list(g.members[r]):
                g.parent[i] = i
                g.members[i] = {i}
                g.photos[i] = {photos[i]}
                g.sum[i] = E[i].astype(np.float64).copy()
                g.reads[i] = collections.Counter([tags[keys[i]]["name"]] if keys[i] in tags else [])
    pool = [next(iter(g.members[r])) for r in g.members if r not in set(anchors) and len(g.members[r]) == 1]
    pool = [i for i in pool if keys[i] not in detached]
    clothes = {}
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='clothes'").fetchone():
        clothes = {r[0]: np.frombuffer(r[1], dtype=np.float32) for r in con.execute("SELECT key,hist FROM clothes")}
    uncertain = []
    frames = burst_neighbors(con)
    no_grow = {p["label"] for p in dec.get("proposals", [])}   # 후보 묶음은 지정된 얼굴만 갖는다
    box_of = {i: (rows[i]["x1"], rows[i]["y1"], rows[i]["x2"], rows[i]["y2"]) for i in range(len(rows))}
    faces_in = collections.defaultdict(list)
    for i, ph in enumerate(photos):
        faces_in[ph].append(i)
    for _round in range(3):
        if not pool or not anchors:
            break
        S = exemplar_scores(E, pool, [{i for i in g.members[r] if frontal[i] >= 0.2} or g.members[r] for r in anchors])
        protos = []
        for r in anchors:
            hs = [clothes[keys[i]] for i in g.members[r] if keys[i] in clothes and frontal[i] >= 0.2][:60]
            protos.append(hs)
        where = {i: n for n, i in enumerate(pool)}
        a_of = {}
        for ai, r in enumerate(anchors):
            for m in g.members[r]:
                a_of[m] = ai
        by_photo = collections.defaultdict(list)
        for i in pool:
            by_photo[photos[i]].append(i)
        accepted = []
        for ph, fs in by_photo.items():
            M = S[[where[i] for i in fs]].copy()
            for ai, r in enumerate(anchors):
                if ph in g.photos[r] or g.lock.get(r) in no_grow:
                    M[:, ai] = -1
            for row, i in enumerate(fs):
                for ni in frames.get(ph, ()):          # 연속 촬영에서 같은 자리에 있던 사람
                    for o in faces_in[ni]:
                        if o in a_of and M[row, a_of[o]] > 0.2 and box_iou(box_of[i], box_of[o]) >= 0.5:
                            M[row, a_of[o]] += T_BURST_BONUS
                if keys[i] in tags:                    # 다른 이름의 명찰이 읽힌 얼굴은 그 사람에게 넣지 않는다
                    for ai, r in enumerate(anchors):
                        name = g.lock[r].partition("|")[2] if r in g.lock else g.strong_name(r)
                        if name and name_differs(name, tags[keys[i]]["name"]):
                            M[row, ai] = -1
            rr, cc = linear_sum_assignment(-M)
            pairs = sorted(((M[x, y], x, y) for x, y in zip(rr, cc)), reverse=True)
            used = set()
            for sc, x, y in pairs:
                alt = max((M[x, z] for z in range(M.shape[1]) if z != y and z not in used), default=-1)
                i = fs[x]
                profile = frontal[i] < 0.25
                if profile:
                    h = clothes.get(keys[i])
                    wear = sorted((float(np.minimum(h, o).sum()) for o in protos[y]), reverse=True)[:5] if h is not None and protos[y] else []
                    if not wear or float(np.mean(wear)) < T_CLOTHES or sc < T_PROFILE or sc - alt < M_PROFILE:
                        continue
                if sc >= T_EX_ASSIGN and sc - alt >= T_EX_MARGIN:
                    used.add(y)
                    accepted.append((fs[x], y))
        if not accepted:
            break
        for i, ai in accepted:
            r = anchors[ai]
            own = g.find(i)
            g.members[r].add(i)
            g.photos[r].add(photos[i])
            g.reads[r] += g.reads.pop(own)
            g.parent[i] = r
            del g.members[own], g.photos[own], g.sum[own]
        got = {i for i, _ in accepted}
        pool = [i for i in pool if i not in got]
    # 옆·뒷모습만 끌어모은 묶음은 사람으로 보지 않고 풀어준다
    for r in list(anchors):
        if r not in g.lock and np.median([frontal[i] for i in g.members[r]]) < 0.15:
            anchors.remove(r)
            for i in list(g.members[r]):
                g.parent[i] = i
                g.members[i] = {i}
                g.photos[i] = {photos[i]}
                g.sum[i] = E[i].astype(np.float64).copy()
                g.reads[i] = collections.Counter([tags[keys[i]]["name"]] if keys[i] in tags else [])
                pool.append(i)
    # 남은 얼굴은 검수 대상. 후보는 마지막 점수 기준으로 보여준다
    leftovers = pool + [next(iter(g.members[r])) for r in list(g.members)
                        if r not in set(anchors) and len(g.members[r]) == 1 and keys[next(iter(g.members[r]))] in detached]
    S = exemplar_scores(E, leftovers, [g.members[r] for r in anchors]) if leftovers and anchors else None
    for n, i in enumerate(leftovers):
        r = g.find(i)
        if rows[i]["px"] >= REVIEW_MIN_PX:
            order = np.argsort(-S[n])[:3] if S is not None else []
            uncertain.append({"key": keys[i], "photo": photos[i], "px": round(rows[i]["px"]), "frontal": round(float(frontal[i]), 2),
                              "cands": [(anchors[int(o)], round(float(S[n][o]), 3)) for o in order if S[n][o] >= 0.25]})
        del g.members[r], g.photos[r], g.sum[r], g.reads[r]

    # ⑤ 명찰 이름이 같은 군집은 얼굴이 어느 정도 닮았으면 합친다
    def top_label(r):
        v = vote([keys[i] for i in g.members[r]], tags, roster)
        return g.lock.get(r) or (v[0]["label"] if v and v[0]["reads"] >= 1 else None)
    buckets = collections.defaultdict(list)
    for r in g.members:
        lab = top_label(r)
        if lab:
            buckets[lab].append(r)
    for lab, rs in buckets.items():
        rs.sort(key=lambda r: -len(g.members[r]))
        base = rs[0]
        for other in rs[1:]:
            a, b = g.find(base), g.find(other)
            if a != b and g.can(a, b) and float(g.cent(a) @ g.cent(b)) >= T_SAME_NAME:
                base = g.union(a, b)

    # ⑤-2 같은 명찰을 여러 묶음이 주장하면, 읽힌 사진이 두 배 이상 많은 묶음만 그 이름을 갖는다
    claim = collections.defaultdict(list)
    for r in g.members:
        for v in vote([keys[i] for i in g.members[r]], tags, roster):
            claim[v["name"]].append((v["reads"], r, v["keys"]))
    for name, cs in claim.items():
        cs.sort(key=lambda x: -x[0])
        if len(cs) > 1 and cs[0][0] >= 2 * cs[1][0]:
            for _, r, _k in cs[1:]:
                for i in g.members[r]:
                    if keys[i] in tags and tags[keys[i]]["name"] == name:
                        del tags[keys[i]]

    # ⑥ 사람 목록 작성
    people = []
    root_to_cid = {}
    seen = collections.Counter()
    for r in sorted(g.members, key=lambda r: -len(g.photos[r])):
        fs = sorted(g.members[r], key=lambda i: -float(g.cent(r) @ E[i]))
        if not fs:
            continue
        k_list = [keys[i] for i in fs]
        v = vote(k_list, tags, roster)
        lock = g.lock.get(r)
        label = lock or (v[0]["label"] if v else None)
        # 명단이 있으면 명단 이름끼리 다툴 때만 충돌로 본다. 나머지는 흐린 판독이라 근거 부족으로 처리한다
        rivals = [x for x in v if not roster or x["label"] in roster_labels] or v
        total = sum(x["score"] for x in rivals) or 1
        share = rivals[0]["score"] / total if v else 0
        if roster and v and not any(x["label"] in roster_labels for x in v):
            share = 1.0
        if lock:
            status = "locked"
        elif label in dec.get("hold", []):      # 이름의 근거가 확인되지 않아 사람의 확정을 기다린다
            status = "weak"
        elif not v:
            status = "unnamed"
        elif share < AUTO_MIN_SHARE:
            status = "conflict"
        elif label and v[0]["reads"] >= AUTO_MIN_READS and (not roster or label in roster_labels):
            status = "auto"
        else:
            status = "weak"
        if len(fs) == 1 and status == "unnamed":
            i = fs[0]
            if rows[i]["px"] >= REVIEW_MIN_PX:
                uncertain.append({"key": keys[i], "photo": photos[i], "px": round(rows[i]["px"]), "cands": []})
            continue
        cid = len(people)
        root_to_cid[r] = cid
        if label:
            seen[label] += 1
        people.append({"cid": cid, "label": label, "status": status, "votes": v[:5], "n_photos": len(g.photos[r]),
                       "faces": [{"key": keys[i], "photo": photos[i], "sim": round(float(g.cent(r) @ E[i]), 3),
                                  "tag": tags[keys[i]]["name"] if keys[i] in tags else None} for i in fs]})
    # 같은 이름이 둘로 남았는데 합칠 수 없었던 경우 → 동명이인 또는 오인식
    for p in people:
        if p["label"] and seen[p["label"]] > 1 and p["status"] != "locked":
            p["status"] = "conflict"
            p["duplicate"] = True
    for u in uncertain:
        u["cands"] = [{"cid": root_to_cid[g.find(c)], "sim": s,
                       "label": people[root_to_cid[g.find(c)]]["label"]} for c, s in u["cands"] if g.find(c) in root_to_cid]
    # 직접 볼 가치가 있는 얼굴만 검수에 올린다(정면이고 어느 정도 큰 얼굴). 나머지는 전체 사진에서만 보인다
    hidden = [u for u in uncertain if not (u.get("frontal", 1) >= 0.25 and u["px"] >= 40)]
    uncertain = [u for u in uncertain if u.get("frontal", 1) >= 0.25 and u["px"] >= 40]
    uncertain.sort(key=lambda u: -u["px"])
    # 단체사진
    face_of = {}
    for p in people:
        for f in p["faces"]:
            face_of[f["key"]] = (p["cid"], p["label"], p["status"])
    groups = []
    for ph in con.execute("SELECT id,w,h,n_faces FROM photos WHERE n_faces>=? ORDER BY n_faces DESC", (GROUP_MIN_FACES,)):
        fs = con.execute("SELECT key,x1,y1,x2,y2,px FROM faces WHERE photo=?", (ph["id"],)).fetchall()
        unk = sum(1 for f in fs if f["key"] not in face_of or face_of[f["key"]][2] not in ("auto", "locked"))
        groups.append({"photo": ph["id"], "n": ph["n_faces"], "unknown": unk, "w": ph["w"], "h": ph["h"]})
    res = {"people": people, "uncertain": uncertain, "groups": groups,
           "stats": {"photos": con.execute("SELECT count(*) FROM photos").fetchone()[0], "faces": len(rows),
                     "people": len(people), "tags": len(tags), "hidden": len(hidden),
                     **collections.Counter(p["status"] for p in people), "uncertain": len(uncertain)}}
    CLUSTERS.write_text(json.dumps(res, ensure_ascii=False), "utf-8")
    print("군집 결과:", res["stats"])
    return res
