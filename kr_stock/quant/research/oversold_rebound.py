#!/usr/bin/env python3
"""퀀트 연구실 4회(3): 과매도 반등 셋업 견고성 점검.

swing_entry_setup.py 에서 유일하게 앞·뒤 기간 모두 플러스였던 '5거래일 -15% 이하 급락 종목을
전날 종가 -5% 지정가로 3일 기다려 사기'를 하락 폭·지정가·시장·연도별로 다시 본다.
청산: 손절 -5% · 목표 +10%(2R) · 10거래일, 비용 왕복 0.23%.
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, stat, SPLIT
from swing_entry_setup import run


def main():
    hist = load()
    cs = {}
    for code, H in hist.items():
        for i in range(20, len(H) - 12):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            if val < 5e9:
                continue
            drop = c / H[i - 5][1] - 1
            if drop > -0.10:
                continue
            nxt = H[i + 1:i + 13]
            if any(abs(nxt[j][1] / (nxt[j - 1][1] if j else c) - 1) > 0.31 for j in range(len(nxt))):
                continue
            cs.setdefault("all", []).append((day, [(b[2], b[3], b[4], b[1]) for b in nxt], c, drop, mkt, val))
    base = sorted(cs["all"], key=lambda x: x[0])
    out = {}
    def go(name, rows, k=5, wait=3):
        rs = run([(d, b, c) for d, b, c, *_ in rows], k, wait)
        out[name] = {"all": stat([r for _, r in rs]), "front": stat([r for d, r in rs if d < SPLIT]), "back": stat([r for d, r in rs if d >= SPLIT]),
                     "years": {y: stat([r for d, r in rs if d.startswith(y)]).get("avg") for y in ("2024", "2025", "2026")}}
    for th in (-0.10, -0.15, -0.20, -0.25):
        go(f"5일 {int(th*100)}% 이하 · -5% 지정가 3일", [x for x in base if x[3] <= th])
    for k, w in ((3, 3), (5, 3), (7, 3), (5, 5)):
        go(f"5일 -15% 이하 · -{k}% 지정가 {w}일", [x for x in base if x[3] <= -0.15], k, w)
    go("5일 -15% 이하 · 코스피", [x for x in base if x[3] <= -0.15 and x[4] == "K"])
    go("5일 -15% 이하 · 코스닥", [x for x in base if x[3] <= -0.15 and x[4] == "Q"])
    go("5일 -15% 이하 · 거래대금 300억+", [x for x in base if x[3] <= -0.15 and x[5] >= 3e10])
    for kx, o in out.items():
        print(f"{kx}: {o['all']['n']}건 승률 {o['all'].get('win')}% 평균 {o['all'].get('avg')}% 낙폭 {o['all'].get('mdd')}% | 앞 {o['front'].get('avg')} 뒤 {o['back'].get('avg')} | 연도 {o['years']}")
    print(json.dumps({"split": SPLIT, "results": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
