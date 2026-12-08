"""매매기록 페이지용 보조 데이터 갱신.

signals.json 에 다음을 채운다 (있는 값은 덮어쓰지 않음, 현재가·지수 현재값만 갱신):
- active 종목 last_price / last_check (네이버 시세)
- 지수 비교용: index_prev[오늘] = 전일 종가, index_last[오늘] = 현재(장 마감 후 실행 시 종가)
  종목별 bench_base(시그널 전일 지수 종가), bench_last(보유 중 현재 지수), bench_exit(청산일 지수)
- report_url: 발송 당시 원문 리포트의 커밋 고정 링크 (커밋된 리포트만)

사용: python3 kr_stock/update_records.py   (점검 끝, 커밋 전에 실행)
"""
import json
import subprocess
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
P = ROOT / "signals.json"
REPO = "https://github.com/wjdtks255-lgtm/Gateio_signal/blob/"
KST = timezone(timedelta(hours=9))
NAVER = "https://polling.finance.naver.com/api/realtime/domestic/"


def num(s):
    return float(str(s).replace(",", ""))


def fetch(kind, codes):
    with urllib.request.urlopen(NAVER + f"{kind}/{','.join(codes)}", timeout=15) as r:
        return {x["itemCode"]: x for x in json.load(r)["datas"]}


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


def main():
    d = json.loads(P.read_text(encoding="utf-8"))
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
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

    if act:
        try:
            px = fetch("stock", [s["code"] for s in act])
            for s in act:
                x = px.get(s["code"])
                if x:
                    s["last_price"] = int(num(x["closePrice"]))
                    s["last_check"] = f"{now:%Y-%m-%d %H:%M} {x['closePrice']} ({x['fluctuationsRatio']}%)"
        except Exception as e:  # noqa: BLE001
            print("price fetch failed:", e)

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


if __name__ == "__main__":
    main()
