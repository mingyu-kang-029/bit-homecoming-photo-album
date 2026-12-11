"""명찰이 읽힌 얼굴을 정답지 삼아, 얼굴만으로 맞힐 수 있는지 한 장씩 빼고 시험한다(leave-one-out)."""
import json, collections
import numpy as np
from common import *
from cluster import exemplar_scores

con = db(); d = json.load(open(CLUSTERS))
known = {n: c for c, n in load_roster()}
rows = {r["key"]: r for r in con.execute("SELECT key,px,frontal,emb FROM faces")}
E_ = np.vstack([np.frombuffer(r["emb"], dtype=np.float32) for r in rows.values()]); idx = {k: i for i, k in enumerate(rows)}
tags = {r["key"]: r["name"] for r in con.execute("SELECT key,name FROM tags") if r["name"] in known}
P = [p for p in d["people"] if p["label"] and p["status"] in ("auto", "locked") and len(p["faces"]) >= 4]
members = [{idx[f["key"]] for f in p["faces"]} for p in P]
names = [p["label"].partition("|")[2] for p in P]
tests = [(k, n) for k, n in tags.items() if n in names]
print("정답지 얼굴", len(tests), "사람", len(P))
res = []
for k, n in tests:
    i = idx[k]
    s = exemplar_scores(E_, [i], [m - {i} for m in members])[0]
    o = np.argsort(-s)
    res.append((names[o[0]] == n, float(s[o[0]]), float(s[o[0]] - s[o[1]]), rows[k]["px"], rows[k]["frontal"]))
R = np.array(res, dtype=float)
print("무조건 1등 정확도", round(R[:, 0].mean(), 4))
for t in (.30, .35, .40, .45):
    for m in (.03, .05, .08, .12):
        a = (R[:, 1] >= t) & (R[:, 2] >= m)
        if a.sum():
            print(f"T={t} M={m}: 배정 {a.mean():.0%}, 정확도 {R[a, 0].mean():.2%} (오답 {int(a.sum() - R[a, 0].sum())}/{int(a.sum())})")
for name, mask in [("옆모습", R[:, 4] < .25), ("작은 얼굴<70px", R[:, 3] < 70)]:
    a = mask & (R[:, 1] >= .40) & (R[:, 2] >= .08)
    print(name, "표본", int(mask.sum()), "배정", int(a.sum()), "정확도", round(R[a, 0].mean(), 3) if a.sum() else None)
