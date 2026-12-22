#!/usr/bin/env python3
"""퀀트 연구실 10회: 돌파 당일 매수 규칙(9회 채택)에 두 가지 쉬기·거르기 조건을 붙여 본다.

기본 규칙(지금 실전): 저점 상승 중 전고점 P 를 종가로 처음 넘은 날 종가 매수, 손절 P×0.97, 목표 2R, 10거래일.
덧붙이는 조건(하나씩, 그리고 둘을 함께):
  (가) 시장 폭: 돌파일 '전날' 같은 시장(코스피/코스닥)에서 오른 종목 비율이 40% 미만이면 쉬기.
       돌파일 '당일' 시장 폭도 참고로 본다(15:07 시점에는 거의 알 수 있는 값).
  (나) 거래대금: 돌파일 거래대금이 직전 20거래일 평균의 2배·3배 이상일 때만.
앞 기간 = 2024~2025 에서 고른 조건을 뒤 기간 = 2026 에서 그대로 확인. 수수료·세금 왕복 0.23%.
사용: python3 kr_stock/quant/research/swing_breakout_filters.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import pivots, sim_level, SPLIT, WAIT, HOLD


def breadth_map(hist):
    up, tot = {}, {}
    for H in hist.values():
        for k in range(1, len(H)):
            d, c, mkt = H[k][0], H[k][1], H[k][8]
            pc = H[k - 1][1]
            if pc <= 0 or abs(c / pc - 1) > 0.31:
                continue
            key = (d, mkt)
            tot[key] = tot.get(key, 0) + 1
            if c > pc:
                up[key] = up.get(key, 0) + 1
    return {k: up.get(k, 0) / v * 100 for k, v in tot.items() if v >= 200}


def main():
    hist = load()
    br = breadth_map(hist)
    trades = []  # (day, ret, prev_breadth, today_breadth, value_x)
    for code, H in hist.items():
        if len(H) < 80:
            continue
        hi, lo = pivots(H)
        hp = lp = 0
        last_bo = -99
        for b in range(30, len(H) - WAIT - HOLD - 1):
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
            if not (H[b - 1][1] <= P < c):
                continue
            if not lo[lp - 1][2] > lo[lp - 2][2]:
                continue
            avg = sum(x[6] for x in H[b - 20:b]) / 20
            if avg < 5e9:
                continue
            seg = H[b:b + WAIT + HOLD + 1]
            if any(abs(seg[k][1] / seg[k - 1][1] - 1) > 0.31 for k in range(1, len(seg))):
                continue
            last_bo = b
            nxt = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]
            r = sim_level(nxt, c, P * 0.97, 2, HOLD)
            if r is None:
                continue
            pb = br.get((H[b - 1][0], mkt))
            tb = br.get((day, mkt))
            trades.append((day, r, pb, tb, val / avg if avg else 0))
    trades.sort()

    def summ(name, f):
        xs = [t for t in trades if f(t)]
        allv = [t[1] for t in xs]
        yrs = {}
        for t in xs:
            yrs.setdefault(t[0][:4], []).append(t[1])
        return {"name": name, "all": stat(allv),
                "front": stat([t[1] for t in xs if t[0] < SPLIT]),
                "back": stat([t[1] for t in xs if t[0] >= SPLIT]),
                "years": {y: round(sum(v) / len(v), 3) for y, v in sorted(yrs.items())}}

    tests = [
        ("기본(지금 규칙)", lambda t: True),
        ("전날 시장 폭 40% 이상일 때만", lambda t: t[2] is not None and t[2] >= 40),
        ("전날 시장 폭 40% 미만(쉬는 날)", lambda t: t[2] is not None and t[2] < 40),
        ("당일 시장 폭 40% 이상일 때만", lambda t: t[3] is not None and t[3] >= 40),
        ("당일 시장 폭 40% 미만(쉬는 날)", lambda t: t[3] is not None and t[3] < 40),
        ("거래대금 평소 2배 이상", lambda t: t[4] >= 2),
        ("거래대금 평소 3배 이상", lambda t: t[4] >= 3),
        ("거래대금 평소 2배 미만", lambda t: t[4] < 2),
        ("전날 폭 40%↑ + 거래대금 2배↑", lambda t: t[2] is not None and t[2] >= 40 and t[4] >= 2),
        ("당일 폭 40%↑ + 거래대금 2배↑", lambda t: t[3] is not None and t[3] >= 40 and t[4] >= 2),
    ]
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT,
           "results": [summ(n, f) for n, f in tests]}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_filters.json"), "w"),
              ensure_ascii=False, indent=1)
    for v in out["results"]:
        print(v["name"]); print("  전체", v["all"]); print("  앞  ", v["front"]); print("  뒤  ", v["back"]); print("  연도", v["years"])


if __name__ == "__main__":
    main()
