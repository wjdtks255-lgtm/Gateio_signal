#!/usr/bin/env python3
"""퀀트 연구실 4회: 단기 시그널(10거래일 보유)의 손절 폭·목표가·보유 기한 검증.

지금 단기 시그널은 '강하게 오른 종목을 다음 날 진입 구간에서 사서 손절 -4~5%, 1차 목표 2R, 2차 목표 3R,
10거래일 보유' 구조다. 실제 선정(뉴스·수급)은 데이터로 재현할 수 없어서, 비슷한 후보군
(당일 +3~15% 상승 · 거래대금 100억 원 이상)을 다음 날 시가에 산 것으로 보고 청산 규칙만 바꿔 비교한다.

- 일봉만 쓰므로 같은 날 손절가와 목표가를 모두 건드리면 손절로 본다(보수적).
- 시가가 손절가 아래로 출발하면 시가에 손절, 목표가 위로 출발하면 시가에 익절.
- 수수료·세금 왕복 0.23% 반영. 2024년부터, 최근 6개월(2026-06-11~)은 뒤 기간으로 따로 확인.
데이터: kr_stock/quant/build.py 가 받아 둔 KRX 일별 전 종목 시세 캐시(~/.cache/kr_quant).
사용: python3 kr_stock/quant/research/swing_exit_grid.py [--cache DIR]
"""
import json, os, statistics as S, sys

COST = 0.23
SPLIT = "20260611"
CACHE = sys.argv[sys.argv.index("--cache") + 1] if "--cache" in sys.argv else os.path.expanduser("~/.cache/kr_quant")


def num(x):
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return 0.0


def load():
    files = sorted(f[:-5] for f in os.listdir(CACHE) if f.endswith(".json") and os.path.getsize(os.path.join(CACHE, f)) > 1000)
    hist = {}
    for day in files:
        for r in json.load(open(os.path.join(CACHE, day + ".json"))):
            c, o, h, l = num(r[2]), num(r[3]), num(r[4]), num(r[5])
            if c > 0 and o > 0:
                hist.setdefault(r[0], []).append((day, c, o, h, l, num(r[6]), num(r[7]), num(r[8]), r[1]))
    return hist


def simulate(bars, entry, stop_pct, tgt_r, hold, trail_be=False):
    """bars: 진입일부터의 (o,h,l,c). 반환: 비용 뺀 수익률 %."""
    stop = entry * (1 - stop_pct / 100)
    risk = entry - stop
    tgt = entry + risk * tgt_r if tgt_r else None
    for i, (o, h, l, c) in enumerate(bars[:hold]):
        if i > 0 and o <= stop:
            return (o / entry - 1) * 100 - COST
        if i > 0 and tgt and o >= tgt:
            return (o / entry - 1) * 100 - COST
        if l <= stop:
            return (stop / entry - 1) * 100 - COST
        if tgt and h >= tgt:
            return (tgt / entry - 1) * 100 - COST
        if trail_be and h >= entry + risk:   # 1R 오르면 손절을 본전으로
            stop = max(stop, entry)
    c = bars[min(hold, len(bars)) - 1][3]
    return (c / entry - 1) * 100 - COST


def stat(xs):
    if not xs:
        return {"n": 0}
    eq = peak = mdd = 0.0
    for x in xs:
        eq += x; peak = max(peak, eq); mdd = min(mdd, eq - peak)
    return {"n": len(xs), "win": round(sum(x > 0 for x in xs) / len(xs) * 100, 1), "avg": round(S.mean(xs), 3),
            "median": round(S.median(xs), 3), "mdd": round(mdd, 1)}


def main():
    hist = load()
    cands = []   # (day, bars from next day, features)
    for code, H in hist.items():
        for i in range(20, len(H) - 11):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            if not (3 <= fl < 15 and val >= 1e10):
                continue
            nxt = H[i + 1:i + 12]
            if any(abs(nxt[k][1] / (nxt[k - 1][1] if k else c) - 1) > 0.31 for k in range(len(nxt))):
                continue   # 액면분할·병합 등
            av = sum(x[5] for x in H[i - 20:i]) / 20
            ma20 = sum(x[1] for x in H[i - 19:i + 1]) / 20
            feat = {"chg": fl, "volx": v / av if av else 0, "near_high": c / h * 100, "above_ma20": c > ma20, "mkt": mkt}
            cands.append((day, [(b[2], b[3], b[4], b[1]) for b in nxt], feat))
    cands.sort(key=lambda x: x[0])
    print(f"후보 {len(cands):,}건 ({cands[0][0]} ~ {cands[-1][0]})")

    grid = {}
    for stop in (3, 4, 5, 7):
        for tr in (1, 1.5, 2, 3, None):
            for hold in (5, 10):
                grid[f"손절 -{stop}% · 목표 {str(tr) + 'R' if tr else '없음'} · {hold}일"] = (stop, tr, hold, False)
    grid["손절 -5% · 목표 2R · 10일 · 1R 오르면 본전 손절"] = (5, 2, 10, True)
    grid["손절 -5% · 목표 3R · 10일 · 1R 오르면 본전 손절"] = (5, 3, 10, True)
    out = {}
    for name, (sp, tr, hold, be) in grid.items():
        rs = [(d, simulate(b, b[0][0], sp, tr, hold, be)) for d, b, f in cands]
        out[name] = {"all": stat([r for _, r in rs]), "front": stat([r for d, r in rs if d < SPLIT]),
                     "back": stat([r for d, r in rs if d >= SPLIT])}
    # 지금 규칙에 가까운 청산(손절 -5%, 목표 2R, 10일)으로 선정 조건별 비교
    base = (5, 2, 10, False)
    sel = {
        "전체": lambda f: True,
        "고가 근처 마감(98% 이상)": lambda f: f["near_high"] >= 98,
        "고가 대비 밀린 마감(95% 미만)": lambda f: f["near_high"] < 95,
        "거래량 평소 3배 이상": lambda f: f["volx"] >= 3,
        "거래량 평소 2배 미만": lambda f: f["volx"] < 2,
        "20일선 위": lambda f: f["above_ma20"],
        "20일선 아래": lambda f: not f["above_ma20"],
        "상승 3~7%": lambda f: f["chg"] < 7,
        "상승 7~15%": lambda f: f["chg"] >= 7,
        "코스피": lambda f: f["mkt"] == "K",
        "코스닥": lambda f: f["mkt"] == "Q",
    }
    out_sel = {}
    for name, fn in sel.items():
        rs = [(d, simulate(b, b[0][0], *base)) for d, b, f in cands if fn(f)]
        out_sel[name] = {"all": stat([r for _, r in rs]), "front": stat([r for d, r in rs if d < SPLIT]),
                         "back": stat([r for d, r in rs if d >= SPLIT])}
    f = lambda s: f"{s['n']}건 승률 {s.get('win')}% 평균 {s.get('avg')}% 중앙 {s.get('median')}%"
    print("\n[청산 규칙]")
    for k in sorted(out, key=lambda k: -out[k]["all"]["avg"]):
        print(f"{k}: 전체 {f(out[k]['all'])} | 앞 {out[k]['front']['avg']}% | 뒤 {out[k]['back']['avg']}%")
    print("\n[선정 조건 · 손절 -5% 목표 2R 10일]")
    for k in sorted(out_sel, key=lambda k: -out_sel[k]["all"]["avg"]):
        print(f"{k}: 전체 {f(out_sel[k]['all'])} | 앞 {out_sel[k]['front']['avg']}% | 뒤 {out_sel[k]['back']['avg']}%")
    print(json.dumps({"n": len(cands), "split": SPLIT, "exit": out, "select": out_sel}, ensure_ascii=False))


if __name__ == "__main__":
    main()
