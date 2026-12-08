"""시그널 진입 시점의 시장 조건을 따로 기록한다 (연구용 데이터 수집, IDEAS 0번).

- trades.csv 는 건드리지 않는다 (열 수로 형식을 구분하므로). 별도 signal_features.csv 에
  entry_time + symbol 을 키로 한 줄씩 남겨, 종료 기록과 나중에 합쳐 분석한다.
- 진입 로직·거래 수에는 영향 없음. 계산이 실패해도 빈 칸으로 남기고 넘어간다.
"""
import csv
import logging
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

FEATURES_FILE = Path(os.getenv("FEATURES_FILE", "signal_features.csv"))
FIELDS = [
    "entry_time", "symbol", "direction", "category", "hour_kst", "weekday",
    "change_24h", "quote_volume_24h",
    "btc_1h", "btc_4h", "btc_change_24h",
    "h1_ema20_dist_atr", "h1_ema200_dist_pct", "h1_adx", "h1_di_plus", "h1_di_minus",
    "h1_macd_hist_atr", "h1_supertrend", "h1_atr_pct", "h4_trend",
    "m15_bb_pctb", "m15_bb_width_pct", "m15_macd_hist_atr", "m15_rsi", "m15_body_ratio",
    "m15_volume_surge", "m15_ema21_dist_atr", "m15_range_pos_20",
]
_btc_cache: Dict[str, Any] = {}


def _bot():
    import bot
    return bot


# ───────────────────────────── 지표 ─────────────────────────────
def _ema_series(values: List[float], n: int) -> List[float]:
    return _bot().ema_series(values, n)


def _macd_hist(closes: List[float]) -> Optional[float]:
    if len(closes) < 40:
        return None
    e12, e26 = _ema_series(closes, 12), _ema_series(closes, 26)
    macd = [a - b for a, b in zip(e12, e26) if math.isfinite(a) and math.isfinite(b)]
    if len(macd) < 10:
        return None
    signal = _ema_series(macd, 9)
    return macd[-1] - signal[-1]


def _di(candles: List[Dict[str, float]], n: int = 14):
    if len(candles) < n * 2 + 1:
        return None, None
    tr_s = pdm_s = mdm_s = 0.0
    trs, pdms, mdms = [], [], []
    for prev, c in zip(candles, candles[1:]):
        up, down = c["h"] - prev["h"], prev["l"] - c["l"]
        pdms.append(up if up > down and up > 0 else 0.0)
        mdms.append(down if down > up and down > 0 else 0.0)
        trs.append(max(c["h"] - c["l"], abs(c["h"] - prev["c"]), abs(c["l"] - prev["c"])))
    tr_s, pdm_s, mdm_s = sum(trs[:n]), sum(pdms[:n]), sum(mdms[:n])
    for tr, p, m in zip(trs[n:], pdms[n:], mdms[n:]):
        tr_s = tr_s - tr_s / n + tr
        pdm_s = pdm_s - pdm_s / n + p
        mdm_s = mdm_s - mdm_s / n + m
    if tr_s <= 0:
        return None, None
    return 100 * pdm_s / tr_s, 100 * mdm_s / tr_s


def _supertrend(candles: List[Dict[str, float]], n: int = 10, mult: float = 3.0) -> Optional[int]:
    """1 = 상승, -1 = 하락."""
    if len(candles) < n + 5:
        return None
    atr = None
    trend, upper, lower = 1, None, None
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1]
        tr = max(c["h"] - c["l"], abs(c["h"] - p["c"]), abs(c["l"] - p["c"]))
        atr = tr if atr is None else (atr * (n - 1) + tr) / n
        if i < n:
            continue
        mid = (c["h"] + c["l"]) / 2
        bu, bl = mid + mult * atr, mid - mult * atr
        upper = bu if upper is None or bu < upper or p["c"] > upper else upper
        lower = bl if lower is None or bl > lower or p["c"] < lower else lower
        if trend == 1 and c["c"] < lower:
            trend = -1
        elif trend == -1 and c["c"] > upper:
            trend = 1
    return trend


def _trend(candles: List[Dict[str, float]]) -> str:
    """EMA20/50 정렬로 본 간단 추세: UP / DOWN / FLAT."""
    if len(candles) < 55:
        return ""
    closes = [c["c"] for c in candles]
    e20, e50 = _ema_series(closes, 20)[-1], _ema_series(closes, 50)[-1]
    if closes[-1] > e20 > e50:
        return "UP"
    if closes[-1] < e20 < e50:
        return "DOWN"
    return "FLAT"


def _r(x: Optional[float], nd: int = 3):
    return "" if x is None or not isinstance(x, (int, float)) or not math.isfinite(x) else round(x, nd)


# ───────────────────────────── 수집 ─────────────────────────────
def _btc(now_ts: int) -> Dict[str, Any]:
    if _btc_cache.get("ts") == now_ts:
        return _btc_cache
    b = _bot()
    out: Dict[str, Any] = {"ts": now_ts}
    try:
        h1 = b.fetch_completed_candles("BTC_USDT", "1h", 3600, now_ts, limit=120)
        h4 = b.fetch_completed_candles("BTC_USDT", "4h", 14400, now_ts, limit=120)
        out["btc_1h"] = _trend(h1)
        out["btc_4h"] = _trend(h4)
        if len(h1) >= 25:
            out["btc_change_24h"] = _r((h1[-1]["c"] / h1[-25]["c"] - 1) * 100, 2)
    except Exception:
        logging.exception("btc features failed")
    _btc_cache.clear()
    _btc_cache.update(out)
    return out


def collect(symbol: str, direction: str, category: str, price: float, change: float, volume: float,
            analysis: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    b = _bot()
    now_ts = int(now.timestamp())
    row: Dict[str, Any] = {k: "" for k in FIELDS}
    kst = now.astimezone(timezone(timedelta(hours=9)))
    row.update({"symbol": symbol, "direction": direction, "category": category,
                "hour_kst": kst.hour, "weekday": kst.weekday(),
                "change_24h": _r(change, 2), "quote_volume_24h": int(volume or 0),
                "h1_adx": _r(analysis.get("adx"), 1), "m15_rsi": _r(analysis.get("rsi15"), 1),
                "m15_body_ratio": _r(analysis.get("body_ratio")), "m15_volume_surge": _r(analysis.get("volume_surge")),
                "m15_ema21_dist_atr": _r(analysis.get("ema_distance_atr"))})
    row.update({k: v for k, v in _btc(now_ts).items() if k in row})
    try:
        h1 = b.fetch_completed_candles(symbol, "1h", 3600, now_ts, limit=220)
        if len(h1) >= 60:
            closes = [c["c"] for c in h1]
            atr = b.atr_value(h1, 14) or 0
            e20 = _ema_series(closes, 20)[-1]
            e200 = _ema_series(closes, 200)[-1] if len(closes) >= 200 else float("nan")
            dip, dim = _di(h1)
            hist = _macd_hist(closes)
            row.update({
                "h1_ema20_dist_atr": _r((price - e20) / atr if atr else None),
                "h1_ema200_dist_pct": _r((price / e200 - 1) * 100 if math.isfinite(e200) else None, 2),
                "h1_di_plus": _r(dip, 1), "h1_di_minus": _r(dim, 1),
                "h1_macd_hist_atr": _r(hist / atr if hist is not None and atr else None),
                "h1_supertrend": _supertrend(h1) or "",
                "h1_atr_pct": _r(atr / price * 100 if price else None),
            })
        h4 = b.fetch_completed_candles(symbol, "4h", 14400, now_ts, limit=120)
        row["h4_trend"] = _trend(h4)
        m15 = b.fetch_completed_candles(symbol, "15m", 900, now_ts, limit=100)
        if len(m15) >= 40:
            closes = [c["c"] for c in m15]
            atr15 = analysis.get("atr15") or b.atr_value(m15, 14) or 0
            last20 = closes[-20:]
            mean = sum(last20) / 20
            sd = (sum((x - mean) ** 2 for x in last20) / 20) ** 0.5
            hist15 = _macd_hist(closes)
            hi20, lo20 = max(c["h"] for c in m15[-20:]), min(c["l"] for c in m15[-20:])
            row.update({
                "m15_bb_pctb": _r((closes[-1] - (mean - 2 * sd)) / (4 * sd) if sd else None),
                "m15_bb_width_pct": _r(4 * sd / mean * 100 if mean else None),
                "m15_macd_hist_atr": _r(hist15 / atr15 if hist15 is not None and atr15 else None),
                "m15_range_pos_20": _r((closes[-1] - lo20) / (hi20 - lo20) if hi20 > lo20 else None),
            })
    except Exception:
        logging.exception("features failed for %s", symbol)
    return row


def record(entry_time: str, row: Dict[str, Any]) -> None:
    row = dict(row, entry_time=entry_time)
    exists = FEATURES_FILE.exists() and FEATURES_FILE.stat().st_size > 0
    try:
        with FEATURES_FILE.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            if not exists:
                w.writeheader()
            w.writerow(row)
    except OSError:
        logging.exception("signal_features.csv write failed")
