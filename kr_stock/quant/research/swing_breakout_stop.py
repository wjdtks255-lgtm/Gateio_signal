#!/usr/bin/env python3
"""퀀트 연구실 12회: 돌파 규칙(11회 채택)의 손절 위치 시험.

지금 규칙은 손절 = 전고점 × 0.97 이라, 전고점을 많이 넘은 종목일수록 손절까지 거리(위험 폭)가 커진다.
같은 거래(저점 상승 중 전고점 첫 종가 돌파 · 돌파 폭 3%↑ · 시장 폭 40%↑ · 거래대금 2배↑)를 놓고
  - 지금: 전고점 -3%
  - 진입가 -5% / -7% / -10% 고정
  - 둘 중 가까운 쪽(전고점 -3%와 진입가 -X% 중 진입가에 가까운 값)
  - 손절까지 거리가 X% 넘는 종목은 아예 사지 않기
를 비교한다. 목표는 모두 손실 폭의 2배, 최대 10거래일, 수수료·세금 왕복 0.23%,
같은 날 손절·목표를 모두 건드리면 손절로 본다.
사용: python3 kr_stock/quant/research/swing_breakout_stop.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import pivots, sim_level, SPLIT, WAIT, HOLD
from swing_breakout_filters import breadth_map


def main():
    hist = load()
    br = breadth_map(hist)
    C = []
    for code, H in hist.items():
        if len(H) < 80:
            continue
        hi, lo = pivots(H)
        hp = lp = 0
        last_bo = -99
        for b in range(60, len(H) - WAIT - HOLD - 1):
            while hp < len(hi) and hi[hp][0] <= b - 1:
                hp += 1
            while lp < len(lo) and lo[lp][0] <= b - 1:
                lp += 1
            if hp < 1 or lp < 2 or b - last_bo < WAIT:
                continue
            day, c, o, h, l, v, val, fl, mkt = H[b]
            if day < "20240101" or c < 1000:
                continue
            P = hi[hp - 1][2]
            if not (H[b - 1][1] <= P < c) or not lo[lp - 1][2] > lo[lp - 2][2]:
                continue
            avg = sum(x[6] for x in H[b - 20:b]) / 20
            if avg < 5e9:
                continue
            seg = H[b:b + WAIT + HOLD + 1]
            if any(abs(seg[k][1] / seg[k - 1][1] - 1) > 0.31 for k in range(1, len(seg))):
                continue
            last_bo = b
            tb = br.get((day, mkt))
            if tb is None or tb < 40 or val / avg < 2 or (c / P - 1) * 100 < 3:
                continue
            nxt = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]
            C.append((day, c, P, nxt))
    C.sort()

    def run(name, stopf, keep=lambda c, P: True):
        rs = []
        for day, c, P, nxt in C:
            if not keep(c, P):
                continue
            r = sim_level(nxt, c, stopf(c, P), 2, HOLD)
            if r is not None:
                rs.append((day, r))
        yrs = {}
        for d, r in rs:
            yrs.setdefault(d[:4], []).append(r)
        return {"name": name, "all": stat([r for _, r in rs]),
                "front": stat([r for d, r in rs if d < SPLIT]), "back": stat([r for d, r in rs if d >= SPLIT]),
                "years": {y: [len(v), round(sum(v) / len(v), 3)] for y, v in sorted(yrs.items())}}

    risk = lambda c, P: (1 - P * 0.97 / c) * 100
    tests = [run("지금: 전고점 -3%", lambda c, P: P * 0.97)]
    for x in (5, 7, 10):
        tests.append(run(f"진입가 -{x}%", lambda c, P, x=x: c * (1 - x / 100)))
    for x in (5, 7, 10):
        tests.append(run(f"가까운 쪽(전고점 -3% · 진입가 -{x}%)", lambda c, P, x=x: max(P * 0.97, c * (1 - x / 100))))
    for x in (7, 10):
        tests.append(run(f"손절 거리 {x}% 넘으면 사지 않기", lambda c, P: P * 0.97, lambda c, P, x=x: risk(c, P) <= x))
    rk = sorted(risk(c, P) for _, c, P, _ in C)
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT,
           "risk_pct": {"median": round(rk[len(rk) // 2], 2), "p90": round(rk[int(len(rk) * .9)], 2)},
           "results": tests}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_stop.json"), "w"),
              ensure_ascii=False, indent=1)
    print("손절 거리", out["risk_pct"])
    for v in tests:
        print(v["name"], "| 전체", v["all"], "| 앞", v["front"], "| 뒤", v["back"], "| 연도", v["years"])


if __name__ == "__main__":
    main()
