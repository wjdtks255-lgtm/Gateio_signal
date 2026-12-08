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


# ── research/lab.py (2026-12-08, 시그널 526건 · 조건 34개 시험) 에서 앞·뒤 절반 모두 +0.10R 이상 우세했던 조건 ──
def _zlsma_last(closes: List[float], n: int = 32) -> float:
    l1 = _linreg(closes, n)
    l2 = _linreg(l1, n)
    return l1[-1] + (l1[-1] - l2[-1])


def _wma(xs: List[float], n: int) -> List[float]:
    w = list(range(1, n + 1)); ws = sum(w)
    return [float("nan")] * (n - 1) + [sum(a * b for a, b in zip(xs[i - n + 1:i + 1], w)) / ws for i in range(n - 1, len(xs))]


def _hma_last(closes: List[float], n: int = 15) -> float:
    a, b = _wma(closes, n // 2), _wma(closes, n)
    diff = [2 * x - y for x, y in zip(a, b) if x == x and y == y]
    return _wma(diff, int(n ** 0.5))[-1]


def _m15_resume(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """15M 종가가 HMA15·ZLSMA32 모두 진입 방향 쪽 = 짧은 봉에서 추세 재개 확인.
    lab: HMA15 같은편 +0.148 vs -0.025R, ZLSMA 반대편이면 -0.018 vs +0.203R. 둘 다 충족 269건 +0.253R(앞 +0.38/뒤 +0.14)."""
    import bot
    cs = [c["c"] for c in bot.fetch_completed_candles(ctx["symbol"], "15m", 900, ctx["now_ts"], limit=120)]
    if len(cs) < 80:
        return None, "캔들 부족"
    s = 1 if ctx["direction"] == "LONG" else -1
    hm, zl = _hma_last(cs), _zlsma_last(cs)
    ok = (cs[-1] - hm) * s > 0 and (cs[-1] - zl) * s > 0
    return ok, "15M 재개 확인" if ok else "15M 아직 반대"


def _h1_supertrend(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """1H 슈퍼트렌드(10,3) 방향 일치. lab: +0.138 vs -0.121R (앞 +0.12 / 뒤 +0.24)."""
    import bot
    import features
    st = features._supertrend(bot.fetch_completed_candles(ctx["symbol"], "1h", 3600, ctx["now_ts"], limit=120))
    if st is None:
        return None, "캔들 부족"
    s = 1 if ctx["direction"] == "LONG" else -1
    return st == s, f"1H 슈퍼트렌드 {'일치' if st == s else '반대'}"


def _h1_macd_not_rising(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """1H MACD 히스토그램이 아직 진입 방향으로 늘지 않음(눌림 진행 중). lab: 늘고 있으면 -0.049 vs +0.201R (앞 -0.12 / 뒤 -0.38)."""
    import bot
    import features
    cs = [c["c"] for c in bot.fetch_completed_candles(ctx["symbol"], "1h", 3600, ctx["now_ts"], limit=120)]
    h0, h1 = features._macd_hist(cs), features._macd_hist(cs[:-1])
    if h0 is None or h1 is None:
        return None, "캔들 부족"
    s = 1 if ctx["direction"] == "LONG" else -1
    ok = (h0 - h1) * s <= 0
    return ok, "1H MACD 눌림 중" if ok else "1H MACD 이미 반등"


def _btc_h4_same(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """BTC 4H 종가>EMA20>EMA50(롱) / 반대(숏) 정배열이 진입 방향과 같음. lab: +0.231 vs -0.082R (앞 +0.16 / 뒤 +0.29).
    주의: 기간 대부분 하락장이라 롱 표본이 거의 없음 → 숏 위주 근거."""
    import bot
    cs = [c["c"] for c in bot.fetch_completed_candles("BTC_USDT", "4h", 14400, ctx["now_ts"], limit=120)]
    if len(cs) < 60:
        return None, "캔들 부족"
    e20, e50 = bot.ema_series(cs, 20)[-1], bot.ema_series(cs, 50)[-1]
    s = 1 if ctx["direction"] == "LONG" else -1
    ok = (cs[-1] - e20) * s > 0 and (e20 - e50) * s > 0
    return ok, "BTC 4H 같은 방향" if ok else "BTC 4H 다름"


def _cci(candles: List[Dict[str, float]], n: int = 20) -> List[float]:
    tp = [(c["h"] + c["l"] + c["c"]) / 3 for c in candles]
    out = [float("nan")] * len(tp)
    for i in range(n - 1, len(tp)):
        seg = tp[i - n + 1:i + 1]
        m = sum(seg) / n
        md = sum(abs(x - m) for x in seg) / n
        out[i] = (tp[i] - m) / (0.015 * md) if md else 0.0
    return out


def _cci_check(ctx: Dict[str, Any], tf: str, sec: int, mode: str) -> Tuple[Optional[bool], str]:
    """볼밴+CCI 연구(2026-12-08 lab, 조건 42개):
    recovered = 4H CCI 가 최근 6봉 안에 진입 반대쪽 100 넘게 갔다가 복귀 — 70건 +0.389R vs +0.074R (앞 +0.43 / 뒤 +0.24).
    calm = 15M CCI 가 진입 방향으로 100 넘지 않음 — 과열이면 -0.010R vs +0.144R (앞 -0.23 / 뒤 -0.16)."""
    import bot
    cs = bot.fetch_completed_candles(ctx["symbol"], tf, sec, ctx["now_ts"], limit=60)
    cc = _cci(cs)
    if len(cc) < 30 or cc[-1] != cc[-1]:
        return None, "캔들 부족"
    s = 1 if ctx["direction"] == "LONG" else -1
    if mode == "calm":
        ok = cc[-1] * s <= 100
        return ok, f"15M CCI {cc[-1]:.0f}"
    past = [v * s for v in cc[-7:-1]]
    ok = min(past) < -100 and cc[-1] * s > -100
    return ok, f"4H CCI {cc[-1]:.0f}"


for _k, _n, _f in (("m15_resume", "15M 추세 재개", _m15_resume),
                   ("h1_supertrend", "1H 슈퍼트렌드 일치", _h1_supertrend),
                   ("h1_macd_pullback", "1H MACD 눌림 중", _h1_macd_not_rising),
                   ("btc_h4_same", "BTC 4H 같은 방향", _btc_h4_same),
                   ("h4_cci_recovered", "4H CCI 눌림 복귀", lambda ctx: _cci_check(ctx, "4h", 14400, "recovered")),
                   ("m15_cci_calm", "15M CCI 과열 아님", lambda ctx: _cci_check(ctx, "15m", 900, "calm"))):
    EXPERIMENTS.append(Experiment(key=_k, name=_n, since="2026-12-08", check=_f))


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
    tags = result["tags"]
    if tags:   # 실험이 늘어도 메시지가 길어지지 않게 두 줄로 압축 (세부 내용은 experiments.csv)
        ok_n = sum(1 for t in tags if t["ok"] is True)
        marks = " · ".join(("✅" if t["ok"] is True else "❌" if t["ok"] is False else "➖") + html.escape(t["name"])
                           for t in tags)
        lines.append(f"🧪 실험 {ok_n}/{len(tags)} 통과")
        lines.append(marks)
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
