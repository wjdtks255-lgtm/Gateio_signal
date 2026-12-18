#!/usr/bin/env python3
"""퀀트 연구실 7회: 종가 베팅도 시장 폭(오른 종목 비율)에 따라 쉬어야 하나?

6회에서 단기 시그널은 '전날 오른 종목이 40% 미만인 시장'에서 새 후보를 쉬기로 했다.
같은 잣대를 종가 베팅(채택 규칙: 3~15% 상승 + 고가의 98% 이상 마감 + 거래량 평소 3배 이상 + 거래대금 100억 원 이상,
다음 날 시가 정리) 거래에 대 본다.

- 당일 시장 폭: 시그널 당일 같은 시장(코스피 K / 코스닥 Q)에서 오른 종목 비율. 15:07 에 네이버 시세로 거의 같은 값을 셀 수 있다.
- 전날 시장 폭: 시그널 전 거래일 같은 시장의 오른 종목 비율(단기 규칙과 같은 기준).
- 종목 쏠림: 당일 시장 폭이 낮은데 혼자 오른 종목인지(당일 폭 < 40%).
시장 폭은 build.py 가 받아 둔 KRX 일별 전 종목 캐시(~/.cache/kr_quant)로 센다(등락률 > 0 인 종목 수 / 거래된 종목 수).
수익률은 trades.csv.gz 의 ret_open(다음 날 시가 정리, 왕복 0.23% 뺀 값).
과최적화를 막기 위해 최근 6개월(뒤 기간)을 따로 떼어 같은 결론이 유지되는지 본다.
사용: python3 kr_stock/quant/research/closing_bet_breadth.py  (결과 JSON 을 마지막 줄에 출력, 같은 이름 .json 으로도 저장)
"""
import csv, glob, gzip, json, os, statistics as S

HERE = os.path.dirname(os.path.abspath(__file__))
TRADES = os.path.join(HERE, "..", "trades.csv.gz")
CACHE = os.path.expanduser("~/.cache/kr_quant")
SPLIT = "20260618"   # 이 날부터 뒤 기간(최근 6개월)


def breadth_table():
    out = {}
    for f in sorted(glob.glob(os.path.join(CACHE, "20*.json"))):
        if os.path.getsize(f) < 100:
            continue
        day = os.path.basename(f)[:8]
        try:
            d = json.load(open(f))
        except Exception:
            continue
        rows = d if isinstance(d, list) else d.get("rows", [])
        cnt = {"K": [0, 0], "Q": [0, 0]}
        for r in rows:
            m = r[1]
            if m not in cnt:
                continue
            try:
                vol, chg = float(r[6]), float(r[8])
            except Exception:
                continue
            if vol <= 0:
                continue
            cnt[m][1] += 1
            cnt[m][0] += chg > 0
        out[day] = {m: (c[0] / c[1] * 100 if c[1] else None) for m, c in cnt.items()}
    return out


def stat(xs):
    if not xs:
        return {"n": 0}
    eq = peak = mdd = 0.0
    for x in xs:
        eq += x; peak = max(peak, eq); mdd = min(mdd, eq - peak)
    return {"n": len(xs), "win": round(sum(x > 0 for x in xs) / len(xs) * 100, 1), "avg": round(S.mean(xs), 3),
            "median": round(S.median(xs), 3), "mdd": round(mdd, 1)}


def bucket(b):
    return "40% 미만" if b < 40 else "40~60%" if b < 60 else "60% 이상"


def main():
    bt = breadth_table()
    days = sorted(bt)
    prev = {days[i]: days[i - 1] for i in range(1, len(days))}
    rows = [r for r in csv.DictReader(gzip.open(TRADES, "rt"))
            if float(r["close_vs_high"]) >= 98 and float(r["volx"]) >= 3]
    groups = {}

    def add(name, r):
        groups.setdefault(name, []).append(r)

    miss = 0
    for r in rows:
        d, m = r["date"], r["mkt"]
        r["ret"] = float(r["ret_open"])
        add("전체", r)
        b = (bt.get(d) or {}).get(m)
        p = (bt.get(prev.get(d)) or {}).get(m) if d in prev else None
        if b is None:
            miss += 1
            continue
        add("당일 시장 폭 " + bucket(b), r)
        if p is not None:
            add("전날 시장 폭 " + bucket(p), r)
            if p < 40 and b < 40:
                add("전날·당일 모두 40% 미만", r)
            if p < 40 <= b:
                add("전날 40% 미만 → 당일 회복", r)
    out = {}
    for name, rs in groups.items():
        out[name] = {"all": stat([r["ret"] for r in rs]),
                     "front": stat([r["ret"] for r in rs if r["date"] < SPLIT]),
                     "back": stat([r["ret"] for r in rs if r["date"] >= SPLIT])}
    period = [min(r["date"] for r in rows), max(r["date"] for r in rows)]
    f = lambda s: f"{s['n']}건 승률 {s.get('win', '-')}% 평균 {s.get('avg', '-')}% 중앙 {s.get('median', '-')}% 낙폭 {s.get('mdd', '-')}%"
    for name in sorted(out, key=lambda k: -out[k]["all"]["n"]):
        o = out[name]
        print(f"{name}: 전체 {f(o['all'])} | 앞 {f(o['front'])} | 뒤 {f(o['back'])}")
    res = {"period": period, "split": SPLIT, "breadth_missing": miss, "groups": out}
    json.dump(res, open(os.path.join(HERE, "closing_bet_breadth.json"), "w"), ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()
