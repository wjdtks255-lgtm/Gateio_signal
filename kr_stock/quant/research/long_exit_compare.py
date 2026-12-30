#!/usr/bin/env python3
"""퀀트 연구실 17회: 중장기(60거래일) 청산 방법 비교.

16회에서 '120일 평균 상승 중 + 120일 최고가 10% 이내' 종목은 두 기간 플러스였지만(-10% 손절·+20% 목표),
이 손절·목표가 성적을 돕는지 깎는지는 재보지 않았다. 같은 진입(매월 첫 거래일 종가)에 청산만 바꿔 비교한다.
A -10% 손절·+20% 목표·60일(지금) / B 60거래일 그대로 보유 / C -10% 손절만(목표 없음) / D -15% 손절·+30% 목표.
같은 날 손절·목표를 모두 건드리면 손절. 수수료·세금 왕복 0.23%. 앞 2024-07~2025-12, 뒤 2026.
사용: python3 kr_stock/quant/research/long_exit_compare.py
"""
import json, os, sys, statistics as S
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST

SPLIT, HOLD = "20260101", 60
EXITS = {"A -10% 손절·+20% 목표": (0.10, 0.20), "B 60거래일 그대로 보유": (None, None),
         "C -10% 손절만": (0.10, None), "D -15% 손절·+30% 목표": (0.15, 0.30)}


def sim(bars, entry, sp, tp):
    stop = entry * (1 - sp) if sp else None
    tgt = entry * (1 + tp) if tp else None
    for o, h, l, c in bars[:HOLD]:
        if stop and o <= stop:
            return (o / entry - 1) * 100 - COST
        if tgt and o >= tgt:
            return (o / entry - 1) * 100 - COST
        if stop and l <= stop:
            return (stop / entry - 1) * 100 - COST
        if tgt and h >= tgt:
            return (tgt / entry - 1) * 100 - COST
    return (bars[HOLD - 1][3] / entry - 1) * 100 - COST


def mdd(rs):
    # 같은 달 진입 평균을 한 번의 '월 수익'으로 보고 누적했을 때 최대 낙폭(%p, 단순 합)
    cum = peak = dd = 0.0
    for r in rs:
        cum += r; peak = max(peak, cum); dd = min(dd, cum - peak)
    return round(dd, 2)


def main():
    hist = load()
    days = sorted({r[0] for H in hist.values() for r in H})
    firsts = set(d for i, d in enumerate(days) if (i == 0 or d[:6] != days[i - 1][:6]) and d >= "20240701")
    rows = []
    for code, H in hist.items():
        idx = {r[0]: i for i, r in enumerate(H)}
        for d in firsts:
            b = idx.get(d)
            if b is None or b < 140 or b + HOLD >= len(H):
                continue
            c = H[b][1]
            if c < 1000 or sum(x[6] for x in H[b - 19:b + 1]) / 20 < 3e9:
                continue
            ma = sum(x[1] for x in H[b - 119:b + 1]) / 120
            ma_prev = sum(x[1] for x in H[b - 139:b - 19]) / 120
            hi120 = max(x[3] for x in H[b - 119:b + 1])
            bars = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]
            if len(bars) < HOLD:
                continue
            sel = c > ma and ma > ma_prev and c >= hi120 * 0.9
            rows.append((d, sel, {k: sim(bars, c, *v) for k, v in EXITS.items()}))
    out = {"period": "2024-07 ~ 2026 (매월 첫 거래일 진입)", "cost": COST, "split": SPLIT, "results": {}, "years": {}, "mdd": {}}
    for grp, fn in (("전체", lambda s: True), ("120일 평균 상승 + 최고가 10% 이내", lambda s: s)):
        for k in EXITS:
            sel = [(d, r[k]) for d, s, r in rows if fn(s)]
            name = f"{grp} | {k}"
            out["results"][name] = {"all": stat([r for _, r in sel]), "front": stat([r for d, r in sel if d < SPLIT]),
                                    "back": stat([r for d, r in sel if d >= SPLIT])}
            out["years"][name] = {y: round(S.mean([r for d, r in sel if d[:4] == y]), 3) for y in ("2024", "2025", "2026") if any(d[:4] == y for d, _ in sel)}
            mon = {}
            for d, r in sel:
                mon.setdefault(d, []).append(r)
            out["mdd"][name] = mdd([S.mean(mon[d]) for d in sorted(mon)])
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "long_exit_compare.json"), "w"), ensure_ascii=False, indent=1)
    for k, v in out["results"].items():
        print(k, "| 앞", v["front"], "| 뒤", v["back"], "| 연", out["years"][k], "| MDD", out["mdd"][k])


if __name__ == "__main__":
    main()
