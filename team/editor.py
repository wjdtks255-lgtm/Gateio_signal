#!/usr/bin/env python3
"""AI 분석팀 편집장 (1단계).

코인 봇(gate_state.json, ai_trades.csv)과 주식 시그널(kr_stock/signals.json)을 읽어
두 시장 공통 형식으로 team/ 폴더에 씁니다. 기존 파일은 읽기만 하고 바꾸지 않습니다.

    python3 team/editor.py [--kr-signals 경로]

결과:
    team/signals.json    진행 중 시그널 (코인 + 주식, 공통 형식)
    team/scorecard.json  AI 위원회 판정별·위원별 성적표 (코인 종료 거래 기준)
형식 설명은 team/schema.md 에 있습니다.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history as team_history  # noqa: E402
import kr_grade  # noqa: E402
import grader  # noqa: E402

TEAM_VERSION = "1.3"
KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
TEAM_DIR = ROOT / "team"

COIN_MAX_SCORE = 6  # bot.py MAX_SCORE

# ai_trades.csv 의 위원별 열 이름 → 표시 이름
MEMBER_COLUMNS = {
    "gemini": "Gemini",
    "gptoss": "GPT-OSS",
    "qwen": "Qwen",
    "deepseek": "OpenRouter",
    "skeptic": "반론위원",
}


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def to_float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def rnd(value: Optional[float], digits: int = 4) -> Optional[float]:
    return None if value is None else round(value, digits)


# ───────────────────────── 코인 ─────────────────────────

def coin_team_score(slot: Dict[str, Any]) -> Dict[str, Any]:
    """팀 점수 = 규칙 점수(0~6)를 100점으로 환산.

    AI 위원회 의견은 함께 기록하지만 점수에는 넣지 않는다. ai_trades.csv 기준으로
    AI 찬성(APPROVE) 거래가 반대(REJECT) 거래보다 성과가 낫다는 근거가 아직 없기 때문.
    성적표(scorecard.json)에서 AI가 앞서는 게 확인되면 가중치를 준다.
    """
    q = to_float(slot.get("score"))
    score = None if q is None else round(max(0.0, min(q / COIN_MAX_SCORE, 1.0)) * 100)

    ai = slot.get("ai") or {}
    votes = ai.get("votes") or {}
    valid = int(ai.get("valid") or 0)
    enter = int(ai.get("enter") or 0)

    dissent = None
    for name, vote in votes.items():
        if name == "반론위원" and vote.get("reason"):
            dissent = vote["reason"]
    split = max(valid - enter, 0)
    return {
        "score": score,
        "votes": {"for": enter, "against": split, "valid": valid,
                  "verdict": ai.get("verdict"), "avg_confidence": ai.get("avg_confidence")},
        "dissent": dissent,
        "members": {
            name: {"decision": v.get("decision"), "confidence": v.get("confidence"),
                   "reason": v.get("reason")}
            for name, v in votes.items()
        },
    }


def coin_signals(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    hist = team_history.load_history(ROOT)
    for symbol, slot in (state.get("active_slots") or {}).items():
        direction = str(slot.get("direction") or "").lower()
        team = coin_team_score(slot)
        stats = team_history.similar(hist, slot.get("strategy_version"), slot.get("score"), slot.get("direction"))
        entry_time = slot.get("entry_time")
        out.append({
            "id": f"crypto-{symbol}-{entry_time}",
            "market": "crypto",
            "symbol": symbol,
            "name": symbol.replace("_USDT", ""),
            "direction": direction,
            "grade": team_history.grade(stats),
            # bot.py 가 진입 순간 슬롯에 저장한 등급 (채점은 이 값으로)
            "grade_at_entry": (slot.get("team") or {}).get("grade", team_history.grade(stats)),
            "score": team["score"],
            "similar_cases": stats,
            "rule_score": slot.get("score"),
            "rule_score_max": COIN_MAX_SCORE,
            "entry": rnd(to_float(slot.get("entry_price"))),
            "stop": rnd(to_float(slot.get("stop_loss"))),
            "targets": [rnd(to_float(slot.get(k))) for k in ("tp1", "tp2", "tp3") if slot.get(k) is not None],
            "reasons": slot.get("reasons") or [],
            "votes": team["votes"],
            "dissent": team["dissent"],
            "members": team["members"],
            "status": "active",
            "progress": {"tp1": bool(slot.get("tp1_reached")), "tp2": bool(slot.get("tp2_reached"))},
            "source": "bot.py",
            "strategy_version": slot.get("strategy_version"),
            "created_at": entry_time,
        })
    return out


# ───────────────────────── 주식 ─────────────────────────

def kr_signals(data: Dict[str, Any], quant_dir: Path, sector_map: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    out = []
    live = kr_grade.live_record(data.get("closed") or [])
    for item in data.get("active") or []:
        g = kr_grade.grade_signal(item, live, quant_dir)
        code = str(item.get("code") or "")
        when = f"{item.get('signal_date', '')} {item.get('signal_time', '')}".strip()
        try:
            created = datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=KST).isoformat()
        except ValueError:
            created = when or None
        entry = item.get("entry")
        out.append({
            "id": f"kr_stock-{code}-{item.get('signal_date')}",
            "market": "kr_stock",
            "symbol": code,
            "name": item.get("name"),
            "exchange": item.get("market"),
            "direction": "long",
            "grade": g["grade"],
            "score": None,
            "grade_basis": g["basis"],
            "similar_cases": g["similar_cases"],
            "type": item.get("type"),
            "sector": item.get("sector") or (sector_map or {}).get(code) or "미분류",
            "sector_active_count": item.get("sector_active_count"),
            "entry": entry if isinstance(entry, list) else [entry],
            "stop": item.get("stop"),
            "targets": [t for t in (item.get("t1"), item.get("t2")) if t is not None],
            "reasons": item.get("reasons") or [],
            "votes": None,
            "dissent": None,
            "status": item.get("status") or "active",
            "last_price": item.get("last_price"),
            "report_url": item.get("report_url"),
            "source": "kr_stock/signals.json",
            "created_at": created,
        })
    return out


# ───────────────────────── 성적표 ─────────────────────────

def _bucket() -> Dict[str, Any]:
    return {"n": 0, "wins": 0, "sum_r": 0.0, "gross_win_r": 0.0, "gross_loss_r": 0.0}


def _add(b: Dict[str, Any], r: float, win: bool) -> None:
    b["n"] += 1
    b["wins"] += int(win)
    b["sum_r"] += r
    if r > 0:
        b["gross_win_r"] += r
    elif r < 0:
        b["gross_loss_r"] += -r


def _finish(b: Dict[str, Any]) -> Dict[str, Any]:
    n = b["n"]
    return {"n": n, "win_rate": round(b["wins"] / n, 3) if n else None,
            "avg_r": round(b["sum_r"] / n, 3) if n else None,
            "total_r": round(b["sum_r"], 2),
            "gross_win_r": round(b["gross_win_r"], 3),
            "gross_loss_r": round(b["gross_loss_r"], 3),
            "profit_factor": (round(b["gross_win_r"] / b["gross_loss_r"], 3)
                              if b["gross_loss_r"] > 0 else None)}


def _finish_cross(b: Dict[str, Any]) -> Dict[str, Any]:
    """교차표 칸 마감. 표본 100건 미만은 판정 보류로 표시한다."""
    out = _finish(b)
    out["judgeable"] = b["n"] >= 100
    return out


def _nested_finish(table: Dict[str, Dict[str, Dict[str, Any]]]) -> Dict[str, Any]:
    return {k: {kk: _finish_cross(vv) for kk, vv in sorted(v.items())}
            for k, v in sorted(table.items())}


def _parse_time(value: str) -> Optional[datetime]:
    """entry_time/closed_at 문자열을 aware datetime으로. 형식을 모르면 None."""
    text = (value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt


def _btc_regime_by_date() -> Dict[str, str]:
    """BTC 일봉으로 날짜별 시장 국면 라벨. 신호일 이전 봉만으로 판정한다(미래 정보 없음).

    라벨: 고변동(최근 20일 일간수익률 표준편차 상위 구간, 절대 기준 3% 이상) /
    추세(ADX14 >= 25) / 횡보(ADX14 < 20) / 전환(그 사이).
    공개 시세 조회 실패 시 빈 dict를 돌려 국면 교차표만 비운다(나머지 집계는 계속).
    """
    url = "https://api.gateio.ws/api/v4/futures/usdt/candlesticks?" + urllib.parse.urlencode(
        {"contract": "BTC_USDT", "interval": "1d", "limit": 400})
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return {}
    bars = sorted(
        ({"t": int(d["t"]), "high": float(d["h"]), "low": float(d["l"]),
          "close": float(d["c"])} for d in raw),
        key=lambda b: b["t"])
    if len(bars) < 60:
        return {}
    closes = [b["close"] for b in bars]
    # ADX14 (Wilder)
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, len(bars)):
        h, l, pc = bars[i]["high"], bars[i]["low"], closes[i - 1]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        up, dn = h - bars[i - 1]["high"], bars[i - 1]["low"] - l
        plus_dm.append(up if up > dn and up > 0 else 0.0)
        minus_dm.append(dn if dn > up and dn > 0 else 0.0)

    def _wilder(vals: List[float], period: int = 14) -> List[Optional[float]]:
        out: List[Optional[float]] = [None] * len(vals)
        if len(vals) < period:
            return out
        s = sum(vals[:period])
        out[period - 1] = s
        for i in range(period, len(vals)):
            s = s - s / period + vals[i]
            out[i] = s
        return out

    atr_s, plus_s, minus_s = _wilder(trs), _wilder(plus_dm), _wilder(minus_dm)
    dx: List[Optional[float]] = []
    for i in range(len(trs)):
        if atr_s[i] and atr_s[i] > 0:
            plus_di = 100 * (plus_s[i] or 0) / atr_s[i]
            minus_di = 100 * (minus_s[i] or 0) / atr_s[i]
            denom = plus_di + minus_di
            dx.append(100 * abs(plus_di - minus_di) / denom if denom > 0 else 0.0)
        else:
            dx.append(None)
    adx: List[Optional[float]] = [None] * len(dx)
    valid = [v for v in dx if v is not None]
    if len(valid) >= 14:
        start = dx.index(valid[0])
        seed = valid[:14]
        cur = sum(seed) / 14
        adx[start + 13] = cur
        for j in range(14, len(valid)):
            cur = (cur * 13 + valid[j]) / 14
            adx[start + j] = cur
    out: Dict[str, str] = {}
    for i in range(40, len(bars)):
        # i일 국면은 i-1일까지의 봉으로만 판정해 신호 당일 미래 정보를 쓰지 않는다.
        rets = [closes[k] / closes[k - 1] - 1 for k in range(i - 19, i) if closes[k - 1] > 0]
        if len(rets) < 15:
            continue
        mean = sum(rets) / len(rets)
        vol = math.sqrt(sum((x - mean) ** 2 for x in rets) / len(rets))
        a = adx[i - 2] if i >= 2 else None  # adx 인덱스는 bars보다 1 짧다
        if vol >= 0.03:
            label = "고변동"
        elif a is not None and a >= 25:
            label = "추세"
        elif a is not None and a < 20:
            label = "횡보"
        else:
            label = "전환"
        day = datetime.fromtimestamp(bars[i]["t"], tz=timezone.utc).date().isoformat()
        out[day] = label
    return out


def _fetch_gate_json(path: str, params: Dict[str, Any]) -> Any:
    url = "https://api.gateio.ws/api/v4" + path + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _contract_name(symbol: str) -> str:
    if "_" in symbol:
        return symbol
    if symbol.endswith("USDT") and len(symbol) > 4:
        return symbol[:-4] + "_USDT"
    return symbol


def _ema_series(vals: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(vals)
    if len(vals) < period:
        return out
    k = 2 / (period + 1)
    cur = sum(vals[:period]) / period
    out[period - 1] = cur
    for i in range(period, len(vals)):
        cur = vals[i] * k + cur * (1 - k)
        out[i] = cur
    return out


def _symbol_indicators(symbol: str) -> Optional[Dict[str, Any]]:
    """종목 일봉으로 진입 직전 완료 봉 기준 지표 배열을 만든다(기록 전용).

    공개 시세 조회 실패 시 None을 돌려 해당 거래는 unknown 칸으로만 집계한다.
    지표는 각 봉까지의 데이터만으로 계산하므로 미래 정보를 쓰지 않는다.
    """
    contract = _contract_name(symbol)
    try:
        raw = _fetch_gate_json("/futures/usdt/candlesticks",
                               {"contract": contract, "interval": "1d", "limit": 400})
    except Exception:
        return None
    bars = []
    for d in raw or []:
        try:
            bars.append({"t": int(d["t"]), "open": float(d["o"]), "high": float(d["h"]),
                         "low": float(d["l"]), "close": float(d["c"]),
                         "vol": float(d.get("v") or 0),
                         "quote_vol": float(d.get("sum") or 0)})
        except Exception:
            continue
    bars.sort(key=lambda b: b["t"])
    if len(bars) < 30:
        return None
    closes = [b["close"] for b in bars]
    n = len(bars)
    # VWAP20 (전형가격 x 거래량, quote 거래대금이 있으면 우선)
    vwap20: List[Optional[float]] = [None] * n
    for i in range(19, n):
        window = bars[i - 19:i + 1]
        qv = sum(b["quote_vol"] for b in window)
        vv = sum(b["vol"] for b in window)
        if qv > 0 and vv > 0:
            vwap20[i] = qv / vv
        elif vv > 0:
            vwap20[i] = sum(((b["high"] + b["low"] + b["close"]) / 3) * b["vol"]
                             for b in window) / vv
    # RSI14 (Wilder)
    rsi: List[Optional[float]] = [None] * n
    if n > 14:
        gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, n)]
        losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, n)]
        avg_g = sum(gains[:14]) / 14
        avg_l = sum(losses[:14]) / 14
        rsi[14] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
        for i in range(15, n):
            avg_g = (avg_g * 13 + gains[i - 1]) / 14
            avg_l = (avg_l * 13 + losses[i - 1]) / 14
            rsi[i] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    ema60 = _ema_series(closes, 60)
    ema12 = _ema_series(closes, 12)
    ema26 = _ema_series(closes, 26)
    macd_line: List[Optional[float]] = [
        (a - b) if (a is not None and b is not None) else None
        for a, b in zip(ema12, ema26)]
    macd_vals = [v for v in macd_line if v is not None]
    signal_vals = _ema_series(macd_vals, 9)
    macd_hist: List[Optional[float]] = [None] * n
    offset = n - len(macd_vals)
    for j, sig in enumerate(signal_vals):
        if sig is not None:
            macd_hist[offset + j] = macd_vals[j] - sig
    # ADX14 / ATR14 (Wilder)
    trs, plus_dm, minus_dm = [], [], []
    for i in range(1, n):
        h, l, pc = bars[i]["high"], bars[i]["low"], closes[i - 1]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        up, dn = h - bars[i - 1]["high"], bars[i - 1]["low"] - l
        plus_dm.append(up if up > dn and up > 0 else 0.0)
        minus_dm.append(dn if dn > up and dn > 0 else 0.0)

    def _wilder(vals: List[float], period: int = 14) -> List[Optional[float]]:
        out: List[Optional[float]] = [None] * len(vals)
        if len(vals) < period:
            return out
        cur = sum(vals[:period])
        out[period - 1] = cur
        for i in range(period, len(vals)):
            cur = cur - cur / period + vals[i]
            out[i] = cur
        return out

    atr_s, plus_s, minus_s = _wilder(trs), _wilder(plus_dm), _wilder(minus_dm)
    atr_pct: List[Optional[float]] = [None] * n
    dx: List[Optional[float]] = []
    for i in range(len(trs)):
        if atr_s[i]:
            atr_pct[i + 1] = (atr_s[i] / 14) / closes[i + 1] * 100 if closes[i + 1] else None
            plus_di = 100 * (plus_s[i] or 0) / atr_s[i]
            minus_di = 100 * (minus_s[i] or 0) / atr_s[i]
            denom = plus_di + minus_di
            dx.append(100 * abs(plus_di - minus_di) / denom if denom > 0 else 0.0)
        else:
            dx.append(None)
    adx: List[Optional[float]] = [None] * n
    valid = [(i, v) for i, v in enumerate(dx) if v is not None]
    if len(valid) >= 14:
        cur = sum(v for _, v in valid[:14]) / 14
        adx[valid[13][0] + 1] = cur
        for j in range(14, len(valid)):
            cur = (cur * 13 + valid[j][1]) / 14
            adx[valid[j][0] + 1] = cur
    vol_ratio: List[Optional[float]] = [None] * n
    for i in range(20, n):
        prev_avg = sum(b["vol"] for b in bars[i - 20:i]) / 20
        if prev_avg > 0:
            vol_ratio[i] = bars[i]["vol"] / prev_avg
    # 펀딩비 부호 (진입 이전 마지막 값만 사용)
    funding: List[Any] = []
    # Gate funding_rate는 from/to 없이 조회하면 최근 약 30일(90건)만 돌려줘
    # 그보다 오래된 진입이 전부 unknown이 된다. 조회 가능 한계(약 180일)까지
    # 90일 구간으로 나눠 가져온다. 180일보다 오래된 진입은 unknown으로 남는다.
    try:
        now_ts = int(datetime.now(timezone.utc).timestamp())
        collected: Dict[int, float] = {}
        for back in (90, 180):
            raw_f = _fetch_gate_json(
                "/futures/usdt/funding_rate",
                {"contract": contract, "limit": 1000,
                 "from": now_ts - back * 86400,
                 "to": now_ts - (back - 90) * 86400})
            for d in raw_f or []:
                collected[int(d["t"])] = float(d["r"])
        funding = sorted(collected.items())
    except Exception:
        funding = []
    return {"bars": bars, "closes": closes, "vwap20": vwap20, "rsi": rsi,
            "ema60": ema60, "macd_hist": macd_hist, "adx": adx,
            "atr_pct": atr_pct, "vol_ratio": vol_ratio, "funding": funding}


def _indicator_buckets(data: Optional[Dict[str, Any]],
                       entry_when: Optional[datetime]) -> Dict[str, str]:
    """진입 직전 완료 일봉 기준 지표 구간 라벨. 못 구하면 unknown."""
    keys = ("vwap20_position", "vwap20_breakout", "rsi14_band", "rsi50_cross",
            "ema60_position", "macd_hist_sign", "adx14_band", "atr_pct_band",
            "volume_ratio_band", "funding_sign")
    out = {k: "unknown" for k in keys}
    if not data or entry_when is None:
        return out
    entry_ts = entry_when.timestamp()
    bars = data["bars"]
    # 완료된 봉만 사용: 봉 시작 + 1일 <= 진입 시각
    idx = bisect.bisect_right([b["t"] + 86400 for b in bars], entry_ts) - 1
    if idx < 0:
        return out
    closes = data["closes"]
    vwap = data["vwap20"][idx]
    if vwap:
        out["vwap20_position"] = "위" if closes[idx] > vwap else "아래"
        prev_vwap = data["vwap20"][idx - 1] if idx > 0 else None
        if prev_vwap:
            if closes[idx - 1] <= prev_vwap and closes[idx] > vwap:
                out["vwap20_breakout"] = "상향돌파"
            elif closes[idx - 1] >= prev_vwap and closes[idx] < vwap:
                out["vwap20_breakout"] = "하향돌파"
            else:
                out["vwap20_breakout"] = "돌파없음"
    r = data["rsi"][idx]
    if r is not None:
        out["rsi14_band"] = ("<30" if r < 30 else "30-50" if r < 50
                             else "50-70" if r < 70 else ">=70")
        prev_r = data["rsi"][idx - 1] if idx > 0 else None
        if prev_r is not None:
            if prev_r < 50 <= r:
                out["rsi50_cross"] = "상향교차"
            elif prev_r >= 50 > r:
                out["rsi50_cross"] = "하향교차"
            else:
                out["rsi50_cross"] = "교차없음"
    e = data["ema60"][idx]
    if e:
        out["ema60_position"] = "위" if closes[idx] > e else "아래"
    mh = data["macd_hist"][idx]
    if mh is not None:
        out["macd_hist_sign"] = "양" if mh > 0 else "음"
    a = data["adx"][idx]
    if a is not None:
        out["adx14_band"] = "<20" if a < 20 else "20-25" if a < 25 else ">=25"
    ap = data["atr_pct"][idx]
    if ap is not None:
        out["atr_pct_band"] = "<3%" if ap < 3 else "3-6%" if ap < 6 else ">=6%"
    vr = data["vol_ratio"][idx]
    if vr is not None:
        out["volume_ratio_band"] = "<0.8" if vr < 0.8 else "0.8-1.5" if vr < 1.5 else ">=1.5"
    funding = data["funding"]
    if funding:
        fi = bisect.bisect_right([t for t, _ in funding], entry_ts) - 1
        if fi >= 0:
            rate = funding[fi][1]
            out["funding_sign"] = "양" if rate > 0 else "음" if rate < 0 else "0"
    return out


def _matched_pairs(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """AI 승인 vs 유사 조건 AI 거절 1:1 매칭(기록 전용 집계).

    방향이 같고, 종목이 같으면 우선, 진입 시각이 가까운 거절 건을 짝짓는다.
    최대 100쌍. 평균 차이(승인-거절)와 짝 차이의 95% 신뢰구간만 낸다.
    """
    approve = [r for r in rows if r["verdict"] == "APPROVE"]
    reject = [r for r in rows if r["verdict"] == "REJECT"]
    used = [False] * len(reject)
    diffs: List[float] = []
    same_symbol = 0
    for a in approve:
        if len(diffs) >= 100:
            break
        best, best_key = None, None
        for j, r in enumerate(reject):
            if used[j] or r["direction"] != a["direction"]:
                continue
            gap = abs((r["when"] - a["when"]).total_seconds()) if r["when"] and a["when"] else 9e18
            key = (0 if r["symbol"] == a["symbol"] else 1, gap)
            if best_key is None or key < best_key:
                best, best_key = j, key
        if best is None:
            continue
        used[best] = True
        same_symbol += int(reject[best]["symbol"] == a["symbol"])
        diffs.append(a["r"] - reject[best]["r"])
    n = len(diffs)
    if n == 0:
        return {"pairs": 0, "note": "짝지을 표본 없음"}
    mean = sum(diffs) / n
    if n > 1:
        sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1))
        half = 1.96 * sd / math.sqrt(n)
    else:
        half = None
    return {
        "pairs": n,
        "same_symbol_pairs": same_symbol,
        "mean_diff_r": round(mean, 3),
        "ci95_r": [round(mean - half, 3), round(mean + half, 3)] if half is not None else None,
        "judgeable": n >= 100,
        "note": "승인-거절 평균 R 차이. 방향 동일, 종목 동일 우선, 진입 시각 근접 순으로 1:1 매칭(최대 100쌍). "
                "ai_trades.csv에 등급·점수 열이 없어 등급 매칭은 제외. 기록 전용, 판정은 100쌍부터.",
    }



# C등급·저거래량 차단 가상 섀도 (2027-01-01 사용자 확인으로 시작, 기록 전용)
# 실제 신호·슬롯·주문은 바꾸지 않는다. 시작 이후 진입해 종료된 새 표본만 세며,
# "차단했을 때"(통과분만)와 "안 했을 때"(차단 대상+통과분)를 비교한다.
VIRTUAL_BLOCK_START = datetime(2027, 1, 1, 9, 13, tzinfo=KST)
VIRTUAL_BLOCK_TARGET_N = 100  # 차단 대상 종료 표본 판정 기준


def _vbucket() -> Dict[str, Any]:
    b = _bucket()
    b["sum_r2"] = 0.0
    return b


def _vadd(b: Dict[str, Any], r: float, win: bool) -> None:
    _add(b, r, win)
    b["sum_r2"] += r * r


def _vfinish(b: Dict[str, Any]) -> Dict[str, Any]:
    out = _finish_cross(b)
    n = b["n"]
    if n > 1:
        var = max(b["sum_r2"] / n - (b["sum_r"] / n) ** 2, 0.0)
        out["sd_r"] = round(math.sqrt(var * n / (n - 1)), 3)
    else:
        out["sd_r"] = None
    return out


def _virtual_block_shadow(classified: List[Dict[str, Any]]) -> Dict[str, Any]:
    """classified: 시작 이후 종료 건의 {r, win, grade, volume_ratio_band} 목록."""
    buckets = {k: _vbucket() for k in (
        "all_new", "would_block", "would_pass", "unknown",
        "block_c_only", "block_volume_only", "block_both")}
    for row in classified:
        r, win = row["r"], row["win"]
        _vadd(buckets["all_new"], r, win)
        is_c = row.get("grade") == "C"
        grade_known = row.get("grade") in ("A", "B", "C")
        is_low_vol = row.get("volume_ratio_band") == "<0.8"
        vol_known = row.get("volume_ratio_band") in ("<0.8", "0.8-1.5", ">=1.5")
        if is_c or is_low_vol:
            _vadd(buckets["would_block"], r, win)
            key = ("block_both" if is_c and is_low_vol
                   else "block_c_only" if is_c else "block_volume_only")
            _vadd(buckets[key], r, win)
        elif grade_known and vol_known:
            _vadd(buckets["would_pass"], r, win)
        else:
            # 차단 조건이 확인되지 않았고 등급·거래량 중 하나라도 모르면
            # 통과로 단정하지 않고 unknown으로 분리한다.
            _vadd(buckets["unknown"], r, win)
    block, pas = buckets["would_block"], buckets["would_pass"]
    no_block = _vbucket()
    for b in (block, pas):
        for k in ("n", "wins", "sum_r", "gross_win_r", "gross_loss_r", "sum_r2"):
            no_block[k] += b[k]
    diff = ci = None
    if block["n"] and pas["n"]:
        diff = round(pas["sum_r"] / pas["n"] - block["sum_r"] / block["n"], 3)
        if block["n"] > 1 and pas["n"] > 1:
            def _var(b):
                return max(b["sum_r2"] / b["n"] - (b["sum_r"] / b["n"]) ** 2, 0.0) * b["n"] / (b["n"] - 1)
            half = 1.96 * math.sqrt(_var(pas) / pas["n"] + _var(block) / block["n"])
            ci = [round(diff - half, 3), round(diff + half, 3)]
    return {
        "started_at": VIRTUAL_BLOCK_START.isoformat(),
        "rule": "진입 등급 C 또는 거래량 배수(직전 20일 평균 대비, 진입 직전 완료 일봉) 0.8배 미만이면 가상 차단",
        "target_blocked_n": VIRTUAL_BLOCK_TARGET_N,
        "progress_blocked": f"{block['n']}/{VIRTUAL_BLOCK_TARGET_N}",
        "judgeable": block["n"] >= VIRTUAL_BLOCK_TARGET_N,
        "all_new_closed": _vfinish(buckets["all_new"]),
        "would_block": _vfinish(block),
        "would_pass": _vfinish(pas),
        "unknown": _vfinish(buckets["unknown"]),
        "block_breakdown": {k: _vfinish(buckets[k]) for k in
                            ("block_c_only", "block_volume_only", "block_both")},
        "comparison": {
            "no_block_classified": _vfinish(no_block),
            "with_block_pass_only": _vfinish(pas),
            "pass_minus_block_avg_r": diff,
            "pass_minus_block_ci95_r": ci,
            "note": "차단 안 했을 때(차단 대상+통과분) 대 차단했을 때(통과분만) 비교. "
                    "unknown은 양쪽 모두에서 제외. 평균 R은 수수료 차감 후, 슬리피지·펀딩비 미차감.",
        },
        "note": "기록 전용 가상 섀도. 실제 신호 차단·슬롯·주문·운영 규칙 변경 없음. "
                "시작 시각 이후 진입해 종료된 새 표본만 집계하며, 차단 대상 종료 "
                f"{VIRTUAL_BLOCK_TARGET_N}건부터 판정한다(그 전 judgeable=false, 판정 보류). "
                "판정 후에도 운영 반영은 별도 승인.",
    }

def _ict_record(root: Path) -> Dict[str, Any]:
    """ICT 스윕 기록 전용 집계. 거래 단위 데이터는 내보내지 않고 집계만 낸다."""
    buckets = {k: _bucket() for k in (
        "overall", "grade_a", "long", "short", "grade_a_long", "grade_a_short")}
    trades = root / "ict_trades.csv"
    if trades.exists():
        with trades.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                r = to_float(row.get("net_r"))
                if r is None:
                    continue
                win = r > 0
                direction = (row.get("direction") or "").strip().upper()
                is_a = (row.get("grade") or "").strip().upper() == "A"
                _add(buckets["overall"], r, win)
                if direction == "LONG":
                    _add(buckets["long"], r, win)
                elif direction == "SHORT":
                    _add(buckets["short"], r, win)
                if is_a:
                    _add(buckets["grade_a"], r, win)
                    if direction == "LONG":
                        _add(buckets["grade_a_long"], r, win)
                    elif direction == "SHORT":
                        _add(buckets["grade_a_short"], r, win)
    state = load_json(root / "ict_state.json") or {}
    open_positions = len(state.get("open") or {}) if isinstance(state, dict) else 0
    overall = _finish_cross(buckets["overall"])
    return {
        "source": "ict_trades.csv (기록 전용, 주문·알림 없음)",
        "target_n": 100,
        "progress": f"{overall['n']}/100",
        "judgeable": overall["n"] >= 100,
        "open_positions": open_positions,
        "overall": overall,
        "grade_a": _finish_cross(buckets["grade_a"]),
        "by_direction": {
            "long": _finish_cross(buckets["long"]),
            "short": _finish_cross(buckets["short"]),
        },
        "grade_a_by_direction": {
            "long": _finish_cross(buckets["grade_a_long"]),
            "short": _finish_cross(buckets["grade_a_short"]),
        },
        "note": "ICT 스윕 1H 기록 전용 집계. 전체·A급(4H 오더블록 자리)·롱/숏 분리, "
                "각 칸 종료 건수·승률·합계·평균 R·Profit Factor. 종료 100건 미만은 "
                "judgeable=false로 임시 판정만 하며, 전략 섀도·차단 가상 검증과 섞지 않는다. "
                "평균 R은 수수료 차감 후, 슬리피지·펀딩비 미차감. 운영 반영은 별도 승인.",
    }



# 빗각 지지·저항 기록 전용 섀도 (2027-01-01 사용자 승인으로 시작, 기록 전용)
# 실제 신호 생성·차단·진입·청산·주문·운영 규칙은 바꾸지 않는다. 진입 직전 완료
# 일봉만으로 최근 피벗 고점 2개(저항 빗각)·피벗 저점 2개(지지 빗각)를 잇고
# 진입 시점까지 연장해, 기존 신호가 빗각에 우호적인 자리였는지만 분리 집계한다.
TRENDLINE_START = datetime(2027, 1, 1, 19, 29, tzinfo=KST)
TRENDLINE_TARGET_N = 100  # 우호/역행 각 칸 종료 표본 판정 기준
TRENDLINE_LOOKBACK = 90   # 피벗 탐색 일봉 수
TRENDLINE_NEAR_ATR = 0.5  # 빗각 근접 판정 거리(ATR 배수)


def _trendline_label(data: Optional[Dict[str, Any]],
                     entry_when: Optional[datetime],
                     direction: str) -> str:
    """진입 자리 분류: aligned(빗각 우호)/against(역행)/neutral/unknown.

    피벗은 좌우 2봉으로 확정되며 확정 봉까지 완료된 것만 쓴다(미래 정보 없음).
    롱 우호 = 지지 빗각 근접 반등 자리 또는 저항 빗각 상향 돌파,
    숏 우호 = 저항 빗각 근접 또는 지지 빗각 하향 이탈. 반대 조합은 against.
    """
    if not data or entry_when is None or direction not in ("long", "short"):
        return "unknown"
    bars = data["bars"]
    idx = bisect.bisect_right([b["t"] + 86400 for b in bars],
                              entry_when.timestamp()) - 1
    if idx < 30:
        return "unknown"
    atr_pct = data["atr_pct"][idx]
    close = data["closes"][idx]
    if not atr_pct or not close:
        return "unknown"
    atr = atr_pct / 100 * close
    start = max(2, idx - TRENDLINE_LOOKBACK)
    highs, lows = [], []
    for i in range(start, idx - 1):  # i+2 <= idx 인 피벗만 확정
        h, l = bars[i]["high"], bars[i]["low"]
        if h >= bars[i-1]["high"] and h >= bars[i-2]["high"] and \
                h > bars[i+1]["high"] and h > bars[i+2]["high"]:
            highs.append((i, h))
        if l <= bars[i-1]["low"] and l <= bars[i-2]["low"] and \
                l < bars[i+1]["low"] and l < bars[i+2]["low"]:
            lows.append((i, l))
    if len(highs) < 2 or len(lows) < 2:
        return "unknown"

    def project(points):
        (x1, y1), (x2, y2) = points[-2], points[-1]
        if x2 == x1:
            return None
        return y2 + (y2 - y1) / (x2 - x1) * (idx - x2)

    resistance, support = project(highs), project(lows)
    if not resistance or not support or resistance <= 0 or support <= 0:
        return "unknown"
    near = TRENDLINE_NEAR_ATR * atr
    near_support = abs(close - support) <= near
    near_resistance = abs(close - resistance) <= near
    broke_up = close > resistance + near
    broke_down = close < support - near
    if direction == "long":
        if near_support or broke_up:
            return "aligned"
        if near_resistance or broke_down:
            return "against"
    else:
        if near_resistance or broke_down:
            return "aligned"
        if near_support or broke_up:
            return "against"
    return "neutral"


def _trendline_shadow(classified: List[Dict[str, Any]]) -> Dict[str, Any]:
    """classified: 시작 이후 진입·종료 건의 {r, win, label, direction} 목록."""
    keys = ("all_new", "aligned", "against", "neutral", "unknown",
            "aligned_long", "aligned_short", "against_long", "against_short")
    buckets = {k: _vbucket() for k in keys}
    for row in classified:
        _vadd(buckets["all_new"], row["r"], row["win"])
        label = row.get("label") if row.get("label") in (
            "aligned", "against", "neutral") else "unknown"
        _vadd(buckets[label], row["r"], row["win"])
        if label in ("aligned", "against") and row.get("direction") in ("long", "short"):
            _vadd(buckets[f"{label}_{row['direction']}"], row["r"], row["win"])
    al, ag = buckets["aligned"], buckets["against"]
    diff = ci = None
    if al["n"] and ag["n"]:
        diff = round(al["sum_r"] / al["n"] - ag["sum_r"] / ag["n"], 3)
        if al["n"] > 1 and ag["n"] > 1:
            def _var(b):
                return max(b["sum_r2"] / b["n"] - (b["sum_r"] / b["n"]) ** 2,
                           0.0) * b["n"] / (b["n"] - 1)
            half = 1.96 * math.sqrt(_var(al) / al["n"] + _var(ag) / ag["n"])
            ci = [round(diff - half, 3), round(diff + half, 3)]
    return {
        "started_at": TRENDLINE_START.isoformat(),
        "rule": "진입 직전 완료 일봉 최근 90봉 피벗(좌우 2봉 확정) 고점 2개 저항 빗각·"
                "저점 2개 지지 빗각을 진입 시점까지 연장. 근접=0.5ATR 이내. "
                "롱 우호=지지 근접/저항 상향 돌파, 숏 우호=저항 근접/지지 하향 이탈, "
                "반대 조합=역행, 그 외 중립, 자료 부족=unknown",
        "target_n": TRENDLINE_TARGET_N,
        "progress_aligned": f"{al['n']}/{TRENDLINE_TARGET_N}",
        "progress_against": f"{ag['n']}/{TRENDLINE_TARGET_N}",
        "judgeable": al["n"] >= TRENDLINE_TARGET_N and ag["n"] >= TRENDLINE_TARGET_N,
        "all_new_closed": _vfinish(buckets["all_new"]),
        "aligned": _vfinish(al),
        "against": _vfinish(ag),
        "neutral": _vfinish(buckets["neutral"]),
        "unknown": _vfinish(buckets["unknown"]),
        "by_direction": {k: _vfinish(buckets[k]) for k in
                         ("aligned_long", "aligned_short",
                          "against_long", "against_short")},
        "comparison": {
            "aligned_minus_against_avg_r": diff,
            "aligned_minus_against_ci95_r": ci,
            "note": "빗각 우호 자리 대 역행 자리 평균 R 차이. unknown·중립 제외. "
                    "평균 R은 수수료 차감 후, 슬리피지·펀딩비 미차감.",
        },
        "note": "기록 전용 빗각 지지·저항 섀도. 실제 신호 생성·차단·진입·청산·주문·"
                "운영 규칙 변경 없음. 시작 시각 이후 진입해 종료된 새 표본만 집계하며, "
                f"우호·역행 각 종료 {TRENDLINE_TARGET_N}건부터 판정한다"
                "(그 전 judgeable=false, 판정 보류). 판정은 승률이 아니라 평균 R·"
                "Profit Factor 중심이며, 판정 후에도 운영 반영은 별도 승인.",
    }

# BTC·골드 기록 전용 섀도 (2027-01-01 사용자 승인으로 시작, 기록 전용)
# 실제 신호 생성·차단·진입·청산·주문·운영 규칙은 바꾸지 않는다. 기존 신호 기록에서
# BTC와 골드만 분리 집계하되, 판정은 사전 등록 시각 이후 진입·종료한 새 표본만으로 한다.
BTC_GOLD_START = datetime(2027, 1, 1, 19, 22, tzinfo=KST)
BTC_GOLD_TARGET_N = 100  # 종목별 새 표본 종료 건수 판정 기준
# bot.py의 금 자산 묶음과 같은 기준. 실제 기록 표기는 주로 XAU_USDT이며,
# 금 연동 토큰(XAUT·PAXG)과 GC·GOLD 표기도 골드로 함께 센다.
BTC_GOLD_BASES = {
    "btc": {"BTC"},
    "gold": {"XAU", "GOLD", "GC", "XAUT", "PAXG"},
}


def _symbol_base(symbol: Any) -> str:
    """BTC_USDT·BTCUSDT·XAU-USDT 같은 표기에서 기초자산만 뽑는다."""
    text = str(symbol or "").strip().upper().replace("-", "_").replace("/", "_")
    base = text.split("_")[0] if text else ""
    for suffix in ("USDT", "USD"):
        if base.endswith(suffix) and len(base) > len(suffix):
            base = base[: -len(suffix)]
            break
    return base


def _btc_gold_asset(symbol: Any) -> Optional[str]:
    base = _symbol_base(symbol)
    for asset, bases in BTC_GOLD_BASES.items():
        if base in bases:
            return asset
    return None


def _btc_gold_scope(rows: List[Dict[str, Any]], open_n: Optional[int]) -> Dict[str, Any]:
    buckets = {k: _bucket() for k in ("overall", "long", "short")}
    for row in rows:
        _add(buckets["overall"], row["r"], row["win"])
        if row.get("direction") in ("long", "short"):
            _add(buckets[row["direction"]], row["r"], row["win"])
    overall = _finish_cross(buckets["overall"])
    return {
        "overall": overall,
        "by_direction": {
            "long": _finish_cross(buckets["long"]),
            "short": _finish_cross(buckets["short"]),
        },
        "open_positions": open_n,
        "progress": f"{overall['n']}/{BTC_GOLD_TARGET_N}",
        "judgeable": overall["n"] >= BTC_GOLD_TARGET_N,
    }


def _btc_gold_shadow(rows: List[Dict[str, Any]],
                     open_signals: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """BTC·골드 분리 집계. 거래 단위 데이터는 내보내지 않고 집계만 낸다.

    all_history는 과거 기록까지 포함한 분리 집계(참고용)이고,
    new_since_start는 사전 등록 시각 이후 진입·종료한 새 표본만으로,
    판정은 이쪽 종료 100건부터 평균 R·PF 중심으로 한다.
    """
    closed = {"btc": [], "gold": []}
    closed_new = {"btc": [], "gold": []}
    for row in rows:
        asset = _btc_gold_asset(row.get("symbol"))
        if asset is None:
            continue
        closed[asset].append(row)
        entry_when, closed_when = row.get("entry_when"), row.get("closed_when")
        if (entry_when is not None and closed_when is not None
                and entry_when >= BTC_GOLD_START and closed_when >= BTC_GOLD_START):
            closed_new[asset].append(row)
    open_all: Dict[str, Optional[int]] = {"btc": None, "gold": None}
    open_new: Dict[str, Optional[int]] = {"btc": None, "gold": None}
    if open_signals is not None:
        open_all = {"btc": 0, "gold": 0}
        open_new = {"btc": 0, "gold": 0}
        for sig in open_signals:
            asset = _btc_gold_asset(sig.get("symbol"))
            if asset is None:
                continue
            open_all[asset] += 1
            entry_when = _parse_time(str(sig.get("entry_time") or ""))
            if entry_when is not None and entry_when >= BTC_GOLD_START:
                open_new[asset] += 1

    def asset_block(asset: str, label: str) -> Dict[str, Any]:
        return {
            "label": label,
            "symbols": sorted(BTC_GOLD_BASES[asset]),
            "all_history": _btc_gold_scope(closed[asset], open_all[asset]),
            "new_since_start": _btc_gold_scope(closed_new[asset], open_new[asset]),
        }

    combined_all = _btc_gold_scope(
        closed["btc"] + closed["gold"],
        None if open_all["btc"] is None else open_all["btc"] + open_all["gold"])
    combined_new = _btc_gold_scope(
        closed_new["btc"] + closed_new["gold"],
        None if open_new["btc"] is None else open_new["btc"] + open_new["gold"])
    return {
        "started_at": BTC_GOLD_START.isoformat(),
        "target_n": BTC_GOLD_TARGET_N,
        "source": "ai_trades.csv 기존 신호 기록 분리 집계 (기록 전용, 신호 생성·차단 없음)",
        "btc": asset_block("btc", "BTC"),
        "gold": asset_block("gold", "골드(XAU 계열)"),
        "combined": {
            "label": "BTC+골드 합산",
            "symbols": sorted(BTC_GOLD_BASES["btc"] | BTC_GOLD_BASES["gold"]),
            "all_history": combined_all,
            "new_since_start": combined_new,
        },
        "note": "기록 전용 BTC·골드 섀도. 실제 신호 생성·차단·진입·청산·주문·운영 규칙 변경 없음. "
                "all_history는 과거 기록까지 포함한 분리 집계(참고용)이고, 판정은 사전 등록 시각 "
                "이후 진입·종료한 new_since_start 새 표본만으로 한다. 종목별 종료 100건 미만은 "
                "judgeable=false, 판정 보류. 판정은 승률이 아니라 평균 R·Profit Factor 중심이며, "
                "평균 R은 수수료 차감 후, 슬리피지·펀딩비 미차감. 판정 후에도 운영 반영은 별도 승인.",
    }


def scorecard(ai_csv: Path, grade_log: Optional[Dict[str, Dict[str, str]]] = None,
              open_signals: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """판정별(찬성/반대) 성과와 위원별 '맞힌 비율'.

    위원이 맞혔다 = ENTER 했는데 이겼거나, SKIP 했는데 졌다.
    선택 편향 확인용으로 판정×방향·종목·종료 월·국면 교차표와
    등급×판정 교차표, 위원 투표 조합별 집계를 함께 낸다.
    등급은 grade_log(진입 때 매긴 등급)를 symbol+entry_time으로 연결하며,
    연결되지 않거나 '-'인 건은 '등급없음'으로 묶는다.
    기록 전용 집계이며 거래 규칙·주문에는 영향을 주지 않는다.
    거래 단위 데이터는 내보내지 않고 집계만 낸다.
    """
    grade_log = grade_log or {}
    by_verdict: Dict[str, Dict[str, Any]] = {}
    by_verdict_direction: Dict[str, Dict[str, Dict[str, Any]]] = {}
    by_verdict_symbol: Dict[str, Dict[str, Dict[str, Any]]] = {}
    by_verdict_month: Dict[str, Dict[str, Dict[str, Any]]] = {}
    by_grade_verdict: Dict[str, Dict[str, Dict[str, Any]]] = {}
    vote_patterns: Dict[str, Dict[str, Any]] = {}
    vote_enter_counts: Dict[str, Dict[str, Any]] = {}
    symbol_counts: Dict[str, int] = {}
    rows = []
    members: Dict[str, Dict[str, int]] = {}
    total = _bucket()
    if ai_csv.exists():
        with ai_csv.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                r = to_float(row.get("net_r"))
                if r is None:
                    continue
                win = r > 0
                _add(total, r, win)
                verdict = (row.get("ai_verdict") or "NONE").strip() or "NONE"
                _add(by_verdict.setdefault(verdict, _bucket()), r, win)
                direction = (row.get("direction") or "").strip().lower() or "unknown"
                symbol = (row.get("symbol") or "").strip().upper() or "UNKNOWN"
                closed_at = (row.get("closed_at") or "").strip()
                month = closed_at[:7] if len(closed_at) >= 7 and closed_at[4] == "-" else "unknown"
                rows.append({"r": r, "win": win, "verdict": verdict,
                             "direction": direction, "symbol": symbol, "month": month,
                             "when": _parse_time(row.get("entry_time") or closed_at),
                             "entry_when": _parse_time(row.get("entry_time") or ""),
                             "closed_when": _parse_time(closed_at)})
                symbol_counts[symbol] = symbol_counts.get(symbol, 0) + 1
                # 등급×판정: 진입 때 매긴 등급(grade_log)을 symbol+entry_time으로 연결.
                # 등급 기록이 시작되기 전 거래와 '-'는 '등급없음'으로 묶는다(소급 채점 없음).
                entry_time = (row.get("entry_time") or "").strip()
                raw_symbol = (row.get("symbol") or "").strip()
                log_row = (grade_log.get(f"crypto-{raw_symbol}-{entry_time}")
                           or grade_log.get(f"crypto-{symbol}-{entry_time}") or {})
                grade = (log_row.get("grade") or "").strip().upper()
                grade = grade if grade in ("A", "B", "C") else "등급없음"
                rows[-1]["grade"] = grade
                _add(by_grade_verdict.setdefault(grade, {}).setdefault(verdict, _bucket()), r, win)
                # 위원 투표 조합: MEMBER_COLUMNS 순서대로 ENTER/SKIP/무효(-) 패턴.
                pattern_parts = []
                enter_votes = 0
                valid_votes = 0
                for col, label in MEMBER_COLUMNS.items():
                    decision = (row.get(f"{col}_decision") or "").strip().upper()
                    if decision not in ("ENTER", "SKIP"):
                        pattern_parts.append(f"{label}:-")
                        continue
                    pattern_parts.append(f"{label}:{'ENTER' if decision == 'ENTER' else 'SKIP'}")
                    valid_votes += 1
                    enter_votes += int(decision == "ENTER")
                    m = members.setdefault(label, {"n": 0, "correct": 0, "enter": 0})
                    m["n"] += 1
                    m["enter"] += int(decision == "ENTER")
                    m["correct"] += int((decision == "ENTER") == win)
                if valid_votes:
                    _add(vote_patterns.setdefault("|".join(pattern_parts), _bucket()), r, win)
                    _add(vote_enter_counts.setdefault(f"{enter_votes}/{valid_votes}", _bucket()),
                         r, win)
    # 종목 교차표는 표본 많은 상위 10개 종목만 따로 두고 나머지는 OTHER로 묶는다.
    top_symbols = {sym for sym, _ in sorted(symbol_counts.items(),
                                            key=lambda kv: (-kv[1], kv[0]))[:10]}
    by_verdict_regime: Dict[str, Dict[str, Dict[str, Any]]] = {}
    regime_by_date = _btc_regime_by_date()
    for row in rows:
        r, win, verdict = row["r"], row["win"], row["verdict"]
        direction, symbol, month = row["direction"], row["symbol"], row["month"]
        _add(by_verdict_direction.setdefault(verdict, {}).setdefault(direction, _bucket()), r, win)
        sym_key = symbol if symbol in top_symbols else "OTHER"
        _add(by_verdict_symbol.setdefault(verdict, {}).setdefault(sym_key, _bucket()), r, win)
        _add(by_verdict_month.setdefault(verdict, {}).setdefault(month, _bucket()), r, win)
        when = row["when"]
        regime = regime_by_date.get(when.date().isoformat()) if when else None
        _add(by_verdict_regime.setdefault(verdict, {}).setdefault(regime or "unknown", _bucket()), r, win)
    # 지표 겹침: 진입 직전 완료 일봉으로 계산한 지표 구간별 집계(기록 전용).
    # 종목별 공개 일봉·펀딩비를 한 번씩만 조회하고, 실패한 종목은 unknown 칸으로만 센다.
    indicator_overlap: Dict[str, Dict[str, Dict[str, Any]]] = {}
    symbol_cache: Dict[str, Optional[Dict[str, Any]]] = {}
    virtual_classified: List[Dict[str, Any]] = []
    trendline_classified: List[Dict[str, Any]] = []
    for row in rows:
        symbol = row["symbol"]
        if symbol not in symbol_cache:
            symbol_cache[symbol] = _symbol_indicators(symbol)
        labels = _indicator_buckets(symbol_cache[symbol], row.get("entry_when"))
        entry_when = row.get("entry_when")
        if entry_when is not None and entry_when >= VIRTUAL_BLOCK_START:
            virtual_classified.append({
                "r": row["r"], "win": row["win"], "grade": row.get("grade"),
                "volume_ratio_band": labels.get("volume_ratio_band")})
        closed_when = row.get("closed_when")
        if (entry_when is not None and closed_when is not None
                and entry_when >= TRENDLINE_START
                and closed_when >= TRENDLINE_START):
            trendline_classified.append({
                "r": row["r"], "win": row["win"],
                "direction": row["direction"],
                "label": _trendline_label(symbol_cache[symbol], entry_when,
                                          row["direction"])})
        for ind, label in labels.items():
            cell = indicator_overlap.setdefault(ind, {}).setdefault(
                label, {"overall": _bucket(), "by_direction": {}, "by_verdict": {}})
            _add(cell["overall"], row["r"], row["win"])
            _add(cell["by_direction"].setdefault(row["direction"], _bucket()),
                 row["r"], row["win"])
            _add(cell["by_verdict"].setdefault(row["verdict"], _bucket()),
                 row["r"], row["win"])
    return {
        "market": "crypto",
        "source": "ai_trades.csv",
        "overall": _finish(total),
        "by_ai_verdict": {k: _finish(v) for k, v in sorted(by_verdict.items())},
        "crosstab": {
            "by_verdict_direction": _nested_finish(by_verdict_direction),
            "by_verdict_symbol": _nested_finish(by_verdict_symbol),
            "by_verdict_month": _nested_finish(by_verdict_month),
            "by_verdict_regime": _nested_finish(by_verdict_regime),
            "by_grade_verdict": _nested_finish(by_grade_verdict),
            "note": "선택 편향 확인용 기록 전용 교차표. 각 칸 n·승률·평균 R·Profit Factor, "
                    "judgeable=false(표본 100건 미만)는 판정 보류. 종목은 상위 10개 외 OTHER. "
                    "국면은 진입일 BTC 일봉 라벨(신호일 이전 봉만으로 판정: 고변동/추세/횡보/전환, "
                    "조회 실패·라벨 없음은 unknown). "
                    "등급×판정은 진입 때 매긴 등급(grade_log, symbol+entry_time 연결) 기준이며, "
                    "등급 기록 시작 전 거래와 '-'는 등급없음으로 묶는다(소급 채점 없음).",
        },
        "vote_combinations": {
            "member_order": list(MEMBER_COLUMNS.values()),
            "patterns": {k: _finish_cross(v) for k, v in sorted(
                vote_patterns.items(), key=lambda kv: (-kv[1]["n"], kv[0]))},
            "by_enter_count": {k: _finish_cross(v) for k, v in sorted(vote_enter_counts.items())},
            "note": "위원 투표 조합별 기록 전용 집계. 패턴은 member_order 순서로 "
                    "위원:ENTER/SKIP/-(무효·미참여). by_enter_count는 ENTER수/유효투표수. "
                    "각 칸 n·승률·평균 R·Profit Factor, judgeable=false(100건 미만)는 판정 보류. "
                    "과거 데이터에서 찾은 조합은 새 표본에서 다시 검증해야 한다.",
        },
        "indicator_overlap": {
            ind: {label: {"overall": _finish_cross(cell["overall"]),
                          "by_direction": {k: _finish_cross(v) for k, v in
                                           sorted(cell["by_direction"].items())},
                          "by_verdict": {k: _finish_cross(v) for k, v in
                                         sorted(cell["by_verdict"].items())}}
                  for label, cell in sorted(labels.items())}
            for ind, labels in sorted(indicator_overlap.items())
        },
        "indicator_overlap_note": "진입 직전 완료 일봉(봉 시작+1일<=진입 시각)만으로 계산한 "
                                  "지표 구간별 기록 전용 집계. 미래 정보 없음. VWAP20 위치·돌파, "
                                  "RSI14 구간·50선 교차, EMA60 위치, MACD 히스토그램 부호, "
                                  "ADX14 구간, ATR% 구간, 거래량 배수(직전 20일 평균 대비), "
                                  "펀딩비 부호(진입 이전 마지막 값). 각 칸 n·승률·평균 R·PF, "
                                  "judgeable=false(100건 미만)는 판정 보류. 조회 실패·자료 부족은 "
                                  "unknown. 과거 데이터에서 찾은 조건은 새 표본에서 다시 검증해야 한다.",
        "matched_pairs": _matched_pairs(rows),
        "virtual_block_shadow": _virtual_block_shadow(virtual_classified),
        "ict_record": _ict_record(ai_csv.parent),
        "btc_gold_shadow": _btc_gold_shadow(rows, open_signals),
        "trendline_shadow": _trendline_shadow(trendline_classified),
        "members": {
            k: {"n": v["n"], "accuracy": round(v["correct"] / v["n"], 3) if v["n"] else None,
                "enter_rate": round(v["enter"] / v["n"], 3) if v["n"] else None}
            for k, v in sorted(members.items())
        },
        "note": "accuracy = ENTER 후 승리 또는 SKIP 후 패배 비율. 표본이 적은 항목은 참고만.",
    }


# ───────────────────────── 실행 ─────────────────────────

def write_if_changed(path: Path, payload: Dict[str, Any]) -> bool:
    """generated_at 만 바뀐 경우는 쓰지 않아 불필요한 커밋을 막는다."""
    old = load_json(path)
    if isinstance(old, dict):
        a = {k: v for k, v in old.items() if k != "generated_at"}
        b = {k: v for k, v in payload.items() if k != "generated_at"}
        if a == b:
            return False
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kr-root", default=str(ROOT),
                    help="kr_stock/ 이 있는 폴더 (워크플로에서는 주식 브랜치 최신본을 풀어서 넘김)")
    args = ap.parse_args()
    kr_root = Path(args.kr_root)

    now = datetime.now(KST).isoformat(timespec="seconds")
    state = load_json(ROOT / "gate_state.json") or {}
    kr = load_json(kr_root / "kr_stock" / "signals.json") or {}

    sector_map = (load_json(kr_root / "kr_stock" / "sector_map.json") or {}).get("sectors", {})
    signals = coin_signals(state) + kr_signals(kr, kr_root / "kr_stock" / "quant", sector_map)
    signals.sort(key=lambda s: str(s.get("created_at") or ""), reverse=True)

    TEAM_DIR.mkdir(exist_ok=True)
    changed = write_if_changed(TEAM_DIR / "signals.json", {
        "team_version": TEAM_VERSION,
        "generated_at": now,
        "grade_rule": {
            "crypto": (f"같은 버전·방향·점수 과거 거래 {team_history.MIN_N}건 이상일 때 평균 "
                       f"+{team_history.GRADE_A_R}R 이상 A, 0R 이상 B, 미만 C. 부족하면 null"),
            "crypto_score": "규칙 점수(0~6)를 100점 환산 (참고용, 등급과 무관). AI 의견은 votes에만 기록",
            "kr_stock_close": (f"종가 베팅: 퀀트 백테스트 비슷한 사례(similar.py) 통과 + 거래당 평균 "
                               f"+{kr_grade.CLOSE_A}% 이상 A, 0% 초과 B, 그 외 C. 당일 데이터 갱신 전이면 null"),
            "kr_stock_swing_long": (f"단기·중장기: 같은 유형 실전 종료 {kr_grade.MIN_N_LIVE}건 이상일 때 "
                                    f"거래당 평균 +{kr_grade.LIVE_A}% 이상 A, 0% 이상 B, 미만 C. 부족하면 null")},
        "count": {"crypto": sum(s["market"] == "crypto" for s in signals),
                  "kr_stock": sum(s["market"] == "kr_stock" for s in signals)},
        "signals": signals,
    })
    log_path = TEAM_DIR / "grade_log.csv"
    added = grader.update_log(log_path, signals, now)
    changed |= bool(added)
    by_grade = grader.score_by_grade(grader.read_log(log_path), grader.crypto_results(ROOT),
                                     grader.kr_results(kr.get("closed") or []))
    changed |= write_if_changed(TEAM_DIR / "scorecard.json", {
        "team_version": TEAM_VERSION,
        "generated_at": now,
        "crypto": scorecard(ROOT / "ai_trades.csv", grader.read_log(log_path),
                            [{"symbol": sym, "entry_time": (slot or {}).get("entry_time")}
                             for sym, slot in (state.get("active_slots") or {}).items()]),
        "kr_stock": {"source": "kr_stock/signals.json closed (무효·미진입 제외, 왕복 비용 0.23% 반영)",
                     "by_type": kr_grade.live_record(kr.get("closed") or []),
                     "sector": kr_grade.sector_record(kr.get("active") or [], kr.get("closed") or [], sector_map),
                     "chase_shadow": kr_grade.chase_record(kr.get("active") or [], kr.get("closed") or [])},
        "by_grade": by_grade,
    })
    print(f"signals: {len(signals)} (changed={changed})")


if __name__ == "__main__":
    main()
