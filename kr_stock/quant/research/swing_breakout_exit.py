#!/usr/bin/env python3
"""퀀트 연구실 20회: 단기 돌파 — 목표가 배수와 보유 기한을 바꾸면 나아지나.

9~13회는 어디서 사고 어디에 손절을 둘지만 바꿨고, 목표(손실 폭의 2배)와 보유 기한(10거래일)은 처음 정한 값 그대로다.
지금 실전 규칙(저점 상승 중 전고점 P 를 종가로 처음 돌파, 당일 시장 폭 40%↑, 거래대금 2배↑, P 보다 3% 이상 위,
등락률 25% 미만, 날마다 거래대금 큰 순 5개)으로 같은 종목을 두고 목표 배수(1.5·2·3배·목표 없음)와
보유 기한(5·10·15·20거래일)만 바꾼다. 손절 P×0.97 그대로. 수수료·세금 왕복 0.23%.
일봉만 쓰므로 같은 날 손절·목표를 모두 건드리면 손절. 앞 기간 2024~2025 에서 고른 조합을 뒤 기간 2026 에서 그대로 확인.
사용: python3 kr_stock/quant/research/swing_breakout_exit.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import pivots, sim_level, SPLIT
from swing_breakout_filters import breadth_map

TOP, MAXH = 5, 20
TGTS = [(1.5, "1.5배"), (2, "2배"), (3, "3배"), (99, "목표 없음")]
HOLDS = [5, 10, 15, 20]


def main():
    hist = load()
    br = breadth_map(hist)
    cands = []
    for code, H in hist.items():
        if len(H) < 80:
            continue
        hi, lo = pivots(H)
        hp = lp = 0
        last_bo = -99
        for b in range(30, len(H) - MAXH - 1):
            while hp < len(hi) and hi[hp][0] <= b - 1:
                hp += 1
            while lp < len(lo) and lo[lp][0] <= b - 1:
                lp += 1
            if hp < 1 or lp < 2 or b - last_bo < 15:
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
            seg = H[b:b + MAXH + 1]
            if any(abs(seg[k][1] / seg[k - 1][1] - 1) > 0.31 for k in range(1, len(seg))):
                continue
            last_bo = b
            tb = br.get((day, mkt))
            gap, vx, chg = (c / P - 1) * 100, (val / avg if avg else 0), (c / H[b - 1][1] - 1) * 100
            if tb is None or tb < 40 or vx < 2 or gap < 3 or chg >= 25:
                continue
            nxt = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + MAXH]]
            cands.append({"day": day, "val": val, "c": c, "stop": P * 0.97, "bars": nxt})
    byday = {}
    for t in cands:
        byday.setdefault(t["day"], []).append(t)
    picked = [t for xs in byday.values() for t in sorted(xs, key=lambda t: t["val"], reverse=True)[:TOP]]
    res = []
    for tr, tn in TGTS:
        for hd in HOLDS:
            xs = [(t["day"], sim_level(t["bars"], t["c"], t["stop"], tr, hd)) for t in picked]
            xs = [(d, r) for d, r in xs if r is not None]
            yrs = {}
            for d, r in xs:
                yrs.setdefault(d[:4], []).append(r)
            res.append({"name": (f"목표 {tn}" if tr < 99 else tn) + f" · {hd}거래일", "tgt": tr, "hold": hd, "all": stat([r for _, r in xs]),
                        "front": stat([r for d, r in xs if d < SPLIT]), "back": stat([r for d, r in xs if d >= SPLIT]),
                        "years": {y: round(sum(v) / len(v), 3) for y, v in sorted(yrs.items())}})
    best_front = max(res, key=lambda v: v["front"]["avg"])
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "n_picked": len(picked),
           "best_front": best_front["name"], "results": res}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_exit.json"), "w"),
              ensure_ascii=False, indent=1)
    print("picked", len(picked), "best front:", best_front["name"])
    for v in res:
        print(f'{v["name"]:16s} 전체 {v["all"]["avg"]:+.3f} n{v["all"]["n"]} 승률 {v["all"]["win"]} 중앙 {v["all"]["median"]} 낙폭 {v["all"]["mdd"]} | 앞 {v["front"]["avg"]:+.3f} | 뒤 {v["back"]["avg"]:+.3f} n{v["back"]["n"]} | {v["years"]}')


if __name__ == "__main__":
    main()
