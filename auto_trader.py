#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gate.io USDT 선물 자동매매 봇
- 진입 판단은 bot.py 의 시그널 로직(analyze_signal)을 그대로 사용하고, 그중 '확실한' 시그널만 실제 주문.
- 최대 동시 포지션 3개. 조건을 만족하는 시그널이 없으면 진입하지 않음(빈 자리를 억지로 채우지 않음).
- 거래 1건 손절 시 계좌의 RISK_PCT(기본 3%) 손실이 되도록 수량 계산.
- 손절·익절은 거래소 조건부 주문(price_orders)으로 걸어 두므로 봇이 잠시 꺼져도 손절은 거래소에서 실행됨.
- 관리: TP1 50% 분할익절 → 스탑 본절+0.15ATR → 15M EMA21 트레일링, TP2 도달 시 스탑 +1.5ATR,
        TP3 전량 익절, 18시간 후 수익 중이면 회전 종료, 24시간 타임스탑.
- 성과 악화 브레이크(BRAKE_MODE): 시그널 봇 최근 30건 평균 R이 -0.1 미만이면 건당 위험 절반,
  실거래 3연속 손절이면 6시간 신규 진입 중지. 기본은 alert(알림만), on 이어야 실제 적용.

실행 전 필수:
- Gate.io 선물 계정을 '단방향(one-way) 포지션 모드'로 설정
- API 키는 선물 거래 권한만, 출금 권한 없이 발급
- 기본은 테스트넷. 실거래는 GATE_LIVE=1 을 명시해야만 동작
"""

import hashlib
import hmac
import json
import logging
import math
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

os.environ.setdefault("LOG_FILE", "auto_trader.log")
import requests  # noqa: E402

import bot  # noqa: E402  (시그널 로직 재사용)

# ───────────────────────────── 설정 ─────────────────────────────
LIVE = os.getenv("GATE_LIVE", "0") == "1"
DRY_RUN = os.getenv("DRY_RUN", "0") == "1"          # 1 이면 주문을 보내지 않고 로그만 남김
API_KEY = os.getenv("GATE_API_KEY", "").strip()
API_SECRET = os.getenv("GATE_API_SECRET", "").strip()
HOST = "https://api.gateio.ws" if LIVE else "https://fx-api-testnet.gateio.ws"
PREFIX = "/api/v4"
SETTLE = "usdt"

MAX_POSITIONS = int(os.getenv("MAX_POSITIONS") or "2")   # 절대 상한 (12/04: 3 → 2)
# 잔고(USDT)에 따라 동시 포지션 수를 자동 조절. "기준:개수" 를 쉼표로 구분, 첫 기준 미만은 1개.
# 기본: 100 미만 1개 / 100 이상 2개 (MAX_POSITIONS 를 넘지 않음)
POSITION_TIERS = os.getenv("POSITION_TIERS") or "100:2"
RISK_PCT = float(os.getenv("RISK_PCT") or "3")        # 손절 1회당 계좌 손실 % (저장소 변수 RISK_PCT 로 조절)
# 레버리지 상한 (12/11): 손절폭 기준 계산값이 46~50배까지 나와 장 마감 뒤 갭에 청산 위험 → 20배로 제한.
# 증거금을 더 쓰는 대신 청산가가 훨씬 멀어짐 (위험 축소 방향만 허용). 증거금 상한에 걸리면 수량이 줄어
# 손절 손실이 RISK_PCT 보다 작아질 수 있음 → 진입 알림·기록은 실제 체결 수량 기준 1R(risk_usdt)을 씀
def _lev_cap() -> int:
    try:
        return max(1, min(20, int(float((os.getenv("MAX_AUTO_LEVERAGE") or "20").strip()))))
    except ValueError:
        return 20  # 잘못된 값이면 기본 20배 (봇이 멈추지 않게)


MAX_AUTO_LEVERAGE = _lev_cap()

# '확실한 시그널' 기준 (bot.py 의 기본 진입 조건을 모두 통과한 뒤 추가로 적용)
STRICT_MIN_SCORE = int(os.getenv("STRICT_MIN_SCORE", "4"))        # 품질 점수 6점 만점 중
STRICT_MIN_ADX = float(os.getenv("STRICT_MIN_ADX", "22"))         # 1H 추세 강도
STRICT_MIN_VOLUME = float(os.getenv("STRICT_MIN_VOLUME") or "1.0")  # 15M 거래량 배수 (11/29: 1.2 → 1.0)
# 코인은 거래량이 확실히 터진 것만 (12/04: v6 코인 부진, 거래량 1.5배↑ 코인만 v5·v6 모두 플러스)
STRICT_MIN_VOLUME_COIN = float(os.getenv("STRICT_MIN_VOLUME_COIN") or "1.5")


def min_volume_for(symbol: str) -> float:
    if bot.get_asset_category(symbol) == "코인":
        return max(STRICT_MIN_VOLUME, STRICT_MIN_VOLUME_COIN)
    return STRICT_MIN_VOLUME
# 추격 진입 제외: 이미 과열된 롱 / 이미 과매도된 숏은 진입하지 않음
# (11/12~11/27 기록: 추격 진입 승률 약 48%, 그 외 약 60%. 11/27 급락 때 손실 대부분이 추격 진입)
CHASE_LONG_RSI15 = float(os.getenv("CHASE_LONG_RSI15", "62"))     # 롱: 15M RSI 이 값 초과면 제외
CHASE_LONG_RSI1H = float(os.getenv("CHASE_LONG_RSI1H", "64"))     # 롱: 1H RSI 이 값 초과면 제외
CHASE_SHORT_RSI15 = float(os.getenv("CHASE_SHORT_RSI15", "38"))   # 숏: 15M RSI 이 값 미만이면 제외
# 같은 방향(롱/숏) 동시 보유 상한: 시장 전체가 한쪽으로 움직일 때 한꺼번에 손절되는 것 방지
COUNT_FOREIGN_SLOTS = (os.getenv("COUNT_FOREIGN_SLOTS") or "0") == "1"
MAX_SAME_DIRECTION = int(os.getenv("MAX_SAME_DIRECTION") or "2")
# AI 위원회 찬성(APPROVE)을 필수로 할지: 0 = 사용 안 함(기본), 1 = 항상 필수, auto = AI 키가 있으면 필수
# 기본값 0: 11/12~11/26 기록에서 AI 반대 거래(188건, +51.2R)가 찬성 거래(78건, +13.9R)보다 성과가 좋았음.
# AI 판정 기록은 시그널 봇(ai_trades.csv)이 계속 남기므로 나중에 다시 비교 가능.
REQUIRE_AI = os.getenv("REQUIRE_AI") or "0"
# 성과 악화 브레이크: 최근 성적이 나빠지면 진입을 줄이거나 쉼
#   off   = 사용 안 함
#   alert = 조건만 판단해서 텔레그램으로 알림, 실제 매매는 그대로 (기본값)
#   on    = 알림 + 실제 적용 (건당 위험 축소 / 신규 진입 일시 중지)
BRAKE_MODE = (os.getenv("BRAKE_MODE") or "alert").strip().lower()
BRAKE_WINDOW = int(os.getenv("BRAKE_WINDOW") or "30")          # 시그널 봇 최근 N건으로 평균 R 계산
BRAKE_MIN_TRADES = int(os.getenv("BRAKE_MIN_TRADES") or "20")  # 이보다 적으면 판단하지 않음 (표본 부족)
BRAKE_AVG_R = float(os.getenv("BRAKE_AVG_R") or "-0.1")        # 최근 평균 R이 이 값 미만이면 '주의'
BRAKE_RESUME_R = float(os.getenv("BRAKE_RESUME_R") or "0")     # '주의' 해제는 평균 R이 이 값 이상으로 회복될 때
BRAKE_RISK_SCALE = float(os.getenv("BRAKE_RISK_SCALE") or "0.5")  # '주의' 때 건당 위험 배수
BRAKE_SL_STREAK = int(os.getenv("BRAKE_SL_STREAK") or "3")     # 자동매매 실거래 연속 손절 N회면 '중지'
BRAKE_PAUSE_HOURS = float(os.getenv("BRAKE_PAUSE_HOURS") or "6")  # 연속 손절 뒤 신규 진입 쉬는 시간
# 일일 손실 한도: 최근 24시간 자동매매 실현 손익 합이 -DAILY_LOSS_LIMIT_R(R 단위, 손절 1회 = -1R) 이하이면
# 신규 진입만 쉼 (보유 포지션 관리는 계속). 브레이크 모드와 상관없이 항상 적용 — 위험을 줄이는 방향만.
DAILY_LOSS_LIMIT_R = float(os.getenv("DAILY_LOSS_LIMIT_R") or "3")
# 계좌 안전장치 (아이디어 출처: virattt/ai-hedge-fund 의 risk/limits.py·paper/tick.py, MIT 라이선스)
#  - 계좌 순자산(잔고+미실현손익)이 고점 대비 DD_HALVE_PCT% 떨어지면 건당 위험 절반 (회복하면 자동 해제)
#  - DD_STOP_PCT% 떨어지면 신규 진입 정지. 사람이 확인하고 풀 때까지 유지 (자동 재개 안 함)
#  - 진입 주문이 24시간 안에 ENTRY_FAIL_HALT번 실패하면 신규 진입 정지 (고장 난 상태로 계속 주문하는 것 방지)
#  - TRADER_HALT=1 이면 무조건 신규 진입 정지 (수동 킬 스위치). 보유 포지션 관리는 어느 경우든 계속함
#  - 정지 해제·고점 재설정: 저장소 변수 TRADER_RESET 값을 아무 새 값으로 바꾸기 (출금 뒤에도 고점 재설정 필요)
#  수동 킬 스위치는 항상 적용, 나머지는 BRAKE_MODE 를 따름 (alert = 알림만, on = 실제 적용)
DD_HALVE_PCT = float(os.getenv("DD_HALVE_PCT") or "15")
DD_STOP_PCT = float(os.getenv("DD_STOP_PCT") or "30")
ENTRY_FAIL_HALT = int(os.getenv("ENTRY_FAIL_HALT") or "2")
TRADER_HALT = (os.getenv("TRADER_HALT") or "0").strip() == "1"
TRADER_RESET = (os.getenv("TRADER_RESET") or "").strip()
if DD_HALVE_PCT >= DD_STOP_PCT:
    raise SystemExit("DD_HALVE_PCT 는 DD_STOP_PCT 보다 작아야 합니다.")

LOOP_SECONDS = 60                 # 포지션 관리 주기
SCAN_EVERY_SECONDS = 300          # 신규 시그널 탐색 주기
REPORT_WEEKDAY_KST = 0            # 주간 리포트 요일 (0 = 월요일)
MILESTONE_EVERY = int(os.getenv("MILESTONE_EVERY") or "10")  # 자동매매 거래 N건마다 누적 리포트
REPORT_HOUR_KST = 9               # 주간 리포트 시각 (한국시간, 이 시각 이후 첫 실행 때)
KST = timezone(timedelta(hours=9))
KEY_WARN_DAYS = 80                # IP 제한 없는 API 키는 90일 뒤 꺼짐 → 이 일수부터 하루 한 번 교체 알림
STOP_UPDATE_MIN_ATR = 0.1         # 트레일링 스탑을 이만큼(ATR 배수) 이상 개선될 때만 주문 교체
STATE_FILE = Path(os.getenv("AUTO_STATE_FILE", "auto_state.json"))

SESSION = requests.Session()
SESSION.headers.update({"Accept": "application/json", "Content-Type": "application/json"})


# ───────────────────────────── Gate.io API (서명) ─────────────────────────────
class GateError(Exception):
    pass


def _sign(method: str, path: str, query: str, body: str, ts: str) -> str:
    body_hash = hashlib.sha512(body.encode("utf-8")).hexdigest()
    payload = "\n".join([method, path, query, body_hash, ts])
    return hmac.new(API_SECRET.encode("utf-8"), payload.encode("utf-8"), hashlib.sha512).hexdigest()


def gate(method: str, path: str, params: Optional[Dict[str, Any]] = None,
         body: Optional[Dict[str, Any]] = None, private: bool = True) -> Any:
    full_path = f"{PREFIX}{path}"
    query = urlencode(params or {})
    body_str = json.dumps(body, separators=(",", ":")) if body is not None else ""
    headers: Dict[str, str] = {}
    if private:
        ts = str(int(time.time()))
        headers = {"KEY": API_KEY, "Timestamp": ts, "SIGN": _sign(method, full_path, query, body_str, ts)}
    url = f"{HOST}{full_path}" + (f"?{query}" if query else "")
    response = SESSION.request(method, url, data=body_str or None, headers=headers, timeout=15)
    if response.status_code >= 400:
        raise GateError(f"{method} {path} {response.status_code}: {response.text[:300]}")
    return response.json() if response.text else None


def get_account() -> Dict[str, Any]:
    return gate("GET", f"/futures/{SETTLE}/accounts")


def get_contract(symbol: str) -> Dict[str, Any]:
    return gate("GET", f"/futures/{SETTLE}/contracts/{symbol}", private=False)


def get_position_size(symbol: str) -> int:
    try:
        pos = gate("GET", f"/futures/{SETTLE}/positions/{symbol}")
        return int(float(pos.get("size", 0) or 0))
    except GateError as exc:
        if "POSITION_NOT_FOUND" in str(exc):
            return 0
        raise


def get_last_price(symbol: str) -> float:
    data = gate("GET", f"/futures/{SETTLE}/tickers", {"contract": symbol}, private=False)
    return bot.safe_float(data[0].get("last")) if data else 0.0


def set_leverage(symbol: str, leverage: int) -> None:
    # 단방향 모드에서 leverage > 0 이면 격리 마진
    if DRY_RUN:
        logging.info("[DRY] leverage %s x%s", symbol, leverage)
        return
    gate("POST", f"/futures/{SETTLE}/positions/{symbol}/leverage", {"leverage": str(leverage)})


def market_order(symbol: str, size: int, reduce_only: bool = False, close: bool = False) -> Dict[str, Any]:
    body: Dict[str, Any] = {"contract": symbol, "size": 0 if close else size, "price": "0", "tif": "ioc",
                            "text": "t-autobot"}
    if close:
        body["close"] = True
    elif reduce_only:
        body["reduce_only"] = True
    if DRY_RUN:
        logging.info("[DRY] market order %s", body)
        return {"id": 0, "fill_price": "0", "size": size}
    return gate("POST", f"/futures/{SETTLE}/orders", body=body)


def place_trigger(symbol: str, trigger_price: float, rule: int, size: int, close: bool, tick: str) -> int:
    """rule: 1 = 가격 >= 트리거, 2 = 가격 <= 트리거. close=True 면 남은 포지션 전량 종료."""
    body = {
        "initial": {"contract": symbol, "size": 0 if close else size, "price": "0", "tif": "ioc",
                    "reduce_only": True, "text": "t-autobot"},
        "trigger": {"strategy_type": 0, "price_type": 0, "price": round_price(trigger_price, tick),
                    "rule": rule, "expiration": 0},
    }
    if close:
        body["initial"]["close"] = True
    if DRY_RUN:
        logging.info("[DRY] trigger %s", body)
        return 0
    result = gate("POST", f"/futures/{SETTLE}/price_orders", body=body)
    return int(result.get("id", 0))


def cancel_trigger(order_id: int) -> None:
    if not order_id or DRY_RUN:
        return
    try:
        gate("DELETE", f"/futures/{SETTLE}/price_orders/{order_id}")
    except GateError as exc:
        logging.info("trigger cancel skipped (%s): %s", order_id, exc)


def cancel_all_triggers(symbol: str) -> None:
    if DRY_RUN:
        return
    try:
        gate("DELETE", f"/futures/{SETTLE}/price_orders", {"contract": symbol})
    except GateError as exc:
        logging.info("trigger cancel-all skipped (%s): %s", symbol, exc)


def round_price(price: float, tick: str) -> str:
    step = float(tick or 0) or 0.0
    if step <= 0:
        return f"{price:.8g}"
    decimals = max(0, -int(math.floor(math.log10(step)))) if step < 1 else 0
    return f"{round(round(price / step) * step, decimals):.{decimals}f}"


# ───────────────────────────── 상태 ─────────────────────────────
def load_state() -> Dict[str, Any]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            logging.exception("state load failed; starting fresh")
    return {"positions": {}, "closed": {}, "sl_history": []}


def save_state(state: Dict[str, Any]) -> None:
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def notify(text: str) -> None:
    tag = "🔴 실거래" if LIVE else "🧪 테스트넷"
    bot.send_telegram_message(f"[{tag}] {text}")


# ───────────────────────────── 확실한 시그널 판정 ─────────────────────────────
def ai_required() -> bool:
    if REQUIRE_AI == "1":
        return True
    if REQUIRE_AI == "0" or not bot.ai_committee:
        return False
    return bool(os.getenv("GEMINI_API_KEY") or os.getenv("GROQ_API_KEY") or os.getenv("OPENROUTER_API_KEY"))


def parse_tiers(text: str) -> List[Tuple[float, int]]:
    tiers = []
    for part in text.split(","):
        try:
            threshold, count = part.split(":")
            tiers.append((float(threshold), int(count)))
        except ValueError:
            logging.warning("POSITION_TIERS 항목을 무시합니다: %r", part)
    return sorted(tiers)


def max_positions_for(equity: float) -> int:
    """잔고 구간에 맞는 최대 동시 포지션 수."""
    count = 1
    for threshold, tier_count in parse_tiers(POSITION_TIERS):
        if equity >= threshold:
            count = tier_count
    return max(1, min(count, MAX_POSITIONS))


def tiers_text() -> str:
    parts, low = [], 0.0
    tiers = parse_tiers(POSITION_TIERS)
    for threshold, count in tiers:
        if threshold > low:  # "0:3" 처럼 0 부터 시작하면 빈 구간은 생략
            parts.append(f"{low:g}~{threshold:g}$ {max_positions_for(low)}개")
        low = threshold
    parts.append(f"{low:g}$ 이상 {max_positions_for(low)}개")
    return " / ".join(parts)


def is_chasing(direction: str, analysis: Dict[str, Any]) -> bool:
    """이미 많이 움직인 뒤 따라 들어가는 진입인지."""
    if direction == "LONG":
        return analysis["rsi15"] > CHASE_LONG_RSI15 or analysis["rsi1h"] > CHASE_LONG_RSI1H
    return analysis["rsi15"] < CHASE_SHORT_RSI15


def same_direction_count(state: Dict[str, Any], direction: str) -> int:
    own = sum(1 for info in state["positions"].values() if info.get("direction") == direction)
    return own + sum(1 for d in state.get("foreign", {}).values() if d == direction)


def is_strong(analysis: Dict[str, Any], symbol: str = "") -> bool:
    return (analysis["score"] >= STRICT_MIN_SCORE
            and analysis["adx"] >= STRICT_MIN_ADX
            and analysis["volume_surge"] >= min_volume_for(symbol))


def in_cooldown(state: Dict[str, Any], symbol: str, direction: str, now: datetime) -> bool:
    info = state["closed"].get(symbol)
    if info:
        elapsed = (now - bot.parse_iso(info["time"], now)).total_seconds()
        hours = bot.SL_COOLDOWN_HOURS if info.get("reason") == "SL" else bot.COOLDOWN_HOURS
        if info.get("direction") == direction and elapsed < hours * 3600:
            return True
        if info.get("reason") == "SL" and info.get("direction") != direction and elapsed < bot.SL_OPPOSITE_COOLDOWN_SECONDS:
            return True
    recent_sl = [t for s, t in state["sl_history"]
                 if s == symbol and (now - bot.parse_iso(t, now)).total_seconds() <= 86400]
    return len(recent_sl) >= bot.MAX_DAILY_SL_LOCKOUT


def find_strong_signals(state: Dict[str, Any], now: datetime) -> List[Dict[str, Any]]:
    raw = bot.fetch_tickers()
    now_ts = int(now.timestamp())
    btc = bot.get_hourly_bias("BTC_USDT", now_ts)
    btc_bias = btc["direction"] if btc else "FLAT"
    candidates = []
    stats = {"cooldown": 0}
    for ticker in raw:
        symbol = str(ticker.get("contract", ""))
        if not symbol.endswith("_USDT") or bot.LEVERAGED_TOKEN_RE.search(symbol):
            continue
        if symbol in state["positions"] or symbol in state.get("foreign", {}):
            continue
        price = bot.safe_float(ticker.get("last"))
        change = bot.safe_float(ticker.get("change_percentage"))
        volume = bot.safe_float(ticker.get("volume_24h_quote") or ticker.get("volume_24h_settle"))
        if price <= 0 or volume < bot.MIN_QUOTE_VOLUME:
            continue
        if change >= bot.MIN_CHANGE_PCT:
            direction = "LONG"
        elif change <= -bot.MIN_CHANGE_PCT:
            direction = "SHORT"
        else:
            continue
        if in_cooldown(state, symbol, direction, now):
            stats["cooldown"] += 1
            continue
        candidates.append((volume, symbol, price, change, direction))

    candidates.sort(reverse=True)
    strong = []
    start = time.time()
    stats.update({"candidates": len(candidates), "analyzed": 0, "no_signal": 0, "score": 0,
                  "adx": 0, "volume": 0, "chasing": 0, "wide_sl": 0})
    for volume, symbol, price, change, direction in candidates[:bot.MAX_CANDIDATES]:
        if time.time() - start > bot.SCAN_BUDGET_SEC:
            break
        try:
            stats["analyzed"] += 1
            analysis = bot.analyze_signal(symbol, direction, now_ts, price, btc_bias)
            if not analysis:
                stats["no_signal"] += 1   # 기본 진입 조건(추세·눌림 재돌파 등) 미충족
                continue
            if not is_strong(analysis, symbol):
                if analysis["score"] < STRICT_MIN_SCORE:
                    stats["score"] += 1
                elif analysis["adx"] < STRICT_MIN_ADX:
                    stats["adx"] += 1
                else:
                    stats["volume"] += 1
                logging.info("below strict filter: %s %s score=%s adx=%.1f vol=%.2f", symbol, direction,
                             analysis["score"], analysis["adx"], analysis["volume_surge"])
                continue
            if is_chasing(direction, analysis):
                stats["chasing"] += 1
                logging.info("chasing entry skipped: %s %s rsi15=%.1f rsi1h=%.1f",
                             symbol, direction, analysis["rsi15"], analysis["rsi1h"])
                continue
            sl_pct = analysis["atr"] * bot.ATR_SL / price * 100.0
            if sl_pct > bot.MAX_SL_PCT:
                stats["wide_sl"] += 1
                continue
            strong.append({"symbol": symbol, "direction": direction, "price": price, "change": change,
                           "volume": volume, "analysis": analysis, "sl_pct": sl_pct, "btc_bias": btc_bias})
        except Exception:
            logging.exception("analysis failed for %s", symbol)
    strong.sort(key=lambda s: (s["analysis"]["score"], s["analysis"]["volume_surge"]), reverse=True)
    logging.info("scan summary: 후보 %d (쿨다운 제외 %d) · 분석 %d · 기본조건 미충족 %d · 점수 미달 %d · ADX 미달 %d · "
                 "거래량 미달 %d · 추격 %d · 손절폭 과다 %d → 통과 %d",
                 stats["candidates"], stats["cooldown"], stats["analyzed"], stats["no_signal"], stats["score"],
                 stats["adx"], stats["volume"], stats["chasing"], stats["wide_sl"], len(strong))
    return strong


def theme_blocked(state: Dict[str, Any], symbol: str, direction: str) -> bool:
    theme, sign = bot.theme_exposure(symbol, direction)
    if not theme:
        return False
    for held, info in state["positions"].items():
        t, s = bot.theme_exposure(held, info["direction"])
        if t == theme and s == sign:
            return True
    return False


def ai_approves(sig: Dict[str, Any]) -> Tuple[bool, str]:
    a = sig["analysis"]
    sign = 1 if sig["direction"] == "LONG" else -1
    price, atr = sig["price"], a["atr"]
    slot = {"direction": sig["direction"], "entry_price": price,
            "stop_loss": price - sign * atr * bot.ATR_SL,
            "tp1": price + sign * atr * bot.ATR_TP_MULTS[0],
            "tp2": price + sign * atr * bot.ATR_TP_MULTS[1],
            "tp3": price + sign * atr * bot.ATR_TP_MULTS[2]}
    text = bot.ai_committee.review_and_format(
        slot, sig["symbol"], bot.get_asset_category(sig["symbol"]), sig["change"], sig["btc_bias"],
        a, {"stats": {}}, time.time())
    verdict = (slot.get("ai") or {}).get("verdict", "UNAVAILABLE")
    return verdict == "APPROVE", text


# ───────────────────────────── 진입 ─────────────────────────────
def experiment_tags(sig: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """진입 시점의 실험 판정 (experiments.py) — 실거래 결과를 실험별로 비교하려고 기록만 함."""
    try:
        import experiments
        res = experiments.evaluate({
            "symbol": sig["symbol"], "direction": sig["direction"],
            "category": bot.get_asset_category(sig["symbol"]), "price": sig["price"],
            "analysis": sig["analysis"], "btc_bias": sig.get("btc_bias"), "now_ts": int(now.timestamp())})
        return {t["key"]: (None if t["ok"] is None else int(t["ok"])) for t in res["tags"]}
    except Exception:
        logging.exception("experiment tags failed for %s", sig.get("symbol"))
        return {}


def open_position(state: Dict[str, Any], sig: Dict[str, Any], now: datetime, limit: int = MAX_POSITIONS,
                  risk_pct: float = RISK_PCT) -> None:
    symbol, direction, a = sig["symbol"], sig["direction"], sig["analysis"]
    sign = 1 if direction == "LONG" else -1
    contract = get_contract(symbol)
    multiplier = bot.safe_float(contract.get("quanto_multiplier"), 1.0) or 1.0
    min_size = int(bot.safe_float(contract.get("order_size_min"), 1.0) or 1)
    tick = str(contract.get("order_price_round", "0"))

    # 실험 판정은 주문 전에 계산 (API 호출이 많아 수 초 걸림 — 주문 뒤에 하면 상태 저장 전 공백이 생김)
    tags = experiment_tags(sig, now)
    account = get_account()
    if account.get("in_dual_mode"):
        raise GateError("양방향(dual) 포지션 모드입니다. 단방향(one-way) 모드로 바꿔 주세요.")
    equity = bot.safe_float(account.get("total"))
    available = bot.safe_float(account.get("available"))
    price = get_last_price(symbol) or sig["price"]

    # 수량: 손절 시 계좌의 risk_pct% 손실 (평소 RISK_PCT, 브레이크 '주의' 때는 줄어듦)
    risk_dist = a["atr"] * bot.ATR_SL
    sl_pct = risk_dist / price * 100.0
    notional = equity * risk_pct / 100.0 / (sl_pct / 100.0)
    leverage, _, _ = bot.calculate_reference_leverage(symbol, sl_pct, sig["volume"], sig["change"],
                                                      a.get("atr_ratio", 1.0))
    leverage = min(leverage, MAX_AUTO_LEVERAGE)
    # 남은 자리 수만큼 가용 증거금을 나눠서, 이 포지션 증거금이 그 몫을 넘지 않게 제한
    free_slots = max(1, limit - occupied(state))
    max_margin = available * 0.95 / free_slots
    if notional / leverage > max_margin:
        notional = max_margin * leverage
    size = int(notional / (price * multiplier))
    if size < min_size:
        logging.info("size too small for %s (%s < %s); skip", symbol, size, min_size)
        return

    set_leverage(symbol, leverage)
    order = market_order(symbol, sign * size)
    fill = bot.safe_float(order.get("fill_price")) or price
    filled = abs(int(bot.safe_float(order.get("size"), size) - bot.safe_float(order.get("left"), 0)))
    if not DRY_RUN:
        filled = abs(get_position_size(symbol))
    if filled <= 0:
        notify(f"⚠️ {symbol} 진입 주문이 체결되지 않았습니다.")
        return

    atr = a["atr"]
    stop = fill - sign * risk_dist
    tp1, tp2, tp3 = (fill + sign * atr * m for m in bot.ATR_TP_MULTS)
    rule_stop, rule_tp = (2, 1) if direction == "LONG" else (1, 2)
    half = filled // 2 if filled // 2 >= min_size else 0
    sl_id = place_trigger(symbol, stop, rule_stop, 0, True, tick)
    tp1_id = place_trigger(symbol, tp1, rule_tp, -sign * half, False, tick) if half else 0
    tp3_id = place_trigger(symbol, tp3, rule_tp, 0, True, tick)

    state["positions"][symbol] = {
        "direction": direction, "entry_price": fill, "entry_time": now.isoformat(),
        "size": filled, "leverage": leverage, "atr": atr, "risk": risk_dist,
        "stop": stop, "tp1": tp1, "tp2": tp2, "tp3": tp3, "tick": tick, "min_size": min_size,
        "tp1_reached": False, "tp2_reached": False,
        "sl_id": sl_id, "tp1_id": tp1_id, "tp3_id": tp3_id,
        "score": a["score"],
        "margin": fill * filled * multiplier / leverage, "equity_at_entry": equity,
        "risk_pct": risk_pct,
        # 실제 1R 금액 = 체결 수량 기준 손절 시 손실 (증거금 부족으로 수량이 줄면 계좌 % 보다 작아짐)
        "risk_usdt": round(filled * multiplier * risk_dist, 4),
        "tags": tags,  # 실험 판정 (기록만, 매매에는 영향 없음)
    }
    save_state(state)
    notify(
        f"🟢 <b>진입</b> {symbol} {bot.dir_tag(direction)}\n"
        f"체결가 <code>{bot.fmt_price(fill)}</code> | 수량 {filled}계약 | {leverage}배 격리\n"
        f"SL <code>{bot.fmt_price(stop)}</code> (계좌 약 -{filled * multiplier * risk_dist / equity * 100 if equity > 0 else risk_pct:.1f}%)\n"
        f"TP1 <code>{bot.fmt_price(tp1)}</code> · TP2 <code>{bot.fmt_price(tp2)}</code> · TP3 <code>{bot.fmt_price(tp3)}</code>\n"
        f"품질 점수 {a['score']}/{bot.MAX_SCORE} · ADX {a['adx']:.1f} · 거래량 {a['volume_surge']:.2f}배"
    )


# ───────────────────────────── 관리 ─────────────────────────────
# ───────────────────────────── 거래소 대조 ─────────────────────────────
def exchange_positions() -> Dict[str, Dict[str, Any]]:
    """거래소에 실제로 열려 있는 포지션 (수량 0 제외)."""
    data = gate("GET", f"/futures/{SETTLE}/positions") or []
    return {p["contract"]: p for p in data if int(bot.safe_float(p.get("size"))) != 0}


def open_triggers() -> Dict[str, List[Dict[str, Any]]]:
    """열려 있는 조건부 주문 전체를 종목별로."""
    data = gate("GET", f"/futures/{SETTLE}/price_orders", {"status": "open"}) or []
    out: Dict[str, List[Dict[str, Any]]] = {}
    for order in data:
        out.setdefault((order.get("initial") or {}).get("contract", ""), []).append(order)
    return out


def is_bot_order(order: Dict[str, Any]) -> bool:
    return str((order.get("initial") or {}).get("text", "")).startswith("t-autobot")


def has_stop_order(orders: List[Dict[str, Any]], direction: str, sl_id: int) -> bool:
    """손절 역할을 하는 전량 종료 조건부 주문이 있는지 (봇 주문 id 또는 같은 방향 규칙)."""
    stop_rule = 2 if direction == "LONG" else 1
    for order in orders:
        if int(bot.safe_float(order.get("id"))) == sl_id:
            return True
        if (order.get("initial") or {}).get("close") and \
                int(bot.safe_float((order.get("trigger") or {}).get("rule"))) == stop_rule:
            return True
    return False


def occupied(state: Dict[str, Any]) -> int:
    """자리 수: 봇 포지션만 센다 (12/08 사용자 결정: 수동 포지션은 자리에서 제외).
    COUNT_FOREIGN_SLOTS=1 이면 예전처럼 수동 포지션도 자리로 센다.
    수동 포지션의 증거금은 가용 증거금(available)에서 이미 빠지고, 같은 방향 한도에는 계속 포함된다."""
    own = len(state["positions"])
    return own + len(state.get("foreign", {})) if COUNT_FOREIGN_SLOTS else own


def trigger_fired(order_id: Any) -> bool:
    """조건부 주문이 실제로 실행됐는지 (TP3 체결 뒤 가격이 되돌아와 SL 로 잘못 기록되는 것 방지)."""
    try:
        oid = int(bot.safe_float(order_id))
        if oid <= 0 or DRY_RUN:
            return False
        o = gate("GET", f"/futures/{SETTLE}/price_orders/{oid}") or {}
        return o.get("status") == "finished" and o.get("finish_as") == "succeeded"
    except Exception:
        return False


def adopt_position(state: Dict[str, Any], symbol: str, pos: Dict[str, Any],
                   orders: List[Dict[str, Any]], now: datetime) -> None:
    """캐시를 잃어버린 봇 포지션을 거래소 주문 정보로 복구."""
    size = int(bot.safe_float(pos.get("size")))
    direction = "LONG" if size > 0 else "SHORT"
    sign = 1 if size > 0 else -1
    entry = bot.safe_float(pos.get("entry_price"))
    contract = get_contract(symbol)
    tick = str(contract.get("order_price_round", "0"))
    min_size = int(bot.safe_float(contract.get("order_size_min"), 1.0) or 1)
    candles = bot.fetch_completed_candles(symbol, "1h", 3600, int(now.timestamp()), limit=60)
    atr = bot.atr_value(candles, 14) or entry * 0.01
    stop_rule = 2 if direction == "LONG" else 1
    sl = tp1 = tp3 = None
    for order in orders:
        is_close = bool((order.get("initial") or {}).get("close"))
        rule = int(bot.safe_float((order.get("trigger") or {}).get("rule")))
        if is_close and rule == stop_rule:
            sl = order
        elif is_close:
            tp3 = order
        else:
            tp1 = order
    price_of = lambda o: bot.safe_float((o.get("trigger") or {}).get("price"))  # noqa: E731
    stop = price_of(sl) if sl else entry - sign * atr * bot.ATR_SL
    multiplier = bot.safe_float(contract.get("quanto_multiplier"), 1.0) or 1.0
    try:
        equity_now = bot.safe_float(get_account().get("total"))
    except Exception:
        equity_now = 0.0
    state["positions"][symbol] = {
        "direction": direction, "entry_price": entry, "entry_time": now.isoformat(),
        "size": abs(size), "leverage": int(bot.safe_float(pos.get("leverage"))), "atr": atr,
        "risk": abs(entry - stop), "stop": stop,
        "tp1": price_of(tp1) if tp1 else entry + sign * atr * bot.ATR_TP_MULTS[0],
        "tp2": entry + sign * atr * bot.ATR_TP_MULTS[1],
        "tp3": price_of(tp3) if tp3 else entry + sign * atr * bot.ATR_TP_MULTS[2],
        "tick": tick, "min_size": min_size,
        "tp1_reached": tp1 is None, "tp2_reached": False,
        "sl_id": int(sl["id"]) if sl else 0, "tp1_id": int(tp1["id"]) if tp1 else 0,
        "tp3_id": int(tp3["id"]) if tp3 else 0, "score": 0, "adopted": True,
        # 복구 포지션도 R·일일 손실 한도에 잡히도록 1R 을 거래소 수량·손절가로 다시 계산
        "risk_usdt": round(abs(size) * multiplier * abs(entry - stop), 4),
        "equity_at_entry": equity_now, "risk_pct": RISK_PCT,
        "margin": entry * abs(size) * multiplier / (int(bot.safe_float(pos.get("leverage"))) or 1),
    }
    notify(f"🔁 <b>봇 기록 복구</b> {symbol} {bot.dir_tag(direction)}\n"
           f"저장된 기록이 없어 거래소 주문으로 다시 관리합니다. 손절 <code>{bot.fmt_price(stop)}</code>"
           f"{'' if sl else ' (새로 걸 예정)'}\n보유 시간은 지금부터 다시 셉니다.")


def reconcile(state: Dict[str, Any], now: datetime) -> Dict[str, List[Dict[str, Any]]]:
    """거래소 포지션과 봇 기록을 맞춤. 봇 주문이 붙은 포지션은 복구, 아니면 '관리 안 함'으로 표시."""
    if DRY_RUN:
        return {}
    positions = exchange_positions()
    triggers = open_triggers()
    foreign: Dict[str, str] = {}
    foreign_info: Dict[str, Dict[str, Any]] = {}
    for symbol, pos in positions.items():
        if symbol in state["positions"]:
            continue
        mine = [o for o in triggers.get(symbol, []) if is_bot_order(o)]
        if mine:
            try:
                adopt_position(state, symbol, pos, mine, now)
            except Exception:
                logging.exception("adopt failed for %s", symbol)
                foreign[symbol] = "LONG" if bot.safe_float(pos.get("size")) > 0 else "SHORT"
            continue
        foreign[symbol] = "LONG" if bot.safe_float(pos.get("size")) > 0 else "SHORT"
    for symbol, direction in foreign.items():
        pos = positions.get(symbol) or {}
        f = bot.safe_float
        lev = f(pos.get("leverage")) or f(pos.get("cross_leverage_limit"))
        # 대시보드 표시용 (매매 판단에는 쓰지 않음)
        foreign_info[symbol] = {"d": direction, "entry": f(pos.get("entry_price")), "mark": f(pos.get("mark_price")),
                                "upnl": round(f(pos.get("unrealised_pnl")), 4), "lev": lev, "liq": f(pos.get("liq_price")),
                                "value": round(f(pos.get("value")), 2), "margin": round(f(pos.get("margin")), 2),
                                "at": now.isoformat()}
    notified = set(state.get("foreign_notified", []))
    for symbol, direction in foreign.items():
        if symbol not in notified:
            notify(f"👀 <b>봇이 관리하지 않는 포지션</b> {symbol} {bot.dir_tag(direction)}\n"
                   "이 종목에는 봇이 진입하지 않아요. 자동봇 자리 계산에서는 빠지지만, "
                   "증거금과 같은 방향 한도에는 반영돼요.")
    state["foreign"] = foreign
    state["foreign_info"] = foreign_info
    state["foreign_notified"] = sorted(foreign)
    if foreign:
        logging.info("foreign positions: %s", foreign)
    return triggers


def key_age_reminder(state: Dict[str, Any], api_key: str, label: str, now: datetime, send_fn) -> None:
    """같은 키를 KEY_WARN_DAYS 일 이상 쓰면 하루 한 번 교체 알림 (키 값은 저장하지 않고 해시 앞부분만)."""
    key_id = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]
    info = state.setdefault("key_age", {})
    today = now.date().isoformat()
    if info.get("id") != key_id:
        info.clear()
        info.update({"id": key_id, "first_seen": today, "last_warn": ""})
    age = (now.date() - date.fromisoformat(info["first_seen"])).days
    if age >= KEY_WARN_DAYS and info.get("last_warn") != today:
        info["last_warn"] = today
        send_fn(f"🔑 <b>{label} API 키 교체 필요</b>\n이 키를 쓴 지 {age}일째예요. IP 제한이 없는 키는 90일이 지나면 "
                "게이트아이오에서 자동으로 꺼집니다. 새 키를 만들어 GitHub Secrets 값을 바꿔 주세요.")


def replace_stop(symbol: str, info: Dict[str, Any], new_stop: float) -> None:
    rule = 2 if info["direction"] == "LONG" else 1
    new_id = place_trigger(symbol, new_stop, rule, 0, True, info["tick"])  # 새 스탑을 먼저 걸고
    cancel_trigger(info.get("sl_id", 0))                                    # 기존 스탑 취소
    info["sl_id"] = new_id
    info["stop"] = new_stop


def realized_pnl(symbol: str, since: datetime) -> Optional[float]:
    """진입 이후 이 종목의 실현손익 + 수수료 + 펀딩비 합계 (USDT). 조회 실패 시 None."""
    if DRY_RUN:
        return None
    try:
        rows = gate("GET", f"/futures/{SETTLE}/account_book",
                    {"contract": symbol, "from": int(since.timestamp()) - 60, "limit": 1000}) or []
        return sum(bot.safe_float(r.get("change")) for r in rows
                   if r.get("type") in ("pnl", "fee", "fund"))
    except GateError:
        logging.exception("account_book failed for %s", symbol)
        return None


def record_close(state: Dict[str, Any], symbol: str, info: Dict[str, Any], reason: str,
                 price: float, now: datetime) -> None:
    cancel_all_triggers(symbol)
    sign = 1 if info["direction"] == "LONG" else -1
    pct = (price - info["entry_price"]) / info["entry_price"] * 100.0 * sign
    final_reason = reason
    if reason == "STOPPED":
        final_reason = "TRAILING_STOP" if info["tp1_reached"] else "SL"
    state["closed"][symbol] = {"time": now.isoformat(), "direction": info["direction"], "reason": final_reason}
    if final_reason == "SL":
        state["sl_history"].append([symbol, now.isoformat()])
    state["sl_history"] = [x for x in state["sl_history"]
                           if (now - bot.parse_iso(x[1], now)).total_seconds() <= 86400]
    del state["positions"][symbol]
    save_state(state)
    leverage = int(bot.safe_float(info.get("leverage"))) or 1
    lines = [f"⚪ <b>종료</b> {symbol} {bot.dir_tag(info['direction'])} | {final_reason}",
             f"진입 <code>{bot.fmt_price(info['entry_price'])}</code> → 종료 무렵 <code>{bot.fmt_price(price)}</code>"
             f" (가격 {pct:+.2f}%)",
             f"레버리지 {leverage}배 반영 <b>{pct * leverage:+.1f}%</b> (증거금 대비, 분할익절 전 기준)"]
    pnl = realized_pnl(symbol, bot.parse_iso(info.get("entry_time", ""), now))
    risk_plan = bot.safe_float(info.get("equity_at_entry")) * bot.safe_float(info.get("risk_pct"), RISK_PCT) / 100.0
    # R 은 실제 체결 수량의 1R 기준 (12/11 부터 기록). 없으면 계획 1R(잔고 × 위험%)
    risk_usdt = bot.safe_float(info.get("risk_usdt")) or risk_plan
    state.setdefault("history", []).append({
        "closed_at": now.isoformat(), "symbol": symbol, "direction": info["direction"],
        "reason": final_reason, "entry": info["entry_price"], "exit": price, "leverage": leverage,
        "entry_time": info.get("entry_time"), "score": info.get("score"),
        "tp1": bool(info.get("tp1_reached")), "tp2": bool(info.get("tp2_reached")),
        "pnl": round(pnl, 4) if pnl is not None else None,
        "r": round(pnl / risk_usdt, 3) if pnl is not None and risk_usdt > 0 else None,
        # 손익 조회 실패 시 가격으로 추정한 R (일일 손실 한도용, 성적 통계에는 안 씀)
        "r_est": round((price - info["entry_price"]) * sign / info["risk"], 3) if bot.safe_float(info.get("risk")) > 0 else None,
        "eq": round(bot.safe_float(info.get("equity_at_entry")), 2),           # 진입 당시 잔고
        "risk_usdt": round(risk_plan, 4),                                        # 계획 1R (잔고 × 위험%)
        "risk_real": info.get("risk_usdt"),                                      # 실제 1R (체결 수량 기준)
        "tags": info.get("tags") or {},                                          # 진입 시 실험 판정
    })
    state["history"] = state["history"][-500:]
    state["trade_count"] = int(state.get("trade_count", 0)) + 1
    save_state(state)
    if pnl is not None:
        margin = bot.safe_float(info.get("margin"))
        equity = bot.safe_float(info.get("equity_at_entry"))
        detail = []
        if margin > 0:
            detail.append(f"증거금 대비 {pnl / margin * 100:+.1f}%")
        if equity > 0:
            detail.append(f"계좌 대비 {pnl / equity * 100:+.2f}%")
        lines.append(f"💵 실제 손익 <b>{pnl:+,.2f} USDT</b> (수수료·펀딩비 포함"
                     f"{' · ' + ' · '.join(detail) if detail else ''})")
    notify("\n".join(lines))
    count = state["trade_count"]
    if MILESTONE_EVERY > 0 and count % MILESTONE_EVERY == 0:
        notify(build_report(state, now, days=None, title=f"🏁 <b>자동매매 {count}건 달성 · 누적 리포트</b>"))


def manage(state: Dict[str, Any], now: datetime, triggers: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> None:
    for symbol, info in list(state["positions"].items()):
        try:
            direction = info["direction"]
            sign = 1 if direction == "LONG" else -1
            entry, atr = info["entry_price"], info["atr"]
            price = get_last_price(symbol)
            size = abs(get_position_size(symbol)) if not DRY_RUN else info["size"]

            if size == 0:  # 거래소에서 SL/TP3 가 실행됐거나 수동 종료
                reached_tp3 = (price - info["tp3"]) * sign >= 0 or trigger_fired(info.get("tp3_id"))
                record_close(state, symbol, info, "TP3" if reached_tp3 else "STOPPED", price, now)
                continue

            def beyond(level: float) -> bool:
                return (price - level) * sign >= 0

            # 손절 주문이 거래소에 없으면(수동 취소 등) 다시 건다
            if triggers is not None and not DRY_RUN:
                if not has_stop_order(triggers.get(symbol, []), direction, int(info.get("sl_id") or 0)):
                    rule = 2 if direction == "LONG" else 1
                    info["sl_id"] = place_trigger(symbol, info["stop"], rule, 0, True, info["tick"])
                    notify(f"🛡️ <b>손절 주문 복구</b> {symbol}\n거래소에 손절 주문이 없어 "
                           f"<code>{bot.fmt_price(info['stop'])}</code>에 다시 걸었습니다.")

            # TP1: 분할익절 체결(수량 감소) 또는 가격 도달
            if not info["tp1_reached"] and (size < info["size"] or beyond(info["tp1"])):
                info["tp1_reached"] = True
                if size >= info["size"] and info.get("tp1_id"):  # 트리거가 아직 안 돌았으면 직접 절반 청산
                    cancel_trigger(info["tp1_id"])
                    half = size // 2
                    if half >= info["min_size"]:
                        market_order(symbol, -sign * half, reduce_only=True)
                replace_stop(symbol, info, entry + sign * atr * bot.PROFIT_LOCK_ATR)
                notify(f"🎯 <b>TP1</b> {symbol} 50% 익절, 스탑을 본절로 이동")

            if info["tp1_reached"]:
                target = info["stop"]
                if not info["tp2_reached"] and beyond(info["tp2"]):
                    info["tp2_reached"] = True
                    target = entry + sign * atr * bot.TP2_LOCK_ATR
                    notify(f"🎯 <b>TP2</b> {symbol} 도달, 스탑을 TP1 가격으로 상향")
                m15 = bot.fetch_completed_candles(symbol, "15m", 900, int(now.timestamp()), limit=50)
                if len(m15) >= 21:
                    ema21 = bot.ema([c["c"] for c in m15], 21)
                    if ema21 and (ema21 - target) * sign > 0 and (price - ema21) * sign > 0:
                        target = ema21
                if (target - info["stop"]) * sign >= atr * STOP_UPDATE_MIN_ATR:
                    replace_stop(symbol, info, target)

            held_h = (now - bot.parse_iso(info["entry_time"], now)).total_seconds() / 3600.0
            pct = (price - entry) / entry * 100.0 * sign
            if held_h >= bot.TIME_STOP_HOURS:
                market_order(symbol, 0, close=True)
                record_close(state, symbol, info, "TIME_STOP", price, now)
                continue
            if held_h >= bot.ROTATE_HOURS and pct >= bot.ROTATE_MIN_PROFIT_PCT:
                market_order(symbol, 0, close=True)
                record_close(state, symbol, info, "ROTATE", price, now)
                continue
            save_state(state)
        except Exception:
            logging.exception("manage failed for %s", symbol)


# ───────────────────────────── 성과 악화 브레이크 ─────────────────────────────
def evaluate_brake(prev_level: str, signal_rows: List[Dict[str, Any]],
                   history: List[Dict[str, Any]], now: datetime) -> Dict[str, Any]:
    """최근 성적으로 브레이크 단계를 정한다. normal / caution(위험 축소) / pause(신규 진입 중지).

    - caution: 시그널 봇 최근 BRAKE_WINDOW건 평균 R < BRAKE_AVG_R.
      한번 걸리면 평균 R이 BRAKE_RESUME_R 이상으로 회복될 때까지 유지 (자주 껐다 켜지지 않게).
    - pause: 자동매매 실거래가 BRAKE_SL_STREAK번 연속 손절이면, 마지막 손절부터 BRAKE_PAUSE_HOURS 동안.
    """
    rows = sorted(signal_rows, key=lambda r: str(r.get("closed_at", "")))[-BRAKE_WINDOW:]
    avg_r = sum(bot.safe_float(r.get("net_r")) for r in rows) / len(rows) if rows else 0.0
    level, reasons = "normal", []
    if len(rows) >= BRAKE_MIN_TRADES:
        if avg_r < BRAKE_AVG_R or (prev_level in ("caution", "pause") and avg_r < BRAKE_RESUME_R):
            level = "caution"
            reasons.append(f"시그널 봇 최근 {len(rows)}건 평균 {avg_r:+.2f}R")
    pause_until = None
    recent = history[-BRAKE_SL_STREAK:] if BRAKE_SL_STREAK > 0 else []
    if len(recent) == BRAKE_SL_STREAK and all(h.get("reason") == "SL" for h in recent):
        until = bot.parse_iso(str(recent[-1].get("closed_at", "")), now) + timedelta(hours=BRAKE_PAUSE_HOURS)
        if now < until:
            level, pause_until = "pause", until
            reasons.append(f"실거래 {BRAKE_SL_STREAK}연속 손절")
    return {"level": level, "avg_r": round(avg_r, 3), "n": len(rows), "reasons": reasons,
            "pause_until": pause_until.isoformat() if pause_until else None}


BRAKE_LABEL = {"normal": "정상", "caution": "주의 (위험 축소)", "pause": "중지 (신규 진입 쉼)"}


def update_brake(state: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """브레이크 단계를 계산하고, 단계가 바뀌면 텔레그램으로 알린다."""
    if BRAKE_MODE == "off":
        return {"level": "normal"}
    prev = state.get("brake", {}).get("level", "normal")
    try:
        result = evaluate_brake(prev, bot.read_trade_csv(), state.get("history", []), now)
    except Exception:
        logging.exception("brake evaluation failed")
        return {"level": "normal"}
    prev_since = state.get("brake", {}).get("since")
    since = prev_since if result["level"] == prev and prev_since else now.isoformat()
    state["brake"] = {"level": result["level"], "since": since, "avg_r": result["avg_r"]}
    if result["level"] != prev:
        applied = BRAKE_MODE == "on"
        lines = [f"🚦 <b>브레이크 {BRAKE_LABEL[prev]} → {BRAKE_LABEL[result['level']]}</b>"]
        if result["reasons"]:
            lines.append("근거: " + " · ".join(result["reasons"]))
        else:
            lines.append(f"시그널 봇 최근 {result['n']}건 평균 {result['avg_r']:+.2f}R 로 회복")
        if result["level"] == "caution":
            lines.append(f"조치: 건당 위험 {RISK_PCT:g}% → {RISK_PCT * BRAKE_RISK_SCALE:g}%")
        elif result["level"] == "pause":
            lines.append(f"조치: {bot.parse_iso(result['pause_until'], now).astimezone(KST):%m/%d %H:%M} (KST)까지 신규 진입 중지")
        else:
            lines.append(f"조치: 건당 위험 {RISK_PCT:g}%로 정상 매매")
        if not applied:
            lines.append("ℹ️ 알림 모드라 실제 매매에는 적용하지 않았어요. 적용하려면 저장소 변수 BRAKE_MODE 를 on 으로.")
        notify("\n".join(lines))
    return result


def daily_loss_r(state: Dict[str, Any], now: datetime) -> float:
    """최근 24시간 자동매매 종료 거래의 R 합계."""
    total = 0.0
    for h in state.get("history", []):
        r = h.get("r")
        if r is None:
            r = h.get("r_est")  # 손익 조회 실패한 거래도 한도에서 빠지지 않게
        if r is None:
            continue
        if (now - bot.parse_iso(str(h.get("closed_at", "")), now)).total_seconds() <= 86400:
            total += float(r)
    return total


def daily_loss_blocked(state: Dict[str, Any], now: datetime) -> bool:
    if DAILY_LOSS_LIMIT_R <= 0:
        return False
    loss = daily_loss_r(state, now)
    hit = loss <= -DAILY_LOSS_LIMIT_R
    if hit and not state.get("daily_loss_alerted"):
        notify(f"🛑 <b>일일 손실 한도</b> 최근 24시간 {loss:+.2f}R (한도 -{DAILY_LOSS_LIMIT_R:g}R)\n"
               "신규 진입을 쉬어요. 보유 포지션 관리는 계속해요. 24시간 합계가 한도 위로 회복되면 자동 재개.")
    if not hit and state.get("daily_loss_alerted"):
        notify(f"✅ 일일 손실 한도 해제 (최근 24시간 {loss:+.2f}R) — 신규 진입 재개")
    state["daily_loss_alerted"] = hit
    return hit


# ───────────────────────────── 계좌 안전장치 ─────────────────────────────
def evaluate_guard(guard: Dict[str, Any], nav: float, now: datetime, reset_token: str = "",
                   manual_halt: bool = False) -> Dict[str, Any]:
    """고점 대비 낙폭·진입 실패·수동 정지를 판단한다. guard(상태 dict)를 고쳐서 돌려준다.

    반환 guard["level"]: normal / halve(위험 절반) / halt(신규 진입 정지)
    guard["halted"]: 사람이 풀어야 하는 정지 사유 (None 이면 없음). 리셋 토큰이 바뀌면 풀림.
    """
    events: List[str] = []
    known = guard.get("reset_token")
    if known is None:
        guard["reset_token"] = reset_token  # 처음 보는 값은 기록만 (실수로 해제되지 않게)
    elif reset_token != known:
        guard["reset_token"] = reset_token
        if guard.get("halted"):
            events.append(f"정지 해제 (사유였던 것: {guard['halted']})")
        guard["halted"] = None
        guard["peak"] = nav
        guard["entry_failures"] = []
        events.append(f"고점을 현재 순자산 {nav:,.2f} USDT 로 재설정")
    if nav > 0 and nav > float(guard.get("peak") or 0):
        guard["peak"] = nav
    peak = float(guard.get("peak") or 0)
    dd = (1 - nav / peak) * 100 if peak > 0 and nav > 0 else 0.0
    guard["drawdown_pct"] = round(dd, 2)
    if not guard.get("halted") and dd >= DD_STOP_PCT:
        guard["halted"] = f"고점 대비 -{dd:.1f}% (한도 -{DD_STOP_PCT:g}%)"
    fails = [t for t in guard.get("entry_failures", [])
             if (now - bot.parse_iso(t, now)).total_seconds() <= 86400]
    guard["entry_failures"] = fails
    if not guard.get("halted") and ENTRY_FAIL_HALT > 0 and len(fails) >= ENTRY_FAIL_HALT:
        guard["halted"] = f"24시간 안에 진입 실패 {len(fails)}회"
    if manual_halt:
        level = "halt"
    elif guard.get("halted"):
        level = "halt"
    elif dd >= DD_HALVE_PCT:
        level = "halve"
    else:
        level = "normal"
    guard["level"] = level
    guard["events"] = events
    return guard


GUARD_LABEL = {"normal": "정상", "halve": "위험 절반", "halt": "신규 진입 정지"}


def update_guard(state: Dict[str, Any], now: datetime, nav: float) -> Dict[str, Any]:
    guard = state.setdefault("guard", {})
    prev = guard.get("level", "normal")
    prev_manual = bool(guard.get("manual"))
    evaluate_guard(guard, nav, now, TRADER_RESET, TRADER_HALT)
    guard["manual"] = TRADER_HALT
    lines = list(guard.pop("events", []))
    if TRADER_HALT != prev_manual:
        lines.append("🛑 수동 킬 스위치 ON — 신규 진입 정지 (TRADER_HALT=1)" if TRADER_HALT
                     else "✅ 수동 킬 스위치 OFF (TRADER_HALT 해제)")
    if guard["level"] != prev:
        lines.append(f"🛡️ <b>계좌 안전장치 {GUARD_LABEL[prev]} → {GUARD_LABEL[guard['level']]}</b>")
        lines.append(f"순자산 {nav:,.2f} USDT · 고점 {float(guard.get('peak') or 0):,.2f} · 낙폭 -{guard['drawdown_pct']:.1f}%")
        if guard.get("halted"):
            lines.append(f"사유: {guard['halted']}. 자동으로 풀리지 않아요. 확인 후 저장소 변수 TRADER_RESET 값을 새 값으로 바꾸면 해제.")
        elif guard["level"] == "halve":
            lines.append(f"조치: 건당 위험 {RISK_PCT:g}% → {RISK_PCT * 0.5:g}% (낙폭 -{DD_HALVE_PCT:g}% 위로 회복하면 해제)")
        if not TRADER_HALT and BRAKE_MODE != "on" and guard["level"] != "normal":
            lines.append("ℹ️ 알림 모드라 실제 매매에는 적용하지 않았어요 (BRAKE_MODE=on 이어야 적용, 수동 킬 스위치는 항상 적용).")
        lines.append("보유 포지션 관리(손절·익절)는 계속해요.")
    if lines:
        notify("\n".join(lines))
    return guard


def guard_decision(guard: Dict[str, Any]) -> Tuple[bool, float]:
    """(신규 진입 막을지, 위험 배수)."""
    if guard.get("manual"):
        return True, 1.0
    if BRAKE_MODE != "on":
        return False, 1.0
    if guard.get("level") == "halt":
        return True, 1.0
    if guard.get("level") == "halve":
        return False, 0.5
    return False, 1.0


def scan_and_enter(state: Dict[str, Any], now: datetime) -> None:
    account = get_account()
    nav = bot.safe_float(account.get("total")) + bot.safe_float(account.get("unrealised_pnl"))
    guard = update_guard(state, now, nav)
    blocked, guard_scale = guard_decision(guard)
    if blocked:
        logging.info("scan skipped: 계좌 안전장치 정지 (%s)", guard.get("halted") or "수동 킬 스위치")
        return
    brake = update_brake(state, now)
    if daily_loss_blocked(state, now):
        logging.info("scan skipped: 일일 손실 한도 (%.2fR)", daily_loss_r(state, now))
        return
    risk_pct = RISK_PCT
    if BRAKE_MODE == "on":
        if brake["level"] == "pause":
            logging.info("scan skipped: 브레이크 중지 (%s까지)", brake.get("pause_until"))
            return
        if brake["level"] == "caution":
            risk_pct = RISK_PCT * BRAKE_RISK_SCALE
    risk_pct *= guard_scale
    equity = bot.safe_float(account.get("total"))
    limit = max_positions_for(equity)
    if state.get("limit") != limit:
        if "limit" in state:
            notify(f"⚖️ 잔고 {equity:,.2f} USDT → 최대 동시 포지션 {state['limit']}개 → <b>{limit}개</b>")
        state["limit"] = limit
    if occupied(state) >= limit:
        logging.info("scan skipped: 자리 없음 (%d/%d 포지션, 봇 외 %d)", occupied(state), limit,
                     len(state.get("foreign", {})))
        return
    signals = find_strong_signals(state, now)
    if signals:
        logging.info("strong signals: %s", [(s["symbol"], s["direction"], s["analysis"]["score"]) for s in signals])
    use_ai = ai_required()
    for sig in signals:
        if occupied(state) >= limit:
            break
        if theme_blocked(state, sig["symbol"], sig["direction"]):
            logging.info("same-theme skipped: %s %s", sig["symbol"], sig["direction"])
            continue
        if same_direction_count(state, sig["direction"]) >= MAX_SAME_DIRECTION:
            logging.info("same-direction cap: %s %s skipped", sig["symbol"], sig["direction"])
            continue
        if use_ai:
            ok, _ = ai_approves(sig)
            if not ok:
                logging.info("AI not approved: %s %s", sig["symbol"], sig["direction"])
                continue
        try:
            open_position(state, sig, now, limit, risk_pct)
        except Exception as exc:
            logging.exception("entry failed for %s", sig["symbol"])
            notify(f"⚠️ {sig['symbol']} 진입 실패: {str(exc)[:200]}")
            state.setdefault("guard", {}).setdefault("entry_failures", []).append(now.isoformat())
            if ENTRY_FAIL_HALT > 0 and len(state["guard"]["entry_failures"]) >= ENTRY_FAIL_HALT:
                break  # 다음 실행에서 안전장치가 정지 여부를 판단


# ───────────────────────────── 주간 리포트 ─────────────────────────────
def _summ(rows: List[Dict[str, Any]], key: str) -> str:
    vals = [r[key] for r in rows if r.get(key) is not None]
    if not vals:
        return "기록 없음"
    wins = sum(1 for v in vals if v > 0)
    unit = "R" if key == "r" else " USDT"
    return f"{len(vals)}건 · 승률 {wins / len(vals):.0%} · 합계 {sum(vals):+,.2f}{unit}"


def signal_bot_eligible(since: datetime) -> List[Dict[str, Any]]:
    """같은 기간 시그널 봇(가상) 거래 중 자동매매 기준을 통과했을 거래."""
    out = []
    for r in bot.read_trade_csv():
        if bot.parse_iso(str(r.get("closed_at", "")), since) < since:
            continue
        if int(bot.safe_float(r.get("strategy_version"))) != bot.STRATEGY_VERSION:
            continue
        if (bot.safe_float(r.get("score")) >= STRICT_MIN_SCORE and bot.safe_float(r.get("adx_1h")) >= STRICT_MIN_ADX
                and bot.safe_float(r.get("volume_surge")) >= min_volume_for(str(r.get("symbol", "")))):
            out.append(r)
    return out


def improvement_hints(rows: List[Dict[str, Any]], sig: List[Dict[str, Any]], manual_pnl: Optional[float]) -> List[str]:
    """표본 수를 지키는 규칙 기반 제안. 근거가 약하면 '유지'를 권함."""
    hints = []
    rs = [r["r"] for r in rows if r.get("r") is not None]
    if len(rs) < 10:
        hints.append(f"실거래 {len(rs)}건으로 표본이 부족해요. 최소 10건(가능하면 30건)까지는 기준을 바꾸지 않는 걸 권해요.")
    else:
        for direction in ("LONG", "SHORT"):
            d = [r["r"] for r in rows if r["direction"] == direction and r.get("r") is not None]
            if len(d) >= 10 and sum(d) / len(d) < -0.15:
                hints.append(f"{'롱' if direction == 'LONG' else '숏'} 평균 {sum(d) / len(d):+.2f}R ({len(d)}건) — "
                             "이 방향 기준 강화를 검토할 만해요.")
        sl = sum(1 for r in rows if r["reason"] == "SL")
        if sl / len(rows) > 0.6:
            hints.append(f"손절 비율 {sl / len(rows):.0%} — 진입 기준이 느슨하거나 장세가 안 맞을 수 있어요.")
    sig_r = [bot.safe_float(r.get("net_r")) for r in sig]
    if len(rs) >= 5 and len(sig_r) >= 5:
        gap = sum(rs) / len(rs) - sum(sig_r) / len(sig_r)
        if gap < -0.3:
            hints.append(f"실거래 평균이 가상 기록보다 {gap:+.2f}R 낮아요 — 체결 지연·슬리피지 점검이 필요해요.")
    if manual_pnl is not None and manual_pnl < 0:
        hints.append(f"직접 매매 손익이 {manual_pnl:+,.2f} USDT예요. 직접 매매에는 손절을 꼭 함께 걸어 주세요.")
    if not hints:
        hints.append("특별히 고칠 점이 보이지 않아요. 지금 기준을 유지하세요.")
    return hints


def build_report(state: Dict[str, Any], now: datetime, days: Optional[int] = 7,
                 title: Optional[str] = None) -> str:
    """days=None 이면 기록 전체(누적) 리포트."""
    history = state.get("history", [])
    if days is None:
        since = min((bot.parse_iso(h["closed_at"], now) for h in history), default=now) - timedelta(minutes=1)
        period = f"누적 {len(history)}건, {since.astimezone(KST):%m/%d}부터"
    else:
        since = now - timedelta(days=days)
        period = f"최근 {days}일"
    hist = [h for h in history if bot.parse_iso(h["closed_at"], now) >= since]
    lines = [f"{title or '📊 <b>자동매매 리포트</b>'} ({period})"]
    if hist:
        lines.append(f"• 실거래: {_summ(hist, 'pnl')} · {_summ(hist, 'r')}")
    else:
        lines.append("• 실거래: 이 기간에 종료된 자동매매 거래가 없어요.")
    for direction, name in (("LONG", "롱"), ("SHORT", "숏")):
        sub = [h for h in hist if h["direction"] == direction]
        if sub:
            lines.append(f"  - {name}: {_summ(sub, 'pnl')}")
    reasons: Dict[str, int] = {}
    for h in hist:
        reasons[h["reason"]] = reasons.get(h["reason"], 0) + 1
    if reasons:
        lines.append("  - 종료 이유: " + ", ".join(f"{k} {v}" for k, v in sorted(reasons.items(), key=lambda x: -x[1])))
    known = [h for h in hist if h.get("pnl") is not None]
    if known:
        best = max(known, key=lambda h: h["pnl"])
        worst = min(known, key=lambda h: h["pnl"])
        lines.append(f"  - 최고 {best['symbol']} {best['pnl']:+.2f} / 최저 {worst['symbol']} {worst['pnl']:+.2f} USDT")

    account_total = manual_pnl = None
    try:
        rows = gate("GET", f"/futures/{SETTLE}/account_book", {"from": int(since.timestamp()), "limit": 1000}) or []
        account_total = sum(bot.safe_float(r.get("change")) for r in rows if r.get("type") in ("pnl", "fee", "fund"))
        manual_pnl = account_total - sum(h["pnl"] for h in known)
        lines.append(f"• 계좌 전체 순손익: {account_total:+,.2f} USDT (자동매매 외 {manual_pnl:+,.2f})")
    except Exception:
        logging.exception("report account_book failed")

    sig = signal_bot_eligible(since)
    if sig:
        sig_r = [bot.safe_float(r.get("net_r")) for r in sig]
        lines.append(f"• 같은 기간 가상 기록(자동매매 기준 통과분): {len(sig_r)}건 · "
                     f"승률 {sum(1 for v in sig_r if v > 0) / len(sig_r):.0%} · 합계 {sum(sig_r):+.1f}R")
    lines.append(f"• 설정: 건당 위험 {RISK_PCT:g}% · 점수 {STRICT_MIN_SCORE}+ · ADX {STRICT_MIN_ADX:g}+ · "
                 f"거래량 {STRICT_MIN_VOLUME:g}배+(코인 {max(STRICT_MIN_VOLUME, STRICT_MIN_VOLUME_COIN):g}배+) · 같은 방향 최대 {MAX_SAME_DIRECTION}개")
    lines.append("\n💡 <b>개선 방향</b>")
    lines += [f"• {h}" for h in improvement_hints(hist, sig, manual_pnl)]
    try:
        import ict_shadow
        ict = ict_shadow.summary(since)
        if ict:
            lines.append("")
            lines += ict
    except Exception:
        logging.exception("ICT summary failed")
    return "\n".join(lines)


def maybe_weekly_report(state: Dict[str, Any], now: datetime) -> None:
    kst = now.astimezone(KST)
    week = kst.strftime("%G-W%V")
    if kst.weekday() == REPORT_WEEKDAY_KST and kst.hour >= REPORT_HOUR_KST and state.get("report_week") != week:
        state["report_week"] = week
        notify(build_report(state, now))
        send_charts(state)


def send_charts(state: Dict[str, Any], token: Optional[str] = None, chat_id: Optional[str] = None) -> None:
    """성적 그래프 앨범 전송 (실패해도 무시)."""
    if DRY_RUN:
        return
    try:
        import charts
        charts.send_report_charts(token or bot.TELEGRAM_TOKEN, chat_id or bot.TELEGRAM_CHAT_ID,
                                  state.get("history", []),
                                  {"score": STRICT_MIN_SCORE, "adx": STRICT_MIN_ADX, "vol": STRICT_MIN_VOLUME,
                                   "vol_coin": max(STRICT_MIN_VOLUME, STRICT_MIN_VOLUME_COIN)},
                                  kind="auto")
    except Exception:
        logging.exception("send_charts failed")


def log_equity(state: Dict[str, Any], now: datetime) -> None:
    """대시보드용 잔고 기록: 1시간에 한 번 (수동 거래 포함 계좌 전체 잔고). 최근 90일만 보관."""
    log = state.setdefault("equity_log", [])
    if log and (now - bot.parse_iso(log[-1][0], now)).total_seconds() < 3600:
        return
    try:
        acc = get_account()
    except Exception:
        logging.exception("equity log failed")
        return
    total = bot.safe_float(acc.get("total"))
    upnl = bot.safe_float(acc.get("unrealised_pnl"))
    if total <= 0 and upnl == 0:
        return
    log.append([now.isoformat(), round(total + upnl, 4)])
    state["equity_log"] = log[-24 * 90:]


def run_once() -> None:
    """GitHub Actions 용: 포지션 관리 + 신규 시그널 탐색을 한 번 하고 종료 (약 5분마다 실행)."""
    if not API_KEY or not API_SECRET:
        raise SystemExit("GATE_API_KEY / GATE_API_SECRET 환경변수를 설정하세요.")
    first_run = not STATE_FILE.exists()
    state = load_state()
    if first_run:
        account = get_account()
        if account.get("in_dual_mode"):
            notify("⚠️ 양방향(dual) 포지션 모드입니다. 단방향(one-way) 모드로 바꿔야 자동매매가 동작합니다.")
            raise SystemExit("dual mode")
        notify(f"🤖 자동매매 시작 (약 5분마다 확인) | 잔고 {bot.safe_float(account.get('total')):.2f} USDT | "
               f"최대 {max_positions_for(bot.safe_float(account.get('total')))}포지션 ({tiers_text()}) · 건당 위험 {RISK_PCT:g}% · 레버리지 최대 {MAX_AUTO_LEVERAGE}배 · 같은 방향 최대 {MAX_SAME_DIRECTION}개 · 추격 진입 제외 · AI 필터 {'ON' if ai_required() else 'OFF'} · 브레이크 {BRAKE_MODE}")
    now = bot.utcnow()
    try:
        key_age_reminder(state, API_KEY, "자동매매(매매용)", now, notify)
        maybe_weekly_report(state, now)
        triggers = reconcile(state, now)
        manage(state, now, triggers)
        scan_and_enter(state, now)
        log_equity(state, now)
    finally:
        save_state(state)


def main() -> None:
    if not API_KEY or not API_SECRET:
        raise SystemExit("GATE_API_KEY / GATE_API_SECRET 환경변수를 설정하세요.")
    account = get_account()
    if account.get("in_dual_mode"):
        raise SystemExit("양방향(dual) 포지션 모드입니다. Gate.io 에서 단방향(one-way) 모드로 바꾼 뒤 실행하세요.")
    mode = "실거래" if LIVE else "테스트넷"
    logging.info("auto trader start: %s, equity %s USDT, dry_run=%s", mode, account.get("total"), DRY_RUN)
    notify(f"🤖 자동매매 시작 | 잔고 {bot.safe_float(account.get('total')):.2f} USDT | "
           f"최대 {max_positions_for(bot.safe_float(account.get('total')))}포지션 ({tiers_text()}) · 건당 위험 {RISK_PCT:g}% · 레버리지 최대 {MAX_AUTO_LEVERAGE}배 · 같은 방향 최대 {MAX_SAME_DIRECTION}개 · 추격 진입 제외 · AI 필터 {'ON' if ai_required() else 'OFF'} · 브레이크 {BRAKE_MODE}")

    state = load_state()
    last_scan = 0.0
    while True:
        now = bot.utcnow()
        try:
            manage(state, now)
            if time.time() - last_scan >= SCAN_EVERY_SECONDS:
                last_scan = time.time()
                scan_and_enter(state, now)
        except Exception:
            logging.exception("loop error")
        time.sleep(LOOP_SECONDS)


if __name__ == "__main__":
    run_once() if os.getenv("RUN_ONCE") == "1" else main()
