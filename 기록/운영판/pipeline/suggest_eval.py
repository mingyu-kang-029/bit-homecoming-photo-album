"""확정된 사람을 무작위로 숨기고, 명찰 없이(탁상 카드+좌석만) 이름을 맞히는지 시험한다."""
import collections, random, sys
import numpy as np
sys.path.insert(0, __file__.rsplit("/", 1)[0])
from suggest import *

data = Data()
conf = [p for p in data.people if p["status"] in ("auto", "locked") and p["label"] in data.seats]
known = known_tables(data)
# 좌석 예측만 따로: 한 명씩 빼고 테이블 맞히기
top1 = top3 = n = 0
for p in conf:
    k2 = {c: t for c, t in known.items() if c != p["cid"]}
    sc = data.table_scores(p["cid"], k2)
    if not sc:
        continue
    order = sorted(sc, key=sc.get, reverse=True)
    n += 1
    top1 += order[0] == known[p["cid"]]
    top3 += known[p["cid"]] in order[:3]
print(f"좌석 예측: 표본 {n}명, 1순위 테이블 적중 {top1 / n:.0%}, 3순위 안 {top3 / n:.0%} (무작위라면 8%)")
missing = [l for l in data.seats if l not in {p["label"] for p in conf}]
unres = [p["cid"] for p in data.people if p["status"] in ("weak", "unnamed", "conflict")]
stat = collections.defaultdict(lambda: [0, 0])
top3hit = tot = assign_ok = assign_tot = 0
rng = random.Random(7)
for rep in range(60):
    hide = rng.sample(conf, 7)
    hid = {p["cid"]: p["label"] for p in hide}
    k2 = {c: t for c, t in known.items() if c not in hid}
    pool = missing + [p["label"] for p in hide]
    cids = list(hid) + unres
    M, parts, best = rank_all(data, cids, pool, k2, use_worn=False)
    for i, c in enumerate(cids[:len(hid)]):
        order = list(np.argsort(-M[i]))
        tot += 1
        top3hit += hid[c] in [pool[j] for j in order[:3]]
        assign_tot += 1
        assign_ok += best.get(c) == hid[c]
        j = order[0]
        sc, seat, worn, card = parts[(c, pool[j])]
        lev = confidence(sc, M[i, order[1]], seat, worn, card, len(data.ev.get(c, {}).get(pool[j].partition("|")[2], {"card": {}})["card"]))
        stat[lev][0] += 1
        stat[lev][1] += pool[j] == hid[c]
print(f"이름 맞히기(명찰 제외, 7명씩 숨기기 60회, {len(missing)}+7명 중 선택): 3순위 안 {top3hit / tot:.0%}, 1:1 배정 적중 {assign_ok / assign_tot:.0%}")
for k in ("유력", "가능성", "참고"):
    a, b = stat[k]
    print(f"  신뢰도 {k}: {a}건, 1순위 적중 {b / a:.0%}" if a else f"  신뢰도 {k}: 0건")
