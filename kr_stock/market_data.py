#!/usr/bin/env python3
"""매매기록 페이지 '시장 한눈에' 띠용 지표를 모아 kr_stock/market.json 에 쓴다.

지표 6개: 코스피, 코스닥, 나스닥, 필라델피아 반도체지수, 원/달러 환율, 미국 10년 국채금리.
- 3개월 일봉 종가: Yahoo 차트 JSON
- 코스피·코스닥 현재값: 네이버 실시간 지수 (Yahoo 는 지연이 있음)
한 지표를 못 받아도 이전 파일의 값을 그대로 두고 나머지만 갱신한다.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "market.json")
UA = {"User-Agent": "Mozilla/5.0"}

# k, 이름, Yahoo 심볼, 단위, 소수 자리, 네이버 지수 코드
ITEMS = [
    ("kospi", "코스피", "^KS11", "", 2, "KOSPI"),
    ("kosdaq", "코스닥", "^KQ11", "", 2, "KOSDAQ"),
    ("nasdaq", "나스닥", "^IXIC", "", 2, None),
    ("sox", "美 반도체", "^SOX", "", 2, None),
    ("usdkrw", "원/달러", "KRW=X", "원", 2, None),
    ("us10y", "美 10년 금리", "^TNX", "%", 3, None),
]


def get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def num(s):
    return float(str(s).replace(",", ""))


def yahoo(sym):
    q = urllib.request.quote(sym, safe="")
    d = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{q}?range=3mo&interval=1d")["chart"]["result"][0]
    m, ts = d["meta"], d.get("timestamp") or []
    closes = d["indicators"]["quote"][0]["close"]
    off = timedelta(seconds=m.get("gmtoffset") or 0)
    hist = []
    for t, c in zip(ts, closes):
        if c is None:
            continue
        day = (datetime.fromtimestamp(t, timezone.utc) + off).strftime("%Y-%m-%d")
        if hist and hist[-1][0] == day:
            hist[-1][1] = c
        else:
            hist.append([day, c])
    price = m.get("regularMarketPrice")
    mt = m.get("regularMarketTime")
    mday = (datetime.fromtimestamp(mt, timezone.utc) + off).strftime("%Y-%m-%d") if mt else None
    if price is not None and mday:
        if hist and hist[-1][0] == mday:
            hist[-1][1] = price
        elif not hist or mday > hist[-1][0]:
            hist.append([mday, price])
    asof = datetime.fromtimestamp(mt, timezone.utc).astimezone(KST).strftime("%Y-%m-%d %H:%M") if mt else None
    return hist, asof


def naver_index():
    out = {}
    d = get("https://polling.finance.naver.com/api/realtime/domestic/index/KOSPI,KOSDAQ")
    for x in d.get("datas", []):
        try:
            v, chg = num(x["closePriceRaw"]), abs(num(x["compareToPreviousClosePriceRaw"]))
            if (x.get("compareToPreviousPrice") or {}).get("code") in ("4", "5"):   # 하한·하락
                chg = -chg
            out[x["itemCode"]] = {"v": v, "prev": v - chg, "day": x["localTradedAt"][:10],
                                  "at": x["localTradedAt"][:16].replace("T", " ")}
        except (KeyError, ValueError, TypeError):
            pass
    return out


def main():
    try:
        old = {i["k"]: i for i in json.load(open(OUT, encoding="utf-8")).get("items", [])}
    except Exception:
        old = {}
    now = datetime.now(KST)
    try:
        nv = naver_index()
    except Exception as e:
        print("naver index failed:", e, file=sys.stderr)
        nv = {}
    items, fails = [], []
    for k, name, sym, unit, dp, ncode in ITEMS:
        try:
            hist, asof = yahoo(sym)
            n = nv.get(ncode) if ncode else None
            if n:
                # 국내 지수는 네이버 실시간 값과 전일 대비로 맞춘다 (Yahoo 는 지연되고 날짜가 빠지기도 함)
                hist = [h for h in hist if h[0] < n["day"]] + [[n["day"], n["v"]]]
                asof = n["at"]
            if len(hist) < 2:
                raise ValueError("history too short")
            hist = [[d, round(c, dp)] for d, c in hist[-70:]]
            v, prev = hist[-1][1], (round(n["prev"], dp) if n else hist[-2][1])
            items.append({"k": k, "name": name, "unit": unit, "dp": dp, "v": v, "prev": prev,
                          "chg": round(v - prev, dp), "pct": round((v / prev - 1) * 100, 2) if prev else None,
                          "date": hist[-1][0], "asof": asof, "h": hist})
        except Exception as e:
            print(f"{k} failed:", e, file=sys.stderr)
            fails.append(k)
            if k in old:
                items.append(old[k])
    if not items:
        print("no data", file=sys.stderr)
        return 1
    data = {"updated": now.strftime("%Y-%m-%d %H:%M"), "items": items}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    print("market.json:", ", ".join(f"{i['k']} {i['v']} ({i['pct']:+.2f}%)" for i in items if i.get("pct") is not None),
          ("| failed: " + ",".join(fails)) if fails else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
