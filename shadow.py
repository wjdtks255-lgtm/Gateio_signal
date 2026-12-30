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


# ───────────── 필터 탈락 신호 (필터 검증용) ─────────────
# analyze_signal 에서 탈락한 후보도 "그때 들어갔다면" 결과를 남겨, 필터마다
# 탈락시킨 신호의 평균 R 을 본다 (마이너스면 필터가 잘 거르는 것, 플러스면 좋은 신호를 막는 것).
# 신호 성적·실험 게이지에는 섞지 않음 (reject_signals.csv / reject_results.csv 따로).
REJECT_FILE = Path("reject_signals.csv")
REJECT_FIELDS = ["entry_time", "symbol", "direction", "category", "price", "stop", "atr", "stage"]
REJECT_SKIP = {"15M 데이터 부족"}


def record_reject(state: Dict[str, Any], now: datetime, symbol: str, direction: str, price: float,
                  info: Dict[str, Any], dedupe_key: str = "") -> bool:
    import bot
    key = dedupe_key or symbol
    stage, h1 = info.get("stage"), info.get("h1")
    if not stage or stage in REJECT_SKIP or not h1 or price <= 0:
        return False
    recent = state.setdefault("reject_recent", {})
    cutoff = now - timedelta(hours=DEDUPE_HOURS)
    for sym in [s for s, t in recent.items() if datetime.fromisoformat(t) < cutoff]:
        recent.pop(sym, None)
    if key in recent:
        return False
    atr = bot.atr_value(h1, 14)
    if not atr or atr <= 0:
        return False
    sign = 1 if direction == "LONG" else -1
    risk = atr * bot.ATR_SL
    stop = price - sign * risk
    if stop <= 0 or risk / price * 100.0 > bot.MAX_SL_PCT:
        return False
    exists = REJECT_FILE.exists() and REJECT_FILE.stat().st_size > 0
    try:
        with REJECT_FILE.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=REJECT_FIELDS)
            if not exists:
                w.writeheader()
            w.writerow({"entry_time": now.isoformat(), "symbol": symbol, "direction": direction,
                        "category": bot.get_asset_category(symbol), "price": price, "stop": stop,
                        "atr": atr, "stage": stage})
    except OSError:
        logging.exception("reject_signals.csv write failed")
        return False
    recent[key] = now.isoformat()
    return True
