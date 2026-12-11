"""3단계: 얼굴을 사람별로 묶고 명찰 투표로 이름을 정한다. 사람이 내린 결정(decisions.json)이 항상 우선한다.
순서: ① 사람이 정한 이름 고정 → ② 뼈대 얼굴 연결 → ③ 묶음 합치기 → ④ 남은 얼굴 1:1 배정
      → ⑤ 같은 명찰 묶음 합치기 → ⑥ 이름·상태 판정"""
import collections, datetime
import numpy as np
from scipy.optimize import linear_sum_assignment
from settings import *
from nametags import jamo_dist

ROSTER_NAMES = set()


def name_differs(a, b):
    if a in ROSTER_NAMES and b in ROSTER_NAMES:   # 명단으로 교정된 이름끼리는 한 글자 차이도 다른 사람
        return a != b
    return jamo_dist(a, b) > 2                    # 한두 자모 차이는 판독 오타로 본다


class Groups:
    """union-find. 묶음마다 얼굴, 사진, 특징 합, 명찰 득표, 고정 이름을 갖는다."""

    def __init__(self, photos, E, reads, no_grow):
        n = len(photos)
        self.photos_of, self.E = photos, E
        self.parent = list(range(n))
        self.members, self.photos, self.sum, self.reads = {}, {}, {}, {}
        for i in range(n):
            self.reset(i, reads.get(i, ()))
        self.lock = {}
        self.no_grow = no_grow     # 후보 묶음은 사람이 확인한 얼굴만 갖는다

    def reset(self, i, reads=()):
        self.parent[i] = i
        self.members[i], self.photos[i] = {i}, {self.photos_of[i]}
        self.sum[i] = self.E[i].astype(np.float64).copy()
        self.reads[i] = collections.Counter(reads)

    def find(self, x):
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def cent(self, r):
        return self.sum[r] / (np.linalg.norm(self.sum[r]) + 1e-9)

    def name(self, r):
        """고정 이름, 아니면 두 장 이상에서 읽힌 1등 명찰 이름."""
        if r in self.lock:
            return self.lock[r].partition("|")[2]
        top = self.reads[r].most_common(1)
        return top[0][0] if top and top[0][1] >= 2 else None

    def read_differs(self, name, r):
        top = self.reads[r].most_common(1)
        return bool(top) and name_differs(name, top[0][0])

    def can(self, a, b):
        if self.photos[a] & self.photos[b]:        # 한 사진에 같은 사람은 둘일 수 없다
            return False
        la, lb = self.lock.get(a), self.lock.get(b)
        if (la and lb and la != lb) or la in self.no_grow or lb in self.no_grow:
            return False
        # 이름이 고정된 묶음에는 명찰이 다르게 읽힌 얼굴을 들이지 않는다
        if (la and self.read_differs(la.partition("|")[2], b)) or (lb and self.read_differs(lb.partition("|")[2], a)):
            return False
        na, nb = self.name(a), self.name(b)
        return not (na and nb and name_differs(na, nb) and self.cent(a) @ self.cent(b) < T_OVERRIDE)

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


def top_k_pairs(E, thresh, k=40, chunk=2000):
    """유사도가 thresh 이상인 얼굴 쌍. 얼굴마다 가장 닮은 k개만 본다."""
    out = []
    for s in range(0, len(E), chunk):
        sim = E[s:s + chunk] @ E.T
        for i, row in enumerate(sim):
            for j in np.argpartition(-row, min(k, len(row) - 1))[:k + 1]:
                if j > s + i and row[j] >= thresh:
                    out.append((float(row[j]), s + i, int(j)))
    return sorted(out, reverse=True)


def exemplar_scores(E, pool, member_sets):
    """얼굴마다, 사람별로 가장 닮은 사진 3장과의 평균 유사도."""
    out = np.zeros((len(pool), len(member_sets)), dtype=np.float32)
    for a, mem in enumerate(member_sets):
        sims = E[pool] @ E[np.fromiter(mem, dtype=int)].T
        k = min(3, sims.shape[1])
        out[:, a] = np.partition(sims, -k, axis=1)[:, -k:].mean(1)
    return out


def iou(a, b):
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0


def burst_neighbors(con):
    """20초 안에 연달아 찍은 사진끼리."""
    seq = []
    for r in con.execute("SELECT id,taken FROM photos WHERE taken IS NOT NULL ORDER BY taken"):
        try:
            seq.append((r["id"], datetime.datetime.fromisoformat(r["taken"].replace(" ", "T"))))
        except ValueError:      # 카메라마다 EXIF 날짜 형식이 달라 읽을 수 없는 값은 건너뛴다
            pass
    out = collections.defaultdict(list)
    for (a, ta), (b, tb) in zip(seq, seq[1:]):
        if (tb - ta).total_seconds() <= 20:
            out[a].append(b)
            out[b].append(a)
    return out


def vote(keys, tags, roster):
    """묶음 안 명찰 이름별 득표(사진 단위 신뢰도 합)와 기수."""
    names = collections.defaultdict(lambda: {"score": 0.0, "photos": set(), "cohorts": collections.Counter(), "keys": []})
    for key in keys:
        t = tags.get(key)
        if t:
            v = names[t["name"]]
            v["score"] += t["conf"]
            v["photos"].add(key.rsplit("_", 1)[0])
            v["keys"].append(key)
            if t["cohort"]:
                v["cohorts"][t["cohort"]] += t["conf"]
    known = {n for _, n in roster}
    # 흐리게 읽힌 명단 밖 이름이 명단 이름과 비슷하면 경쟁자가 아니라 지지표로 친다
    for name in [n for n in names if roster and n not in known and not names[n]["cohorts"]]:
        near = sorted((jamo_dist(name, k), k) for k in names if k in known)
        if near and near[0][0] <= 3:
            v = names.pop(name)
            names[near[0][1]]["score"] += v["score"]
            names[near[0][1]]["photos"] |= v["photos"]
    out = []
    for name, v in names.items():
        cohort = v["cohorts"].most_common(1)[0][0] if v["cohorts"] else None
        if not cohort and roster:
            c = [rc for rc, rn in roster if rn == name]
            cohort = c[0] if len(c) == 1 else None
        out.append({"name": name, "cohort": cohort, "score": round(v["score"], 2), "reads": len(v["photos"]),
                    "keys": v["keys"][:8], "label": f"{cohort}|{name}" if cohort else None})
    return sorted(out, key=lambda x: -x["score"])


def run():
    con, dec, roster = db(), load_decisions(), load_roster()
    ROSTER_NAMES.clear()
    ROSTER_NAMES.update(n for _, n in roster)
    roster_labels = {f"{c}|{n}" for c, n in roster}
    ignore, detached, assign = set(dec["ignore"]), set(dec["detached"]), dec["assign"]
    rows = [r for r in con.execute("SELECT key,photo,px,score,frontal,emb,clothes,x1,y1,x2,y2 FROM faces") if r["key"] not in ignore]
    keys = [r["key"] for r in rows]
    photos = [r["photo"] for r in rows]
    E = np.vstack([np.frombuffer(r["emb"], dtype=np.float32) for r in rows])
    frontal = np.array([r["frontal"] for r in rows])
    idx = {k: i for i, k in enumerate(keys)}
    tags = {r["key"]: dict(r) for r in con.execute("SELECT * FROM tags")}
    tag_of = lambda i: [tags[keys[i]]["name"]] if keys[i] in tags else []
    no_grow = {p["label"] for p in dec["proposals"]}
    g = Groups(photos, E, {i: tag_of(i) for i in range(len(rows))}, no_grow)
    is_core = np.array([(r["px"] >= CORE_MIN_PX and r["score"] >= 0.6 and r["frontal"] >= 0.25 and r["key"] not in detached)
                        or r["key"] in assign for r in rows])

    # ① 사람이 정해준 이름끼리 먼저 묶어 고정한다. 사람의 판단이 우선이라 같은 사진 제약도 넘어선다
    by_label = collections.defaultdict(list)
    for k, lab in assign.items():
        if k in idx:
            by_label[lab].append(idx[k])
    for lab, ids in by_label.items():
        r = ids[0]
        for j in ids[1:]:
            a, b = g.find(r), g.find(j)
            if a != b:
                r = g.union(a, b)
        g.lock[g.find(ids[0])] = lab

    # ② 뼈대 얼굴(크고 선명한 정면)을 유사도 높은 쌍부터 잇는다
    core = np.where(is_core)[0]
    for _, a, b in top_k_pairs(E[core], T_LINK):
        ra, rb = g.find(int(core[a])), g.find(int(core[b]))
        if ra != rb and g.can(ra, rb) and g.cent(ra) @ g.cent(rb) >= T_GUARD:
            g.union(ra, rb)

    # ③ 묶음 중심끼리 닮았으면 합친다. 더 합칠 게 없을 때까지(최대 6번)
    for _ in range(6):
        roots = [r for r in g.members if is_core[list(g.members[r])].any()]
        C = np.vstack([g.cent(r) for r in roots])
        S = np.triu(C @ C.T, 1)
        merged = 0
        for s, i, j in sorted(((S[i, j], i, j) for i, j in zip(*np.where(S >= T_MERGE))), reverse=True):
            a, b = g.find(roots[i]), g.find(roots[j])
            if a != b and g.can(a, b) and g.cent(a) @ g.cent(b) >= T_MERGE:
                g.union(a, b)
                merged += 1
        if not merged:
            break

    # ④ 정면 얼굴이 충분한 묶음(anchor)만 사람으로 남기고, 나머지 얼굴은 하나씩 사진 단위 1:1로 배정한다
    anchors = [r for r in g.members if r in g.lock or sum(frontal[i] >= 0.4 for i in g.members[r]) >= MIN_FRONTAL_FACES]
    anchor_set = set(anchors)
    for r in [r for r in g.members if r not in anchor_set and len(g.members[r]) > 1]:
        for i in list(g.members[r]):
            g.reset(i, tag_of(i))
    pool = [r for r in g.members if r not in anchor_set and keys[r] not in detached]
    clothes = {i: np.frombuffer(rows[i]["clothes"], dtype=np.float32) for i in range(len(rows)) if rows[i]["clothes"]}
    frames = burst_neighbors(con)
    faces_in = collections.defaultdict(list)
    for i, ph in enumerate(photos):
        faces_in[ph].append(i)
    box = lambda i: (rows[i]["x1"], rows[i]["y1"], rows[i]["x2"], rows[i]["y2"])
    for _ in range(3):
        if not pool or not anchors:
            break
        S = exemplar_scores(E, pool, [{i for i in g.members[r] if frontal[i] >= 0.2} or g.members[r] for r in anchors])
        wear = [[clothes[i] for i in g.members[r] if i in clothes and frontal[i] >= 0.2][:60] for r in anchors]
        row_of = {i: n for n, i in enumerate(pool)}
        anchor_of = {m: ai for ai, r in enumerate(anchors) for m in g.members[r]}
        names = [g.name(r) for r in anchors]
        by_photo = collections.defaultdict(list)
        for i in pool:
            by_photo[photos[i]].append(i)
        accepted = []
        for ph, fs in by_photo.items():
            M = S[[row_of[i] for i in fs]].copy()
            for ai, r in enumerate(anchors):
                if ph in g.photos[r] or g.lock.get(r) in no_grow:
                    M[:, ai] = -1
            for row, i in enumerate(fs):
                for nb in frames.get(ph, ()):        # 연속 촬영에서 같은 자리에 있던 사람에게 가점
                    for o in faces_in[nb]:
                        if o in anchor_of and M[row, anchor_of[o]] > 0.2 and iou(box(i), box(o)) >= 0.5:
                            M[row, anchor_of[o]] += T_BURST_BONUS
                if keys[i] in tags:                  # 다른 이름의 명찰이 읽힌 얼굴은 그 사람에게 넣지 않는다
                    for ai, name in enumerate(names):
                        if name and name_differs(name, tags[keys[i]]["name"]):
                            M[row, ai] = -1
            rr, cc = linear_sum_assignment(-M)
            used = set()
            for sc, x, y in sorted(((M[x, y], x, y) for x, y in zip(rr, cc)), reverse=True):
                alt = max((M[x, z] for z in range(M.shape[1]) if z != y and z not in used), default=-1)
                i = fs[x]
                if frontal[i] < 0.25:                # 옆모습은 더 엄격하게, 옷 색까지 맞아야 붙인다
                    h = clothes.get(i)
                    sims = sorted((float(np.minimum(h, o).sum()) for o in wear[y]), reverse=True)[:5] if h is not None else []
                    if not sims or np.mean(sims) < T_CLOTHES or sc < T_PROFILE or sc - alt < M_PROFILE:
                        continue
                if sc >= T_EX_ASSIGN and sc - alt >= T_EX_MARGIN:
                    used.add(y)
                    accepted.append((i, anchors[y]))
        if not accepted:
            break
        for i, r in accepted:
            g.members[r].add(i)
            g.photos[r].add(photos[i])
            g.reads[r] += g.reads.pop(i)
            g.parent[i] = r
            del g.members[i], g.photos[i], g.sum[i]
        got = {i for i, _ in accepted}
        pool = [i for i in pool if i not in got]
    # 옆·뒷모습만 끌어모은 묶음은 사람으로 보지 않고 다시 푼다
    for r in [r for r in anchors if r not in g.lock and np.median(frontal[list(g.members[r])]) < 0.15]:
        anchors.remove(r)
        for i in list(g.members[r]):
            g.reset(i, tag_of(i))
            pool.append(i)

    # 주인을 못 찾은 얼굴은 검수 후보와 함께 따로 둔다
    anchor_set = set(anchors)
    leftovers = pool + [r for r in g.members if r not in anchor_set and len(g.members[r]) == 1 and keys[r] in detached]
    S = exemplar_scores(E, leftovers, [g.members[r] for r in anchors]) if leftovers and anchors else None
    uncertain = []
    for n, i in enumerate(leftovers):
        if rows[i]["px"] >= REVIEW_MIN_PX:
            order = np.argsort(-S[n])[:3] if S is not None else []
            uncertain.append({"key": keys[i], "photo": photos[i], "px": round(rows[i]["px"]), "frontal": round(float(frontal[i]), 2),
                              "cands": [(anchors[o], round(float(S[n][o]), 3)) for o in order if S[n][o] >= 0.25]})
        r = g.find(i)
        del g.members[r], g.photos[r], g.sum[r], g.reads[r]

    # ⑤ 명찰 이름이 같은 묶음은 얼굴이 어느 정도 닮았으면 합친다
    def label_of(r):
        v = vote([keys[i] for i in g.members[r]], tags, roster)
        return g.lock.get(r) or (v[0]["label"] if v else None)
    buckets = collections.defaultdict(list)
    for r in g.members:
        if lab := label_of(r):
            buckets[lab].append(r)
    for rs in buckets.values():
        rs.sort(key=lambda r: -len(g.members[r]))
        base = rs[0]
        for other in rs[1:]:
            a, b = g.find(base), g.find(other)
            if a != b and g.can(a, b) and g.cent(a) @ g.cent(b) >= T_SAME_NAME:
                base = g.union(a, b)
    # 같은 명찰을 여러 묶음이 주장하면, 읽힌 사진이 두 배 이상 많은 묶음만 그 이름을 갖는다
    claim = collections.defaultdict(list)
    for r in g.members:
        for v in vote([keys[i] for i in g.members[r]], tags, roster):
            claim[v["name"]].append((v["reads"], r))
    for name, cs in claim.items():
        cs.sort(key=lambda x: -x[0])
        if len(cs) > 1 and cs[0][0] >= 2 * cs[1][0]:
            for _, r in cs[1:]:
                for i in g.members[r]:
                    if keys[i] in tags and tags[keys[i]]["name"] == name:
                        del tags[keys[i]]

    # ⑥ 사람 목록과 상태: locked(사람이 정함) auto(자동 확정) conflict(이름 충돌) weak(근거 부족) unnamed(이름 없음)
    people, cid_of, seen = [], {}, collections.Counter()
    for r in sorted(g.members, key=lambda r: -len(g.photos[r])):
        fs = sorted(g.members[r], key=lambda i: -float(g.cent(r) @ E[i]))
        v = vote([keys[i] for i in fs], tags, roster)
        lock = g.lock.get(r)
        label = lock or (v[0]["label"] if v else None)
        # 명단 이름끼리 다툴 때만 충돌로 본다. 명단 밖 이름은 흐린 판독이라 근거 부족으로 처리한다
        rivals = [x for x in v if not roster or x["label"] in roster_labels] or v
        share = 1.0 if roster and v and not any(x["label"] in roster_labels for x in v) else \
            (rivals[0]["score"] / (sum(x["score"] for x in rivals) or 1) if v else 0)
        if lock:
            status = "locked"
        elif label in dec["hold"]:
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
            if rows[fs[0]]["px"] >= REVIEW_MIN_PX:
                uncertain.append({"key": keys[fs[0]], "photo": photos[fs[0]], "px": round(rows[fs[0]]["px"]), "cands": []})
            continue
        cid_of[r] = len(people)
        seen[label] += bool(label)
        people.append({"cid": len(people), "label": label, "status": status, "votes": v[:5], "n_photos": len(g.photos[r]),
                       "faces": [{"key": keys[i], "photo": photos[i], "sim": round(float(g.cent(r) @ E[i]), 3),
                                  "tag": tags[keys[i]]["name"] if keys[i] in tags else None} for i in fs]})
    for p in people:      # 같은 이름이 둘로 남았는데 합칠 수 없었던 경우: 동명이인 또는 오인식
        if p["label"] and seen[p["label"]] > 1 and p["status"] != "locked":
            p["status"], p["duplicate"] = "conflict", True
    for u in uncertain:
        u["cands"] = [{"cid": cid_of[g.find(c)], "sim": s, "label": people[cid_of[g.find(c)]]["label"]}
                      for c, s in u["cands"] if g.find(c) in cid_of]
    # 정면이고 어느 정도 큰 얼굴만 검수에 올린다. 나머지는 전체 사진에서만 보인다
    worth = lambda u: u.get("frontal", 1) >= 0.25 and u["px"] >= 40
    hidden = sum(not worth(u) for u in uncertain)
    uncertain = sorted(filter(worth, uncertain), key=lambda u: -u["px"])

    known = {f["key"] for p in people if p["status"] in ("auto", "locked") for f in p["faces"]}
    groups = []
    for ph in con.execute("SELECT id,w,h,n_faces FROM photos WHERE n_faces>=? ORDER BY n_faces DESC", (GROUP_MIN_FACES,)):
        fs = [r["key"] for r in con.execute("SELECT key FROM faces WHERE photo=?", (ph["id"],))]
        groups.append({"photo": ph["id"], "n": ph["n_faces"], "unknown": sum(k not in known for k in fs), "w": ph["w"], "h": ph["h"]})
    res = {"people": people, "uncertain": uncertain, "groups": groups,
           "stats": {"photos": con.execute("SELECT count(*) FROM photos").fetchone()[0], "faces": len(rows), "people": len(people),
                     "tags": len(tags), "hidden": hidden, **collections.Counter(p["status"] for p in people), "uncertain": len(uncertain)}}
    CLUSTERS.write_text(json.dumps(res, ensure_ascii=False), "utf-8")
    print("묶음 결과:", res["stats"])
    return res
