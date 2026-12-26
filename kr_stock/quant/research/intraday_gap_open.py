#!/usr/bin/env python3
"""퀀트 연구실 14회: 장중 시그널 근사 — 갭 상승 출발 종목을 시가에 사면 그날 안에 이익이 나나.

장중 시그널은 아직 규칙이 없다(로드맵: 미검증). 일봉만 있으므로 '아침 시가에 이미 전날보다 크게 올라 출발한 종목을
시가에 사는 경우'로 근사한다. 시가 갭 1~3%, 3~6%, 6~10% 로 나누고
  (가) 그날 종가 정리, (나) 그날 시가 -3% 손절(장중 저가가 닿으면 손절로 봄) + 종가 정리, (다) 다음 날 시가 정리
를 비교한다. 대상: 종가 1,000원 이상, 직전 20거래일 평균 거래대금 50억 원 이상, 전날 등락 ±29% 이내.
추가로 전날 같은 시장에서 오른 종목 비율(시장 폭) 50% 이상인 날만 보는 경우도 확인한다.
수수료·세금 왕복 0.23%. 앞 기간 2024~2025, 뒤 기간 2026.
사용: python3 kr_stock/quant/research/intraday_gap_open.py
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, COST
from swing_breakout_retest import SPLIT
from swing_breakout_filters import breadth_map


def main():
    hist = load()
    br = breadth_map(hist)
    days = sorted({k[0] for k in br})
    prev = {d: days[i - 1] for i, d in enumerate(days) if i}
    R = {}
    for code, H in hist.items():
        for i in range(21, len(H) - 1):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            pc = H[i - 1][1]
            if day < "20240101" or pc < 1000 or abs(H[i - 1][1] / H[i - 2][1] - 1) > 0.29:
                continue
            if sum(x[6] for x in H[i - 20:i]) / 20 < 5e9:
                continue
            g = (o / pc - 1) * 100
            if g < 1 or g >= 10 or c / pc - 1 > 0.31:
                continue
            bin_ = "1~3%" if g < 3 else "3~6%" if g < 6 else "6~10%"
            stop = o * 0.97
            a = (c / o - 1) * 100 - COST
            b = (stop / o - 1) * 100 - COST if l <= stop else a
            nx = (H[i + 1][2] / o - 1) * 100 - COST
            pb = br.get((prev.get(day), mkt))
            for key in (bin_, bin_ + " · 전날 시장 폭 50%↑" if pb is not None and pb >= 50 else None):
                if key:
                    R.setdefault(key, []).append((day, a, b, nx))
    out = []
    for k in sorted(R):
        xs = sorted(R[k])
        for j, lab in ((1, "그날 종가"), (2, "시가 -3% 손절 + 종가"), (3, "다음 날 시가")):
            rs = [(x[0], x[j]) for x in xs]
            out.append({"name": f"시가 갭 {k} · {lab} 정리", "all": stat([r for _, r in rs]),
                        "front": stat([r for d, r in rs if d < SPLIT]), "back": stat([r for d, r in rs if d >= SPLIT])})
    json.dump({"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "results": out},
              open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "intraday_gap_open.json"), "w"),
              ensure_ascii=False, indent=1)
    for v in out:
        print(v["name"], "| 앞", v["front"], "| 뒤", v["back"])


if __name__ == "__main__":
    main()
