#!/usr/bin/env python3
"""퀀트 연구실 15회: 돌파 종목을 들고 있는 동안 시장 전체가 크게 빠진 날, 그날 종가에 정리하는 게 나을까.

12/28 실전에서 미국 반도체 규제 우려로 시장 전체가 밀린 날 단기·중장기 종목이 함께 손절됐다. 그래서
11회 채택 규칙(저점 상승 중 전고점 첫 종가 돌파 · 돌파 폭 3%↑ · 시장 폭 40%↑ · 거래대금 2배↑,
전고점 -3% 손절, 목표 손실 폭 2배, 최대 10거래일) 거래에서, 보유 중 같은 시장의 오른 종목 비율이
X% 미만인 날(시장 급락일) 그날 종가에 정리하는 방식을 지금과 비교한다. X = 15, 20, 25.
'그날 종목도 내렸을 때만'으로 좁힌 경우도 본다.
수수료·세금 왕복 0.23%, 일봉만 쓰고 같은 날 손절·목표를 모두 건드리면 손절로 본다. 앞 2024~2025, 뒤 2026.
사용: python3 kr_stock/quant/research/swing_breakout_marketdrop.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import pivots, sim_level, SPLIT, WAIT, HOLD
from swing_breakout_filters import breadth_map


def sim_drop(bars, entry, stop, tgt_r, hold, brs, X, own_down):
    risk = entry - stop
    tgt = entry + risk * tgt_r
    prev = entry
    for i, (o, h, l, c) in enumerate(bars[:hold]):
        if o <= stop or o >= tgt:
            return (o / entry - 1) * 100 - COST
        if l <= stop:
            return (stop / entry - 1) * 100 - COST
        if h >= tgt:
            return (tgt / entry - 1) * 100 - COST
        b = brs[i]
        if b is not None and b < X and (not own_down or c < prev):
            return (c / entry - 1) * 100 - COST
        prev = c
    return (bars[:hold][-1][3] / entry - 1) * 100 - COST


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
            nx = H[b + 1:b + 1 + HOLD]
            C.append((day, c, P, [(x[2], x[3], x[4], x[1]) for x in nx], [br.get((x[0], mkt)) for x in nx]))
    C.sort(key=lambda t: t[0])

    def summ(name, f):
        rs = [(d, f(c, P, n, bs)) for d, c, P, n, bs in C]
        yrs = {}
        for d, r in rs:
            yrs.setdefault(d[:4], []).append(r)
        return {"name": name, "all": stat([r for _, r in rs]),
                "front": stat([r for d, r in rs if d < SPLIT]), "back": stat([r for d, r in rs if d >= SPLIT]),
                "years": {y: [len(v), round(sum(v) / len(v), 3)] for y, v in sorted(yrs.items())}}

    hit = {X: sum(any(b is not None and b < X for b in bs) for *_, bs in C) for X in (15, 20, 25)}
    tests = [summ("지금: 손절가까지 들고 감", lambda c, P, n, bs: sim_level(n, c, P * 0.97, 2, HOLD))]
    for X in (15, 20, 25):
        for own, lab in ((False, ""), (True, " · 그 종목도 내린 날만")):
            tests.append(summ(f"시장 폭 {X}% 미만인 날 종가 정리{lab}",
                              lambda c, P, n, bs, X=X, own=own: sim_drop(n, c, P * 0.97, 2, HOLD, bs, X, own)))
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "n": len(C), "hit": hit, "results": tests}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_marketdrop.json"), "w"),
              ensure_ascii=False, indent=1)
    print("거래", len(C), "급락일 겪은 거래", hit)
    for v in tests:
        print(v["name"], "| 전체", v["all"], "| 앞", v["front"], "| 뒤", v["back"], "| 연도", v["years"])


if __name__ == "__main__":
    main()
