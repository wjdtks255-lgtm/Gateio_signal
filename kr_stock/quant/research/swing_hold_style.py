#!/usr/bin/env python3
"""퀀트 연구실 8회: 단기 후보를 '얼마나 오래, 언제 사서 언제 파느냐'만 바꿔 비교.

단기 후보(당일 +3~15% 상승 · 거래대금 100억 원 이상, 12/17 채택한 '전날 시장 폭 40% 미만 쉬기' 적용 전/후)를
같은 종목 묶음으로 두고 진입·청산 방식만 바꾼다.
- 지금 방식: 다음 날 시가 진입 · 손절 -5% · 목표 2R · 10거래일
- 종가 진입: 신호 당일 종가에 사서 (a) 다음 날 시가 (b) 다음 날 종가 (c) 3거래일 뒤 종가 (d) 지금 청산 규칙
- 하루 매매: 다음 날 시가에 사서 그날 종가에 정리
일봉만 쓰므로 같은 날 손절·목표를 모두 건드리면 손절. 수수료·세금 왕복 0.23%.
앞 기간 = 2024~2025, 뒤 기간 = 2026. 앞 기간에서 고른 방식을 뒤 기간에서 그대로 다시 확인한다.
사용: python3 kr_stock/quant/research/swing_hold_style.py [--cache DIR]
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, simulate, stat, COST

SPLIT = "20260101"


def breadth(hist):
    up, tot = {}, {}
    for H in hist.values():
        for day, c, o, h, l, v, val, fl, mkt in H:
            if v > 0:
                k = (day, mkt)
                tot[k] = tot.get(k, 0) + 1
                up[k] = up.get(k, 0) + (fl > 0)
    return {k: up[k] / tot[k] * 100 for k in tot if tot[k] >= 200}


def main():
    hist = load()
    br = breadth(hist)
    days = sorted({d for d, _ in br})
    prev = {days[i]: days[i - 1] for i in range(1, len(days))}
    cands = []
    for code, H in hist.items():
        for i in range(20, len(H) - 11):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            if day < "20240101" or not (3 <= fl < 15 and val >= 1e10):
                continue
            nxt = H[i + 1:i + 12]
            if any(abs(nxt[k][1] / (nxt[k - 1][1] if k else c) - 1) > 0.31 for k in range(len(nxt))):
                continue
            pb = br.get((prev.get(day), mkt))
            cands.append((day, c, [(b[2], b[3], b[4], b[1]) for b in nxt], pb))
    cands.sort(key=lambda x: x[0])

    def styles(c, bars):
        o1, h1, l1, c1 = bars[0]
        # 종가 진입 + 지금 청산 규칙: 진입 다음 날부터 손절·목표 판정(첫날 시가 갭도 반영)
        return {
            "지금 방식(다음 날 시가 · 손절5%·목표2R·10일)": simulate(bars, o1, 5, 2, 10),
            "다음 날 시가 사서 그날 종가 정리": (c1 / o1 - 1) * 100 - COST,
            "당일 종가 사서 다음 날 시가 정리": (o1 / c - 1) * 100 - COST,
            "당일 종가 사서 다음 날 종가 정리": (c1 / c - 1) * 100 - COST,
            "당일 종가 사서 3거래일 뒤 종가 정리": (bars[2][3] / c - 1) * 100 - COST,
            "당일 종가 사서 손절5%·목표2R·10일": simulate([(c, c, c, c)] + bars, c, 5, 2, 11),
        }

    res = {}
    for label, keep in (("전체 후보", lambda pb: True), ("전날 시장 폭 40% 이상만(지금 규칙)", lambda pb: pb is not None and pb >= 40)):
        acc = {}
        for d, c, bars, pb in cands:
            if not keep(pb):
                continue
            for k, r in styles(c, bars).items():
                acc.setdefault(k, []).append((d, r))
        res[label] = {k: {"all": stat([r for _, r in v]), "front": stat([r for d, r in v if d < SPLIT]),
                          "back": stat([r for d, r in v if d >= SPLIT])} for k, v in acc.items()}
        years = {}
        for k, v in acc.items():
            years[k] = {y: round(sum(r for d, r in v if d[:4] == y) / max(1, sum(1 for d, _ in v if d[:4] == y)), 3)
                        for y in ("2024", "2025", "2026")}
        res[label + " 연도별"] = years
    for label, block in res.items():
        print(f"\n[{label}]")
        for k, s in block.items():
            if "all" in s:
                a = s["all"]
                print(f"{k}: {a['n']}건 승률 {a['win']}% 평균 {a['avg']}% 중앙 {a['median']}% 낙폭 {a['mdd']} | 앞 {s['front']['avg']}% ({s['front']['n']}) | 뒤 {s['back']['avg']}% ({s['back']['n']})")
            else:
                print(k, s)
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_hold_style.json")
    json.dump({"split": SPLIT, "first": cands[0][0], "last": cands[-1][0], "result": res}, open(out, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
