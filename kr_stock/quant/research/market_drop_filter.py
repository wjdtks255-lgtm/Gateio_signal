#!/usr/bin/env python3
"""퀀트 연구실 3회: 시장이 크게 빠진 날에도 종가 베팅을 해도 되나?

채택 규칙(고가의 98% 이상 마감 + 거래량 평소 3배 이상 + 3~15% 상승 + 거래대금 100억 원 이상,
다음 날 시가 정리) 거래(kr_stock/quant/trades.csv.gz)를 시그널 당일 시장 상황별로 나눠 본다.

- 당일 지수 등락: 종목이 속한 시장(코스피 K → ^KS11, 코스닥 Q → ^KQ11)의 당일 등락률
- 지수 20일 평균선 위/아래 (당일 종가 기준)
- 전날 밤 미국 S&P500·필라델피아 반도체 지수 등락 (한국 장 시작 전에 이미 알 수 있는 값)
지수 일별 데이터는 query1.finance.yahoo.com 에서 받는다. 수익률은 trades.csv.gz 그대로(왕복 0.23% 뺀 값).
과최적화를 막기 위해 최근 6개월(뒤 기간)을 따로 떼어 같은 결론이 유지되는지 본다.
사용: python3 kr_stock/quant/research/market_drop_filter.py  (결과 JSON 을 마지막 줄에 출력)
"""
import csv, datetime as dt, gzip, json, os, statistics as S, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TRADES = os.path.join(HERE, "..", "trades.csv.gz")
SPLIT = "20260611"   # 이 날부터 뒤 기간(최근 6개월)


def yahoo(sym):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1=1696000000&period2={int(dt.datetime.now().timestamp())}&interval=1d"
    rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    r = json.load(urllib.request.urlopen(rq, timeout=30))["chart"]["result"][0]
    off = r["meta"]["gmtoffset"]
    out = {}
    for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]):
        if c:
            out[dt.datetime.utcfromtimestamp(t + off).strftime("%Y%m%d")] = c
    return out


def daily(series):
    days = sorted(series)
    chg, ma_ok = {}, {}
    for i in range(1, len(days)):
        d, p = days[i], series[days[i]]
        chg[d] = (p / series[days[i - 1]] - 1) * 100
        if i >= 20:
            ma_ok[d] = p >= sum(series[x] for x in days[i - 19:i + 1]) / 20
    return days, chg, ma_ok


def prev_us(us_days, us_chg, d):
    """한국 날짜 d 의 장 시작 전에 끝난 가장 최근 미국 거래일 등락률."""
    lo, hi = 0, len(us_days)
    while lo < hi:
        m = (lo + hi) // 2
        if us_days[m] < d:
            lo = m + 1
        else:
            hi = m
    return us_chg.get(us_days[lo - 1]) if lo else None


def stat(xs):
    if not xs:
        return {"n": 0}
    eq = peak = mdd = 0.0
    for x in xs:
        eq += x; peak = max(peak, eq); mdd = min(mdd, eq - peak)
    return {"n": len(xs), "win": round(sum(x > 0 for x in xs) / len(xs) * 100, 1), "avg": round(S.mean(xs), 3),
            "median": round(S.median(xs), 3), "mdd": round(mdd, 1)}


def main():
    ks, kq, sp, sox = (daily(yahoo(s)) for s in ("%5EKS11", "%5EKQ11", "%5EGSPC", "%5ESOX"))
    rows = [r for r in csv.DictReader(gzip.open(TRADES, "rt"))
            if float(r["close_vs_high"]) >= 98 and float(r["volx"]) >= 3]
    groups = {}

    def add(name, r):
        groups.setdefault(name, []).append(r)

    for r in rows:
        d = r["date"]
        idx = ks if r["mkt"] == "K" else kq
        c = idx[1].get(d)
        r["ret"] = float(r["ret_open"])
        add("전체", r)
        if c is not None:
            add("지수 -2% 이하" if c <= -2 else "지수 -2~-1%" if c <= -1 else "지수 -1~0%" if c <= 0 else "지수 0~+1%" if c <= 1 else "지수 +1% 초과", r)
            if c <= -1.5:
                add("지수 -1.5% 이하", r)
        ok = idx[2].get(d)
        if ok is not None:
            add("지수 20일선 위" if ok else "지수 20일선 아래", r)
        u = prev_us(sp[0], sp[1], d)
        if u is not None:
            add("전날 밤 S&P500 -1.5% 이하" if u <= -1.5 else "전날 밤 S&P500 -1.5% 초과", r)
        x = prev_us(sox[0], sox[1], d)
        if x is not None and x <= -3:
            add("전날 밤 반도체 지수 -3% 이하", r)
        if c is not None and c <= -1.5 and ok is False:
            add("지수 -1.5% 이하 + 20일선 아래", r)
    out = {}
    for name, rs in groups.items():
        rs.sort(key=lambda r: r["date"])
        out[name] = {"all": stat([r["ret"] for r in rs]),
                     "front": stat([r["ret"] for r in rs if r["date"] < SPLIT]),
                     "back": stat([r["ret"] for r in rs if r["date"] >= SPLIT])}
    period = [min(r["date"] for r in rows), max(r["date"] for r in rows)]
    for name in sorted(out, key=lambda k: -out[k]["all"]["n"]):
        o = out[name]
        f = lambda s: f"{s['n']}건 승률 {s.get('win', '-')}% 평균 {s.get('avg', '-')}% 중앙 {s.get('median', '-')}% 낙폭 {s.get('mdd', '-')}%"
        print(f"{name}: 전체 {f(o['all'])} | 앞 {f(o['front'])} | 뒤 {f(o['back'])}")
    print(json.dumps({"period": period, "split": SPLIT, "groups": out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
