"""공개 성적 대시보드 (GitHub Pages).

시그널 봇 가상 기록(trades.csv), 새 전략 기록 모드(ict_trades.csv),
자동매매 실계좌 기록(auto_state.json, 워크플로가 Actions 캐시에서 복원)을 사용한다.
실계좌 잔고·손익 공개는 사용자 결정 (2026-12-06). 잔고는 수동 거래 포함 계좌 전체.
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


def auto_data():
    try:
        st = json.loads(Path("auto_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    hist = []
    for h in st.get("history", []):
        hist.append({"t": str(h.get("closed_at", ""))[:19] + "Z", "s": str(h.get("symbol", "")).replace("_USDT", ""),
                     "d": "L" if h.get("direction") == "LONG" else "S", "x": h.get("reason", ""),
                     "c": bot.get_asset_category(str(h.get("symbol", ""))),
                     "r": None if h.get("r") is None else round(float(h["r"]), 3),
                     "p": None if h.get("pnl") is None else round(float(h["pnl"]), 2)})
    hist.sort(key=lambda x: x["t"])
    eq = [[str(t)[:19] + "Z", round(float(v), 2)] for t, v in st.get("equity_log", [])]
    opn = [{"s": s.replace("_USDT", ""), "d": "L" if p.get("direction") == "LONG" else "S",
            "e": p.get("entry_price"), "t": str(p.get("entry_time", ""))[:19] + "Z", "tp1": bool(p.get("tp1_reached"))}
           for s, p in (st.get("positions") or {}).items()]
    return {"history": hist, "equity": eq, "open": opn, "brake": (st.get("brake") or {}).get("level", "")}


def main():
    data = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "version": bot.STRATEGY_VERSION, "signal": signal_rows(), "ict": ict_rows(), "ict_open": ict_open(),
            "auto": auto_data()}
    html = Path(__file__).with_name("dashboard_template.html").read_text(encoding="utf-8")
    html = html.replace("/*__DATA__*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(html, encoding="utf-8")
    auto = data["auto"]
    print(f"dashboard: 시그널 {len(data['signal'])}건 · ICT {len(data['ict'])}건 · "
          f"자동매매 {len(auto['history']) if auto else '없음'} → {OUT / 'index.html'}")


if __name__ == "__main__":
    main()
