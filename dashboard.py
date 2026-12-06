"""공개 성적 대시보드 (GitHub Pages).

시그널 봇 가상 기록(trades.csv)과 새 전략 기록 모드(ict_trades.csv)만 사용한다.
계좌 잔고·실거래 손익은 넣지 않는다 (저장소가 공개라서).
사용: python dashboard.py [출력폴더=site]
"""
import csv
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import bot

MIN_VERSION = 5
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "site")


def signal_rows():
    rows = []
    for r in bot.read_trade_csv():
        v = int(bot.safe_float(r.get("strategy_version")))
        if v < MIN_VERSION:
            continue
        rows.append({"t": str(r["closed_at"])[:19] + "Z", "s": r["symbol"].replace("_USDT", ""),
                     "d": "L" if r["direction"] == "LONG" else "S", "c": r.get("category", ""),
                     "r": round(float(r["net_r"]), 3), "x": r.get("exit_reason", ""), "v": v})
    rows.sort(key=lambda x: x["t"])
    return rows


def ict_rows():
    path = Path("ict_trades.csv")
    rows = []
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.append({"t": r["closed_at"][:19] + "Z", "s": r["symbol"].replace("_USDT", ""),
                             "d": "L" if r["direction"] == "LONG" else "S", "c": r.get("category", ""),
                             "r": round(bot.safe_float(r.get("net_r")), 3), "x": r.get("exit_reason", ""),
                             "g": r.get("grade", "")})
    rows.sort(key=lambda x: x["t"])
    return rows


def ict_open():
    try:
        st = json.loads(Path("ict_state.json").read_text(encoding="utf-8"))
        return len(st.get("open", {}))
    except (OSError, ValueError):
        return 0


def main():
    data = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "version": bot.STRATEGY_VERSION, "signal": signal_rows(), "ict": ict_rows(), "ict_open": ict_open()}
    html = Path(__file__).with_name("dashboard_template.html").read_text(encoding="utf-8")
    html = html.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(html, encoding="utf-8")
    print(f"dashboard: 시그널 {len(data['signal'])}건 · ICT {len(data['ict'])}건 → {OUT / 'index.html'}")


if __name__ == "__main__":
    main()
