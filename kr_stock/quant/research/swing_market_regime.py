#!/usr/bin/env python3
"""퀀트 연구실 6회: 단기 시그널을 시장 상태로 거르면 나아지나?

실전 단기 기록(12월 첫 2주)에서 진입한 4건 중 3건이 손절됐고, 그중 2건은 시장 급락일에 손절가를 깼다.
그래서 '종목 조건'이 아니라 '그날 시장 상태'로 진입을 거르는 규칙을 검증한다.

후보: 당일 +3~15% · 거래대금 100억 원 이상(4회·5회와 같은 후보군), 다음 날 시가 매수.
청산: 손절 -5% · 목표 2R(+10%) · 보유 10거래일(일봉, 같은 날 둘 다 닿으면 손절). 비용 왕복 0.23%.
시장 상태(시그널 당일 종가 기준, 종목이 속한 시장 지수):
  - 지수가 20일선 위/아래, 20일선이 올라가는 중인지
  - 시장 폭: 그날 오른 종목 비율(같은 시장, 캐시에서 계산)
  - 지수 당일 등락
보유 기한 5일 변형도 함께 본다. 앞 기간 2024~2025에서 고른 조건을 뒤 기간 2026에서 그대로 확인한다.
데이터: ~/.cache/kr_quant(KRX 일별 시세), Yahoo 차트(^KS11, ^KQ11 일봉).
사용: python3 kr_stock/quant/research/swing_market_regime.py [--cache DIR]
"""
import json, os, sys, urllib.request
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from swing_exit_grid import load, simulate, stat

SPLIT = "20260101"
STOP, TR = 5, 2
KST = timezone(timedelta(hours=9))


def index_series(sym):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1=1698796800&period2=1830000000&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    d = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
    out = {}
    for t, c in zip(d["timestamp"], d["indicators"]["quote"][0]["close"]):
        if c:
            out[datetime.fromtimestamp(t, KST).strftime("%Y%m%d")] = c
    return out


def regime(series):
    days = sorted(series)
    r = {}
    for i in range(25, len(days)):
        cs = [series[x] for x in days[i - 19:i + 1]]
        ma = sum(cs) / 20
        pma = sum(series[x] for x in days[i - 24:i - 4]) / 20
        r[days[i]] = {"above": series[days[i]] > ma, "rising": ma > pma,
                      "chg": (series[days[i]] / series[days[i - 1]] - 1) * 100}
    return r


def main():
    hist = load()
    idx = {"K": regime(index_series("%5EKS11")), "Q": regime(index_series("%5EKQ11"))}
    # 시장 폭: 날짜·시장별 오른 종목 비율
    up, tot = {}, {}
    for H in hist.values():
        for b in H:
            k = (b[0], b[8])
            tot[k] = tot.get(k, 0) + 1
            up[k] = up.get(k, 0) + (b[7] > 0)
    cands = []
    for code, H in hist.items():
        for i in range(20, len(H) - 11):
            day, c, o, h, l, v, val, fl, mkt = H[i]
            if not (3 <= fl < 15 and val >= 1e10) or day < "20240101":
                continue
            nxt = H[i + 1:i + 11]
            if any(abs(nxt[j][1] / (nxt[j - 1][1] if j else c) - 1) > 0.31 for j in range(len(nxt))):
                continue
            rg = idx.get(mkt, {}).get(day)
            if not rg:
                continue
            bars = [(b[2], b[3], b[4], b[1]) for b in nxt]
            br = up[(day, mkt)] / tot[(day, mkt)] * 100
            cands.append({"d": day, "m": mkt, "rg": rg, "br": br,
                          "r10": simulate(bars, bars[0][0], STOP, TR, 10),
                          "r5": simulate(bars, bars[0][0], STOP, TR, 5)})
    rules = {
        "전체 후보(지금 규칙과 같은 후보군)": lambda x: True,
        "지수 20일선 위": lambda x: x["rg"]["above"],
        "지수 20일선 아래": lambda x: not x["rg"]["above"],
        "지수 20일선 위 + 20일선 상승 중": lambda x: x["rg"]["above"] and x["rg"]["rising"],
        "지수 20일선 아래 + 20일선 하락 중": lambda x: not x["rg"]["above"] and not x["rg"]["rising"],
        "시장 폭 60% 이상(오른 종목이 많은 날)": lambda x: x["br"] >= 60,
        "시장 폭 40% 미만(혼자 오른 날)": lambda x: x["br"] < 40,
        "지수 당일 -1% 이하": lambda x: x["rg"]["chg"] <= -1,
        "지수 당일 +1% 이상": lambda x: x["rg"]["chg"] >= 1,
        "20일선 위 + 시장 폭 50% 이상": lambda x: x["rg"]["above"] and x["br"] >= 50,
        "20일선 아래 또는 시장 폭 40% 미만(쉬는 날)": lambda x: (not x["rg"]["above"]) or x["br"] < 40,
    }
    out = {}
    for name, f in rules.items():
        xs = [x for x in cands if f(x)]
        for hold in (10, 5):
            k = f"r{hold}"
            out[f"{name} · {hold}일"] = {"front": stat([x[k] for x in xs if x["d"] < SPLIT]),
                                         "back": stat([x[k] for x in xs if x["d"] >= SPLIT]),
                                         "all": stat([x[k] for x in xs])}
    fmt = lambda s: f"{s['n']}건 승률 {s.get('win')}% 평균 {s.get('avg')}% 중앙 {s.get('median')}% 낙폭 {s.get('mdd')}"
    for k, o in out.items():
        print(k)
        for p in ("all", "front", "back"):
            print("   ", p, fmt(o[p]))
    json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "swing_market_regime.json"), "w"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
