"""그림자 기록: 시그널 조건은 통과했는데 슬롯(8개)·코인 슬롯(6개)·테마 제한 때문에
잡지 못한 신호를 연구용으로 shadow_signals.csv 에 남긴다.

- 텔레그램 알림·trades.csv·자동매매에는 아무 영향 없음 (기록만).
- 결과(익절/손절)는 연구 쪽에서 5분봉으로 현행 청산 규칙을 재생해 계산한다.
- 같은 종목은 DEDUPE_HOURS 안에 한 번만 기록 (실제 봇이 보유 중 재진입하지 않는 것과 비슷하게).
"""
import csv
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict

SHADOW_FILE = Path("shadow_signals.csv")
FIELDS = ["entry_time", "symbol", "direction", "category", "price", "stop", "tp1", "tp2", "tp3",
          "atr", "score", "why", "auto_ok", "tags"]
DEDUPE_HOURS = 6


def record(state: Dict[str, Any], now: datetime, item: Dict[str, Any], why: str) -> bool:
    symbol, direction = item["symbol"], item["direction"]
    recent = state.setdefault("shadow_recent", {})
    cutoff = now - timedelta(hours=DEDUPE_HOURS)
    for sym in [s for s, t in recent.items() if datetime.fromisoformat(t) < cutoff]:
        recent.pop(sym, None)
    if symbol in recent:
        return False
    analysis = item["analysis"]
    auto_ok, tags = "", "{}"
    try:
        import experiments
        res = experiments.evaluate({
            "symbol": symbol, "direction": direction, "category": item["category"], "price": item["price"],
            "analysis": analysis, "btc_bias": item.get("btc_bias"), "now_ts": item.get("now_ts")})
        auto_ok = "" if res["auto_ok"] is None else int(res["auto_ok"])
        tags = json.dumps({t["key"]: (None if t["ok"] is None else int(t["ok"])) for t in res["tags"]},
                          ensure_ascii=False)
    except Exception:
        logging.exception("shadow experiments failed for %s", symbol)
    tp1, tp2, tp3 = item["targets"]
    exists = SHADOW_FILE.exists() and SHADOW_FILE.stat().st_size > 0
    try:
        with SHADOW_FILE.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if not exists:
                w.writeheader()
            w.writerow({
                "entry_time": now.isoformat(), "symbol": symbol, "direction": direction,
                "category": item["category"], "price": item["price"], "stop": item["stop"],
                "tp1": tp1, "tp2": tp2, "tp3": tp3, "atr": analysis.get("atr"),
                "score": analysis.get("score"), "why": why, "auto_ok": auto_ok, "tags": tags,
            })
    except OSError:
        logging.exception("shadow_signals.csv write failed")
        return False
    recent[symbol] = now.isoformat()
    logging.info("Shadow signal recorded: %s %s (%s)", symbol, direction, why)
    return True
