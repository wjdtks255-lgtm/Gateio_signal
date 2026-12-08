"""시그널 봇 매매법 표기 + 실험 트랙.

시그널 봇(데이터 수집·실험장)이 새 시그널을 낼 때
- 어떤 매매법 기준으로 잡은 시그널인지
- 자동봇(실전) 진입 기준을 통과하는지
- 진행 중인 실험 트랙(필터·조건)마다 통과/불통과
를 메시지에 표기하고 experiments.csv 에 남긴다. 시그널 봇의 진입 자체는 바꾸지 않는다.

실험 트랙 추가 방법 (② 단계, 백테스트 통과한 것만):
    EXPERIMENTS.append(Experiment(
        key="btc4h_long",                 # 짧은 영문 키 (experiments.csv 기록용, 바꾸지 말 것)
        name="BTC 4H 추세 롱 필터",        # 메시지에 보이는 이름
        since="2026-12-10",               # 실험 시작일
        check=lambda ctx: (ok, "설명"),    # ok: True/False/None(판단 불가)
    ))
ctx 는 dict: symbol, direction, category, price, analysis(bot.analyze_signal 결과), btc_bias, now_ts.
check 안에서 캔들이 더 필요하면 bot.fetch_completed_candles 등을 써도 된다(예외는 자동으로 '판단 불가').
"""
import csv
import html
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

EXPERIMENTS_FILE = Path("experiments.csv")
FIELDS = ["entry_time", "symbol", "direction", "strategy", "auto_ok", "auto_why", "tags"]

# 시그널 봇 기본 매매법 (기준선). bot.py 진입 로직을 바꾸면 여기 설명도 같이 바꾼다.
STRATEGY_KEY = "trend_pullback"
STRATEGY_NAME = "추세 눌림목"
STRATEGY_DESC = "1H EMA20/50/200 정렬 + 15M EMA21 눌림 후 재돌파"


@dataclass
class Experiment:
    key: str
    name: str
    since: str
    check: Callable[[Dict[str, Any]], Tuple[Optional[bool], str]]


# 진행 중인 실험 트랙 (연구 세션이 ② 단계에서 추가, 끝난 실험은 지우고 LOG.md 에 결과 기록)
EXPERIMENTS: List[Experiment] = []


def _linreg(xs: List[float], n: int) -> List[float]:
    """Pine ta.linreg(x, n, 0): 최근 n 개 최소제곱 직선의 마지막 값."""
    out = [float("nan")] * len(xs)
    mx = (n - 1) / 2
    sxx = sum((k - mx) ** 2 for k in range(n))
    for i in range(n - 1, len(xs)):
        seg = xs[i - n + 1:i + 1]
        if any(v != v for v in seg):
            continue
        my = sum(seg) / n
        slope = sum((k - mx) * (v - my) for k, v in enumerate(seg)) / sxx
        out[i] = my + slope * (n - 1 - mx)
    return out


def _zl1h_pullback(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """1H ZLSMA(32) 반대편에서 진입(롱=종가<ZLSMA, 숏=종가>ZLSMA) = 더 깊은 눌림.
    research/aegis.py 사용자 지표(SMRT) 시험 → 실제 시그널 526건(v5+)에 대 보니
    반대편 +0.200R(앞 +0.335 / 뒤 +0.056) vs 같은편 -0.023R(앞 +0.099 / 뒤 -0.132), 자동기준 +0.572 vs -0.186."""
    import bot
    hs = bot.fetch_completed_candles(ctx["symbol"], "1h", 3600, ctx["now_ts"], limit=120)
    closes = [c["c"] for c in hs]
    if len(closes) < 70:
        return None, "캔들 부족"
    l1 = _linreg(closes, 32)
    l2 = _linreg(l1, 32)
    z = l1[-1] + (l1[-1] - l2[-1])
    if z != z:
        return None, "계산 불가"
    s = 1 if ctx["direction"] == "LONG" else -1
    ok = (closes[-1] - z) * s < 0
    return ok, f"1H ZLSMA {'반대편(깊은 눌림)' if ok else '같은편'}"


EXPERIMENTS.append(Experiment(
    key="zl1h_pullback",
    name="1H ZLSMA 깊은 눌림",
    since="2026-12-08",
    check=_zl1h_pullback,
))


def auto_check(ctx: Dict[str, Any]) -> Tuple[bool, str]:
    """자동봇(auto_trader.py)의 진입 필터를 그대로 적용. 포지션 수·쿨다운 등 계좌 상황은 제외."""
    import auto_trader as at  # 지연 import (auto_trader 가 bot 을 import 하므로)
    a, symbol, direction = ctx["analysis"], ctx["symbol"], ctx["direction"]
    misses = []
    if a["score"] < at.STRICT_MIN_SCORE:
        misses.append(f"점수 {a['score']}<{at.STRICT_MIN_SCORE}")
    if a["adx"] < at.STRICT_MIN_ADX:
        misses.append(f"ADX {a['adx']:.0f}<{at.STRICT_MIN_ADX:g}")
    vmin = at.min_volume_for(symbol)
    if a["volume_surge"] < vmin:
        misses.append(f"거래량 {a['volume_surge']:.2f}<{vmin:g}배")
    if at.is_chasing(direction, a):
        misses.append("추격 진입")
    return (not misses), ", ".join(misses)


def evaluate(ctx: Dict[str, Any]) -> Dict[str, Any]:
    try:
        auto_ok, auto_why = auto_check(ctx)
    except Exception:
        logging.exception("auto check failed")
        auto_ok, auto_why = None, "판단 불가"
    tags = []
    for exp in EXPERIMENTS:
        try:
            ok, detail = exp.check(ctx)
        except Exception:
            logging.exception("experiment %s failed", exp.key)
            ok, detail = None, "판단 불가"
        tags.append({"key": exp.key, "name": exp.name, "ok": ok, "detail": detail})
    return {"auto_ok": auto_ok, "auto_why": auto_why, "tags": tags}


def message_block(result: Dict[str, Any]) -> str:
    lines = [f"🧭 <b>매매법</b> {STRATEGY_NAME} ({STRATEGY_DESC})"]
    if result["auto_ok"] is True:
        lines.append("🤖 자동봇 진입 기준: ✅ 통과")
    elif result["auto_ok"] is False:
        lines.append(f"🤖 자동봇 진입 기준: ❌ 미달 ({html.escape(result['auto_why'])})")
    for t in result["tags"]:
        mark = "✅" if t["ok"] is True else "❌" if t["ok"] is False else "➖"
        lines.append(f"🧪 실험 · {html.escape(t['name'])}: {mark}"
                     + (f" ({html.escape(t['detail'])})" if t["detail"] else ""))
    return "\n".join(lines)


def record(entry_time: str, symbol: str, direction: str, result: Dict[str, Any]) -> None:
    exists = EXPERIMENTS_FILE.exists() and EXPERIMENTS_FILE.stat().st_size > 0
    try:
        with EXPERIMENTS_FILE.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if not exists:
                w.writeheader()
            w.writerow({
                "entry_time": entry_time, "symbol": symbol, "direction": direction, "strategy": STRATEGY_KEY,
                "auto_ok": "" if result["auto_ok"] is None else int(result["auto_ok"]),
                "auto_why": result["auto_why"],
                "tags": json.dumps({t["key"]: (None if t["ok"] is None else int(t["ok"])) for t in result["tags"]},
                                   ensure_ascii=False),
            })
    except OSError:
        logging.exception("experiments.csv write failed")
