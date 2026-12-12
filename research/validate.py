"""퀀트 Q4 (2026-12-12): lab.py 조건 판정 검증 강화.
- 워크포워드: 시간순 4등분, 각 구간에서 충족-불충족 차이의 부호가 같은 방향인 구간 수
- 순열검정(5000회): 충족/불충족 라벨을 섞어 평균 차이 p값 (양측) + Mann-Whitney(중앙값 기준, 큰 손익에 덜 휘둘림)
- 다중검정 보정: Benjamini-Hochberg FDR (조건 수 전체 반영) + Bonferroni 참고
- 부트스트랩 95% 신뢰구간 (차이)
- (크래시아웃 보강) 시그널이 같은 시각·같은 날에 몰려 있어(31일, 같은 분 묶음 다수) 단순 순열검정은 p 를 과소평가함
  → 원형 이동 검정(라벨 순서를 통째로 밀어 자기상관 유지) p_circ, 일자 묶음 부트스트랩 CI(day_lo/day_hi)를 함께 계산.
  판정은 p_circ 기준 BH-FDR.
사용: 저장소 루트에서 python /path/research/validate.py
"""
import csv
import math
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.argv.append("--quiet")
import lab  # noqa: E402

try:
    from scipy.stats import mannwhitneyu
except Exception:  # scipy 없으면 생략
    mannwhitneyu = None

rng = np.random.default_rng(7)
lab.main()
recs = lab.RECS
r_all = np.array([x["r"] for x in recs])
n = len(recs)
names = sorted({k for x in recs for k in x["c"]})
rows = []
for nm in names:
    lab_ = np.array([x["c"].get(nm) for x in recs], dtype=object)
    yes, no = lab_ == True, lab_ == False  # noqa: E712
    if yes.sum() < 40 or no.sum() < 40:
        continue
    ry, rn = r_all[yes], r_all[no]
    d = ry.mean() - rn.mean()
    # 워크포워드 4구간
    qs = np.array_split(np.arange(n), 4)
    qd = []
    for q in qs:
        m = np.zeros(n, bool); m[q] = True
        a, b = r_all[m & yes], r_all[m & no]
        qd.append(a.mean() - b.mean() if len(a) >= 8 and len(b) >= 8 else float("nan"))
    same = sum(1 for v in qd if not math.isnan(v) and np.sign(v) == np.sign(d))
    valid = sum(1 for v in qd if not math.isnan(v))
    # 순열검정
    idx = np.where(yes | no)[0]; vals = r_all[idx]; ny = int(yes.sum())
    perm = np.empty(5000)
    for i in range(5000):
        s = rng.permutation(len(vals))
        perm[i] = vals[s[:ny]].mean() - vals[s[ny:]].mean()
    p = (np.sum(np.abs(perm) >= abs(d)) + 1) / (len(perm) + 1)
    pmw = mannwhitneyu(ry, rn).pvalue if mannwhitneyu else float("nan")
    bs = [rng.choice(ry, len(ry)).mean() - rng.choice(rn, len(rn)).mean() for _ in range(2000)]
    lo, hi = np.percentile(bs, [2.5, 97.5])
    yb, ob = yes, (yes | no)
    shp = []
    for k in rng.integers(20, n - 20, 3000):
        yy, oo = np.roll(yb, k), np.roll(ob, k)
        mm = ob & oo
        if (mm & yy).sum() and (mm & ~yy).sum():
            shp.append(r_all[mm & yy].mean() - r_all[mm & ~yy].mean())
    p_circ = (np.sum(np.abs(shp) >= abs(d)) + 1) / (len(shp) + 1)
    days = np.array([x["t"][:10] for x in recs]); ud = np.unique(days); dbs = []
    pos = {u: np.where(days == u)[0] for u in ud}
    for _ in range(1000):
        ix = np.concatenate([pos[u] for u in rng.choice(ud, len(ud))])
        a, b = r_all[ix][yes[ix]], r_all[ix][no[ix]]
        if len(a) and len(b):
            dbs.append(a.mean() - b.mean())
    dlo, dhi = np.percentile(dbs, [2.5, 97.5])
    rows.append({"name": nm, "p_circ": p_circ, "day_lo": dlo, "day_hi": dhi, "n_yes": int(yes.sum()), "diff": d, "med_diff": float(np.median(ry) - np.median(rn)),
                 "q1": qd[0], "q2": qd[1], "q3": qd[2], "q4": qd[3], "wf_same": same, "wf_valid": valid,
                 "p_perm": p, "p_mw": pmw, "ci_lo": lo, "ci_hi": hi})
# BH FDR
m = len(rows)
order = sorted(range(m), key=lambda i: rows[i]["p_circ"])
q_prev = 1.0
for rank, i in reversed(list(enumerate(order, 1))):
    q_prev = min(q_prev, rows[i]["p_circ"] * m / rank)
    rows[i]["q_bh"] = q_prev
for x in rows:
    x["bonf"] = min(1.0, x["p_perm"] * m)
    day_ok = x["day_lo"] > 0 or x["day_hi"] < 0
    x["verdict"] = ("확실" if x["q_bh"] < 0.10 and x["wf_same"] >= 3 and day_ok else
                    "유력" if x["p_circ"] < 0.05 and x["wf_same"] >= 3 else
                    "약함")
rows.sort(key=lambda x: x["p_circ"])
print(f"\nQ4 검증: 시그널 {n}건 · 조건 {m}개(양쪽 40건↑) · 순열 5000회 · BH-FDR")
print(f"{'조건':24s} {'충족':>4s} {'차이':>7s} {'4구간 차이':>27s} {'일치':>4s} {'p단순':>6s} {'p원형':>6s} {'q(BH)':>6s} {'일자묶음 CI':>15s} 판정")
for x in rows:
    qtxt = " ".join(f"{v:+.2f}" if not math.isnan(v) else "  -  " for v in (x["q1"], x["q2"], x["q3"], x["q4"]))
    print(f"{x['name']:24s} {x['n_yes']:4d} {x['diff']:+7.3f} {qtxt:>27s} {x['wf_same']}/{x['wf_valid']} "
          f"{x['p_perm']:6.3f} {x['p_circ']:6.3f} {x['q_bh']:6.3f} [{x['day_lo']:+.2f},{x['day_hi']:+.2f}] {x['verdict']}")
p = HERE / "results" / "validate.csv"
today = time.strftime("%Y-%m-%d")
old = [r for r in csv.DictReader(p.open())] if p.exists() else []
old = [r for r in old if r["date"] != today]
fields = ["date", "signals"] + list(rows[0].keys())
for x in rows:
    old.append({"date": today, "signals": n, **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in x.items()}})
with p.open("w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(old)
