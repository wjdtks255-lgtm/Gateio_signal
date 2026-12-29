#!/usr/bin/env python3
"""퀀트 연구실 16회: 중장기(60거래일) 규칙의 첫 백테스트 — 주가 추세 조건만으로 시작한다.

중장기 방식은 아직 한 번도 검증하지 않았다. 실적(DART) 조건을 붙이기 전에, 지금 중장기 후보 기준 중
시세만으로 잴 수 있는 '주가가 120일 평균 위(장기 추세 상승)'가 그 자체로 도움이 되는지 먼저 본다.
매월 첫 거래일 종가에 산다. 거래가 충분한 종목만(최근 20거래일 평균 거래대금 30억원 이상, 종가 1,000원 이상).
청산: 진입가 -10% 손절 · +20% 목표(손실 폭 2배) · 최대 60거래일 뒤 종가. 같은 날 손절·목표를 모두 건드리면 손절.
수수료·세금 왕복 0.23%. 앞 기간 = 2024-07~2025-12 진입(120일 평균을 만들려면 2024년 상반기가 필요),
뒤 기간 = 2026년 진입(60거래일이 다 지나지 않은 거래는 뺀다).
비교: 전체 / 120일 평균 위 / 120일 평균 위 + 120일 평균이 한 달 전보다 높음 / 위 조건 + 120일 최고가에서 10% 이내 /
반대로 120일 평균 아래. 또 같은 달 전체 평균을 뺀 '초과 수익'도 본다(시장 탓을 빼기 위해).
사용: python3 kr_stock/quant/research/long_trend_baseline.py
"""
import json, os, sys, statistics as S
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST

SPLIT = "20260101"
HOLD, STOP, TGT = 60, 0.10, 0.20


def sim(bars, entry):
    stop, tgt = entry * (1 - STOP), entry * (1 + TGT)
    for o, h, l, c in bars[:HOLD]:
        if o <= stop or o >= tgt:
            return (o / entry - 1) * 100 - COST
        if l <= stop:
            return (stop / entry - 1) * 100 - COST
        if h >= tgt:
            return (tgt / entry - 1) * 100 - COST
    return (bars[HOLD - 1][3] / entry - 1) * 100 - COST


def main():
    hist = load()
    days = sorted({r[0] for H in hist.values() for r in H})
    firsts = [d for i, d in enumerate(days) if i == 0 or d[:6] != days[i - 1][:6]]
    firsts = set(d for d in firsts if d >= "20240701")
    rows = []  # (day, ret, flags)
    for code, H in hist.items():
        idx = {r[0]: i for i, r in enumerate(H)}
        for d in firsts:
            b = idx.get(d)
            if b is None or b < 140 or b + HOLD >= len(H):
                continue
            c = H[b][1]
            if c < 1000:
                continue
            if sum(x[6] for x in H[b - 19:b + 1]) / 20 < 3e9:
                continue
            ma = sum(x[1] for x in H[b - 119:b + 1]) / 120
            ma_prev = sum(x[1] for x in H[b - 139:b - 19]) / 120
            hi120 = max(x[3] for x in H[b - 119:b + 1])
            bars = [(x[2], x[3], x[4], x[1]) for x in H[b + 1:b + 1 + HOLD]]
            if len(bars) < HOLD:
                continue
            rows.append((d, sim(bars, c), {"above": c > ma, "rising": ma > ma_prev, "nearhi": c >= hi120 * 0.9}))
    mon = {}
    for d, r, f in rows:
        mon.setdefault(d, []).append(r)
    mavg = {d: S.mean(v) for d, v in mon.items()}
    groups = {
        "전체": lambda f: True,
        "120일 평균 위": lambda f: f["above"],
        "120일 평균 위 + 평균 상승 중": lambda f: f["above"] and f["rising"],
        "위 + 120일 최고가 10% 이내": lambda f: f["above"] and f["rising"] and f["nearhi"],
        "120일 평균 아래": lambda f: not f["above"],
    }
    out = {"period": "2024-07 ~ 2026-12 (매월 첫 거래일 진입)", "cost": COST, "split": SPLIT,
           "exit": "-10% 손절 · +20% 목표 · 최대 60거래일", "results": {}, "years": {}}
    for name, fn in groups.items():
        sel = [(d, r) for d, r, f in rows if fn(f)]
        ex = [(d, r - mavg[d]) for d, r in sel]
        out["results"][name] = {
            "all": stat([r for _, r in sel]),
            "front": stat([r for d, r in sel if d < SPLIT]),
            "back": stat([r for d, r in sel if d >= SPLIT]),
            "excess_front": round(S.mean([x for d, x in ex if d < SPLIT]), 3),
            "excess_back": round(S.mean([x for d, x in ex if d >= SPLIT]), 3),
        }
        out["years"][name] = {y: round(S.mean([r for d, r in sel if d[:4] == y]), 3) for y in ("2024", "2025", "2026") if any(d[:4] == y for d, _ in sel)}
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "long_trend_baseline.json"), "w"), ensure_ascii=False, indent=1)
    for k, v in out["results"].items():
        print(k, "| 앞", v["front"], "| 뒤", v["back"], "| 초과 앞", v["excess_front"], "뒤", v["excess_back"])
    print(out["years"])


if __name__ == "__main__":
    main()
