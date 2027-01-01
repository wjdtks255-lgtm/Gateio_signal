#!/usr/bin/env python3
"""퀀트 연구실 18회: 종가 베팅 — 휴장이 끼어 다음 거래일까지 오래 쉬는 날의 성적.

12/30(올해 마지막 거래일)에 종가 베팅 3종목을 냈고 1/4 시가에 정리한다. 다음 거래일까지 쉬는 날이 길수록
밤사이 소식이 더 쌓여 시가 결과가 달라질 수 있는데, 이를 따로 잰 적이 없다.
trades.csv.gz(종가 베팅 기준에 맞은 전 종목 사례: 다음 날 시가 정리 수익 ret_open)를 쓴다.
쉬는 기간 = 시그널 날과 다음 거래일 사이 달력 일수. 1일(평일 다음 날) / 3일(보통 주말) / 2일·4일 이상(공휴일·연휴 낀 경우).
지금 규칙: 상승률 3~15% · 고가의 98% 이상 · 거래량 3배 이상 · 거래대금 100억 이상. ret_open 은 이미 수수료·세금 왕복 0.23%를 뺀 값(평균 +0.38%로 확인).
앞 기간 2024~2025, 뒤 기간 2026.
사용: python3 kr_stock/quant/research/close_holiday_gap.py
"""
import csv, gzip, json, os, statistics as S
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "trades.csv.gz")
COST, SPLIT = 0.23, "20260101"


def d(s):
    return date(int(s[:4]), int(s[4:6]), int(s[6:]))


def stat(xs):
    if not xs:
        return {"n": 0}
    eq = pk = dd = 0.0
    for x in xs:
        eq += x; pk = max(pk, eq); dd = min(dd, eq - pk)
    return {"n": len(xs), "win": round(sum(x > 0 for x in xs) / len(xs) * 100, 1), "avg": round(S.mean(xs), 3),
            "median": round(S.median(xs), 3), "mdd": round(dd, 1)}


def main():
    rows = list(csv.DictReader(gzip.open(SRC, "rt")))
    days = sorted({r["date"] for r in rows})
    gap = {a: (d(b) - d(a)).days for a, b in zip(days, days[1:])}
    sel = [r for r in rows if r["date"] in gap and 3 <= float(r["chg"]) < 15 and float(r["close_vs_high"]) >= 98
           and float(r["volx"]) >= 3 and float(r["val_eok"]) >= 100]
    raw_check = S.mean(float(r["ret_open"]) for r in sel)
    groups = {"평일 다음 날(1일)": lambda g: g == 1, "3일(대부분 주말)": lambda g: g == 3,
              "공휴일 하루 낀 평일(2일)": lambda g: g == 2, "연휴·긴 휴장(4일 이상)": lambda g: g >= 4,
              "쉬는 날 낀 전체(2일 이상)": lambda g: g >= 2}
    out = {"period": "2024-01 ~ 2026-12", "cost": COST, "split": SPLIT, "mean_ret_open_raw": round(raw_check, 3),
           "results": {}, "days": {}}
    for name, fn in groups.items():
        xs = [(r["date"], float(r["ret_open"])) for r in sel if fn(gap[r["date"]])]
        out["results"][name] = {"all": stat([x for _, x in xs]), "front": stat([x for t, x in xs if t < SPLIT]),
                                "back": stat([x for t, x in xs if t >= SPLIT])}
        out["days"][name] = sorted({t for t, _ in xs if gap[t] >= 4})[:40] if "4일" in name else len({t for t, _ in xs})
    # 연휴 사례는 날짜별로도 남긴다(표본이 적어 하루 결과가 크게 좌우함)
    by = {}
    for r in sel:
        if gap[r["date"]] >= 4:
            by.setdefault(r["date"], []).append(float(r["ret_open"]))
    out["long_by_day"] = [{"date": t, "gap": gap[t], "n": len(v), "avg": round(S.mean(v), 2)} for t, v in sorted(by.items())]
    json.dump(out, open(os.path.join(HERE, "close_holiday_gap.json"), "w"), ensure_ascii=False, indent=1)
    print("raw mean", out["mean_ret_open_raw"])
    for k, v in out["results"].items():
        print(k, "| 전체", v["all"], "| 앞", v["front"].get("avg"), v["front"]["n"], "| 뒤", v["back"].get("avg"), v["back"]["n"])
    for x in out["long_by_day"]:
        print(x)


if __name__ == "__main__":
    main()
