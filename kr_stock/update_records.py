"""매매기록 페이지용 보조 데이터 갱신.

signals.json 에 다음을 채운다 (있는 값은 덮어쓰지 않음, 현재가·지수 현재값만 갱신):
- active 종목 last_price / last_check (네이버 시세)
- 지수 비교용: index_prev[오늘] = 전일 종가, index_last[오늘] = 현재(장 마감 후 실행 시 종가)
  종목별 bench_base(시그널 전일 지수 종가), bench_last(보유 중 현재 지수), bench_exit(청산일 지수)
- report_url: 발송 당시 원문 리포트의 커밋 고정 링크 (커밋된 리포트만)
- sector / sector_active_count: sector_map.json 업종 태그와 동시 보유(active) 같은 업종 수.
  기록 전용이며 실제 상한·차단에는 쓰지 않는다. 맵에 없으면 미분류.
- chase_entry / chase_shadow_*: 진입구간 상단 위 추격·갭 진입을 가상으로 기록해
  비추격 진입과 성적을 비교하는 기록 전용 섀도. 실제 진입·차단·종료 규칙은 바꾸지 않는다.
  추격 가상 청산은 같은 손절가·1차 목표가·보유 기한을 쓰고, 종료 100건부터 판정한다.
- entered: 진입 구간에 처음 닿은 시각 (시그널 시점 기준가가 구간 안이면 시그널 시각)
- 자동 종료 (closed 로 이동):
  - 진입 구간에 한 번도 닿지 않은 채 1차 목표가 이상으로 오르면 closed_noentry (미진입, 통계 제외)
  - 시그널 다음 거래일부터 HOLD_DAYS 거래일째 장 마감 뒤: 진입했으면 종가로 closed_expired,
    진입 못 했으면 closed_noentry
- 시그널 유형(type): swing 단기(기본, 10거래일), long 중장기(60거래일),
  close 종가 베팅(당일 16:30 이후 정규장 종가로 진입 판정, 다음 거래일 정규장 시가로 정리;
        2026-12-10 이전 시그널은 다음 거래일 10:00 이후 첫 실행 가격으로 정리)
- 휴장일(주말, holidays.json)에는 아무것도 바꾸지 않는다.

사용: python3 kr_stock/update_records.py   (점검 끝, 커밋 전에 실행)
      python3 kr_stock/update_records.py --is-open   (오늘 장이 열리면 종료 코드 0, 휴장이면 1)
"""
import json
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
P = ROOT / "signals.json"
REPO = "https://github.com/wjdtks255-lgtm/Gateio_signal/blob/"
KST = timezone(timedelta(hours=9))
NAVER = "https://polling.finance.naver.com/api/realtime/domestic/"
# 시그널 유형: swing(단기, 기본), close(종가 베팅), long(중장기)
HOLD = {"swing": 10, "close": 1, "long": 60}   # 보유 기한(시그널 다음 거래일부터 거래일 수)
HOLD_DAYS = HOLD["swing"]
CLOSE_AFTER = "15:40"   # 이 시각 이후 실행에서 기한 만료 처리(단기·중장기)
CLOSE_BET_FIX = "16:30" # 종가 베팅: 이 시각 이후 실행에서 당일 종가로 진입 여부 판정
                        # (16:30 전에는 네이버 현재가가 장 마감 뒤 NXT 가격을 보여 정규장 종가와 다를 수 있다)
CLOSE_BET_EXIT = "10:00"  # 종가 베팅(옛 규칙): 다음 거래일 이 시각 이후 첫 실행 가격으로 정리
CLOSE_OPEN_FROM = "2026-12-11"  # 이날 이후 시그널은 다음 거래일 정규장 시가로 정리 (백테스트 결과 반영)
CLOSE_OPEN_AT = "09:01"   # 정규장 시가가 정해진 뒤
REGULAR_END = "15:30"     # 이 시각 이후에는 네이버 closePrice 대신 KRX 정규장 종가(야후)를 쓴다
                          # (15:40 이후 네이버 closePrice 는 NXT 애프터마켓 가격이 된다)
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"


def kind_of(s):
    return s.get("type") if s.get("type") in HOLD else "swing"


def holidays():
    try:
        return json.loads((ROOT / "holidays.json").read_text(encoding="utf-8"))["holidays"]
    except Exception:  # noqa: BLE001
        return {}


def is_trading_day(day, hol):
    return day.weekday() < 5 and day.isoformat() not in hol


def trading_days_after(start, end, hol):
    """start(시그널일) 다음 날부터 end 까지의 거래일 수."""
    d, n = start + timedelta(days=1), 0
    while d <= end:
        n += is_trading_day(d, hol)
        d += timedelta(days=1)
    return n


def num(s):
    try:
        return float(str(s).replace(",", ""))
    except ValueError:   # 장 시작 전 시세는 시가 등이 '-' 로 온다
        return 0.0


def fetch(kind, codes):
    with urllib.request.urlopen(NAVER + f"{kind}/{','.join(codes)}", timeout=15) as r:
        return {x["itemCode"]: x for x in json.load(r)["datas"]}


def krx_closes(stocks, now):
    """KRX 정규장 종가 {code: 종가} (야후 일봉 중 오늘 KST 날짜 봉). 실패·미확정 종목은 빠진다."""
    out = {}
    end = now.replace(hour=15, minute=30, second=0, microsecond=0).timestamp()
    for s in stocks:
        code = s["code"]
        sfx = ".KQ" if market_of(s) == "KOSDAQ" else ".KS"
        try:
            req = urllib.request.Request(YAHOO + f"{code}{sfx}?range=5d&interval=1d",
                                         headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as r:
                res = json.load(r)["chart"]["result"][0]
            if (res["meta"].get("regularMarketTime") or 0) < end:   # 정규장 종가가 아직 반영 안 됨
                continue
            for ts, c in zip(res.get("timestamp") or [], res["indicators"]["quote"][0].get("close") or []):
                if c and datetime.fromtimestamp(ts, KST).date() == now.date():
                    out[code] = round(c)
        except Exception as e:  # noqa: BLE001
            print("yahoo close failed:", code, e)
    return out


def sector_map():
    try:
        return json.loads((ROOT / "sector_map.json").read_text(encoding="utf-8")).get("sectors", {})
    except Exception:  # noqa: BLE001
        return {}


def stamp_sectors(act, closed, now):
    """업종 태그와 동시 보유 업종 수 기록(기록 전용, 상한·차단 없음)."""
    smap = sector_map()
    for s in act + closed:
        s["sector"] = smap.get(str(s.get("code") or "")) or s.get("sector") or "미분류"
    counts = {}
    for s in act:
        counts[s["sector"]] = counts.get(s["sector"], 0) + 1
    for s in act:
        s["sector_active_count"] = counts[s["sector"]]
        s["sector_recorded_at"] = f"{now:%Y-%m-%d %H:%M}"


def update_chase_shadow(s, x, now, today, hhmm, n_days):
    """추격·갭 진입 기록 전용 섀도. 실제 entered/종료 판정에는 영향을 주지 않는다."""
    if s.get("chase_shadow_status") == "closed":
        return
    try:
        hi_e = float(s["entry"][1])
    except Exception:  # noqa: BLE001
        return
    cur = num(x["closePrice"])
    typ = kind_of(s)
    if not s.get("chase_shadow_entry_price"):
        ref = s.get("ref_price")
        if ref and float(ref) > hi_e:
            s["chase_shadow_entry_price"] = int(float(ref))
            s["chase_shadow_entered_at"] = f"{s.get('signal_date')} {s.get('signal_time') or ''}".strip()
            s["chase_shadow_basis"] = "signal_ref_above_zone"
        elif not s.get("entered") and cur > hi_e and (typ != "close" or (s.get("signal_date") == today and hhmm >= CLOSE_BET_FIX)):
            s["chase_shadow_entry_price"] = int(cur)
            s["chase_shadow_entered_at"] = f"{today} {hhmm}"
            s["chase_shadow_basis"] = "observed_above_zone"
        if s.get("chase_shadow_entry_price"):
            s["chase_entry"] = True
            s["chase_pct"] = round((s["chase_shadow_entry_price"] / hi_e - 1) * 100, 2)
            s["chase_shadow_status"] = "open"
    if s.get("entered") and not s.get("chase_shadow_entry_price"):
        s["chase_entry"] = False
        s["chase_pct"] = None
    if not s.get("chase_shadow_entry_price"):
        return
    entered_day = str(s.get("chase_shadow_entered_at") or "")[:10]
    lo = num(x.get("lowPrice") if x.get("lowPrice") not in (None, "", "-") else x["closePrice"])
    hi = num(x.get("highPrice") if x.get("highPrice") not in (None, "", "-") else x["closePrice"])
    # 진입 당일 고가·저가는 진입 전 움직임이 섞일 수 있어 현재가로만 청산을 본다.
    stop_hit = cur <= s["stop"] if entered_day == today else lo <= s["stop"]
    t1_hit = cur >= s["t1"] if entered_day == today else hi >= s["t1"]
    exit_price = exit_reason = None
    if stop_hit:
        exit_price, exit_reason = s["stop"], "추격 섀도 손절가 도달"
    elif t1_hit:
        exit_price, exit_reason = s["t1"], "추격 섀도 1차 목표가 도달"
    elif typ == "close" and n_days >= HOLD["close"] and hhmm >= CLOSE_OPEN_AT:
        op = num(x.get("openPriceRaw") or x.get("openPrice") or 0)
        if op > 0 and x.get("marketSessionType") != "preMarket":
            exit_price, exit_reason = int(op), "추격 섀도 다음 거래일 시가 정리"
    elif typ != "close" and n_days >= HOLD[typ] and hhmm >= CLOSE_AFTER:
        exit_price, exit_reason = int(cur), "추격 섀도 보유 기한 경과"
    if exit_price:
        s["chase_shadow_status"] = "closed"
        s["chase_shadow_exit_price"] = int(exit_price)
        s["chase_shadow_exit_reason"] = exit_reason
        s["chase_shadow_closed_at"] = f"{now:%Y-%m-%d %H:%M}"


def stamp_chase_classification(act, closed):
    """과거 기록은 확인 가능한 범위만 분류하고, 모르면 unknown 으로 남긴다."""
    for s in act + closed:
        if s.get("chase_shadow_entry_price"):
            s["chase_entry"] = True
            continue
        if "chase_entry" in s:
            continue
        try:
            hi_e = float(s["entry"][1])
        except Exception:  # noqa: BLE001
            continue
        ref = s.get("ref_price") or s.get("entry_price")
        if ref and float(ref) > hi_e:
            s["chase_entry"] = True
            s["chase_pct"] = round((float(ref) / hi_e - 1) * 100, 2)
            s.setdefault("chase_shadow_basis", "historical_ref_above_zone_outcome_unknown")
        elif s.get("entered"):
            s["chase_entry"] = False
            s["chase_pct"] = None


def market_of(s):
    return "KOSDAQ" if str(s.get("market", "")).upper().startswith("KOSDAQ") else "KOSPI"


def report_link(s):
    day = ROOT / "reports" / s["signal_date"]
    if not day.is_dir():
        return None
    hhmm = (s.get("signal_time") or "00:00").replace(":", "")
    for f in sorted(day.glob("*.md")):
        if f.name[:4] < hhmm or s["name"] not in f.read_text(encoding="utf-8"):
            continue
        rel = f.relative_to(ROOT.parent).as_posix()
        sha = subprocess.run(["git", "log", "--diff-filter=A", "--format=%H", "-1", "--", rel],
                             cwd=ROOT.parent, capture_output=True, text=True).stdout.strip()
        if sha:
            return REPO + sha + "/" + rel
    return None


def close(s, act, closed, status, price, reason, now):
    act.remove(s)
    s.update(status=status, exit_price=price, exit_reason=reason, closed_at=f"{now:%Y-%m-%d %H:%M}")
    s.setdefault("alerts", []).append(f"{status} {now:%Y-%m-%d %H:%M} {price or ''}".strip())
    closed.append(s)
    print("closed:", s["name"], status)


KINDS = {"briefing": "모닝 브리핑", "signal": "매수 후보", "intraday": "장중 점검",
         "alert": "장중 점검 · 알림", "closing": "종가 베팅", "long": "중장기 후보", "weekly": "주간 결산"}


def write_reports_index(limit=80):
    """매매기록 페이지의 '최근 리포트'용 목록 (최신순)."""
    items = []
    for f in sorted((ROOT / "reports").glob("*/*.md"), reverse=True):
        kind = f.stem.split("_", 1)[-1]
        if kind not in KINDS:
            continue
        items.append({"date": f.parent.name, "time": f.stem[:2] + ":" + f.stem[2:4], "kind": kind,
                      "label": KINDS[kind], "path": f.relative_to(ROOT.parent).as_posix()})
        if len(items) >= limit:
            break
    out = ROOT / "reports_index.json"
    text = json.dumps(items, ensure_ascii=False, indent=1) + "\n"
    if not out.exists() or out.read_text(encoding="utf-8") != text:
        out.write_text(text, encoding="utf-8")


def main():
    write_reports_index()
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    hol = holidays()
    if not is_trading_day(now.date(), hol):
        print(f"휴장일({hol.get(today, '주말')}): 갱신하지 않음")
        return
    d = json.loads(P.read_text(encoding="utf-8"))
    act, closed = d.get("active", []), d.get("closed", [])

    try:
        idx = fetch("index", ["KOSPI", "KOSDAQ"])
        for m, x in idx.items():
            cur = num(x["closePrice"])
            prev = round(cur - num(x["compareToPreviousClosePrice"]), 2)
            d.setdefault("index_prev", {}).setdefault(today, {})[m] = prev
            d.setdefault("index_last", {}).setdefault(today, {})[m] = cur
    except Exception as e:  # noqa: BLE001
        print("index fetch failed:", e)
        idx = {}

    px = {}
    if act:
        try:
            px = fetch("stock", [s["code"] for s in act])
            if now.strftime("%H:%M") >= REGULAR_END:
                # 장 마감 뒤에는 NXT 가격 대신 KRX 정규장 종가로 평가·판정 (야후 실패 시 네이버 값 유지)
                for code, c in krx_closes([s for s in act if s["code"] in px], now).items():
                    px[code]["closePrice"] = str(c)
            for s in act:
                x = px.get(s["code"])
                if x:
                    s["last_price"] = int(num(x["closePrice"]))
                    s["last_check"] = f"{now:%Y-%m-%d %H:%M} {x['closePrice']} ({x['fluctuationsRatio']}%)"
        except Exception as e:  # noqa: BLE001
            print("price fetch failed:", e)

    hhmm = now.strftime("%H:%M")
    for s in list(act):
        x = px.get(s["code"])
        if not x or s.get("status", "active") != "active":
            continue
        lo_e, hi_e = s["entry"]
        typ = kind_of(s)
        n = trading_days_after(datetime.strptime(s["signal_date"], "%Y-%m-%d").date(), now.date(), hol)
        update_chase_shadow(s, x, now, today, hhmm, n)
        if typ == "close":
            cur = num(x["closePrice"])
            if s["signal_date"] == today:
                # 진입 여부는 장 마감(종가 단일가) 뒤 종가로만 판정
                if hhmm >= CLOSE_BET_FIX and not s.get("entered"):
                    if cur > hi_e:
                        close(s, act, closed, "closed_noentry", None, "종가가 진입 구간 위에서 마감(미진입)", now)
                    elif cur < s["stop"]:
                        close(s, act, closed, "closed_void", None, "종가가 손절가 아래에서 마감(무효)", now)
                    else:
                        s["entered"] = f"{today} 15:30"
                        s["entry_price"] = int(cur)   # 종가 베팅은 당일 종가가 실제 진입가
                continue
            if not s.get("entered"):
                close(s, act, closed, "closed_noentry", None, "시그널 당일 종가로 진입하지 못함(미진입)", now)
            elif n >= HOLD["close"] and hhmm >= CLOSE_OPEN_AT and x.get("marketSessionType") != "preMarket" \
                    and 0 < num(x.get("openPriceRaw") or x.get("openPrice") or 0) < s["stop"]:
                # 다음 날 시가가 손절가 아래로 출발하면 시가에 손절
                close(s, act, closed, "closed_stop", int(num(x.get("openPriceRaw") or x.get("openPrice"))),
                      "종가 베팅: 다음 날 시가가 손절가 아래로 출발해 시가에 손절", now)
            elif n >= HOLD["close"] and s["signal_date"] < CLOSE_OPEN_FROM and hhmm >= CLOSE_OPEN_AT \
                    and x.get("marketSessionType") != "preMarket" and num(x.get("lowPrice") or x["closePrice"]) <= s["stop"]:
                close(s, act, closed, "closed_stop", s["stop"], "종가 베팅: 정리 전 손절가 이탈", now)
            elif n >= HOLD["close"] and s["signal_date"] >= CLOSE_OPEN_FROM:
                op = num(x.get("openPriceRaw") or x.get("openPrice") or 0)
                if hhmm >= CLOSE_OPEN_AT and op > 0 and x.get("marketSessionType") != "preMarket":
                    close(s, act, closed, "closed_expired", int(op), "종가 베팅: 다음 거래일 시가로 정리", now)
            elif n >= HOLD["close"] and hhmm >= CLOSE_BET_EXIT:
                close(s, act, closed, "closed_expired", int(cur), "종가 베팅: 다음 거래일 오전 10시 이후 가격으로 정리", now)
            continue
        hold_days = HOLD[typ]
        pv = lambda k: x[k] if x.get(k) not in (None, "", "-") else x["closePrice"]
        cur, lo, hi = num(x["closePrice"]), num(pv("lowPrice")), num(pv("highPrice"))
        # 장중 시그널의 당일 고가·저가는 시그널 이전 움직임이 섞여 있으므로 쓰지 않는다
        intraday_sig = s["signal_date"] == today and (s.get("signal_time") or "00:00") >= "09:00"
        sig_day = intraday_sig
        if not s.get("entered"):
            ref = s.get("ref_price")
            if intraday_sig and ref and lo_e <= ref <= hi_e:
                s["entered"] = f"{today} {s.get('signal_time')}"
            elif cur <= hi_e or (not intraday_sig and lo <= hi_e):
                s["entered"] = f"{today} {hhmm}"
        if not s.get("entered") and hi >= s["t1"] and (not sig_day or cur >= s["t1"]):
            close(s, act, closed, "closed_noentry", None, "진입 구간에 닿지 않은 채 1차 목표가 도달(미진입)", now)
            continue
        if n >= hold_days and hhmm >= CLOSE_AFTER:
            if s.get("entered"):
                close(s, act, closed, "closed_expired", int(cur), f"보유 기한 {hold_days}거래일 경과, 종가 정리", now)
            else:
                close(s, act, closed, "closed_noentry", None, f"보유 기한 {hold_days}거래일 동안 진입 구간에 닿지 않음(미진입)", now)

    stamp_sectors(act, closed, now)
    stamp_chase_classification(act, closed)
    prev, last = d.get("index_prev", {}), d.get("index_last", {})
    for s in act + closed:
        m = market_of(s)
        if "bench_base" not in s and m in prev.get(s["signal_date"], {}):
            s["bench_base"] = prev[s["signal_date"]][m]
        if s in act and m in last.get(today, {}):
            s["bench_last"] = last[today][m]
        if s in closed and "bench_exit" not in s and s.get("closed_at"):
            cd = s["closed_at"][:10]
            if m in last.get(cd, {}):
                s["bench_exit"] = last[cd][m]
        if not s.get("report_url"):
            link = report_link(s)
            if link:
                s["report_url"] = link

    P.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"updated: active {len(act)} closed {len(closed)}")


def ensure_merge_driver():
    """signals.json 충돌 자동 해결 드라이버 등록(merge_records.py, .gitattributes). 실패해도 무시."""
    try:
        import subprocess
        root = Path(__file__).resolve().parent.parent
        drv = "python3 kr_stock/merge_records.py %O %A %B"
        cur = subprocess.run(["git", "-C", str(root), "config", "--get", "merge.krrecords.driver"],
                             capture_output=True, text=True).stdout.strip()
        if cur != drv:
            subprocess.run(["git", "-C", str(root), "config", "merge.krrecords.driver", drv], capture_output=True)
            subprocess.run(["git", "-C", str(root), "config", "merge.krrecords.name", "KR signals.json merge"], capture_output=True)
    except Exception:
        pass


if __name__ == "__main__":
    ensure_merge_driver()
    if "--is-open" in sys.argv:
        _now = datetime.now(KST)
        _hol = holidays()
        _open = is_trading_day(_now.date(), _hol)
        print("open" if _open else f"closed: {_hol.get(_now.strftime('%Y-%m-%d'), '주말')}")
        sys.exit(0 if _open else 1)
    main()
