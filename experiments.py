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


# 12/11 정리: 30건 넘게 쌓여 '효과 없음' → 실험 목록에서 뺌 (함수는 통합 매매법이 씀)
#   1H ZLSMA 깊은 눌림  통과 58건 -0.44R vs 미달 17건 +0.25R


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


# 12/11 정리 ('효과 없음'으로 뺌): 15M 추세 재개 통과 49건 -0.40R vs 미달 26건 -0.06R ·
#   1H 슈퍼트렌드 일치 70건 -0.33R vs 5건 +0.37R · 1H MACD 눌림 중 63건 -0.43R vs 12건 +0.47R
# 12/12 정리: 15M CCI 과열 아님 통과 64건 -0.21R, 미달 5건뿐(거르는 효과 없음)
# 12/12 BTC 4H 같은 방향 복귀: 재확인 '실패'는 미달 2건으로 낸 판정이라 무효 (하락장이라 거의 다 통과).
#   Q4 검증(시간 상관 반영)에서 가장 강한 조건(4구간 모두 +, 일자묶음 CI +0.02~+0.63, 12/09~ 통과 +0.05R vs 미달 -0.58R)
#   → 같은 key 로 이어서 기록, 재확인에 미달 5건이 모일 때까지 판정 보류.
# 12/17 정리: BTC 4H 같은 방향 재확인 실패 — 재확인 통과 181건 -0.20R vs 미달 -0.25R (차이 +0.05R < +0.1R).
#   1차 30건 +0.27R 은 우연이었던 것으로 판단. (함수는 기록용으로 남김)
# 12/26 실험 끝: 재확인 실패 — 재확인 통과 52건 -0.32R vs 미달 388건 -0.01R → 뺌
# EXPERIMENTS.append(Experiment(key="h4_cci_recovered", name="4H CCI 눌림 복귀", since="2026-12-08",
#                              check=lambda ctx: _cci_check(ctx, "4h", 14400, "recovered")))


# ── 통합 매매법 v1 (2026-12-08, research/lab.py score_study) ──
# 기본 시그널(추세 눌림목) + 연구에서 모은 좋은점 5개(+1)·피할점 4개(-1) 합계 점수. 가중치 없이 모두 1점(과최적화 방지).
# 시그널 526건: 점수≥+2 345건 +0.285R(앞 +0.39/뒤 +0.16, 승률 59%) vs 전체 +0.114R · 자동기준 45/70건 +0.677R(전체 +0.312R).
# 점수≥+3 은 자동기준 진입을 절반 넘게 줄여서(30/70) 기준선은 +2. 조건 선택에 전체 데이터를 썼으므로 진짜 검증은 앞으로 쌓일 데이터.
UNIFIED_MIN = 2


def _unified(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import bot
    import features
    s = 1 if ctx["direction"] == "LONG" else -1
    sym, now = ctx["symbol"], ctx["now_ts"]
    m15 = bot.fetch_completed_candles(sym, "15m", 900, now, limit=120)
    h1 = bot.fetch_completed_candles(sym, "1h", 3600, now, limit=120)
    h4 = bot.fetch_completed_candles(sym, "4h", 14400, now, limit=60)
    b4 = bot.fetch_completed_candles("BTC_USDT", "4h", 14400, now, limit=120)
    if len(m15) < 80 or len(h1) < 80 or len(h4) < 30 or len(b4) < 60:
        return None, "캔들 부족"
    c15 = [c["c"] for c in m15]; c1 = [c["c"] for c in h1]; cb = [c["c"] for c in b4]
    cci15, cci4 = _cci(m15), _cci(h4)
    st1 = features._supertrend(h1)
    mh0, mh1 = features._macd_hist(c1), features._macd_hist(c1[:-1])
    be20, be50 = bot.ema_series(cb, 20)[-1], bot.ema_series(cb, 50)[-1]
    good = {
        "깊은눌림": (c1[-1] - _zlsma_last(c1)) * s < 0,
        "15M HMA": (c15[-1] - _hma_last(c15)) * s > 0,
        "BTC 4H": (cb[-1] - be20) * s > 0 and (be20 - be50) * s > 0,
        "1H ST": st1 == s,
        "4H CCI복귀": min(v * s for v in cci4[-7:-1]) < -100 and cci4[-1] * s > -100,
    }
    bad = {
        "15M ZL반대": (c15[-1] - _zlsma_last(c15)) * s < 0,
        "15M CCI과열": cci15[-1] * s > 100,
        "1H MACD이미반등": mh0 is not None and mh1 is not None and (mh0 - mh1) * s > 0,
        "15M CCI막복귀": min(v * s for v in cci15[-7:-1]) < -100 and cci15[-1] * s > -100,
    }
    score = sum(good.values()) - sum(bad.values())
    plus = [k for k, v in good.items() if v]; minus = [k for k, v in bad.items() if v]
    detail = f"점수 {score:+d}" + (f" (+{'·'.join(plus)}" if plus else " (") + (f" / -{'·'.join(minus)})" if minus else ")")
    return score >= UNIFIED_MIN, detail


# 12/11 정리: 통합 매매법 v1 통과 52건 -0.36R vs 미달 20건 -0.14R → 실험 목록에서 뺌 (v2 가 이어받음)


# ── 통합 매매법 v2 (2026-12-10, lab.py 재판정: 시그널 563건, 조건 66개) ──
# 빠진 것: 1H ZLSMA 깊은눌림·4H CCI복귀(뒤 절반 차이 +0.02 로 기준 미달).
# 새로 들어온 것: 주말(+1), 4H MACD 히스토그램 진입방향 증가(+1), 15M 지지/저항 추세선 이탈 = 깊은 눌림(+1), 1H ADX>40 과열(-1).
# 점수≥+2: 361건 +0.262R(앞 +0.39/뒤 +0.11) · 자동기준 50/83건 +0.539R. v1 은 30건 판정까지 함께 기록.
def _pivots(xs: List[float], i: int, k: int, kind: str, look: int = 120) -> List[int]:
    out = []
    for j in range(max(k, i - look), i - k + 1):
        w = xs[j - k:j + k + 1]
        if (kind == "low" and xs[j] == min(w)) or (kind == "high" and xs[j] == max(w)):
            out.append(j)
    return out


def _tl_broken(m15: List[Dict[str, float]], s: int, atr: float) -> bool:
    """롱=최근 확정 저점 2개가 높아지는 15M 지지선 아래 / 숏=고점 2개가 낮아지는 저항선 위 (lab m15_tl_broken)."""
    xs = [c["l"] if s > 0 else c["h"] for c in m15]
    i = len(xs) - 1
    pv = _pivots(xs, i, 3, "low" if s > 0 else "high")
    if len(pv) < 2 or not atr:
        return False
    j1, j2 = pv[-2], pv[-1]
    if (xs[j2] - xs[j1]) * s <= 0:
        return False
    line = xs[j2] + (xs[j2] - xs[j1]) / (j2 - j1) * (i - j2)
    return (m15[-1]["c"] - line) * s < 0


def _unified_v2(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    from datetime import datetime, timedelta, timezone
    import bot
    import features
    s = 1 if ctx["direction"] == "LONG" else -1
    sym, now = ctx["symbol"], ctx["now_ts"]
    m15 = bot.fetch_completed_candles(sym, "15m", 900, now, limit=160)
    h1 = bot.fetch_completed_candles(sym, "1h", 3600, now, limit=120)
    h4 = bot.fetch_completed_candles(sym, "4h", 14400, now, limit=80)
    b4 = bot.fetch_completed_candles("BTC_USDT", "4h", 14400, now, limit=120)
    if len(m15) < 130 or len(h1) < 80 or len(h4) < 40 or len(b4) < 60:
        return None, "캔들 부족"
    c15 = [c["c"] for c in m15]; c1 = [c["c"] for c in h1]; c4 = [c["c"] for c in h4]; cb = [c["c"] for c in b4]
    cci15 = _cci(m15)
    st1 = features._supertrend(h1)
    mh0, mh1 = features._macd_hist(c1), features._macd_hist(c1[:-1])
    m40, m41 = features._macd_hist(c4), features._macd_hist(c4[:-1])
    be20, be50 = bot.ema_series(cb, 20)[-1], bot.ema_series(cb, 50)[-1]
    adx1 = bot.adx_value(h1)
    kst = datetime.fromtimestamp(now, timezone(timedelta(hours=9)))
    good = {
        "15M HMA": (c15[-1] - _hma_last(c15)) * s > 0,
        "BTC 4H": (cb[-1] - be20) * s > 0 and (be20 - be50) * s > 0,
        "1H ST": st1 == s,
        "4H MACD↑": m40 is not None and m41 is not None and (m40 - m41) * s > 0,
        "주말": kst.weekday() >= 5,
        "15M 추세선이탈": _tl_broken(m15, s, bot.atr_value(m15) or 0.0),
    }
    bad = {
        "15M ZL반대": (c15[-1] - _zlsma_last(c15)) * s < 0,
        "15M CCI과열": cci15[-1] * s > 100,
        "1H MACD이미반등": mh0 is not None and mh1 is not None and (mh0 - mh1) * s > 0,
        "15M CCI막복귀": min(v * s for v in cci15[-7:-1]) < -100 and cci15[-1] * s > -100,
        "1H ADX40": adx1 is not None and adx1 > 40,
    }
    score = sum(good.values()) - sum(bad.values())
    plus = [k for k, v in good.items() if v]; minus = [k for k, v in bad.items() if v]
    detail = f"점수 {score:+d}" + (f" (+{'·'.join(plus)}" if plus else " (") + (f" / -{'·'.join(minus)})" if minus else ")")
    return score >= UNIFIED_MIN, detail


# 12/12 정리: 통합 매매법 v2 통과 35건 -0.58R, 미달 6건뿐(거르는 효과 없음) → 실험 목록에서 뺌 (v3 가 이어받음)


def _m15_tl_broken(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    """15M 추세선 이탈 = 깊은 눌림 (lab 12/10·12/12 연속 좋은점: 76건 +0.31R vs +0.12R, 앞 +0.30/뒤 +0.12)."""
    import bot
    s = 1 if ctx["direction"] == "LONG" else -1
    m15 = bot.fetch_completed_candles(ctx["symbol"], "15m", 900, ctx["now_ts"], limit=160)
    if len(m15) < 130:
        return None, "캔들 부족"
    ok = _tl_broken(m15, s, bot.atr_value(m15) or 0.0)
    return ok, "15M 추세선 아래(깊은 눌림)" if ok else "추세선 이탈 없음"


# ── 퀀트 Q1 (2026-12-12): 미결제약정(OI)·개인 계좌 쏠림 — Gate contract_stats(1h) ──
# lab(시그널 601건): OI 4시간 +2% 넘게 증가 144건 -0.09R vs +0.14R (앞 -0.27/뒤 -0.24) 피할점
#                   개인 계좌 롱숏비율이 24h 평균보다 진입 방향으로 쏠림 122건 -0.13R vs +0.14R (앞 -0.19/뒤 -0.43) 피할점
# 펀딩비 과열·큰손 방향·시장가 체결 방향·OI 감소는 차이 없음/불안정 (변형 9개 시험).
def _flow_flags(ctx: Dict[str, Any]) -> Optional[Dict[str, bool]]:
    import math
    import bot
    now = ctx["now_ts"]
    raw = bot.api_get("/contract_stats", {"contract": ctx["symbol"], "interval": "1h", "from": now - 30 * 3600, "limit": 40})
    st = sorted((x for x in (raw or []) if int(x.get("time", 0)) < now), key=lambda x: int(x["time"]))
    if len(st) < 25:
        return None
    s = 1 if ctx["direction"] == "LONG" else -1
    oi = lambda x: float(x.get("open_interest_usd") or 0)
    ac = [math.log(float(x.get("lsr_account") or 0)) if float(x.get("lsr_account") or 0) > 0 else None for x in st[-24:]]
    if None in ac or oi(st[-5]) <= 0:
        return None
    return {"OI급증": oi(st[-1]) / oi(st[-5]) - 1 > 0.02,
            "개인쏠림": (ac[-1] - sum(ac) / len(ac)) * s > 0.05}


def _flow_flags_v4(ctx: Dict[str, Any]) -> Optional[Dict[str, bool]]:
    """v4 용: Q1 두 개 + 펀딩비 과열·OI 24시간 +5% 증가 (lab quant_conds 와 같은 기준, 진입 전 스냅샷만)."""
    import math
    import bot
    now = ctx["now_ts"]
    raw = bot.api_get("/contract_stats", {"contract": ctx["symbol"], "interval": "1h", "from": now - 30 * 3600, "limit": 40})
    st = sorted((x for x in (raw or []) if int(x.get("time", 0)) < now), key=lambda x: int(x["time"]))
    if len(st) < 25:
        return None
    s = 1 if ctx["direction"] == "LONG" else -1
    oi = lambda x: float(x.get("open_interest_usd") or 0)
    ac = [math.log(float(x.get("lsr_account") or 0)) if float(x.get("lsr_account") or 0) > 0 else None for x in st[-24:]]
    if None in ac or oi(st[-5]) <= 0 or oi(st[-25]) <= 0:
        return None
    return {"OI급증": oi(st[-1]) / oi(st[-5]) - 1 > 0.02,
            "개인쏠림": (ac[-1] - sum(ac) / len(ac)) * s > 0.05,
            "펀딩과열": float(st[-1].get("last_funding_rate") or 0) * s > 0.0001,
            "OI 24h↑": oi(st[-1]) / oi(st[-25]) - 1 > 0.05}


def _flow_calm(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    f = _flow_flags(ctx)
    if f is None:
        return None, "데이터 부족"
    bad = [k for k, v in f.items() if v]
    return not bad, ("과열: " + "·".join(bad)) if bad else "OI·쏠림 조용"


# ── 통합 매매법 v3 (2026-12-12, lab.py 재판정: 시그널 601건, 조건 65개) ──
# v2 는 미달이 너무 적었음(거르는 효과 없음) → v3 는 lab 이 이번에 통과시킨 조건만으로, 신호 절반 안팎을 거르도록.
# +1: 15M HMA15 진입방향 · 15M 추세선 이탈(깊은 눌림) · 4H CCI 눌림 복귀 · 4H MACD 히스토그램 진입방향 증가
# -1: 15M ZLSMA 반대편 · 15M CCI 과열 · OI 4시간 +2% 급증 · 개인 계좌 쏠림 증가
# 점수≥+1: 342/601건 통과(43% 거름) +0.243R(앞 +0.48/뒤 +0.04) 승률 59% · 자동기준 49/88건 +0.474R(전체 +0.126R).
# v2 대비 뺀 것: BTC 4H(앞 +0.09)·1H 슈퍼트렌드(뒤 +0.04)·주말(뒤 0.00)·1H MACD 이미반등·15M CCI 막복귀·1H ADX40(앞 차이 -0.1 미달).
UNIFIED_V3_MIN = 1


def _unified_v3(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import bot
    import features
    s = 1 if ctx["direction"] == "LONG" else -1
    sym, now = ctx["symbol"], ctx["now_ts"]
    m15 = bot.fetch_completed_candles(sym, "15m", 900, now, limit=160)
    h4 = bot.fetch_completed_candles(sym, "4h", 14400, now, limit=80)
    if len(m15) < 130 or len(h4) < 40:
        return None, "캔들 부족"
    c15 = [c["c"] for c in m15]; c4 = [c["c"] for c in h4]
    cci15, cci4 = _cci(m15), _cci(h4)
    m40, m41 = features._macd_hist(c4), features._macd_hist(c4[:-1])
    try:
        flow = _flow_flags(ctx) or {}
    except Exception:
        flow = {}
    good = {
        "15M HMA": (c15[-1] - _hma_last(c15)) * s > 0,
        "15M 추세선이탈": _tl_broken(m15, s, bot.atr_value(m15) or 0.0),
        "4H CCI복귀": min(v * s for v in cci4[-7:-1]) < -100 and cci4[-1] * s > -100,
        "4H MACD↑": m40 is not None and m41 is not None and (m40 - m41) * s > 0,
    }
    bad = {
        "15M ZL반대": (c15[-1] - _zlsma_last(c15)) * s < 0,
        "15M CCI과열": cci15[-1] * s > 100,
        "OI급증": bool(flow.get("OI급증")),
        "개인쏠림": bool(flow.get("개인쏠림")),
    }
    score = sum(good.values()) - sum(bad.values())
    plus = [k for k, v in good.items() if v]; minus = [k for k, v in bad.items() if v]
    detail = f"점수 {score:+d}" + (f" (+{'·'.join(plus)}" if plus else " (") + (f" / -{'·'.join(minus)})" if minus else ")")
    return score >= UNIFIED_V3_MIN, detail + f" · 기준 +{UNIFIED_V3_MIN}"


# 12/17 정리 (exp_stage 1차 판정, 함수는 기록용으로 남김):
#   15M 추세선 이탈 통과 30건 -0.20R, 차이 -0.05R · OI·개인쏠림 과열 아님 1차 차이 +0.06R ·
#   통합 v3 1차 통과 -0.43R, 차이 +0.10R 미만(경계) → 모두 치움. 하락·횡보장에서 좋은점 조건들이 거르는 힘을 잃음.


# ── 통합 매매법 v4 (2026-12-17, lab.py 재판정: 시그널 724건, 조건 66개) ──
# v3 는 1차 통과 30건 -0.43R, 차이 +0.10R 미만으로 치움. v4 는 이번 lab 이 통과시킨 조건 전부로 다시 구성.
# +1: BTC 4H 정배열 같은 방향 · 15M HMA15 진입방향 · 1H EMA20/50/200 정배열 · 15M 추세선 이탈(깊은 눌림)
# -1: 개인 쏠림 증가 · 15M ZLSMA 반대편 · 15M CCI 과열 · 4H MACD 히스토그램 이미 진입방향 · OI 4h +2% · 펀딩비 과열 · OI 24h +5%
# 점수≥0: 492/724건(32% 거름) +0.220R(앞 +0.317/뒤 +0.127, 전체 +0.070R) 승률 57% · 자동기준 79/107건 +0.241R.
# (≥+1 은 320건 +0.287R 이지만 자동기준을 45/107 로 절반 넘게 줄여 기준 0)
UNIFIED_V4_MIN = 0


def _unified_v4(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import bot
    import features
    s = 1 if ctx["direction"] == "LONG" else -1
    sym, now = ctx["symbol"], ctx["now_ts"]
    m15 = bot.fetch_completed_candles(sym, "15m", 900, now, limit=160)
    h1 = bot.fetch_completed_candles(sym, "1h", 3600, now, limit=260)
    h4 = bot.fetch_completed_candles(sym, "4h", 14400, now, limit=80)
    if len(m15) < 130 or len(h1) < 210 or len(h4) < 40:
        return None, "캔들 부족"
    c15 = [c["c"] for c in m15]; c1 = [c["c"] for c in h1]; c4 = [c["c"] for c in h4]
    e20, e50, e200 = (bot.ema_series(c1, n)[-1] for n in (20, 50, 200))
    btc_ok, _ = _btc_h4_same(ctx)
    m40 = features._macd_hist(c4)
    try:
        flow = _flow_flags_v4(ctx) or {}
    except Exception:
        flow = {}
    good = {
        "BTC 4H": bool(btc_ok),
        "15M HMA": (c15[-1] - _hma_last(c15)) * s > 0,
        "1H 정배열": (e20 - e50) * s > 0 and (e50 - e200) * s > 0,
        "15M 추세선이탈": _tl_broken(m15, s, bot.atr_value(m15) or 0.0),
    }
    bad = {
        "개인쏠림": bool(flow.get("개인쏠림")),
        "15M ZL반대": (c15[-1] - _zlsma_last(c15)) * s < 0,
        "15M CCI과열": _cci(m15)[-1] * s > 100,
        "4H MACD 이미": m40 is not None and m40 * s > 0,
        "OI급증": bool(flow.get("OI급증")),
        "펀딩과열": bool(flow.get("펀딩과열")),
        "OI 24h↑": bool(flow.get("OI 24h↑")),
    }
    score = sum(good.values()) - sum(bad.values())
    plus = [k for k, v in good.items() if v]; minus = [k for k, v in bad.items() if v]
    detail = f"점수 {score:+d}" + (f" (+{'·'.join(plus)}" if plus else " (") + (f" / -{'·'.join(minus)})" if minus else ")")
    return score >= UNIFIED_V4_MIN, detail + f" · 기준 {UNIFIED_V4_MIN:+d}"


# 12/19 실험 끝: 통과 30건 1차 판정 차이 작음 (통과 -0.04R vs 미달 -0.01R) → 뺌
# EXPERIMENTS.append(Experiment(key="unified_v4", name="통합 매매법 v4", since="2026-12-17", check=_unified_v4))


# ── 시장 국면: BTC 4H 추세장 (2026-12-17 퀀트 Q3) ──
# 시그널 726건(11/12~12/17)을 진입 직전 완성된 BTC 4H 봉 기준 국면으로 나눔:
#   ADX≥25 이고 BTC 4H 종가가 EMA50 기준 진입 방향 쪽 335건 +0.232R vs 나머지 391건 -0.074R
#   (앞 절반 +0.276 vs -0.019 / 뒤 절반 +0.138 vs -0.103) · 자동기준 42건 +0.207R vs 65건 +0.139R.
#   BTC 4H ADX<20(횡보장) 210건 -0.156R (앞 -0.145 / 뒤 -0.161) → 횡보장 진입이 손실의 큰 몫.
#   과거 데이터 한 번 본 결과라 우연일 수 있음 → 새 데이터 30건으로 판정.
def _btc_trend_regime(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import bot
    cs = bot.fetch_completed_candles("BTC_USDT", "4h", 14400, ctx["now_ts"], limit=120)
    if len(cs) < 60:
        return None, "캔들 부족"
    adx = bot.adx_value(cs)
    if adx is None:
        return None, "캔들 부족"
    e50 = bot.ema_series([c["c"] for c in cs], 50)[-1]
    s = 1 if ctx["direction"] == "LONG" else -1
    ok = adx >= 25 and (cs[-1]["c"] - e50) * s > 0
    return ok, f"BTC 4H ADX {adx:.0f} · {'방향 일치' if (cs[-1]['c'] - e50) * s > 0 else '방향 반대'}"


# 12/26 실험 끝: 1차 차이 작음 (통과 30건 -0.09R vs 미달 -0.06R) · 재확인 구간 통과 49건 -0.25R → 뺌
# EXPERIMENTS.append(Experiment(key="btc_trend_regime", name="BTC 4H 추세장(ADX≥25·방향 일치)", since="2026-12-17", check=_btc_trend_regime))


# ── ICT 런던 킬존 피하기 (2026-12-19 연구, IDEAS 18 ICT 세부) ──
# 시그널 758건(11/12~12/18): 진입 시각이 KST 16~19시(UTC 07~10시, ICT 런던 킬존)인 97건 -0.087R vs 나머지 +0.107R
#   (앞 절반 차이 -0.27 / 뒤 절반 -0.12 / 자동기준 -0.28) · 뉴욕 킬존은 오히려 +0.19R 라 '킬존 = 좋다'는 아님.
#   롱은 반대(+0.19)·숏만 나쁨(-0.36) → 우연일 수 있음 → 새 데이터 30건으로 판정. 기록만 (진입 안 바꿈).
def _not_london_kz(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import datetime as _dt
    h = _dt.datetime.fromtimestamp(ctx["now_ts"], _dt.timezone(_dt.timedelta(hours=9))).hour
    return not (16 <= h < 19), f"KST {h}시"


# 12/23 실험 끝: 1차 미달 1건뿐(거르는 비율 낮음) · 새 데이터 통과 129건 -0.25R vs 미달 11건 +0.06R 로 가설과 반대 → 뺌
# EXPERIMENTS.append(Experiment(key="not_london_kz", name="런던 킬존(KST 16~19시) 아님", since="2026-12-19", check=_not_london_kz))


# ── AI 리서치 데스크 (2026-12-12, ai_desk.py) — 반드시 맨 마지막 (앞 실험 결과를 근거로 씀) ──
# 기존 AI 위원회(같은 질문 5명 다수결)는 찬성 +0.03R < 반대 +0.09R 로 가려내지 못함 →
# 담당별 다른 자료 + 우리 연구의 과거 성적을 번호 근거로 주고, 팀장이 결론, 코드가 근거 대조.
def _ai_desk(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import ai_desk
    return ai_desk.meeting(ctx, list(ctx.get("prior_tags") or []))


# 12/17 정리: AI 리서치 데스크 1차 판정 — 팀장 '진입' 30건 -0.35R, '보류'와 차이 -0.01R → 가려내는 힘 없음.
#   (기존 AI 위원회에 이어 두 번째 실패) 실험에서 빼서 회의·AI 호출을 멈춤. 코드(ai_desk.py)와 기록은 남김.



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
        ctx["prior_tags"] = tags   # 앞선 실험 결과 (AI 리서치 데스크가 근거로 씀)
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
    for uni in (t for t in result["tags"] if t["key"].startswith("unified_")):
        if uni["ok"] is not None:
            lines.append(f"🏁 <b>{html.escape(uni['name'])}</b>: {'✅ 통과' if uni['ok'] else '❌ 미달'} · {html.escape(uni['detail'])}")
    tags = [t for t in result["tags"] if not t["key"].startswith("unified_")]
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


# ── 15M 최근 FVG 없음 = 급하게 뻗은 직후 추격 진입 피하기 (2026-12-26 연구) ──
# lab 시그널 898건(11/12~12/26): 진입 직전 15M 5봉 안에 진입 방향 FVG(3봉 갭)가 생긴 327건 -0.039R vs 나머지 +0.094R
#   (앞 절반 차이 -0.11 / 뒤 -0.14 / 자동기준 -0.24) · 12/19 에 이어 두 번째 피할점. 우연일 수 있음 → 새 데이터 30건으로 판정. 기록만.
def _no_m15_fvg(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import bot
    cs = bot.fetch_completed_candles(ctx["symbol"], "15m", 900, ctx["now_ts"], limit=20)
    if len(cs) < 7:
        return None, "캔들 부족"
    s = 1 if ctx["direction"] == "LONG" else -1
    fvg = any((cs[k]["l"] > cs[k - 2]["h"]) if s > 0 else (cs[k]["h"] < cs[k - 2]["l"])
              for k in range(len(cs) - 5, len(cs)))
    return not fvg, "15M 최근 FVG 있음(급등락 직후)" if fvg else "15M 최근 FVG 없음"


# 2026-12-30 치움: 1차 통과 30건 -0.18R vs 미달 -0.15R (차이 -0.03R), 그 뒤 통과 94건 -0.44R vs 미달 46건 -0.01R → 과거 피할점이 새 데이터에선 반대
# EXPERIMENTS.append(Experiment(key="no_m15_fvg", name="15M 최근 FVG 없음(추격 피하기)", since="2026-12-26", check=_no_m15_fvg))


# ── 지친 자리 아님 (2027-01-02 연구): 15M 일목 구름 안 · 1H 되돌림 재시도 3회 이상 · 1H ADX 40 초과 중 하나라도 해당하면 미달 ──
# lab 시그널 1061건(11/12~1/1): 통과 634건 +0.111R vs 미달 427건 -0.138R (앞 절반 차이 +0.15 / 뒤 +0.34 / 4구간 모두 같은 방향 / 자동기준 92건 +0.24 vs 70건 -0.08)
#   피할점 여러 개 중 골라 묶은 것이라 우연일 수 있음 → 새 데이터 30건으로 판정. 기록만.
def _retry_count(cs: List[Dict[str, float]], s: int, n: int = 20) -> int:
    """되돌림 뒤 재시도 횟수 (알 브룩스 H1/H2…, 숏은 거울). n봉 신고가가 나오면 0 으로 초기화."""
    hi = [c["h"] * s if s > 0 else c["l"] * s for c in cs]   # 숏은 부호를 뒤집어 같은 식으로 계산
    cnt, pulled = 0, False
    for i in range(n - 1, len(hi)):
        if hi[i] >= max(hi[i - n + 1:i + 1]):
            cnt, pulled = 0, False
        elif hi[i] < hi[i - 1]:
            pulled = True
        elif hi[i] > hi[i - 1] and pulled:
            cnt, pulled = cnt + 1, False
    return cnt


def _in_cloud(cs: List[Dict[str, float]]) -> bool:
    """종가가 일목 구름(9/26/52, 26봉 선행) 안에 있는지. 캔들 78개 이상 필요."""
    past = cs[:-26]
    mid = lambda n: (max(c["h"] for c in past[-n:]) + min(c["l"] for c in past[-n:])) / 2
    a, b = (mid(9) + mid(26)) / 2, mid(52)
    return min(a, b) <= cs[-1]["c"] <= max(a, b)


def _not_tired(ctx: Dict[str, Any]) -> Tuple[Optional[bool], str]:
    import bot
    m15 = bot.fetch_completed_candles(ctx["symbol"], "15m", 900, ctx["now_ts"], limit=100)
    h1 = bot.fetch_completed_candles(ctx["symbol"], "1h", 3600, ctx["now_ts"], limit=220)
    adx = bot.adx_value(h1, 14) if len(h1) >= 60 else None
    if len(m15) < 78 or adx is None:
        return None, "캔들 부족"
    n = _retry_count(h1, 1 if ctx["direction"] == "LONG" else -1)
    bad = [t for t, x in (("15M 구름 안", _in_cloud(m15)), (f"1H 재시도 {n}회", n >= 3), (f"1H ADX {adx:.0f}", adx > 40)) if x]
    return not bad, " · ".join(bad) if bad else "지친 신호 없음"


EXPERIMENTS.append(Experiment(key="not_tired", name="지친 자리 아님(구름 안·3차 재시도·ADX40 제외)", since="2027-01-02", check=_not_tired))
