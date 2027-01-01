#!/usr/bin/env python3
"""퀀트 연구실 13회(주간): 돌파 뒤 종가가 넘었던 전고점 아래로 되돌아오면 바로 정리하는 게 나을까.

11회 채택 규칙(저점 상승 중 전고점 첫 종가 돌파 · 돌파 폭 3%↑ · 시장 폭 40%↑ · 거래대금 2배↑, 전고점 -3% 손절,
목표 손실 폭 2배, 최대 10거래일) 거래에서, 보유 중 어느 날 종가가 전고점 아래로 내려오면
  (가) 그날 종가에 정리 / (나) 다음 날 시가에 정리
하는 방식을 지금(손절가까지 들고 감)과 비교한다. '처음 3거래일 안에만' 적용하는 경우도 본다.
수수료·세금 왕복 0.23%, 일봉만 쓰고 같은 날 손절·목표를 모두 건드리면 손절로 본다.
사용: python3 kr_stock/quant/research/swing_breakout_failback.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import pivots, sim_level, SPLIT, WAIT, HOLD
from swing_breakout_filters import breadth_map


def sim_fail(bars, entry, stop, P, tgt_r, hold, mode, within):
    risk = entry - stop
    tgt = entry + risk * tgt_r
    bars = bars[:hold]
    for i, (o, h, l, c) in enumerate(bars):
        if o <= stop or o >= tgt:
            return (o / entry - 1) * 100 - COST
        if l <= stop:
            return (stop / entry - 1) * 100 - COST
        if h >= tgt:
            return (tgt / entry - 1) * 100 - COST
        if c < P and i < within:
            if mode == "close" or i + 1 >= len(bars):
                return (c / entry - 1) * 100 - COST
            return (bars[i + 1][0] / entry - 1) * 100 - COST
    return (bars[-1][3] / entry - 1) * 100 - COST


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
            C.append((day, c, P, [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]))
    C.sort()

    def summ(name, f):
        rs = [(d, f(c, P, nxt)) for d, c, P, nxt in C]
        rs = [(d, r) for d, r in rs if r is not None]
        yrs = {}
        for d, r in rs:
            yrs.setdefault(d[:4], []).append(r)
        return {"name": name, "all": stat([r for _, r in rs]),
                "front": stat([r for d, r in rs if d < SPLIT]), "back": stat([r for d, r in rs if d >= SPLIT]),
                "years": {y: [len(v), round(sum(v) / len(v), 3)] for y, v in sorted(yrs.items())}}

    fell = sum(any(x[3] < P for x in nxt) for _, c, P, nxt in C)
    tests = [summ("지금: 손절가까지 들고 감", lambda c, P, n: sim_level(n, c, P * 0.97, 2, HOLD))]
    for mode, lab in (("close", "그날 종가"), ("open", "다음 날 시가")):
        for w, wl in ((HOLD, "보유 내내"), (3, "처음 3거래일")):
            tests.append(summ(f"전고점 아래 마감 시 {lab} 정리({wl})",
                              lambda c, P, n, m=mode, w=w: sim_fail(n, c, P * 0.97, P, 2, HOLD, m, w)))
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "n": len(C),
           "fell_below": fell, "results": tests}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_failback.json"), "w"),
              ensure_ascii=False, indent=1)
    print("거래", len(C), "전고점 아래 마감 경험", fell)
    for v in tests:
        print(v["name"], "| 전체", v["all"], "| 앞", v["front"], "| 뒤", v["back"], "| 연도", v["years"])


if __name__ == "__main__":
    main()
