#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gate.io USDT Futures Signal Bot - version 6.0 (Chase & Weak-Trend Filters)
- Telegram signal-only bot; it does NOT place orders.
- 1h trend (EMA50/EMA200 + RSI + ADX) + 15m pullback/reclaim entry confirmation.
- Reduced SL (1.2 ATR = -0.8R) & Increased RRR (TP1 1.5 ATR = +1.25R with 50% partial profit lock).
- 15m EMA21 Trailing Stop after TP1 reach + accurate blended R accounting.
- Balanced entry thresholds to prevent signal starvation while preserving win rate.
- v5: quality score counts only optional factors (0~6); mandatory filters are pass/fail only.
- v6: 1H ADX >= 20, long min score 3, no chasing entries (long 15m RSI <= 62 & 1h RSI <= 64, short 15m RSI >= 38).
- AI committee (Gemini + Groq) reviews each new signal for reference/logging only (ai_committee.py).
"""

import csv
import json
import logging
import html
import math
import os
import collections
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

try:
    import ai_committee
except Exception:
    ai_committee = None

# ───────────────────────────── Configuration ─────────────────────────────
TELEGRAM_TOKEN = os.getenv("GATE_TELEGRAM_TOKEN") or os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("GATE_TELEGRAM_CHAT_ID") or os.getenv("CHAT_ID")

BASE_URL = "https://api.gateio.ws/api/v4/futures/usdt"
STATE_FILE = Path(os.getenv("STATE_FILE", "gate_state.json"))
TRADES_FILE = Path(os.getenv("TRADES_FILE", "trades.csv"))
LOG_FILE = Path(os.getenv("LOG_FILE", "gate_signal_bot.log"))

MAX_SLOTS = 8
MAX_CRYPTO_SLOTS = 6          # 코인 최대 6개 → 주식·지수·원자재용 최소 2자리 유지
MAX_CANDIDATES = 60           # 탐색 후보 확대 (40 -> 60)
SCAN_BUDGET_SEC = 150
MIN_CHANGE_PCT = 1.5
MIN_QUOTE_VOLUME = 200_000.0
LEVERAGED_TOKEN_RE = re.compile(r"\d+[LS]_USDT$")

# ----------------- Strategy v5 Parameters -----------------
STRATEGY_VERSION = 6          # v6: ADX 20·롱 점수 3·추격 진입 제외 (통계는 v6 거래부터 새로 집계, v5 기록은 CSV에 보존)

# Risk & RRR Structure
ATR_SL = 1.2                  # 손절 폭 축소 (1.2 ATR)
ATR_TP_MULTS = (1.5, 3.0, 5.0)# TP1(1.5 ATR = +1.25R), TP2(3.0 ATR = +2.5R), TP3(5.0 ATR = +4.17R)
TP1_CLOSE_PCT = 0.5           # TP1 도달 시 50% 분할 익절 반영
PROFIT_LOCK_ATR = 0.15        # TP1 달성 후 잔여 물량 스탑을 Entry + 0.15 ATR(본절+수수료)로 이동
TP2_LOCK_ATR = 1.5            # TP2 달성 후 잔여 물량 스탑을 +1.5 ATR(TP1 가격)로 상향

# Cooldown & Anti-Whipsaw
COOLDOWN_HOURS = 2            # 일반 청산 쿨다운
SL_COOLDOWN_HOURS = 4         # 손절(SL) 발생 시 동일 방향 쿨다운 (4시간)
MAX_DAILY_SL_LOCKOUT = 2      # 24시간 내 2회 이상 SL 발생 종목 락아웃

# Filters & Indicators (신호 빈도 정상화 조정)
ADX_MIN_1H = 20.0             # 1시간 ADX 기준 (v6: 17.5 -> 20. v5 기록에서 20 미만 26건 승률 42%, -5.4R)
BODY_RATIO_MIN = 0.32         # 15분봉 캔들 몸통 비율 (0.35 -> 0.32)
MIN_VOLUME_SURGE = 1.05
MAX_EMA_DISTANCE_ATR = 1.35   # EMA21 이격 허용치 (1.25 -> 1.35)

# 품질 점수 (v5): 필수 조건(추세 정렬·눌림 재돌파·BTC 필터)은 통과/탈락만 판단하고 점수에 넣지 않음.
# 선택 항목만 채점 → ADX 최대 2 + 거래량 최대 2 + EMA 기울기 1 + 캔들 몸통 1 = 최대 6점
ADX_GOOD_1H = 20.0            # 1H ADX 20 이상 +1
ADX_STRONG_1H = 25.0          # 1H ADX 25 이상 +2
VOLUME_STRONG = 1.5           # 거래량 1.5배 이상 +2 (MIN_VOLUME_SURGE 이상은 +1)
SLOPE_GOOD_PCT = 0.06         # 1H EMA20 기울기 ±0.06% 이상 +1
BODY_STRONG = 0.48            # 15M 캔들 몸통 비율 0.48 이상 +1
MAX_SCORE = 6
MIN_SCORE_LONG = 3            # 롱 최소 점수 (v6: 2 -> 3. v5 기록에서 2점 29건 -2.7R)
MIN_SCORE_SHORT = 2           # 숏 최소 점수 (기존 6/9 보다 조금 엄격, 예전처럼 하려면 1)
# v6 추격 진입 제외: 롱 15M RSI 상한 68 -> 62, 1H 상한 70 -> 64, 숏 15M 하한 32 -> 38
# (v5 기록 366건: 추격 진입을 빼면 합계 +59.5R -> +67.1R, 최대 낙폭 25.9R -> 17.6R, 기록 전반·후반 모두 개선)
RSI_LONG_15M = (46.0, 62.0)   # 눌림목 직후 반등 구간 포착
RSI_SHORT_15M = (38.0, 54.0)  # 되돌림 직후 하락 구간 포착
RSI_LONG_1H = (48.0, 64.0)
RSI_SHORT_1H = (30.0, 54.0)
BTC_FILTER_ENABLED = True

MAX_SL_PCT = 7.0
FEE_ROUNDTRIP = 0.001
DRAW_BAND_R = 0.05

# 참고 레버리지: 격리 마진에서 청산가가 손절가보다 LIQ_BUFFER 배 이상 멀리 있도록 종목마다 계산
MAX_REFERENCE_LEVERAGE = 50   # 계산값이 이보다 크면 여기서 자름 (거래소 종목별 최대치도 함께 적용)
MIN_REFERENCE_LEVERAGE = 1
LIQ_BUFFER = 1.5              # 청산 거리 ≥ 손절폭 × 1.5 (꼬리·슬리피지 여유)
DEFAULT_MAINT_RATE = 0.005    # 거래소에서 유지증거금률을 못 받아오면 쓰는 값
RISK_PER_TRADE_PCT = 1.0      # 포지션 크기 안내용: 손절 1회에 계좌의 몇 %를 잃을지
# 권장 레버리지 = 최대 안전 레버리지 × 종목 상황 감산 (해당하는 것끼리 곱함)
LEV_LOW_LIQUIDITY = ((2_000_000, 0.5, "거래대금 적음"), (10_000_000, 0.75, "거래대금 보통"))  # 24h USDT 미만이면
LEV_BIG_MOVE = ((10.0, 0.6, "24h 급등락"), (5.0, 0.8, "24h 큰 변동"))                         # |24h 변동%| 이상이면
AI_IN_MESSAGE = os.getenv("AI_IN_MESSAGE", "0") == "1"
SIGNAL_CHART_ENABLED = os.getenv("SIGNAL_CHART_ENABLED", "1") == "1"
STRONG_VOLUME_SURGE = 1.5     # 거래량 이 배수 이상이면 ⭐ 강한 신호 표시 (진입 규칙과 무관, 표시·집계용)
STRONG_SINCE = "2026-11-23"   # ⭐ 표시를 시작한 날(UTC). 이후 거래만 따로 집계해 실전 검증
LEV_ATR_EXPANSION = (1.5, 0.7, "변동성 급증")                                                  # 1H ATR 이 하루 전의 몇 배 이상이면

ROTATE_HOURS = 18
ROTATE_MIN_PROFIT_PCT = 0.5
TIME_STOP_HOURS = 24
SL_OPPOSITE_COOLDOWN_SECONDS = 900
MAX_PER_THEME = 1
SHADOW_MAX_PER_RUN = 10      # 그림자 기록(shadow.py) 한 번 실행 최대 건수
REJECT_SHADOW_MAX_PER_RUN = 8  # 필터 탈락 신호 그림자 기록 한 번 실행 최대 건수 (필터 검증용)

DAILY_REPORT_ENABLED = True
DAILY_REPORT_HOUR_UTC = 0
FAIL_ALERT_THRESHOLD = 3
MISSING_TICKER_ALERT_AFTER = 3

BASE_CSV_FIELDS = [
    "closed_at", "symbol", "direction", "category", "leverage",
    "entry_time", "entry_price", "exit_price", "exit_reason",
    "holding_hours", "gross_r", "net_r", "mfe_r", "mae_r",
    "leverage_pct", "outcome",
]
ENTRY_AUDIT_FIELDS = [
    "strategy_version", "score", "required_score", "rsi_1h", "rsi_15m",
    "adx_1h", "volume_surge",
]
CSV_FIELDS = BASE_CSV_FIELDS
FULL_CSV_FIELDS = BASE_CSV_FIELDS + ENTRY_AUDIT_FIELDS
AUDIT_CSV_FIELDS = ["closed_at", "symbol"] + ENTRY_AUDIT_FIELDS
AUDIT_FILE = Path(os.getenv(
    "AUDIT_FILE",
    str(TRADES_FILE.with_name(f"{TRADES_FILE.stem}_audit.csv")),
))
LEGACY_CSV_FIELDS = BASE_CSV_FIELDS[:-1]

NUM_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣"]

STOCK_BASES = {
    "SKHYNIX", "TSLA", "AAPL", "NVDA", "MSFT", "AMZN", "META", "NFLX",
    "GOOGL", "BABA", "AMD", "INTC", "PLTR", "COIN", "MSTR", "CRCL",
    "SOXL", "SOXS", "TQQQ", "SQQQ", "GOOG", "AVGO", "MU", "TSM",
    "SMCI", "ORCL", "AMAT", "QCOM", "ARM", "HOOD", "SNDK", "NBIS",
    "SKHY", "SAMSUNG", "EWY", "KORU", "IREN", "AAOI", "ASTS", "LITE",
}
INDEX_BASES = {
    "SPX", "NAS", "NDX", "DJI", "US30", "US100", "NIKKEI", "VIX", "DAX",
    "SPY", "QQQ",
}
COMMODITY_BASES = {
    "CL", "GC", "SI", "HG", "NG", "XAU", "XAG", "WTI", "BRENT",
    "GOLD", "SILVER", "OIL", "NATGAS", "XAUT", "PAXG",
}

SESSION = requests.Session()
SESSION.headers.update({
    "Accept": "application/json",
    "User-Agent": "GateSignalBot/6.1",
})

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler()],
)

# ───────────────────────────── Common helpers ─────────────────────────────
def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(value: str, default: Optional[datetime] = None) -> datetime:
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return default or utcnow()


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def fmt_price(price: float) -> str:
    if price >= 1000:
        return f"{price:.2f}"
    if price >= 1:
        return f"{price:.4f}"
    if price >= 0.01:
        return f"{price:.5f}"
    return f"{price:.8f}"


def fmt_hours(hours: float) -> str:
    hours = max(0.0, hours)
    whole = int(hours)
    minutes = int((hours - whole) * 60)
    return f"{whole}시간 {minutes:02d}분"


def dir_tag(direction: str) -> str:
    return "🟢 롱" if direction == "LONG" else "🔴 숏"


def chart_link(symbol: str) -> str:
    return f"https://www.gate.com/futures/USDT/{symbol}"


def pct_move(direction: str, entry: float, price: float) -> float:
    if entry <= 0:
        return 0.0
    if direction == "LONG":
        return (price - entry) / entry * 100.0
    return (entry - price) / entry * 100.0


def r_move(direction: str, entry: float, price: float, risk: float) -> float:
    if risk <= 0:
        return 0.0
    if direction == "LONG":
        return (price - entry) / risk
    return (entry - price) / risk


def send_telegram(message: str, reply_to: Optional[int] = None) -> Optional[int]:
    """메시지를 보내고 message_id 를 돌려준다(실패 시 None). reply_to 가 있으면 그 메시지에 답장."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logging.warning("Telegram credentials are missing; message was not sent.")
        return None
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload: Dict[str, Any] = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_to:
        # 원래 시그널이 지워졌어도 알림은 그대로 나가게 한다
        payload["reply_parameters"] = {"message_id": int(reply_to), "allow_sending_without_reply": True}
    try:
        response = SESSION.post(url, json=payload, timeout=12)
        if response.status_code == 400 and "parse entities" in response.text:
            # HTML 형식 오류로 시그널이 통째로 사라지지 않도록 태그를 벗겨 한 번 더 보낸다
            logging.error("Telegram HTML parse failed, resending as plain text: %s", response.text[:300])
            payload.pop("parse_mode")
            payload["text"] = html.unescape(re.sub(r"</?[a-zA-Z][^<>]*>", "", message))[:4000]
            response = SESSION.post(url, json=payload, timeout=12)
        if response.status_code != 200:
            logging.error("Telegram send failed: %s %s", response.status_code, response.text[:300])
            return None
        try:
            return int(response.json()["result"]["message_id"])
        except (ValueError, KeyError, TypeError):
            return 0
    except requests.RequestException as exc:
        logging.error("Telegram request failed: %s", exc)
        return None


def send_telegram_message(message: str) -> bool:
    return send_telegram(message) is not None

# ───────────────────────────── State and CSV ──────────────────────────────
def default_state() -> Dict[str, Any]:
    return {
        "active_slots": {},
        "stats": {
            "wins": 0, "draws": 0, "losses": 0, "total": 0,
            "r_count": 0, "sum_r": 0.0, "win_r": 0.0,
            "loss_r": 0.0, "recent_r": [], "positive_count": 0,
        },
        "closed_symbols": {},
        "fail_count": 0,
        "last_report_date": "",
        "csv_stats_offset": None,
        "strategy_version": STRATEGY_VERSION,
    }


def load_state() -> Dict[str, Any]:
    state = default_state()
    if not STATE_FILE.exists():
        return state
    try:
        with STATE_FILE.open("r", encoding="utf-8") as handle:
            saved = json.load(handle)
        if not isinstance(saved, dict):
            return state
        for key in ("active_slots", "closed_symbols"):
            if isinstance(saved.get(key), dict):
                state[key] = saved[key]
        if isinstance(saved.get("stats"), dict):
            state["stats"].update(saved["stats"])

        old_closed = saved.get("closed_symbols", {})
        normalized_closed = {}
        if isinstance(old_closed, list):
            for symbol in old_closed:
                normalized_closed[str(symbol)] = {
                    "time": utcnow().isoformat(), "direction": "LONG", "reason": "SL"
                }
        elif isinstance(old_closed, dict):
            for symbol, value in old_closed.items():
                if isinstance(value, str):
                    normalized_closed[str(symbol)] = {
                        "time": value, "direction": "LONG", "reason": "SL"
                    }
                elif isinstance(value, dict):
                    normalized_closed[str(symbol)] = value
        state["closed_symbols"] = normalized_closed
        for key in ("fail_count", "last_report_date", "csv_stats_offset", "strategy_version"):
            if key in saved:
                state[key] = saved[key]
        for key in ("last_scan", "scan_agg", "shadow_recent", "reject_recent"):  # 표시·리포트·그림자 기록 중복 방지용 (예전엔 매번 지워졌음)
            if isinstance(saved.get(key), dict):
                state[key] = saved[key]
    except Exception as exc:
        logging.exception("Unable to load state file: %s", exc)
        try:
            os.replace(STATE_FILE, STATE_FILE.with_suffix(STATE_FILE.suffix + ".corrupt"))
        except OSError:
            pass
    return state


def save_state(state: Dict[str, Any]) -> None:
    tmp_path = STATE_FILE.with_suffix(STATE_FILE.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
    os.replace(tmp_path, STATE_FILE)


def append_trade_csv(row: Dict[str, Any]) -> None:
    exists = TRADES_FILE.exists() and TRADES_FILE.stat().st_size > 0
    with TRADES_FILE.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})

    audit_exists = AUDIT_FILE.exists() and AUDIT_FILE.stat().st_size > 0
    try:
        with AUDIT_FILE.open("a", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=AUDIT_CSV_FIELDS, extrasaction="ignore")
            if not audit_exists:
                writer.writeheader()
            writer.writerow({field: row.get(field, "") for field in AUDIT_CSV_FIELDS})
    except OSError:
        logging.exception("Unable to append strategy audit row to %s", AUDIT_FILE)


def read_trade_csv() -> List[Dict[str, Any]]:
    if not TRADES_FILE.exists():
        return []
    records: List[Dict[str, Any]] = []
    with TRADES_FILE.open("r", newline="", encoding="utf-8-sig") as handle:
        for raw in csv.reader(handle):
            if not raw or not any(str(value).strip() for value in raw):
                continue
            if raw[0].strip().lower() == "closed_at":
                continue
            if len(raw) == 15:
                record = dict(zip(LEGACY_CSV_FIELDS, raw))
            elif len(raw) == len(BASE_CSV_FIELDS):
                record = dict(zip(BASE_CSV_FIELDS, raw))
            elif len(raw) == len(FULL_CSV_FIELDS):
                record = dict(zip(FULL_CSV_FIELDS, raw))
            else:
                continue
            for field in FULL_CSV_FIELDS:
                record.setdefault(field, "")
            try:
                record["net_r"] = float(record["net_r"])
                record["gross_r"] = safe_float(record.get("gross_r"))
                record["mfe_r"] = safe_float(record.get("mfe_r"))
                record["mae_r"] = safe_float(record.get("mae_r"))
                record["holding_hours"] = safe_float(record.get("holding_hours"))
                record["leverage_pct"] = safe_float(record.get("leverage_pct"))
            except (TypeError, ValueError):
                continue
            records.append(record)

    if AUDIT_FILE.exists():
        audit_by_trade: Dict[Tuple[str, str], Dict[str, str]] = {}
        try:
            with AUDIT_FILE.open("r", newline="", encoding="utf-8-sig") as handle:
                for audit in csv.DictReader(handle):
                    key = (str(audit.get("closed_at", "")), str(audit.get("symbol", "")))
                    if key[0] and key[1]:
                        audit_by_trade[key] = audit
        except OSError:
            pass
        for record in records:
            audit = audit_by_trade.get((str(record.get("closed_at", "")), str(record.get("symbol", ""))))
            if audit:
                for field in ENTRY_AUDIT_FIELDS:
                    if audit.get(field, "") != "":
                        record[field] = audit[field]
    return records


def classify_trade(net_r: float) -> str:
    if net_r > DRAW_BAND_R:
        return "win"
    if net_r < -DRAW_BAND_R:
        return "loss"
    return "draw"


def calculate_stats(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    stats = {
        "wins": 0, "draws": 0, "losses": 0, "total": 0,
        "r_count": 0, "sum_r": 0.0, "win_r": 0.0,
        "loss_r": 0.0, "recent_r": [], "positive_count": 0,
        "directional": {},
    }
    for record in records:
        net_r = safe_float(record.get("net_r"))
        outcome = classify_trade(net_r)
        stats["total"] += 1
        stats[{"win": "wins", "draw": "draws", "loss": "losses"}[outcome]] += 1
        stats["r_count"] += 1
        stats["sum_r"] += net_r
        if net_r > 0:
            stats["positive_count"] += 1
            stats["win_r"] += net_r
        elif net_r < 0:
            stats["loss_r"] += abs(net_r)
        stats["recent_r"].append(round(net_r, 3))
    stats["recent_r"] = stats["recent_r"][-50:]
    for side in ("LONG", "SHORT"):
        subset = [record for record in records if record.get("direction") == side]
        side_wins = sum(1 for record in subset if classify_trade(safe_float(record.get("net_r"))) == "win")
        side_draws = sum(1 for record in subset if classify_trade(safe_float(record.get("net_r"))) == "draw")
        side_losses = sum(1 for record in subset if classify_trade(safe_float(record.get("net_r"))) == "loss")
        side_profit = sum(max(0.0, safe_float(record.get("net_r"))) for record in subset)
        side_loss = sum(abs(min(0.0, safe_float(record.get("net_r")))) for record in subset)
        side_total = len(subset)
        decisive = side_wins + side_losses
        stats["directional"][side] = {
            "total": side_total,
            "wins": side_wins,
            "draws": side_draws,
            "losses": side_losses,
            "win_rate": side_wins / decisive * 100.0 if decisive else 0.0,
            "avg_r": sum(safe_float(record.get("net_r")) for record in subset) / side_total if side_total else 0.0,
            "pf": side_profit / side_loss if side_loss else 0.0,
        }
    strong = [r for r in records if safe_float(r.get("volume_surge")) >= STRONG_VOLUME_SURGE]
    stats["strong"] = {
        "all": subset_summary(strong),
        "since": subset_summary([r for r in strong if str(r.get("closed_at", "")) >= STRONG_SINCE]),
    }
    return stats


def subset_summary(subset: List[Dict[str, Any]]) -> Dict[str, Any]:
    rs = [safe_float(r.get("net_r")) for r in subset]
    wins = sum(1 for v in rs if classify_trade(v) == "win")
    decisive = wins + sum(1 for v in rs if classify_trade(v) == "loss")
    return {
        "total": len(rs),
        "win_rate": wins / decisive * 100.0 if decisive else 0.0,
        "avg_r": sum(rs) / len(rs) if rs else 0.0,
        "sum_r": sum(rs),
    }


def sync_stats_from_csv(state: Dict[str, Any]) -> Dict[str, Any]:
    records = read_trade_csv()
    current_records = [
        record for record in records
        if int(safe_float(record.get("strategy_version"), 0)) == STRATEGY_VERSION
    ]
    stats = calculate_stats(current_records)
    stats["strategy_version"] = STRATEGY_VERSION
    stats["csv_rows"] = len(records)
    stats["excluded_other_versions"] = len(records) - len(current_records)
    stats["first_closed_at"] = current_records[0].get("closed_at", "") if current_records else ""
    stats["last_closed_at"] = current_records[-1].get("closed_at", "") if current_records else ""
    state["stats"] = stats
    return stats


def build_stats_line(stats: Dict[str, Any]) -> str:
    total = int(stats.get("total", 0))
    wins = int(stats.get("wins", 0))
    draws = int(stats.get("draws", 0))
    losses = int(stats.get("losses", 0))
    decisive = wins + losses
    win_rate = wins / decisive * 100.0 if decisive else 0.0
    avg_r = stats.get("sum_r", 0.0) / total if total else 0.0
    loss_r = stats.get("loss_r", 0.0)
    pf = stats.get("win_r", 0.0) / loss_r if loss_r > 0 else 0.0
    recent = stats.get("recent_r", [])[-20:]
    recent_sum = sum(recent)
    positive_rate = stats.get("positive_count", wins) / total * 100.0 if total else 0.0
    directional = stats.get("directional", {})
    long_stats = directional.get("LONG", {})
    short_stats = directional.get("SHORT", {})
    long_line = (
        f"롱 {long_stats.get('win_rate', 0.0):.1f}% / PF {long_stats.get('pf', 0.0):.2f} "
        f"/ 평균 {long_stats.get('avg_r', 0.0):+.2f}R"
    )
    short_line = (
        f"숏 {short_stats.get('win_rate', 0.0):.1f}% / PF {short_stats.get('pf', 0.0):.2f} "
        f"/ 평균 {short_stats.get('avg_r', 0.0):+.2f}R"
    )
    first_closed = str(stats.get("first_closed_at", ""))[:10]
    last_closed = str(stats.get("last_closed_at", ""))[:10]
    period = f"{first_closed}~{last_closed} UTC" if first_closed else f"신규 v{STRATEGY_VERSION} 거래 대기"
    judge = " · 판정 보류(100건 미만)" if total < 100 else ""
    return "\n".join([
        f"📈 <b>[코인] 전략 v{int(stats.get('strategy_version', STRATEGY_VERSION))} 성적</b> <i>{period}{judge}</i>",
        f"<code>{total}전 {wins}승 {draws}무 {losses}패</code>",
        f"<code>승률 {win_rate:.1f}% (무 제외)</code>",
        f"<code>순플러스 종료 {positive_rate:.1f}% | 평균 R {avg_r:+.2f} | PF {pf:.2f}</code>",
        f"<code>{long_line}</code>",
        f"<code>{short_line}</code>",
        f"<code>최근 {len(recent)}전 {recent_sum:+.1f}R</code>",
    ] + strong_stats_lines(stats))


def strong_stats_lines(stats: Dict[str, Any]) -> List[str]:
    strong = stats.get("strong")
    if not strong:
        return []
    def fmt(label: str, item: Dict[str, Any]) -> str:
        if not item.get("total"):
            return f"<code>{label} 0건</code>"
        return (f"<code>{label} {item['total']}건 | 승률 {item['win_rate']:.0f}% | "
                f"평균 {item['avg_r']:+.2f}R | 합계 {item['sum_r']:+.1f}R</code>")
    return [
        f"⭐ <b>강한 신호 (거래량 {STRONG_VOLUME_SURGE:g}배↑)</b>",
        fmt("전체", strong.get("all", {})),
        fmt(f"{STRONG_SINCE[5:].replace('-', '/')} 이후", strong.get("since", {})),
    ]

# ───────────────────────────── Gate API ──────────────────────────────────
def api_get(path: str, params: Optional[Dict[str, Any]] = None) -> Optional[Any]:
    try:
        response = SESSION.get(f"{BASE_URL}{path}", params=params, timeout=12)
        if response.status_code == 200:
            return response.json()
    except requests.RequestException:
        pass
    return None


def fetch_tickers() -> List[Dict[str, Any]]:
    data = api_get("/tickers")
    return data if isinstance(data, list) else []


def parse_candles(raw: Any) -> List[Dict[str, float]]:
    candles: List[Dict[str, float]] = []
    for item in raw or []:
        try:
            candles.append({
                "t": int(item["t"]),
                "o": float(item["o"]),
                "h": float(item["h"]),
                "l": float(item["l"]),
                "c": float(item["c"]),
                "v": float(item.get("v", 0) or 0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    candles.sort(key=lambda candle: candle["t"])
    return candles


def fetch_completed_candles(symbol: str, interval: str, seconds: int,
                            now_ts: int, limit: int = 150) -> List[Dict[str, float]]:
    raw = api_get("/candlesticks", {
        "contract": symbol,
        "interval": interval,
        "limit": limit,
    })
    return [candle for candle in parse_candles(raw) if candle["t"] + seconds <= now_ts]


def fetch_completed_5m(symbol: str, from_ts: int, now_ts: int) -> List[Dict[str, float]]:
    if from_ts >= now_ts:
        return []
    raw = api_get("/candlesticks", {
        "contract": symbol,
        "interval": "5m",
        "from": int(from_ts),
        "to": int(now_ts),
    })
    return [candle for candle in parse_candles(raw) if candle["t"] >= from_ts and candle["t"] + 300 <= now_ts]

# ───────────────────────────── Indicators ─────────────────────────────────
def ema_series(values: List[float], period: int) -> List[float]:
    if not values:
        return []
    if len(values) < period:
        seed = sum(values) / len(values)
        return [seed for _ in values]
    result: List[float] = [float("nan")] * (period - 1)
    ema_val = sum(values[:period]) / period
    result.append(ema_val)
    multiplier = 2.0 / (period + 1.0)
    for value in values[period:]:
        ema_val = (value - ema_val) * multiplier + ema_val
        result.append(ema_val)
    return result


def ema(values: List[float], period: int) -> Optional[float]:
    series = ema_series(values, period)
    return series[-1] if series and math.isfinite(series[-1]) else None


def rsi_wilder(values: List[float], period: int = 14) -> Optional[float]:
    if len(values) < period + 1:
        return None
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for index in range(period, len(changes)):
        avg_gain = (avg_gain * (period - 1) + gains[index]) / period
        avg_loss = (avg_loss * (period - 1) + losses[index]) / period
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def atr_value(candles: List[Dict[str, float]], period: int = 14) -> Optional[float]:
    if len(candles) < period + 1:
        return None
    true_ranges = []
    for index in range(1, len(candles)):
        current = candles[index]
        previous_close = candles[index - 1]["c"]
        true_ranges.append(max(
            current["h"] - current["l"],
            abs(current["h"] - previous_close),
            abs(current["l"] - previous_close),
        ))
    if len(true_ranges) < period:
        return None
    value = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def adx_value(candles: List[Dict[str, float]], period: int = 14) -> Optional[float]:
    if len(candles) < period * 2 + 1:
        return None
    tr_values: List[float] = []
    plus_values: List[float] = []
    minus_values: List[float] = []
    for index in range(1, len(candles)):
        current = candles[index]
        previous = candles[index - 1]
        up_move = current["h"] - previous["h"]
        down_move = previous["l"] - current["l"]
        tr = max(
            current["h"] - current["l"],
            abs(current["h"] - previous["c"]),
            abs(current["l"] - previous["c"]),
        )
        tr_values.append(tr)
        plus_values.append(up_move if up_move > down_move and up_move > 0 else 0.0)
        minus_values.append(down_move if down_move > up_move and down_move > 0 else 0.0)

    smoothed_tr = sum(tr_values[:period])
    smoothed_plus = sum(plus_values[:period])
    smoothed_minus = sum(minus_values[:period])
    dx_values: List[float] = []

    for index in range(period, len(tr_values)):
        smoothed_tr = smoothed_tr - (smoothed_tr / period) + tr_values[index]
        smoothed_plus = smoothed_plus - (smoothed_plus / period) + plus_values[index]
        smoothed_minus = smoothed_minus - (smoothed_minus / period) + minus_values[index]
        if smoothed_tr <= 0:
            continue
        plus_di = 100.0 * smoothed_plus / smoothed_tr
        minus_di = 100.0 * smoothed_minus / smoothed_tr
        denominator = plus_di + minus_di
        dx_values.append(100.0 * abs(plus_di - minus_di) / denominator if denominator else 0.0)

    if len(dx_values) < period:
        return None
    adx = sum(dx_values[:period]) / period
    for dx in dx_values[period:]:
        adx = ((adx * (period - 1)) + dx) / period
    return adx


def candle_body_ratio(candle: Dict[str, float]) -> float:
    total_range = candle["h"] - candle["l"]
    if total_range <= 0:
        return 0.0
    return abs(candle["c"] - candle["o"]) / total_range


def close_position(candle: Dict[str, float]) -> float:
    total_range = candle["h"] - candle["l"]
    if total_range <= 0:
        return 0.5
    return (candle["c"] - candle["l"]) / total_range


def volume_surge(candles: List[Dict[str, float]], lookback: int = 20) -> float:
    if len(candles) < lookback + 1:
        return 0.0
    previous = [candle["v"] for candle in candles[-(lookback + 1):-1]]
    average = sum(previous) / len(previous) if previous else 0.0
    return candles[-1]["v"] / average if average > 0 else 0.0

# ───────────────────────────── Asset and theme ────────────────────────────
def get_asset_category(symbol: str) -> str:
    base = symbol.upper().split("_")[0]
    if base in STOCK_BASES:
        return "주식"
    if base in INDEX_BASES:
        return "지수"
    if base in COMMODITY_BASES:
        return "원자재"
    return "코인"


THEMES = {
    "반도체": {"SOXL": 1, "SOXS": -1, "SKHYNIX": 1, "SKHY": 1, "SAMSUNG": 1, "NVDA": 1, "AMD": 1,
              "INTC": 1, "MU": 1, "TSM": 1, "AVGO": 1, "AMAT": 1},
    "미국지수": {"NAS": 1, "NDX": 1, "SPX": 1, "US100": 1, "US30": 1,
                "DJI": 1, "TQQQ": 1, "SQQQ": -1, "SPY": 1, "QQQ": 1},
    "한국지수": {"EWY": 1, "KORU": 1},
    # 같은 자산을 다른 티커로 중복 진입하지 않도록 묶음
    "금": {"XAU": 1, "XAUT": 1, "PAXG": 1, "GC": 1, "GOLD": 1},
    "은": {"XAG": 1, "SI": 1, "SILVER": 1},
}


def theme_exposure(symbol: str, direction: str) -> Tuple[Optional[str], int]:
    base = symbol.upper().split("_")[0]
    for theme, members in THEMES.items():
        if base in members:
            return theme, members[base] * (1 if direction == "LONG" else -1)
    return None, 0


def count_theme_slots(active: Dict[str, Any], theme: str, sign: int) -> int:
    count = 0
    for symbol, info in active.items():
        current_theme, current_sign = theme_exposure(symbol, info.get("direction", "LONG"))
        if current_theme == theme and current_sign == sign:
            count += 1
    return count


def calculate_reference_leverage(symbol: str, sl_pct: float, quote_volume: float = 0.0,
                                 change_24h: float = 0.0, atr_ratio: float = 1.0) -> Tuple[int, int, List[str]]:
    """(권장 레버리지, 최대 안전 레버리지, 감산 이유) 를 돌려줌.
    최대 안전: 격리 마진 청산 거리(≈ 1/레버리지 - 유지증거금률)가 손절폭 × LIQ_BUFFER 이상인 최대값.
    권장: 최대 안전값에서 유동성·급등락·변동성 급증 상황만큼 낮춘 값."""
    contract = api_get(f"/contracts/{symbol}")
    contract = contract if isinstance(contract, dict) else {}
    maint_rate = safe_float(contract.get("maintenance_rate"), DEFAULT_MAINT_RATE) or DEFAULT_MAINT_RATE
    exchange_max = int(safe_float(contract.get("leverage_max"), MAX_REFERENCE_LEVERAGE)) or MAX_REFERENCE_LEVERAGE
    if sl_pct <= 0:
        return MIN_REFERENCE_LEVERAGE, MIN_REFERENCE_LEVERAGE, []
    max_safe = int(1.0 / (sl_pct / 100.0 * LIQ_BUFFER + maint_rate))
    max_safe = max(MIN_REFERENCE_LEVERAGE, min(max_safe, exchange_max, MAX_REFERENCE_LEVERAGE))

    factor = 1.0
    reasons: List[str] = []
    for limit, mult, label in LEV_LOW_LIQUIDITY:
        if 0 < quote_volume < limit:
            factor *= mult
            reasons.append(f"{label} ×{mult:g}")
            break
    for limit, mult, label in LEV_BIG_MOVE:
        if abs(change_24h) >= limit:
            factor *= mult
            reasons.append(f"{label} ×{mult:g}")
            break
    limit, mult, label = LEV_ATR_EXPANSION
    if atr_ratio >= limit:
        factor *= mult
        reasons.append(f"{label} ×{mult:g}")
    recommended = max(MIN_REFERENCE_LEVERAGE, int(max_safe * factor))
    return recommended, max_safe, reasons

# ───────────────────────────── Signal analysis ────────────────────────────
def get_hourly_bias(symbol: str, now_ts: int) -> Optional[Dict[str, Any]]:
    candles = fetch_completed_candles(symbol, "1h", 3600, now_ts, limit=220)
    if len(candles) < 60:
        return None
    closes = [candle["c"] for candle in candles]
    ema20_now = ema(closes, 20)
    ema50_now = ema(closes, 50)
    ema200_now = ema(closes, 200) if len(closes) >= 200 else ema50_now
    ema20_prev = ema(closes[:-5], 20)
    adx = adx_value(candles, 14)
    rsi = rsi_wilder(closes, 14)

    if None in (ema20_now, ema50_now, ema200_now, ema20_prev, adx, rsi):
        return None

    slope_pct = (ema20_now - ema20_prev) / ema20_prev * 100.0 if ema20_prev else 0.0
    last_close = closes[-1]

    # 롱 조건: 1H EMA50 >= EMA200 정배열 + 가격 > EMA20 > EMA50 + ADX >= 17.5
    if (last_close > ema20_now > ema50_now and ema50_now >= ema200_now
            and slope_pct > 0.02 and rsi > 48.0 and adx >= ADX_MIN_1H):
        direction = "LONG"
    # 숏 조건: 1H EMA50 <= EMA200 역배열 + 가격 < EMA20 < EMA50 + ADX >= 17.5
    elif (last_close < ema20_now < ema50_now and ema50_now <= ema200_now
          and slope_pct < -0.02 and rsi < 52.0 and adx >= ADX_MIN_1H):
        direction = "SHORT"
    else:
        direction = "FLAT"

    return {
        "direction": direction,
        "ema20": ema20_now,
        "ema50": ema50_now,
        "ema200": ema200_now,
        "adx": adx,
        "rsi": rsi,
        "slope_pct": slope_pct,
        "candles": candles,
    }


SCAN_FUNNEL: "collections.Counter[str]" = collections.Counter()
# 마지막 analyze_signal 탈락 정보 (필터 탈락 그림자 기록용 — 판단 로직에는 영향 없음)
LAST_REJECT: Dict[str, Any] = {}


# 이번 스캔에서 'BTC 방향 충돌'로 탈락한 후보 (symbol, direction, price) — record_btc_only 가 스캔 뒤에 씀
BTC_CONFLICTS: List[Tuple[str, str, float]] = []
BTC_ONLY_MAX_PER_RUN = 5
BTC_ONLY_STAGE = "BTC 충돌만 걸림(나머지 통과)"


def record_btc_only(state: Dict[str, Any], now: datetime, now_ts: int, start_time: float) -> int:
    """BTC 방향 충돌 말고는 모든 필터를 통과한 신호를 따로 기록 (2026-12-30 연구, 기록 전용 — 진입·알림 영향 없음).
    기존 'BTC 방향 충돌' 기록은 뒤쪽 15M 조건을 보기 전 단계라 필터 완화 효과를 그대로 말해주지 않는다."""
    import shadow as shadow_mod
    n = 0
    k = (now_ts // 300) * BTC_ONLY_MAX_PER_RUN % max(1, len(BTC_CONFLICTS))   # 많을 때 앞쪽 종목만 보지 않게 시작 위치를 돌림
    for symbol, direction, price in (BTC_CONFLICTS[k:] + BTC_CONFLICTS[:k])[:BTC_ONLY_MAX_PER_RUN]:
        if time.time() - start_time > SCAN_BUDGET_SEC:
            break
        try:
            if analyze_signal(symbol, direction, now_ts, price, "FLAT"):
                info = {"stage": BTC_ONLY_STAGE, "h1": LAST_REJECT.get("h1")}
                n += shadow_mod.record_reject(state, now, symbol, direction, price, info, dedupe_key=f"{symbol}|btc_only")
        except Exception:
            logging.exception("btc-only shadow failed for %s", symbol)
    return n


def _reject(stage: str) -> None:
    """탈락 단계를 세기만 한다 (판단 로직에는 영향 없음 — 시장 스캐너 표시용)."""
    SCAN_FUNNEL[stage] += 1
    LAST_REJECT["stage"] = stage
    return None


def analyze_signal(symbol: str, direction: str, now_ts: int,
                   current_price: float, btc_bias: str) -> Optional[Dict[str, Any]]:
    LAST_REJECT.clear()
    hourly = get_hourly_bias(symbol, now_ts)
    LAST_REJECT["h1"] = hourly["candles"] if hourly else None
    if not hourly or hourly["direction"] != direction:
        return _reject("1H 추세 불일치")

    h1_candles = hourly["candles"]
    h1_rsi = hourly["rsi"]
    if direction == "LONG":
        if not (RSI_LONG_1H[0] <= h1_rsi <= RSI_LONG_1H[1]):
            return _reject("1H RSI 범위 밖")
    else:
        if not (RSI_SHORT_1H[0] <= h1_rsi <= RSI_SHORT_1H[1]):
            return _reject("1H RSI 범위 밖")

    category = get_asset_category(symbol)
    if BTC_FILTER_ENABLED and category == "코인" and symbol != "BTC_USDT":
        if btc_bias not in ("FLAT", direction):
            return _reject("BTC 방향 충돌")

    m15 = fetch_completed_candles(symbol, "15m", 900, now_ts, limit=100)
    if len(m15) < 45:
        return _reject("15M 데이터 부족")
    closes = [candle["c"] for candle in m15]
    ema9_series = ema_series(closes, 9)
    ema21_series = ema_series(closes, 21)
    ema9_now = ema9_series[-1]
    ema21_now = ema21_series[-1]
    if not math.isfinite(ema9_now) or not math.isfinite(ema21_now):
        return _reject("15M 데이터 부족")

    atr15 = atr_value(m15, 14)
    rsi15 = rsi_wilder(closes, 14)
    if atr15 is None or atr15 <= 0 or rsi15 is None:
        return _reject("15M 데이터 부족")

    last = m15[-1]
    previous = m15[-2]
    body_ratio = candle_body_ratio(last)
    close_pos = close_position(last)
    surge = volume_surge(m15)
    ema_distance_atr = abs(current_price - ema21_now) / atr15

    if ema_distance_atr > MAX_EMA_DISTANCE_ATR:
        return _reject("EMA21에서 너무 멂(추격)")
    if body_ratio < BODY_RATIO_MIN:
        return _reject("15M 캔들 몸통 약함")

    pullback_bars = m15[-6:-1]
    pullback_seen = False
    for index, candle in enumerate(pullback_bars, start=len(m15) - 6):
        e21 = ema21_series[index]
        if not math.isfinite(e21):
            continue
        if direction == "LONG" and candle["l"] <= e21 + atr15 * 0.30:
            pullback_seen = True
            break
        if direction == "SHORT" and candle["h"] >= e21 - atr15 * 0.30:
            pullback_seen = True
            break

    if direction == "LONG":
        if not (ema9_now > ema21_now and last["c"] > ema9_now > ema21_now):
            return _reject("15M EMA 정렬 안 됨")
        if not (last["c"] > last["o"] and close_pos >= 0.58):
            return _reject("15M 마감 약함")
        if not (RSI_LONG_15M[0] <= rsi15 <= RSI_LONG_15M[1]):
            return _reject("15M RSI 범위 밖")
        if not pullback_seen:
            return _reject("눌림 없음")
        if current_price <= ema9_now:
            return _reject("현재가 EMA9 반대편")
        if last["c"] <= previous["c"]:
            return _reject("직전봉 대비 후퇴")
    else:
        if not (ema9_now < ema21_now and last["c"] < ema9_now < ema21_now):
            return _reject("15M EMA 정렬 안 됨")
        if not (last["c"] < last["o"] and close_pos <= 0.42):
            return _reject("15M 마감 약함")
        if not (RSI_SHORT_15M[0] <= rsi15 <= RSI_SHORT_15M[1]):
            return _reject("15M RSI 범위 밖")
        if not pullback_seen:
            return _reject("눌림 없음")
        if current_price >= ema9_now:
            return _reject("현재가 EMA9 반대편")
        if last["c"] >= previous["c"]:
            return _reject("직전봉 대비 후퇴")

    # 필수 조건은 여기까지 오면 이미 통과한 것이므로 근거로만 표시하고 점수에는 넣지 않음
    reasons: List[str] = [
        "[필수] 1H EMA20/50/200 추세 정렬",
        "[필수] 15M EMA21 눌림 후 재돌파",
    ]
    if BTC_FILTER_ENABLED and category == "코인" and symbol != "BTC_USDT":
        reasons.append(f"[필수] BTC 방향 충돌 없음 ({btc_bias})")

    # 선택 항목만 채점 (최대 MAX_SCORE)
    score = 0
    adx_1h = hourly["adx"]
    if adx_1h >= ADX_STRONG_1H:
        score += 2
        reasons.append(f"1H ADX {adx_1h:.1f} 강한 추세 (+2)")
    elif adx_1h >= ADX_GOOD_1H:
        score += 1
        reasons.append(f"1H ADX {adx_1h:.1f} (+1)")
    if surge >= VOLUME_STRONG:
        score += 2
        reasons.append(f"거래량 급증 {surge:.2f}배 (+2)")
    elif surge >= MIN_VOLUME_SURGE:
        score += 1
        reasons.append(f"거래량 증가 {surge:.2f}배 (+1)")
    if abs(hourly["slope_pct"]) >= SLOPE_GOOD_PCT:
        score += 1
        reasons.append(f"1H EMA20 기울기 {hourly['slope_pct']:+.2f}% (+1)")
    if body_ratio >= BODY_STRONG:
        score += 1
        reasons.append(f"15M 캔들 몸통 {body_ratio:.2f} (+1)")

    required_score = MIN_SCORE_LONG if direction == "LONG" else MIN_SCORE_SHORT
    if score < required_score:
        return _reject("점수 미달")

    atr1h = atr_value(h1_candles, 14)
    if atr1h is None or atr1h <= 0:
        return _reject("15M 데이터 부족")
    atr1h_day_ago = atr_value(h1_candles[:-24], 14)
    atr_ratio = atr1h / atr1h_day_ago if atr1h_day_ago else 1.0

    return {
        "score": score,
        "required_score": required_score,
        "max_score": MAX_SCORE,
        "reasons": reasons,
        "atr": atr1h,
        "atr_ratio": atr_ratio,
        "atr15": atr15,
        "rsi15": rsi15,
        "rsi1h": h1_rsi,
        "adx": hourly["adx"],
        "volume_surge": surge,
        "body_ratio": body_ratio,
        "ema20_1h": hourly["ema20"],
        "ema50_1h": hourly["ema50"],
        "ema_distance_atr": ema_distance_atr,
    }

# ───────────────────────────── Position management ───────────────────────
def migrate_slot(info: Dict[str, Any]) -> None:
    entry = safe_float(info.get("entry_price"))
    if entry <= 0:
        return
    direction = info.get("direction", "LONG")
    info.setdefault("direction", direction)
    info.setdefault("leverage", 3)
    atr = safe_float(info.get("atr"))
    if atr <= 0:
        old_risk = safe_float(info.get("risk"))
        atr = old_risk / ATR_SL if old_risk > 0 else entry * 0.01
        info["atr"] = atr
    if safe_float(info.get("risk")) <= 0:
        info["risk"] = atr * ATR_SL
    risk = safe_float(info.get("risk"))
    sign = 1 if direction == "LONG" else -1
    info.setdefault("tp1", entry + sign * atr * ATR_TP_MULTS[0])
    info.setdefault("tp2", entry + sign * atr * ATR_TP_MULTS[1])
    info.setdefault("tp3", entry + sign * atr * ATR_TP_MULTS[2])
    info.setdefault("initial_stop", entry - sign * risk)
    info.setdefault("stop_loss", info.get("initial_stop", entry - sign * risk))
    info.setdefault("tp1_reached", False)
    info.setdefault("tp2_reached", False)
    info.setdefault("max_fav", entry)
    info.setdefault("max_adv", entry)
    info.setdefault("missing_ticker_count", 0)
    info.setdefault("missing_ticker_alerted", False)
    info.setdefault("strategy_version", STRATEGY_VERSION)
    info.setdefault("entry_time", utcnow().isoformat())
    if "last_candle_ts" not in info:
        dt = parse_iso(info.get("entry_time", ""), utcnow())
        info["last_candle_ts"] = int(dt.timestamp()) // 300 * 300

    tp1_lock = entry + sign * atr * PROFIT_LOCK_ATR
    info.setdefault("tp1_lock_price", tp1_lock)
    info.setdefault("tp2_lock_price", entry + sign * atr * TP2_LOCK_ATR)


def step_position(info: Dict[str, Any], high: float, low: float, ema21_15m: Optional[float] = None) -> Tuple[List[str], Optional[Tuple[str, float]]]:
    direction = info["direction"]
    entry = safe_float(info["entry_price"])
    stop = safe_float(info["stop_loss"])
    tp1 = safe_float(info["tp1"])
    tp2 = safe_float(info["tp2"])
    tp3 = safe_float(info["tp3"])
    atr = safe_float(info["atr"])
    events: List[str] = []

    if direction == "LONG":
        info["max_fav"] = max(safe_float(info.get("max_fav"), entry), high)
        info["max_adv"] = min(safe_float(info.get("max_adv"), entry), low)

        if not info.get("tp1_reached"):
            if low <= stop:
                return events, ("STOP", stop)
            if high >= tp3:
                return events, ("TP3", tp3)
            if high >= tp1:
                info["tp1_reached"] = True
                new_stop = entry + (atr * PROFIT_LOCK_ATR)
                info["stop_loss"] = max(stop, new_stop)
                events.append("TP1")
        else:
            be_stop = entry + (atr * PROFIT_LOCK_ATR)
            current_trail = max(be_stop, safe_float(info["stop_loss"]))
            if ema21_15m and math.isfinite(ema21_15m):
                current_trail = max(current_trail, ema21_15m)
            info["stop_loss"] = current_trail

            if low <= info["stop_loss"]:
                return events, ("STOP", info["stop_loss"])
            if high >= tp3:
                return events, ("TP3", tp3)
            if high >= tp2 and not info.get("tp2_reached"):
                info["tp2_reached"] = True
                new_stop = entry + (atr * TP2_LOCK_ATR)
                info["stop_loss"] = max(info["stop_loss"], new_stop)
                events.append("TP2")

    else:
        info["max_fav"] = min(safe_float(info.get("max_fav"), entry), low)
        info["max_adv"] = max(safe_float(info.get("max_adv"), entry), high)

        if not info.get("tp1_reached"):
            if high >= stop:
                return events, ("STOP", stop)
            if low <= tp3:
                return events, ("TP3", tp3)
            if low <= tp1:
                info["tp1_reached"] = True
                new_stop = entry - (atr * PROFIT_LOCK_ATR)
                info["stop_loss"] = min(stop, new_stop)
                events.append("TP1")
        else:
            be_stop = entry - (atr * PROFIT_LOCK_ATR)
            current_trail = min(be_stop, safe_float(info["stop_loss"]))
            if ema21_15m and math.isfinite(ema21_15m):
                current_trail = min(current_trail, ema21_15m)
            info["stop_loss"] = current_trail

            if high >= info["stop_loss"]:
                return events, ("STOP", info["stop_loss"])
            if low <= tp3:
                return events, ("TP3", tp3)
            if low <= tp2 and not info.get("tp2_reached"):
                info["tp2_reached"] = True
                new_stop = entry - (atr * TP2_LOCK_ATR)
                info["stop_loss"] = min(info["stop_loss"], new_stop)
                events.append("TP2")

    return events, None


def stop_reason(info: Dict[str, Any]) -> str:
    if info.get("tp2_reached"):
        return "TP2_PROTECT"
    if info.get("tp1_reached"):
        return "TRAILING_STOP"
    return "SL"


def finalize_trade(state: Dict[str, Any], symbol: str, info: Dict[str, Any],
                   reason: str, exit_price: float, now: datetime) -> Dict[str, Any]:
    direction = info["direction"]
    entry = safe_float(info["entry_price"])
    risk = safe_float(info["risk"])

    raw_exit_r = r_move(direction, entry, exit_price, risk)
    if info.get("tp1_reached"):
        tp1_price = safe_float(info.get("tp1"), exit_price)
        tp1_r = r_move(direction, entry, tp1_price, risk)
        gross_r = (TP1_CLOSE_PCT * tp1_r) + ((1.0 - TP1_CLOSE_PCT) * raw_exit_r)
    else:
        gross_r = raw_exit_r

    fee_r = (FEE_ROUNDTRIP * entry / risk) if risk > 0 else 0.0
    net_r = gross_r - fee_r
    outcome = classify_trade(net_r)
    leverage = safe_float(info.get("leverage"), 1.0)
    raw_pct = pct_move(direction, entry, exit_price)
    leverage_pct = round(raw_pct * leverage, 2)
    entry_dt = parse_iso(info.get("entry_time", ""), now)
    holding_hours = max((now - entry_dt).total_seconds() / 3600.0, 0.0)
    mfe_r = r_move(direction, entry, safe_float(info.get("max_fav"), entry), risk)
    mae_r = r_move(direction, entry, safe_float(info.get("max_adv"), entry), risk)

    append_trade_csv({
        "closed_at": now.isoformat(),
        "symbol": symbol,
        "direction": direction,
        "category": get_asset_category(symbol),
        "leverage": leverage,
        "entry_time": info.get("entry_time", ""),
        "entry_price": entry,
        "exit_price": exit_price,
        "exit_reason": reason,
        "holding_hours": round(holding_hours, 2),
        "gross_r": round(gross_r, 3),
        "net_r": round(net_r, 3),
        "mfe_r": round(mfe_r, 3),
        "mae_r": round(mae_r, 3),
        "leverage_pct": leverage_pct,
        "outcome": outcome,
        "strategy_version": int(safe_float(info.get("strategy_version"), STRATEGY_VERSION)),
        "score": int(safe_float(info.get("score"))),
        "required_score": int(safe_float(info.get("required_score"))),
        "rsi_1h": round(safe_float(info.get("rsi_1h")), 2),
        "rsi_15m": round(safe_float(info.get("rsi_15m")), 2),
        "adx_1h": round(safe_float(info.get("adx_1h")), 2),
        "volume_surge": round(safe_float(info.get("volume_surge")), 3),
    })

    if ai_committee:
        ai_committee.log_closed_trade(symbol, info, net_r, outcome, reason, now)

    state["closed_symbols"][symbol] = {
        "time": now.isoformat(),
        "direction": direction,
        "reason": reason,
    }
    state["active_slots"].pop(symbol, None)
    return {
        "reason": reason,
        "exit_price": exit_price,
        "gross_r": gross_r,
        "net_r": net_r,
        "outcome": outcome,
        "hours": holding_hours,
        "leverage_pct": leverage_pct,
    }


def build_event_message(symbol: str, info: Dict[str, Any], event: str) -> str:
    direction = info["direction"]
    entry = safe_float(info["entry_price"])
    leverage = safe_float(info.get("leverage"), 1.0)
    target = safe_float(info["tp1"] if event == "TP1" else info["tp2"])
    pct = pct_move(direction, entry, target)
    stop = safe_float(info["stop_loss"])
    if event == "TP1":
        title = "🎯 <b>[코인·선물] TP1 도달 (50% 분할 익절 반영)</b>"
        detail = f"본절 보정 스탑: <code>{fmt_price(stop)}</code> + 15M EMA21 트레일링 가동"
    else:
        title = "🎯🎯 <b>[코인·선물] TP2 도달</b>"
        detail = f"수익 보호 스탑: <code>{fmt_price(stop)}</code>"
    return (
        f"{title} | {dir_tag(direction)}\n"
        f"<a href='{chart_link(symbol)}'>[{get_asset_category(symbol)}] {symbol}</a>\n\n"
        f"진입 <code>{fmt_price(entry)}</code> → 목표 <code>{fmt_price(target)}</code>\n"
        f"가격 변동 <code>{pct:+.2f}%</code> · <code>{r_move(direction, entry, target, safe_float(info.get('risk'))):+.1f}R</code>"
        f" ({leverage:g}배 참고값: <code>{pct * leverage:+.1f}%</code>)\n"
        f"🔒 {detail}"
    )


def build_close_message(symbol: str, info: Dict[str, Any], trade: Dict[str, Any]) -> str:
    direction = info["direction"]
    entry = safe_float(info["entry_price"])
    exit_price = safe_float(trade["exit_price"])
    leverage = safe_float(info.get("leverage"), 1.0)
    price_pct = pct_move(direction, entry, exit_price)
    labels = {
        "SL": "🛑 <b>[코인·선물] 손절 종료</b>",
        "TRAILING_STOP": "💰 <b>[코인·선물] 트레일링 스탑 수익 청산</b>",
        "TP2_PROTECT": "✅ <b>[코인·선물] TP2 이후 수익 보호 종료</b>",
        "TP3": "🏆 <b>[코인·선물] TP3 최종 목표 도달</b>",
        "ROTATE": "🔄 <b>[코인·선물] 회전 종료</b>",
        "TIME_STOP": "⏳ <b>[코인·선물] 타임스탑 종료</b>",
    }
    result_label = {"win": "승", "draw": "무", "loss": "패"}[trade["outcome"]]
    return (
        f"{labels.get(trade['reason'], '📌 <b>[코인·선물] 포지션 종료</b>')} | {dir_tag(direction)}\n"
        f"<a href='{chart_link(symbol)}'>[{get_asset_category(symbol)}] {symbol}</a>\n\n"
        f"진입 <code>{fmt_price(entry)}</code> → 종료 <code>{fmt_price(exit_price)}</code>\n"
        f"가격 변동 <code>{price_pct:+.2f}%</code> ({leverage:g}배 참고값: <code>{price_pct * leverage:+.1f}%</code>)\n"
        f"순손익 <code>{trade['net_r']:+.2f}R</code> | 결과 <b>{result_label}</b>\n"
        f"보유 <code>{fmt_hours(trade['hours'])}</code>"
        f"{_close_extra(info, trade)}"
    )


def _close_extra(info: Dict[str, Any], trade: Dict[str, Any]) -> str:
    try:
        import signal_pro
        return signal_pro.close_extra(info, trade)
    except Exception:
        logging.exception("close extra failed")
        return ""


def manage_positions(state: Dict[str, Any], tickers: Dict[str, float], now: datetime) -> bool:
    active = state["active_slots"]
    now_ts = int(now.timestamp())
    changed = False
    alerts: List[Tuple[str, Optional[int]]] = []

    for symbol, info in list(active.items()):
        try:
            migrate_slot(info)
            entry = safe_float(info.get("entry_price"))
            risk = safe_float(info.get("risk"))
            if entry <= 0 or risk <= 0:
                continue

            if symbol not in tickers or tickers[symbol] <= 0:
                info["missing_ticker_count"] = int(info.get("missing_ticker_count", 0)) + 1
                if (info["missing_ticker_count"] >= MISSING_TICKER_ALERT_AFTER
                        and not info.get("missing_ticker_alerted")):
                    alerts.append((
                        f"⚠️ <b>시세 조회 지연</b>\n<code>{symbol}</code> 시세가 연속 조회되지 않습니다.",
                        info.get("msg_id")))
                    info["missing_ticker_alerted"] = True
                changed = True
                continue
            else:
                info["missing_ticker_count"] = 0
                info["missing_ticker_alerted"] = False

            m15_candles = fetch_completed_candles(symbol, "15m", 900, now_ts, limit=50)
            ema21_15m = None
            if m15_candles and len(m15_candles) >= 21:
                closes = [c["c"] for c in m15_candles]
                ema21_15m = ema(closes, 21)

            close_event = None
            next_candle_from = int(info.get("last_candle_ts", now_ts // 300 * 300)) + 300
            for candle in fetch_completed_5m(symbol, next_candle_from, now_ts):
                events, close_event = step_position(info, candle["h"], candle["l"], ema21_15m)
                for event in events:
                    alerts.append((build_event_message(symbol, info, event), info.get("msg_id")))
                    changed = True
                info["last_candle_ts"] = candle["t"]
                if close_event:
                    break

            current_price = tickers[symbol]
            if not close_event:
                events, close_event = step_position(info, current_price, current_price, ema21_15m)
                for event in events:
                    alerts.append((build_event_message(symbol, info, event), info.get("msg_id")))
                    changed = True

            if close_event:
                kind, exit_price = close_event
                reason = stop_reason(info) if kind == "STOP" else "TP3"
                trade = finalize_trade(state, symbol, info, reason, exit_price, now)
                alerts.append((build_close_message(symbol, info, trade), info.get("msg_id")))
                changed = True
                continue

            entry_dt = parse_iso(info.get("entry_time", ""), now)
            holding_hours = (now - entry_dt).total_seconds() / 3600.0
            if holding_hours >= TIME_STOP_HOURS:
                trade = finalize_trade(state, symbol, info, "TIME_STOP", current_price, now)
                alerts.append((build_close_message(symbol, info, trade), info.get("msg_id")))
                changed = True
            elif holding_hours >= ROTATE_HOURS:
                profit_pct = pct_move(info["direction"], entry, current_price)
                if profit_pct >= ROTATE_MIN_PROFIT_PCT:
                    trade = finalize_trade(state, symbol, info, "ROTATE", current_price, now)
                    alerts.append((build_close_message(symbol, info, trade), info.get("msg_id")))
                    changed = True
        except Exception:
            logging.exception("Position manager failed for %s", symbol)

    for alert, reply_to in alerts:
        send_telegram(alert, reply_to)
    return changed

# ───────────────────────────── New signal scan ───────────────────────────
def check_daily_sl_count(symbol: str, history_records: List[Dict[str, Any]], now: datetime) -> int:
    count = 0
    for rec in history_records:
        if rec.get("symbol") == symbol and rec.get("exit_reason") == "SL":
            closed_at = parse_iso(rec.get("closed_at", ""), now)
            if (now - closed_at).total_seconds() <= 86400:
                count += 1
    return count


def record_scan(state: Dict[str, Any], now: datetime, btc_bias: str,
                movers: int, analyzed: int, qualified: int) -> None:
    """마지막 스캔 결과와 리포트 이후 누적 탈락 사유를 상태에 남긴다 (표시 전용)."""
    try:
        funnel = dict(SCAN_FUNNEL.most_common())
        state["last_scan"] = {"time": now.isoformat(), "btc": btc_bias, "movers": movers,
                              "analyzed": analyzed, "qualified": qualified, "funnel": funnel}
        agg = state.setdefault("scan_agg", {"since": now.isoformat(), "runs": 0, "analyzed": 0,
                                            "qualified": 0, "funnel": {}, "btc": {}})
        agg["runs"] += 1
        agg["analyzed"] += analyzed
        agg["qualified"] += qualified
        for key, value in funnel.items():
            agg["funnel"][key] = agg["funnel"].get(key, 0) + value
        agg["btc"][btc_bias] = agg["btc"].get(btc_bias, 0) + 1
    except Exception:
        logging.exception("record scan failed")


def identify_new_signals(state: Dict[str, Any], raw_tickers: List[Dict[str, Any]],
                         now: datetime, start_time: float, btc_bias: str) -> bool:
    active = state["active_slots"]
    closed = state["closed_symbols"]
    now_ts = int(now.timestamp())
    changed = False
    candidates: List[Tuple[float, str, float, float, str]] = []
    history_records = read_trade_csv()

    for ticker in raw_tickers:
        try:
            symbol = str(ticker.get("contract", ""))
            if not symbol.endswith("_USDT") or LEVERAGED_TOKEN_RE.search(symbol):
                continue
            if symbol in active:
                continue

            if check_daily_sl_count(symbol, history_records, now) >= MAX_DAILY_SL_LOCKOUT:
                continue

            price = safe_float(ticker.get("last"))
            change = safe_float(ticker.get("change_percentage"))
            volume = safe_float(ticker.get("volume_24h_quote") or ticker.get("volume_24h_settle"))
            if price <= 0 or volume < MIN_QUOTE_VOLUME:
                continue
            if change >= MIN_CHANGE_PCT:
                direction = "LONG"
            elif change <= -MIN_CHANGE_PCT:
                direction = "SHORT"
            else:
                continue

            closed_info = closed.get(symbol)
            if isinstance(closed_info, dict):
                closed_at = parse_iso(closed_info.get("time", ""), now)
                elapsed = (now - closed_at).total_seconds()
                previous_direction = closed_info.get("direction", "")

                required_cooldown = (SL_COOLDOWN_HOURS * 3600) if closed_info.get("reason") == "SL" else (COOLDOWN_HOURS * 3600)
                if previous_direction == direction and elapsed < required_cooldown:
                    continue
                if (closed_info.get("reason") == "SL"
                        and previous_direction != direction
                        and elapsed < SL_OPPOSITE_COOLDOWN_SECONDS):
                    continue
            candidates.append((volume, symbol, price, change, direction))
        except Exception:
            continue

    candidates.sort(key=lambda item: item[0], reverse=True)
    qualified: List[Dict[str, Any]] = []
    SCAN_FUNNEL.clear()
    BTC_CONFLICTS.clear()
    analyzed = 0
    reject_n = 0
    for volume, symbol, price, change, direction in candidates[:MAX_CANDIDATES]:
        if time.time() - start_time > SCAN_BUDGET_SEC:
            logging.info("Scan budget exceeded; remaining candidates deferred.")
            break
        try:
            theme, theme_sign = theme_exposure(symbol, direction)
            if theme and count_theme_slots(active, theme, theme_sign) >= MAX_PER_THEME:
                continue

            analyzed += 1
            analysis = analyze_signal(symbol, direction, now_ts, price, btc_bias)
            if not analysis:
                if LAST_REJECT.get("stage") == "BTC 방향 충돌":
                    BTC_CONFLICTS.append((symbol, direction, price))
                # 필터 탈락 신호도 결과를 기록 → 필터가 나쁜 거래를 거르는지, 좋은 거래를 막는지 검증 (기록만)
                if reject_n < REJECT_SHADOW_MAX_PER_RUN:
                    try:
                        import shadow as shadow_mod
                        if shadow_mod.record_reject(state, now, symbol, direction, price, LAST_REJECT):
                            reject_n += 1
                    except Exception:
                        logging.exception("reject shadow failed for %s", symbol)
                continue

            atr = analysis["atr"]
            risk = atr * ATR_SL
            sign = 1 if direction == "LONG" else -1
            tp1, tp2, tp3 = (price + sign * atr * multiplier for multiplier in ATR_TP_MULTS)
            stop = price - sign * risk
            if stop <= 0 or tp1 <= 0 or tp2 <= 0 or tp3 <= 0:
                continue
            if risk / price * 100.0 > MAX_SL_PCT:
                continue

            category = get_asset_category(symbol)
            qualified.append({
                "volume": volume,
                "symbol": symbol,
                "price": price,
                "change": change,
                "direction": direction,
                "analysis": analysis,
                "risk": risk,
                "stop": stop,
                "targets": (tp1, tp2, tp3),
                "category": category,
            })
        except Exception:
            logging.exception("Candidate analysis failed for %s", symbol)

    record_scan(state, now, btc_bias, len(candidates), analyzed, len(qualified))
    qualified.sort(
        key=lambda item: (item["analysis"]["score"], item["volume"]),
        reverse=True,
    )
    crypto_slots = sum(1 for symbol in active if get_asset_category(symbol) == "코인")

    shadow_n = 0

    def shadow(item: Dict[str, Any], why: str) -> None:
        # 기록만 남김 (알림·trades.csv·자동매매 영향 없음). 한 번 실행에 최대 SHADOW_MAX_PER_RUN 건
        nonlocal shadow_n
        if shadow_n >= SHADOW_MAX_PER_RUN:
            return
        try:
            import shadow as shadow_mod
            if shadow_mod.record(state, now, dict(item, btc_bias=btc_bias, now_ts=now_ts), why):
                shadow_n += 1
        except Exception:
            logging.exception("shadow record failed for %s", item.get("symbol"))

    for item in qualified:
        if len(active) >= MAX_SLOTS:
            shadow(item, "슬롯 가득")
            continue
        symbol = item["symbol"]
        direction = item["direction"]
        price = item["price"]
        change = item["change"]
        analysis = item["analysis"]
        risk = item["risk"]
        stop = item["stop"]
        tp1, tp2, tp3 = item["targets"]
        category = item["category"]

        if category == "코인" and crypto_slots >= MAX_CRYPTO_SLOTS:
            shadow(item, "코인 슬롯 가득")
            continue
        theme, theme_sign = theme_exposure(symbol, direction)
        if theme and count_theme_slots(active, theme, theme_sign) >= MAX_PER_THEME:
            shadow(item, f"테마 제한({theme})")
            continue

        try:
            atr = analysis["atr"]
            sign = 1 if direction == "LONG" else -1
            sl_pct = risk / price * 100.0
            leverage, max_leverage, lev_reasons = calculate_reference_leverage(
                symbol, sl_pct, item["volume"], change, analysis.get("atr_ratio", 1.0))
            position_pct = RISK_PER_TRADE_PCT / sl_pct * 100.0  # 손절 시 계좌 RISK_PER_TRADE_PCT% 손실이 되는 포지션 크기
            entry_time = now.isoformat()
            active[symbol] = {
                "strategy_version": STRATEGY_VERSION,
                "direction": direction,
                "entry_price": price,
                "entry_time": entry_time,
                "leverage": leverage,
                "risk": risk,
                "atr": atr,
                "tp1": tp1,
                "tp2": tp2,
                "tp3": tp3,
                "stop_loss": stop,
                "initial_stop": stop,
                "tp1_lock_price": price + sign * atr * PROFIT_LOCK_ATR,
                "tp2_lock_price": price + sign * atr * TP2_LOCK_ATR,
                "tp1_reached": False,
                "tp2_reached": False,
                "max_fav": price,
                "max_adv": price,
                "last_candle_ts": now_ts // 300 * 300,
                "score": analysis["score"],
                "required_score": analysis["required_score"],
                "rsi_1h": analysis["rsi1h"],
                "rsi_15m": analysis["rsi15"],
                "adx_1h": analysis["adx"],
                "volume_surge": analysis["volume_surge"],
                "reasons": analysis["reasons"],
                "missing_ticker_count": 0,
                "missing_ticker_alerted": False,
            }
            changed = True
            if category == "코인":
                crypto_slots += 1

            def target_pct(target: float) -> float:
                return pct_move(direction, price, target)

            ai_block = ai_committee.review_and_format(
                active[symbol], symbol, category, change, btc_bias, analysis, state, start_time
            ) if ai_committee else ""
            if not AI_IN_MESSAGE:
                # 527건 분석상 AI 찬성/반대가 성적을 못 가려서 메시지에서는 뺀다 (기록은 실험용으로 계속)
                ai_block = ""
            try:
                # AI 분석팀 등급: 같은 버전·방향·점수의 과거 실제 성적 (team/history.py). 실패해도 시그널은 그대로 나감
                from team import history as team_history
                team_stats = team_history.similar(
                    team_history.load_history(), STRATEGY_VERSION, analysis["score"], direction)
                active[symbol]["team"] = {"grade": team_history.grade(team_stats), **team_stats}
                ai_block = (ai_block or "") + team_history.telegram_block(team_stats)
            except Exception:
                logging.exception("team grade failed for %s", symbol)
            # 손실 구간 경고 (2026-12-31 성적표: 롱 390건 -0.133R, C등급 229건 -0.207R).
            # 표시 전용 위험 축소: 신호·슬롯·기록은 그대로 두고 카드에 경고를 붙인다.
            risk_flags = []
            if direction == "LONG":
                risk_flags.append("롱 과거 성적 음수 구간")
            if (active[symbol].get("team") or {}).get("grade") == "C":
                risk_flags.append("C등급 과거 성적 음수 구간")
            active[symbol]["risk_flags"] = risk_flags
            if risk_flags:
                ai_block = (ai_block or "") + "\n⚠️ <b>손실 구간 경고:</b> " + " · ".join(risk_flags) + " — 비중 축소·신중 진입 구간입니다."

            exp_block = ""
            exp_result = None
            try:
                import experiments
                exp_result = experiments.evaluate({
                    "symbol": symbol, "direction": direction, "category": category, "price": price,
                    "analysis": analysis, "btc_bias": btc_bias, "now_ts": now_ts})
                experiments.record(entry_time, symbol, direction, exp_result)
                exp_block = experiments.message_block(exp_result)
            except Exception:
                logging.exception("experiments failed for %s", symbol)
            try:
                import features  # 진입 시점 시장 조건을 signal_features.csv 에 따로 기록 (연구용)
                features.record(entry_time, features.collect(
                    symbol, direction, category, price, change, item["volume"], analysis, now))
            except Exception:
                logging.exception("features failed for %s", symbol)
            strong = analysis["volume_surge"] >= STRONG_VOLUME_SURGE
            try:
                import signal_pro
                message = signal_pro.signal_card(
                    symbol, category, direction, price, stop, [tp1, tp2, tp3], risk, analysis,
                    leverage, max_leverage, lev_reasons, position_pct, exp_result, exp_block, ai_block,
                    strong, STRATEGY_VERSION, MAX_SCORE)
            except Exception:
                logging.exception("signal card failed for %s; using plain card", symbol)
                signal_pro = None
                message = (
                    f"🛡️ <b>[코인·선물] 신규 시그널 (v{STRATEGY_VERSION}) | 점수 {analysis['score']}/{MAX_SCORE}</b> | {dir_tag(direction)}\n"
                    f"<a href='{chart_link(symbol)}'>[{category}] {symbol}</a>\n\n"
                    f"{exp_block}\n\n"
                    f"진입가 <code>{fmt_price(price)}</code> | 권장 레버리지 <code>{leverage}배</code>\n"
                    f"🎯 TP1 <code>{fmt_price(tp1)} ({target_pct(tp1):+.2f}%)</code>\n"
                    f"🎯 TP2 <code>{fmt_price(tp2)} ({target_pct(tp2):+.2f}%)</code>\n"
                    f"🏆 TP3 <code>{fmt_price(tp3)} ({target_pct(tp3):+.2f}%)</code>\n"
                    f"🛑 SL <code>{fmt_price(stop)} ({target_pct(stop):+.2f}%)</code>"
                    f"{ai_block}\n\n"
                    "⚠️ 시그널·가상 추적 전용입니다."
                )
            msg_id = send_telegram(message)
            if msg_id:
                active[symbol]["msg_id"] = msg_id
            if signal_pro and SIGNAL_CHART_ENABLED:
                signal_pro.send_signal_chart(symbol, active[symbol], msg_id)
            logging.info("New signal v%s: %s %s score=%s/%s", STRATEGY_VERSION, symbol, direction, analysis["score"], MAX_SCORE)
        except Exception:
            logging.exception("Candidate activation failed for %s", symbol)
    return changed

# ───────────────────────────── Status and main ────────────────────────────
def build_slot_status_message(state: Dict[str, Any], tickers: Dict[str, float],
                               stats: Dict[str, Any]) -> str:
    active = state["active_slots"]
    symbols = list(active.keys())
    longs = sum(1 for symbol in symbols if active[symbol].get("direction") == "LONG")
    shorts = len(symbols) - longs
    kst = (utcnow() + timedelta(hours=9)).strftime("%m-%d %H:%M")
    lines = [f"📊 <b>[코인] 슬롯 현황 ({len(symbols)} / {MAX_SLOTS}) | 🟢 롱 {longs} / 🔴 숏 {shorts}</b>", f"<i>기준 {kst} KST</i>\n"]

    for index in range(MAX_SLOTS):
        icon = NUM_EMOJI[index] if index < len(NUM_EMOJI) else f"{index + 1}."
        if index >= len(symbols):
            lines.append(f"{icon} (빈 슬롯)")
            continue
        symbol = symbols[index]
        info = active[symbol]
        migrate_slot(info)
        direction = info["direction"]
        entry = safe_float(info["entry_price"])
        leverage = safe_float(info.get("leverage"), 1.0)
        price = tickers.get(symbol, entry)
        pct = pct_move(direction, entry, price)
        entry_dt = parse_iso(info.get("entry_time", ""), utcnow())
        holding = fmt_hours(max((utcnow() - entry_dt).total_seconds() / 3600.0, 0.0))
        if info.get("tp2_reached"):
            status = f"🎯🎯 TP2 도달 | 보호 스탑 {fmt_price(safe_float(info['stop_loss']))}"
        elif info.get("tp1_reached"):
            status = f"🎯 TP1 50% 완료 | EMA21 트레일링 {fmt_price(safe_float(info['stop_loss']))}"
        else:
            status = "📈 홀딩"
        lines.append(
            f"{icon} {dir_tag(direction)} <b>[{get_asset_category(symbol)}]</b> "
            f"<a href='{chart_link(symbol)}'>{symbol}</a>\n"
            f"   <code>{r_move(direction, entry, price, safe_float(info.get('risk'))):+.2f}R · {pct:+.2f}% ({leverage:g}배 {pct * leverage:+.1f}%) | 보유 {holding}</code>\n"
            f"   <code>{status}</code>"
        )
    lines.append("\n" + build_stats_line(stats))
    if ai_committee and AI_IN_MESSAGE:
        ai_line = ai_committee.build_ai_stats_line()
        if ai_line:
            lines.append("\n" + ai_line)
        board = ai_committee.build_scoreboard_text()
        if board:
            lines.append("\n" + board)
    return "\n".join(lines)


def maybe_send_daily_report(state: Dict[str, Any], tickers: Dict[str, float],
                            now: datetime, stats: Dict[str, Any]) -> bool:
    if not DAILY_REPORT_ENABLED:
        return False
    today = now.strftime("%Y-%m-%d")
    if now.hour < DAILY_REPORT_HOUR_UTC or state.get("last_report_date") == today:
        return False
    report = build_slot_status_message(state, tickers, stats)
    try:
        import signal_pro
        scanner = signal_pro.scanner_block(state)
        report = (f"🌅 <b>[코인] 일일 리포트</b> <i>{(now + timedelta(hours=9)).strftime('%m-%d')} KST</i>\n{signal_pro.period_summary_line()}\n\n{report}"
                  + (f"\n\n{scanner}" if scanner else ""))
        state["scan_agg"] = {"since": now.isoformat(), "runs": 0, "analyzed": 0,
                             "qualified": 0, "funnel": {}, "btc": {}}
    except Exception:
        logging.exception("period summary failed")
    send_telegram_message(report)
    state["last_report_date"] = today
    if now.weekday() == 0:
        try:
            import signal_pro
            weekly = signal_pro.weekly_report()
            if weekly:
                send_telegram_message(weekly)
        except Exception:
            logging.exception("weekly report failed")
    send_daily_charts()
    return True


def send_daily_charts() -> None:
    """하루 1번 리포트 뒤에 시그널 봇 성적 그래프(시그널 기록만)를 앨범으로 전송."""
    try:
        import charts
        charts.send_report_charts(TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, kind="signal")
    except Exception:
        logging.exception("daily charts failed")


def run_bot() -> None:
    start_time = time.time()
    state = load_state()
    now = utcnow()
    raw_tickers = fetch_tickers()
    if not raw_tickers:
        state["fail_count"] = int(state.get("fail_count", 0)) + 1
        failures = state["fail_count"]
        if failures == FAIL_ALERT_THRESHOLD or (
            failures > FAIL_ALERT_THRESHOLD and (failures - FAIL_ALERT_THRESHOLD) % 12 == 0
        ):
            send_telegram_message(
                f"⚠️ <b>[운영·코인] 봇 오류 경고</b>\nGate.io 시세 조회가 {failures}회 연속 실패했습니다."
            )
        sync_stats_from_csv(state)
        save_state(state)
        return

    state["fail_count"] = 0
    tickers: Dict[str, float] = {}
    for ticker in raw_tickers:
        symbol = ticker.get("contract")
        price = safe_float(ticker.get("last"))
        if symbol and price > 0:
            tickers[str(symbol)] = price

    max_cooldown = timedelta(hours=max(COOLDOWN_HOURS, SL_COOLDOWN_HOURS))
    state["closed_symbols"] = {
        symbol: info for symbol, info in state["closed_symbols"].items()
        if (now - parse_iso(info.get("time", ""), now - max_cooldown * 2)) < max_cooldown
    }

    changed_positions = manage_positions(state, tickers, now)
    # 슬롯이 가득 차도 스캔은 한다: 새 진입은 없고 통과한 신호는 그림자 기록(shadow.py)으로만 남는다
    btc = get_hourly_bias("BTC_USDT", int(now.timestamp()))
    btc_bias = btc["direction"] if btc else "FLAT"
    changed_new = identify_new_signals(state, raw_tickers, now, start_time, btc_bias)

    stats = sync_stats_from_csv(state)
    # 슬롯 현황은 포지션 변경(신규·종료·이벤트) 때마다 매번 보낸다 (2026-12-28 강정산 지시로 복원)
    if changed_positions or changed_new:
        send_telegram_message(build_slot_status_message(state, tickers, stats))
    maybe_send_daily_report(state, tickers, now, stats)
    save_state(state)
    try:   # 알림·진입·상태 저장이 모두 끝난 뒤 기록만 (여기서 멈춰도 신호 상태는 이미 저장됨)
        if record_btc_only(state, now, int(now.timestamp()), start_time):
            save_state(state)   # 중복 기록 방지 시각 저장
    except Exception:
        logging.exception("btc-only shadow failed")


if __name__ == "__main__":
    run_bot()
