#!/usr/bin/env python3
"""전날 시장 폭(같은 시장에서 오른 종목 비율) 확인 — 퀀트 연구실 6회, 단기 시그널 쉬는 날 규칙(12/17 사용자 승인).

연구 결과(research/swing_market_regime.py): 전날 같은 시장에서 오른 종목이 40% 미만이었던 날의 단기 후보는
2024~2025 -0.49%, 2026 -1.08%로 두 기간 모두 전체(-0.38%, -0.63%)보다 나빴다. 60% 이상인 날은 두 기간 모두 나았다.
그래서 시장 폭 40% 미만인 시장의 새 단기 후보는 내지 않는다(보유 종목에는 적용하지 않음).

데이터: KRX 일별 시세(build.py 와 같은 캐시 ~/.cache/kr_quant). 아직 안 올라왔으면 네이버 시세(전 종목, 정규장 종가 기준)로 대신 센다.
사용: python3 kr_stock/quant/breadth.py [--day YYYYMMDD|today] [--json] [--save]
  --save: 결과를 breadth_log.json 에 남긴다(장 마감 뒤 기록 갱신 예약이 '--day today --save' 로 매일 저장, 아침에는 이 기록을 먼저 읽음).
  네이버 시세는 장 시작 전(PREOPEN)에는 등락률이 0으로 나오므로, 오늘 15:40 이후에 오늘을 셀 때만 쓴다.
  --day 를 빼면 오늘(한국시간) 이전 가장 최근 거래일. 출력: 시장별 오른 종목 비율과 쉬는 날 여부.
"""
import json, os, sys, urllib.request
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
CACHE = os.path.expanduser("~/.cache/kr_quant")
REST_BELOW = 40.0
KST = timezone(timedelta(hours=9))


def holidays():
    try:
        h = json.load(open(os.path.join(HERE, "..", "holidays.json")))
        h = h.get("holidays", h) if isinstance(h, dict) else h
        return {str(x).replace("-", "")[:8] for x in h}
    except Exception:
        return set()


def prev_trading_day(today=None):
    d = (today or datetime.now(KST)).date()
    hs = holidays()
    for _ in range(15):
        d -= timedelta(days=1)
        s = d.strftime("%Y%m%d")
        if d.weekday() < 5 and s not in hs:
            return s
    return None


def from_krx(day):
    p = os.path.join(CACHE, day + ".json")
    if not os.path.exists(p) or os.path.getsize(p) < 1000:
        if os.path.exists(p):
            os.remove(p)
        if not os.environ.get("KRX_API_KEY"):
            return None
        try:
            os.makedirs(CACHE, exist_ok=True)
            argv, sys.argv = sys.argv, ["build"]
            import build
            sys.argv = argv
            build.download(day)
        except Exception:
            return None
        if not os.path.exists(p) or os.path.getsize(p) < 1000:
            if os.path.exists(p):
                os.remove(p)
            return None
    rows = json.load(open(p))
    out = {}
    for r in rows:
        try:
            fl = float(str(r[8]).replace(",", ""))
        except ValueError:
            continue
        m = out.setdefault(r[1], [0, 0])
        m[0] += fl > 0
        m[1] += 1
    return out


def from_naver():
    """네이버 시세로 센다. 정규장 시작 전에는 전날 정규장 등락률이 나온다."""
    lst = json.load(open(os.path.join(HERE, "..", "stocks.json")))["list"]
    mk = {c: m for c, _, m in lst}
    codes = list(mk)
    out = {}
    for i in range(0, len(codes), 80):
        url = "https://polling.finance.naver.com/api/realtime/domestic/stock/" + ",".join(codes[i:i + 80])
        try:
            data = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20))
        except Exception:
            continue
        for x in data.get("datas", []):
            if x.get("marketStatus") == "PREOPEN":
                continue
            try:
                fl = float(str(x.get("fluctuationsRatioRaw", x.get("fluctuationsRatio"))).replace(",", ""))
            except (TypeError, ValueError):
                continue
            m = out.setdefault(mk.get(x.get("itemCode"), "?"), [0, 0])
            m[0] += fl > 0
            m[1] += 1
    out.pop("?", None)
    return out if sum(v[1] for v in out.values()) > 500 and sum(v[0] for v in out.values()) > 0 else None


LOG = os.path.join(HERE, "breadth_log.json")


def load_log():
    try:
        return json.load(open(LOG))
    except Exception:
        return {}


def breadth(day=None, naver_ok=None):
    """naver_ok: 네이버 시세가 그 날의 정규장 결과인지. 기본은 '오늘 장 마감(15:40) 뒤 오늘을 셀 때'만 참."""
    now = datetime.now(KST)
    today = now.strftime("%Y%m%d")
    day = day or prev_trading_day()
    if naver_ok is None:
        naver_ok = day == today and now.strftime("%H%M") >= "1540"
    log = load_log()
    if day in log:
        return log[day]
    cnt, src = from_krx(day), "KRX"
    if not cnt and naver_ok:
        cnt, src = from_naver(), "네이버"
    if not cnt:
        return {"day": day, "source": None, "error": "시장 폭을 확인하지 못했습니다"}
    res = {"day": day, "source": src}
    for m, name in (("K", "코스피"), ("Q", "코스닥")):
        if m in cnt and cnt[m][1]:
            pct = round(cnt[m][0] / cnt[m][1] * 100, 1)
            res[m] = {"name": name, "up": cnt[m][0], "total": cnt[m][1], "pct": pct, "rest": pct < REST_BELOW}
    return res


def save(res):
    if res.get("source") and "K" in res:
        log = load_log()
        log[res["day"]] = res
        log = dict(sorted(log.items())[-60:])
        json.dump(log, open(LOG, "w"), ensure_ascii=False, indent=1)


def main():
    day = sys.argv[sys.argv.index("--day") + 1] if "--day" in sys.argv else None
    if day == "today":
        day = datetime.now(KST).strftime("%Y%m%d")
    r = breadth(day)
    if "--save" in sys.argv:
        save(r)
    if "--json" in sys.argv:
        print(json.dumps(r, ensure_ascii=False))
        return
    if r.get("error"):
        print(r["error"])
        sys.exit(3)
    for m in ("K", "Q"):
        if m in r:
            x = r[m]
            print(f"{r['day']} {x['name']} 오른 종목 {x['up']}/{x['total']} = {x['pct']}% → "
                  + ("새 단기 후보 쉬기(40% 미만)" if x["rest"] else "정상"))


if __name__ == "__main__":
    main()
