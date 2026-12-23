#!/usr/bin/env python3
"""퀀트 연구실 11회: 10회 채택 돌파 규칙(당일 시장 폭 40%↑ + 거래대금 2배↑)이 2024년에 왜 손실이었나.

거래를 몇 가지 기준으로 나눠 앞 기간(2024~2025)·뒤 기간(2026)·연도별 성적을 본다.
  - 시장: 코스피 / 코스닥
  - 회사 크기 대신 쓰는 값: 직전 20거래일 평균 거래대금(50~100억, 100~300억, 300억 이상)
  - 돌파 폭: 종가가 전고점보다 몇 % 위에서 끝났나(3% 미만 / 3~7% / 7% 이상)
  - 종목 추세: 돌파일 종가가 60거래일 평균 위인가
  - 시장 추세: 같은 시장의 최근 20거래일 평균 시장 폭이 50% 이상인가
수수료·세금 왕복 0.23%, 일봉만 쓰고 같은 날 손절·목표를 모두 건드리면 손절로 본다(swing_breakout_retest 와 같은 계산).
사용: python3 kr_stock/quant/research/swing_breakout_2024.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import pivots, sim_level, SPLIT, WAIT, HOLD
from swing_breakout_filters import breadth_map


def main():
    hist = load()
    br = breadth_map(hist)
    days = sorted({k[0] for k in br})
    br20 = {}
    for m in ("K", "Q"):
        xs = [(d, br.get((d, m))) for d in days]
        for i, (d, _) in enumerate(xs):
            w = [v for _, v in xs[max(0, i - 20):i] if v is not None]
            if len(w) >= 15:
                br20[(d, m)] = sum(w) / len(w)
    T = []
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
            if tb is None or tb < 40 or val / avg < 2:
                continue
            nxt = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]
            r = sim_level(nxt, c, P * 0.97, 2, HOLD)
            if r is None:
                continue
            ma60 = sum(x[1] for x in H[b - 59:b + 1]) / 60
            T.append({"day": day, "r": r, "mkt": mkt, "avg": avg / 1e8, "gap": (c / P - 1) * 100,
                      "up60": c > ma60, "mtrend": br20.get((day, mkt))})
    T.sort(key=lambda t: t["day"])

    def summ(name, f):
        xs = [t for t in T if f(t)]
        yrs = {}
        for t in xs:
            yrs.setdefault(t["day"][:4], []).append(t["r"])
        return {"name": name, "all": stat([t["r"] for t in xs]),
                "front": stat([t["r"] for t in xs if t["day"] < SPLIT]),
                "back": stat([t["r"] for t in xs if t["day"] >= SPLIT]),
                "years": {y: [len(v), round(sum(v) / len(v), 3)] for y, v in sorted(yrs.items())}}

    tests = [
        ("10회 규칙 전체", lambda t: True),
        ("코스피", lambda t: t["mkt"] == "K"),
        ("코스닥", lambda t: t["mkt"] == "Q"),
        ("평균 거래대금 50~100억", lambda t: t["avg"] < 100),
        ("평균 거래대금 100~300억", lambda t: 100 <= t["avg"] < 300),
        ("평균 거래대금 300억 이상", lambda t: t["avg"] >= 300),
        ("돌파 폭 3% 미만", lambda t: t["gap"] < 3),
        ("돌파 폭 3~7%", lambda t: 3 <= t["gap"] < 7),
        ("돌파 폭 7% 이상", lambda t: t["gap"] >= 7),
        ("돌파 폭 3% 이상", lambda t: t["gap"] >= 3),
        ("종목 60일 평균 위", lambda t: t["up60"]),
        ("종목 60일 평균 아래", lambda t: not t["up60"]),
        ("시장 20일 평균 폭 50% 이상", lambda t: t["mtrend"] is not None and t["mtrend"] >= 50),
        ("시장 20일 평균 폭 50% 미만", lambda t: t["mtrend"] is not None and t["mtrend"] < 50),
    ]
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "results": [summ(n, f) for n, f in tests]}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_breakout_2024.json"), "w"),
              ensure_ascii=False, indent=1)
    for v in out["results"]:
        print(v["name"], "| 전체", v["all"], "| 앞", v["front"], "| 뒤", v["back"], "| 연도", v["years"])


if __name__ == "__main__":
    main()
