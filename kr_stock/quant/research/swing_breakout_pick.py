#!/usr/bin/env python3
"""퀀트 연구실 19회: 단기 전고점 돌파 — 같은 날 후보가 5개를 넘을 때 어떤 5개를 고르나.

지금 실전: 규칙에 맞은 후보 중 오늘 거래대금이 큰 순서로 최대 5개만 시그널로 낸다(나머지는 이름만).
이 '거래대금 순' 고르기가 나은지 따로 잰 적이 없다. 또 한 날 후보가 많이 몰리는 날(같은 테마가 한꺼번에 뜨는 날)의
성적이 다른지도 본다(12/22 반도체 장비 4종목 동시 손절이 계기).
규칙(지금 실전 그대로): 저점 상승 중 전고점 P 를 종가로 처음 넘은 날 종가 매수, 당일 같은 시장 오른 종목 40% 이상,
거래대금 20일 평균 2배 이상, 종가가 P 보다 3% 이상 위. 손절 P×0.97, 목표 2R, 10거래일. 수수료·세금 왕복 0.23%.
비교하는 고르기(후보 6개 이상인 날에만 차이가 남):
  거래대금 큰 순(지금) / 거래대금 배수 큰 순 / 돌파 폭 작은 순(손절 가까움) / 등락률 작은 순 / 그날 후보 전부
앞 기간 2024~2025, 뒤 기간 2026.
사용: python3 kr_stock/quant/research/swing_breakout_pick.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import pivots, sim_level, SPLIT, WAIT, HOLD
from swing_breakout_filters import breadth_map

TOP = 5


def main():
    hist = load()
    br = breadth_map(hist)
    cands = []  # dict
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
            tb = br.get((day, mkt))
            gap = (c / P - 1) * 100
            vx = val / avg if avg else 0
            chg = (c / H[b - 1][1] - 1) * 100
            if tb is None or tb < 40 or vx < 2 or gap < 3 or chg >= 25:
                continue
            nxt = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]
            r = sim_level(nxt, c, P * 0.97, 2, HOLD)
            if r is None:
                continue
            cands.append({"day": day, "code": code, "ret": r, "val": val, "vx": vx, "gap": gap, "chg": chg})
    byday = {}
    for t in cands:
        byday.setdefault(t["day"], []).append(t)

    def pick(key, rev):
        out = []
        for d, xs in byday.items():
            out += sorted(xs, key=lambda t: t[key], reverse=rev)[:TOP]
        return out

    def summ(name, xs):
        return {"name": name, "all": stat([t["ret"] for t in xs]),
                "front": stat([t["ret"] for t in xs if t["day"] < SPLIT]),
                "back": stat([t["ret"] for t in xs if t["day"] >= SPLIT])}

    crowd = {d for d, xs in byday.items() if len(xs) > TOP}
    res = [summ("그날 후보 전부", cands),
           summ("거래대금 큰 순 5개(지금)", pick("val", True)),
           summ("거래대금 배수 큰 순 5개", pick("vx", True)),
           summ("돌파 폭 작은 순 5개", pick("gap", False)),
           summ("등락률 작은 순 5개", pick("chg", False))]
    # 후보가 몰린 날만 따로(고르기 차이가 실제로 나는 날)
    only = lambda xs: [t for t in xs if t["day"] in crowd]
    crowd_res = [summ("몰린 날: 후보 전부", only(cands)),
                 summ("몰린 날: 거래대금 큰 순 5개(지금)", only(pick("val", True))),
                 summ("몰린 날: 고르지 않고 남은 후보", [t for t in only(cands) if t not in only(pick("val", True))]),
                 summ("몰린 날: 거래대금 배수 큰 순 5개", only(pick("vx", True))),
                 summ("몰린 날: 돌파 폭 작은 순 5개", only(pick("gap", False))),
                 summ("몰린 날: 등락률 작은 순 5개", only(pick("chg", False)))]
    size = [summ("후보 1~2개인 날", [t for t in cands if len(byday[t["day"]]) <= 2]),
            summ("후보 3~5개인 날", [t for t in cands if 3 <= len(byday[t["day"]]) <= 5]),
            summ("후보 6개 이상인 날", [t for t in cands if len(byday[t["day"]]) >= 6])]
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "days": len(byday),
           "crowd_days": len(crowd), "results": res, "crowd": crowd_res, "size": size}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_pick.json"), "w"),
              ensure_ascii=False, indent=1)
    print("days", len(byday), "crowd days", len(crowd))
    for grp in (res, crowd_res, size):
        for v in grp:
            print(v["name"], "| 전체", v["all"], "| 앞", v["front"].get("avg"), v["front"]["n"], "| 뒤", v["back"].get("avg"), v["back"]["n"])
        print()


if __name__ == "__main__":
    main()
