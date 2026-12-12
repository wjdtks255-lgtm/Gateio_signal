#!/usr/bin/env python3
"""퀀트 연구실 4회(2): 단기 시그널의 진입 방식과 셋업 비교.

swing_exit_grid.py 에서 '강하게 오른 종목을 다음 날 시가에 사기'는 청산 규칙과 상관없이 평균 마이너스였다.
여기서는 (1) 다음 날 바로 사지 않고 전날 종가보다 k% 낮은 지정가로 기다렸다 사는 눌림목 진입,
(2) 다른 셋업(20일 신고가 돌파, 20일선 위 3일 연속 하락 뒤 반등 대기, 과매도 반등)을 같은 청산 규칙으로 비교한다.
청산: 진입가 기준 손절 -5% · 목표 2R(+10%) · 10거래일(일봉, 같은 날 둘 다 닿으면 손절). 비용 왕복 0.23%.
최근 6개월(2026-06-11~)을 뒤 기간으로 따로 확인한다.
사용: python3 kr_stock/quant/research/swing_entry_setup.py [--cache DIR]
"""
import json, os, statistics as S, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, simulate, stat, SPLIT

STOP, TR, HOLD = 5, 2, 10


def fill(bars, prev_close, k, wait=1):
    """전날 종가 대비 k% 아래 지정가. wait 일 안에 닿으면 체결. (체결 인덱스, 가격) 또는 None."""
    lim = prev_close * (1 - k / 100)
    for i in range(min(wait, len(bars))):
        o, h, l, c = bars[i]
        if o <= lim:
            return i, o
        if l <= lim:
            return i, lim
    return None


def run(cands, k, wait):
    rs = []
    for d, bars, prev_close in cands:
        f = fill(bars, prev_close, k, wait) if k is not None else (0, bars[0][0])
        if not f:
            continue
        i, px = f
        rest = bars[i:]
        # 체결한 날의 고가는 체결 전에 나왔을 수 있어 목표 도달로 치지 않는다(그날 고가 = 체결가와 종가 중 큰 값).
        # 그날 저가가 손절가 아래면 손절로 본다(보수적).
        o, h, l, c = rest[0]
        rest = [(px, max(px, c), l, c)] + rest[1:]
        if len(rest) < 2:
            continue
        rs.append((d, simulate(rest, px, STOP, TR, HOLD)))
    return rs


def main():
    hist = load()
    setups = {"강하게 오른 종목(+3~15%, 거래대금 100억+)": [], "20일 신고가 돌파(거래대금 100억+)": [],
              "20일선 위 종목의 3일 연속 하락": [], "과매도(5일 -15% 이하) 반등 대기": []}
    for code, H in hist.items():
        for i in range(20, len(H) - 12):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            nxt = H[i + 1:i + 13]
            prev = c if True else None
            if any(abs(nxt[j][1] / (nxt[j - 1][1] if j else c) - 1) > 0.31 for j in range(len(nxt))):
                continue
            bars = [(b[2], b[3], b[4], b[1]) for b in nxt]
            closes = [x[1] for x in H[i - 20:i]]
            ma20 = (sum(closes[1:]) + c) / 20
            if 3 <= fl < 15 and val >= 1e10:
                setups["강하게 오른 종목(+3~15%, 거래대금 100억+)"].append((day, bars, c))
            if val >= 1e10 and c > max(closes) and fl > 0:
                setups["20일 신고가 돌파(거래대금 100억+)"].append((day, bars, c))
            if val >= 5e9 and c > ma20 and H[i][7] < 0 and H[i - 1][7] < 0 and H[i - 2][7] < 0:
                setups["20일선 위 종목의 3일 연속 하락"].append((day, bars, c))
            if val >= 5e9 and c / H[i - 5][1] - 1 <= -0.15:
                setups["과매도(5일 -15% 이하) 반등 대기"].append((day, bars, c))
    out = {}
    for name, cs in setups.items():
        cs.sort(key=lambda x: x[0])
        for k, wait in ((None, 1), (0, 1), (2, 1), (3, 2), (5, 3)):
            label = f"{name} · " + ("다음 날 시가 매수" if k is None else f"전날 종가 -{k}% 지정가 {wait}일 대기")
            rs = run(cs, k, wait)
            out[label] = {"cands": len(cs), "all": stat([r for _, r in rs]), "front": stat([r for d, r in rs if d < SPLIT]),
                          "back": stat([r for d, r in rs if d >= SPLIT])}
    f = lambda s: f"{s['n']}건 승률 {s.get('win')}% 평균 {s.get('avg')}% 중앙 {s.get('median')}%"
    for kx in sorted(out, key=lambda kx: -(out[kx]["all"].get("avg") or -9)):
        o = out[kx]
        print(f"{kx}: {f(o['all'])} | 앞 {o['front'].get('avg')}% ({o['front']['n']}) | 뒤 {o['back'].get('avg')}% ({o['back']['n']})")
    print(json.dumps({"split": SPLIT, "rule": "손절 -5% · 목표 2R · 10거래일", "results": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
