#!/usr/bin/env python3
"""매매기록 페이지 '시장 한눈에' 띠용 지표를 모아 kr_stock/market.json 에 쓴다.

지표 6개: 코스피, 코스닥, 나스닥, 필라델피아 반도체지수, 원/달러 환율, 미국 10년 국채금리.
- 3개월 일봉 종가: Yahoo 차트 JSON
- 코스피·코스닥 현재값: 네이버 실시간 지수 (Yahoo 는 지연이 있음)
한 지표를 못 받아도 이전 파일의 값을 그대로 두고 나머지만 갱신한다.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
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


def stock_chart(code, market):
    """시그널 종목 일봉 OHLCV. 브라우저는 네이버·야후 직접 호출이 CORS·403으로 막혀
    페이지 차트는 이 서버 수집본(market.json charts)을 읽는다."""
    sfxs = [".KQ", ".KS"] if market == "KOSDAQ" else [".KS", ".KQ"]
    for sfx in sfxs:
        try:
            d = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}{sfx}?range=1y&interval=1d")
            res = d["chart"]["result"][0]
            q = res["indicators"]["quote"][0]
            off = timedelta(seconds=(res.get("meta") or {}).get("gmtoffset") or 32400)
            rows = []
            for i, t in enumerate(res.get("timestamp") or []):
                o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
                if None in (o, h, l, c):
                    continue
                day = (datetime.fromtimestamp(t, timezone.utc) + off).strftime("%Y-%m-%d")
                row = [day, round(o), round(h), round(l), round(c), int(q["volume"][i] or 0)]
                if rows and rows[-1][0] == day:
                    rows[-1] = row
                else:
                    rows.append(row)
            if len(rows) > 5:
                return rows[-160:]
        except Exception as e:
            print(f"chart {code}{sfx} failed:", e, file=sys.stderr)
    return None


def signal_charts(old_charts):
    try:
        sig = json.load(open(os.path.join(HERE, "signals.json"), encoding="utf-8"))
    except Exception:
        return old_charts
    codes = {}
    for k in ("active", "closed"):
        for s in sig.get(k, []):
            if s.get("code"):
                codes[s["code"]] = s.get("market") or ""
    # 리그 보유종목 차트용: 시가총액 순 stocks.json 상위 100종목도 함께 수집한다.
    # (삼성바이오로직스처럼 시그널에 없는 보유종목이 market.json에 없어 차트가 안 떴다)
    try:
        stocks = json.load(open(os.path.join(HERE, "stocks.json"), encoding="utf-8"))
        for x in (stocks.get("list") or [])[:100]:
            if x and x[0] and x[0] not in codes:
                codes[x[0]] = "KOSDAQ" if len(x) > 2 and x[2] == "Q" else "KOSPI"
    except Exception as e:
        print("stocks.json read failed:", e, file=sys.stderr)
    charts = {}
    for code, market in sorted(codes.items()):
        rows = stock_chart(code, market)
        if rows:
            charts[code] = rows
        elif code in old_charts:
            charts[code] = old_charts[code]
    return charts


CHARTS_DIR = os.path.join(HERE, "charts")


def all_chart_shards():
    """전 종목(코스피·코스닥) 일봉을 코드 앞 2자리 샤드 파일로 하루 1번 수집한다.
    리그 검색 종목 차트용. market.json에 다 넣으면 파일이 너무 커서 샤드로 나눈다.
    워크플로 시간 제한(5분) 안에 끝나도록 병렬 수집하고 시간 상한을 둔다."""
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    idx_path = os.path.join(CHARTS_DIR, "index.json")
    try:
        idx = json.load(open(idx_path, encoding="utf-8"))
        # 오늘 이미 수집했으면 건너뛴다. 단 장 마감(15:30) 뒤에는 종가 반영을 위해 한 번 더 수집한다.
        if idx.get("date") == today and not (now.hour >= 16 and str(idx.get("updated", ""))[11:13] < "16"):
            return
    except Exception:
        pass
    try:
        stocks = json.load(open(os.path.join(HERE, "stocks.json"), encoding="utf-8"))
        lst = [x for x in (stocks.get("list") or []) if x and x[0]]
    except Exception as e:
        print("stocks.json read failed:", e, file=sys.stderr)
        return
    os.makedirs(CHARTS_DIR, exist_ok=True)
    shards = {}
    for x in lst:
        shards.setdefault(x[0][:2], {})
    for pre in shards:
        try:
            shards[pre] = json.load(open(os.path.join(CHARTS_DIR, pre + ".json"), encoding="utf-8"))
        except Exception:
            shards[pre] = {}
    deadline = time.time() + 210
    done = 0

    def job(x):
        if time.time() > deadline:
            return x[0], None
        return x[0], stock_chart(x[0], "KOSDAQ" if len(x) > 2 and x[2] == "Q" else "KOSPI")

    with ThreadPoolExecutor(max_workers=24) as ex:
        for code, rows in ex.map(job, lst):
            if rows:
                shards[code[:2]][code] = rows
                done += 1
    for pre, data in shards.items():
        if data:
            with open(os.path.join(CHARTS_DIR, pre + ".json"), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                f.write("\n")
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump({"date": today, "updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
                   "collected": done, "total": len(lst)}, f, ensure_ascii=False)
        f.write("\n")
    print(f"chart shards: {done}/{len(lst)}")
    commit_shards()


def commit_shards():
    """워크플로 커밋 단계는 market.json만 담으므로, 샤드는 여기서 직접 커밋·푸시한다.
    market.json도 함께 담아 워크플로 단계가 중복 커밋하지 않게 한다."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    root = os.path.dirname(HERE)
    def git(*a):
        return subprocess.run(["git", "-C", root, *a], capture_output=True, text=True)
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("add", "kr_stock/charts", "kr_stock/market.json")
    if git("diff", "--cached", "--quiet").returncode == 0:
        return
    if git("commit", "-q", "-m", "Update KR chart shards [skip ci]").returncode != 0:
        print("chart shards commit failed", file=sys.stderr)
        return
    branch = os.environ.get("GITHUB_REF_NAME") or "HEAD"
    for attempt in range(4):
        if git("push", "origin", f"HEAD:{branch}").returncode == 0:
            print("chart shards pushed")
            return
        git("fetch", "origin", branch)
        if git("rebase", f"origin/{branch}").returncode != 0:
            git("rebase", "--abort")
            break
        time.sleep(5 * (attempt + 1))
    print("chart shards push failed", file=sys.stderr)



def main():
    try:
        old_data = json.load(open(OUT, encoding="utf-8"))
        old = {i["k"]: i for i in old_data.get("items", [])}
        old_charts = old_data.get("charts") or {}
    except Exception:
        old, old_charts = {}, {}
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
    data = {"updated": now.strftime("%Y-%m-%d %H:%M"), "items": items,
            "charts": signal_charts(old_charts)}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        f.write("\n")
    try:
        all_chart_shards()
    except Exception as e:
        print("chart shards failed:", e, file=sys.stderr)
    print("market.json:", ", ".join(f"{i['k']} {i['v']} ({i['pct']:+.2f}%)" for i in items if i.get("pct") is not None),
          ("| failed: " + ",".join(fails)) if fails else "")
    return 0


if __name__ == "__main__":
    sys.exit(main())
