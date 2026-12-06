"""Gate.io 선물 캔들 다운로드 (캐시). 사용: python fetch.py 15m 2026-11-06 2026-12-04"""
import json, sys, time
from datetime import datetime, timezone
from pathlib import Path
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402

OUT = Path(__file__).parent / "data"
SEC = {"5m": 300, "15m": 900, "1h": 3600}


def fetch(symbol, interval, start, end):
    path = OUT / interval / f"{symbol}.json"
    if path.exists():
        return
    step, rows, t = SEC[interval] * 1900, {}, start
    while t < end:
        r = requests.get(f"{bot.BASE_URL}/candlesticks", timeout=20,
                         params={"contract": symbol, "interval": interval, "from": t, "to": min(t + step, end)})
        if r.status_code != 200:
            print(symbol, r.status_code, r.text[:80]); return
        for c in r.json():
            rows[int(c["t"])] = [int(c["t"]), float(c["o"]), float(c["h"]), float(c["l"]), float(c["c"]), float(c.get("v") or 0)]
        t += step
        time.sleep(0.12)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([rows[k] for k in sorted(rows)]))


if __name__ == "__main__":
    interval = sys.argv[1]
    start = int(datetime.fromisoformat(sys.argv[2]).replace(tzinfo=timezone.utc).timestamp())
    end = int(datetime.fromisoformat(sys.argv[3]).replace(tzinfo=timezone.utc).timestamp())
    syms = sorted({r["symbol"] for r in bot.read_trade_csv() if int(bot.safe_float(r.get("strategy_version"))) >= 5})
    for i, s in enumerate(syms):
        fetch(s, interval, start, end)
    print("done", len(syms))
