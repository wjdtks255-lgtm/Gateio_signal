#!/usr/bin/env python3
"""후보 매매법 기록 전용 섀도 (실제 주문·텔레그램 알림·시그널 진입 영향 없음).

2026-12-20 재검증에서 살아남은 후보만 실제 시장 데이터로 나란히 기록한다.
  - 코인: VWAP 돌파 확인, RSI 50선·과매도 (롱·숏)
  - 주식: MACD×RSI (매수만)
  - 주식: 전고점 돌파 즉시 진입(prev_high_breakout)·눌림 재시험 확인
    (prev_high_retest) (매수만, 2026-12-21 백테스트 후 사용자 승인으로 추가)
  - 주식: RSI 과매도 기본형(stock_rsi_oversold, RSI14≤30)과 국면 필터형
    (stock_rsi_oversold_regime, RSI14≤30이고 신호일 KOSPI≤60일선)
    (매수만, 2026-12-22~23 백테스트·국면 검증 후 사용자 승인으로 추가.
    이 두 전략은 백테스트 기본 청산(base: 보유 20봉·손절 2ATR)만 기록한다)
  - 주식: 기준봉 후 눌림 진입(stock_base_pullback) (매수만, 2026-12-23
    개미 털기 vs 세력 이탈 백테스트 후 사용자 승인으로 추가. 거래량 급감·
    중심선 지지 조건은 성적을 깎아 넣지 않고, base 청산만 기록한다)
  - 코인 코호트 B: VWAP 돌파 확인, RSI 50선·과매도 (롱·숏, 2026-12-28
    사용자 승인으로 추가. 기존 12심볼 제외, Gate.io USDT 무기한 선물 중
    코인 계약만·상장 180일 이상·스테이블/레버리지 제외, 직전 30일 일별
    거래대금 중앙값 상위 12심볼을 회의방 #145에 먼저 기록하고 고정했다.
    코호트 A(기존 12, 2026-12-20부터)와 따로 세며 섞어 100건을 채우지
    않는다. 소급 기록 없음)
  - 주식 코호트 B: 기존 24종목 제외, 코스피 대형주 중 유동성 상위권
    24종목(2027-01-01 사전 등록·고정, 교체 금지)을 같은 8전략으로 기록
    (2027-01-01 사용자 승인으로 추가. 코호트 A(기존 24)와 따로 세며
    섞어 100건을 채우지 않는다. 소급 기록 없음)
  - 가속 코호트 C(2027-01-01 사용자 지시로 추가, 사전 등록·고정·교체 금지,
    소급 기록 없음): 코인 36심볼(기존 24 제외, Gate.io USDT 무기한 중
    주식·원자재 토큰/스테이블/레버리지 제외, 직전 30일 완료 일봉 거래대금
    중앙값 상위)과 주식 36종목(기존 48 제외, 최근 60거래일 거래대금
    중앙값 상위, 시총 1조원 이상·일봉 200거래일 이상, 코스닥 포함)을
    같은 전략으로 기록한다. A/B와 따로 세며 섞어 100건을 채우지 않는다.
    종목이 많아져도 3분 실행 제한 안에 들도록 시세 조회만 병렬로 하고
    기록 처리는 순차로 한다.
  - 코인 4시간봉 섀도(crypto4h, 2027-01-01 백테스트 후 추가): 일봉과 같은
    봉 수 규칙(VWAP20·RSI14)을 4h 봉에 적용한 별개 지평 전략이다.
    백테스트(2024-03~2026, 24심볼, 비용 반영·펀딩 미반영)에서 VWAP
    hold20 평균 +0.023R·후반 음수, RSI -0.003R로 성과 기대가 아니라
    종료 100건 도달이 코호트당 약 20~29일(일봉 125~163일)로 빨라
    빠르게 판정·기각하려고 기록한다. 일봉 전략 판정을 대신하지 않으며
    코호트 A/B/C·롱숏을 따로 센다. 청산 변형은 base(보유 20봉)와
    hold60(보유 60봉)을 나란히 기록한다.
  - 주식: 느린 MACD(stock_slow_macd, MACD 48/104를 종가 대비 %로 환산해
    +0.5% 상향 돌파, -2% 아래에서 신호 청산)와 OBV 신고치
    (stock_obv_new_high, OBV 10일 평균이 직전 100일 최고를 넘고 종가가
    200일선 위, OBV 10일 평균이 직전 100일 최저 아래에서 신호 청산)
    (매수만, 2026-12-28 백테스팅연구소 설정 백테스트 후 사용자 승인으로
    추가. 채널 방식(손절 없음·장기 보유)이 아니라 우리 표준 청산
    base(보유 20봉·손절 2ATR, 신호 청산 병행)만 기록한다)
백테스트와 같은 규칙: 일봉 종가 신호 → 다음 봉 시가 가상 체결, 미래 정보 없음,
전략·종목·변형당 동시 1포지션. 청산 변형 3개를 나란히 기록한다.
  - base: 보유 20봉 · 손절 2ATR (백테스트 기본)
  - hold40: 보유 40봉 · 손절 2ATR
  - stop15: 보유 20봉 · 손절 1.5ATR
비용 반영 Net R: 코인 수수료+슬리피지 편도 0.10% + 펀딩비 실제값,
주식 왕복 약 0.31%(수수료·슬리피지·매도세금). 판정은 변형별 종료 100건부터.

입력은 공개 시세만 쓴다(Gate.io 공개 API, Yahoo 공개 일봉). 계좌 정보 없음.
출력: team/shadow_state.json, team/shadow_trades.csv, team/shadow_scorecard.json

    python3 team/strategy_shadow.py [--dry-run]

워크플로 연결(실행 단계 + 커밋 목록 추가)은 워크플로 파일 권한이 있는
컴퓨터 클로드 인수인계로 분리한다. 자세한 내용은 team/strategy-shadow.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

KST = timezone(timedelta(hours=9))
TEAM_DIR = Path(__file__).resolve().parent
STATE_FILE = TEAM_DIR / "shadow_state.json"
TRADES_FILE = TEAM_DIR / "shadow_trades.csv"
SCORECARD_FILE = TEAM_DIR / "shadow_scorecard.json"
UA = {"User-Agent": "Mozilla/5.0"}

COINS_A = ["BTC_USDT", "ETH_USDT", "SOL_USDT", "XRP_USDT", "DOGE_USDT", "ADA_USDT",
           "LINK_USDT", "AVAX_USDT", "LTC_USDT", "BCH_USDT", "DOT_USDT", "NEAR_USDT"]
# 코호트 B: 2026-12-28 선정 고정(교체 금지). 선정 근거는 회의방 #145 순위표.
COINS_B = ["ZEC_USDT", "HYPE_USDT", "SUI_USDT", "BNB_USDT", "PEPE_USDT", "UNI_USDT",
           "WLD_USDT", "AAVE_USDT", "PUMP_USDT", "BTW_USDT", "XLM_USDT",
           "PIEVERSE_USDT"]
# 코호트 C: 2027-01-01 선정 고정(교체 금지). 기존 24 제외, 직전 30일
# 완료 일봉 거래대금 중앙값 상위 36심볼. 선정 근거는 회의방 #145 기록.
COINS_C = ["ONDO_USDT", "INJ_USDT", "TAO_USDT", "TRX_USDT", "STRK_USDT",
           "BLESS_USDT", "APT_USDT", "TRUMP_USDT", "OP_USDT", "ENA_USDT",
           "VVV_USDT", "TIA_USDT", "PENGU_USDT", "POWER_USDT", "INIT_USDT",
           "EVAA_USDT", "SKYAI_USDT", "FIGHT_USDT", "FET_USDT", "ETC_USDT",
           "WLFI_USDT", "HBAR_USDT", "ARB_USDT", "FARTCOIN_USDT", "O_USDT",
           "VIRTUAL_USDT", "ETHFI_USDT", "ICP_USDT", "RIVER_USDT", "GT_USDT",
           "SHIB_USDT", "FIL_USDT", "AKE_USDT", "EDEN_USDT", "WIF_USDT",
           "ORDI_USDT"]
COINS = COINS_A + COINS_B + COINS_C
COIN_COHORT = {c: "A" for c in COINS_A}
COIN_COHORT.update({c: "B" for c in COINS_B})
COIN_COHORT.update({c: "C" for c in COINS_C})
STOCKS_A = {  # 코호트 A: 재검증 24종목과 동일
    "005930": "삼성전자", "000660": "SK하이닉스", "035420": "네이버", "005380": "현대차",
    "373220": "LG에너지솔루션", "207940": "삼성바이오로직스", "005490": "POSCO홀딩스",
    "035720": "카카오", "051910": "LG화학", "006400": "삼성SDI", "068270": "셀트리온",
    "105560": "KB금융", "055550": "신한지주", "012330": "현대모비스", "028260": "삼성물산",
    "066570": "LG전자", "096770": "SK이노베이션", "003550": "LG", "034730": "SK",
    "015760": "한국전력", "032830": "삼성생명", "086790": "하나금융지주",
    "017670": "SK텔레콤", "030200": "KT",
}
# 코호트 B: 2027-01-01 사전 등록·고정(교체 금지). 선정 기준: 코호트 A 제외,
# 코스피 상장 대형주 중 거래대금·시가총액 상위권 유동성 종목 24개.
# 선정 근거는 회의방 #145 기록. A와 따로 세며 섞어 100건을 채우지 않는다.
STOCKS_B = {
    "000270": "기아", "012450": "한화에어로스페이스", "042660": "한화오션",
    "329180": "HD현대중공업", "009540": "HD한국조선해양", "010130": "고려아연",
    "011200": "HMM", "024110": "기업은행", "316140": "우리금융지주",
    "138930": "BNK금융지주", "175330": "JB금융지주", "323410": "카카오뱅크",
    "259960": "크래프톤", "251270": "넷마블", "036570": "엔씨소프트",
    "090430": "아모레퍼시픽", "051900": "LG생활건강", "097950": "CJ제일제당",
    "271560": "오리온", "000810": "삼성화재", "005830": "DB손해보험",
    "006800": "미래에셋증권", "039490": "키움증권", "071050": "한국금융지주",
}
# 코호트 C: 2027-01-01 사전 등록·고정(교체 금지). 기존 48 제외, 최근
# 60거래일 거래대금 중앙값 상위 36종목(시총 1조원 이상·일봉 200거래일
# 이상). 코스닥은 Yahoo 심볼 접미사(.KQ)를 코드에 붙여 구분한다.
STOCKS_C = {
    "009150": "삼성전기", "402340": "SK스퀘어", "036930": "주성엔지니어링",
    "353200": "대덕전자", "028050": "삼성E&A", "034020": "두산에너빌리티",
    "042700": "한미반도체", "222800": "심텍", "298040": "효성중공업",
    "267260": "HD현대일렉트릭", "010120": "LS ELECTRIC", "000150": "두산",
    "064400": "LG씨엔에스", "030530": "원익홀딩스", "278470": "에이피알",
    "053800": "안랩", "009830": "한화솔루션", "196170": "알테오젠",
    "018260": "삼성에스디에스", "403870": "HPSP", "003490": "대한항공",
    "108490": "로보티즈", "010170": "대한광통신", "007660": "이수페타시스",
    "240810": "원익IPS", "079550": "LIG디펜스앤에어로스페이스",
    "086520": "에코프로", "011070": "LG이노텍", "003670": "포스코퓨처엠",
    "010140": "삼성중공업", "033780": "KT&G", "277810": "레인보우로보틱스",
    "180640": "한진칼", "003230": "삼양식품", "080220": "제주반도체",
    "007810": "코리아써키트",
}
KOSDAQ_CODES = {"036930", "222800", "030530", "053800", "196170", "403870",
                "108490", "010170", "240810", "086520", "277810", "080220"}
STOCKS = {**STOCKS_A, **STOCKS_B, **STOCKS_C}
STOCK_COHORT = {c: "A" for c in STOCKS_A}
STOCK_COHORT.update({c: "B" for c in STOCKS_B})
STOCK_COHORT.update({c: "C" for c in STOCKS_C})
VARIANTS = {"base": {"hold": 20, "stop_atr": 2.0},
            "hold40": {"hold": 40, "stop_atr": 2.0},
            "stop15": {"hold": 20, "stop_atr": 1.5},
            # hold60은 코인 4시간봉 섀도 전용(보유 60봉=10일 상당).
            "hold60": {"hold": 60, "stop_atr": 2.0}}
DAILY_VARIANTS = ("base", "hold40", "stop15")
H4_VARIANTS = ("base", "hold60")
# 전략별 기록할 청산 변형. 없으면 전부 기록한다. RSI 과매도 두 전략은
# 기본형 대 국면 필터형 비교가 목적이라 백테스트 기본 청산(base)만 쓴다.
STRATEGY_VARIANTS = {"vwap_breakout": DAILY_VARIANTS,
                     "rsi50": DAILY_VARIANTS,
                     "macd_rsi": DAILY_VARIANTS,
                     "prev_high_breakout": DAILY_VARIANTS,
                     "prev_high_retest": DAILY_VARIANTS,
                     "stock_rsi_oversold": ("base",),
                     "stock_rsi_oversold_regime": ("base",),
                     "stock_base_pullback": ("base",),
                     "stock_slow_macd": ("base",),
                     "stock_obv_new_high": ("base",)}
COIN_COST_SIDE = 0.0010          # 수수료+슬리피지 편도
STOCK_COST_ROUNDTRIP = 0.0031    # 수수료·슬리피지·매도세금 왕복
MIN_SAMPLE = 100                 # 판정 기준
WARMUP = 60                      # 지표 워밍업 봉 수
FIELDS = ["closed_at", "market", "symbol", "strategy", "variant", "direction",
          "signal_date", "entry_date", "entry", "stop", "exit_date", "exit",
          "exit_reason", "hold_bars", "gross_pct", "net_pct", "net_r",
          "funding_pct", "regime", "cohort"]


# ---------- 지표 (백테스트와 같은 계산, 표준 라이브러리만) ----------

def ema(vals: Sequence[float], n: int) -> List[float]:
    k = 2.0 / (n + 1)
    out, cur = [], None
    for v in vals:
        cur = v if cur is None else v * k + cur * (1 - k)
        out.append(cur)
    return out


def ewm_alpha(vals: Sequence[float], alpha: float) -> List[float]:
    out, cur = [], None
    for v in vals:
        cur = v if cur is None else v * alpha + cur * (1 - alpha)
        out.append(cur)
    return out


def rsi(closes: Sequence[float], n: int = 14) -> List[Optional[float]]:
    up, dn = [0.0], [0.0]
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        up.append(max(d, 0.0))
        dn.append(max(-d, 0.0))
    au, ad = ewm_alpha(up, 1.0 / n), ewm_alpha(dn, 1.0 / n)
    return [None if ad[i] == 0 else 100 - 100 / (1 + au[i] / ad[i])
            for i in range(len(closes))]


def atr(bars: List[Dict[str, float]], n: int = 14) -> List[float]:
    trs = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b["high"] - b["low"])
        else:
            pc = bars[i - 1]["close"]
            trs.append(max(b["high"] - b["low"], abs(b["high"] - pc), abs(b["low"] - pc)))
    return ewm_alpha(trs, 1.0 / n)


def adx(bars: List[Dict[str, float]], n: int = 14) -> List[Optional[float]]:
    a = atr(bars, n)
    pdm, mdm = [0.0], [0.0]
    for i in range(1, len(bars)):
        up = bars[i]["high"] - bars[i - 1]["high"]
        dn = bars[i - 1]["low"] - bars[i]["low"]
        pdm.append(up if up > dn and up > 0 else 0.0)
        mdm.append(dn if dn > up and dn > 0 else 0.0)
    sp, sm = ewm_alpha(pdm, 1.0 / n), ewm_alpha(mdm, 1.0 / n)
    dx: List[Optional[float]] = []
    for i in range(len(bars)):
        if a[i] == 0:
            dx.append(None)
            continue
        pdi, mdi = 100 * sp[i] / a[i], 100 * sm[i] / a[i]
        dx.append(None if pdi + mdi == 0 else 100 * abs(pdi - mdi) / (pdi + mdi))
    filled = [0.0 if v is None else v for v in dx]
    smoothed = ewm_alpha(filled, 1.0 / n)
    return [None if dx[i] is None else smoothed[i] for i in range(len(bars))]


def regime_at(bars: List[Dict[str, float]], idx: int,
              atrs: List[float], adxs: List[Optional[float]]) -> str:
    """진입 시점 국면. 과거 데이터만 쓴다(변동성 백분위 최근 252봉)."""
    pcts = [atrs[i] / bars[i]["close"] * 100 for i in range(max(0, idx - 251), idx + 1)
            if bars[i]["close"] > 0]
    if len(pcts) >= 60:
        cur = atrs[idx] / bars[idx]["close"] * 100
        vol_pct = sum(1 for p in pcts if p <= cur) / len(pcts) * 100
        if vol_pct >= 80:
            return "고변동성"
    a = adxs[idx]
    if a is not None and a >= 25:
        return "추세장"
    if a is not None and a < 20:
        return "횡보장"
    return "전환/불명확"


def slow_macd_pct(closes: Sequence[float]) -> List[float]:
    """느린 MACD 48/104를 종가 대비 %로 환산 (2026-12-28 백테스트와 동일)."""
    fast, slow = ema(closes, 48), ema(closes, 104)
    return [(a - b) / c * 100 if c > 0 else 0.0
            for a, b, c in zip(fast, slow, closes)]


def obv_ma10(bars: List[Dict[str, float]]) -> List[float]:
    """OBV(종가 방향×거래량 누적)의 10봉 평균 (백테스트와 동일)."""
    obv, cur = [], 0.0
    for i, b in enumerate(bars):
        if i > 0:
            d = b["close"] - bars[i - 1]["close"]
            cur += (1.0 if d > 0 else -1.0 if d < 0 else 0.0) * b["volume"]
        obv.append(cur)
    return [sum(obv[max(0, i - 9):i + 1]) / len(obv[max(0, i - 9):i + 1])
            for i in range(len(obv))]


# ---------- 신호 (백테스트 규칙 그대로) ----------

def signals(market: str, bars: List[Dict[str, float]],
            kospi_below_ma60: Optional[Dict[str, bool]] = None
            ) -> Dict[str, List[Tuple[int, int]]]:
    """전략명 → [(신호 봉 index, 방향 +1/-1)] 와 청산 신호를 함께 계산한다."""
    closes = [b["close"] for b in bars]
    r = rsi(closes)
    out: Dict[str, List[Tuple[int, int]]] = {}
    if market.startswith("crypto"):
        # 20봉 롤링 VWAP (일봉은 20일, 4시간봉은 80시간) (일봉 대용, 백테스트와 동일)
        vwap: List[Optional[float]] = []
        for i in range(len(bars)):
            if i < 19:
                vwap.append(None)
                continue
            win = bars[i - 19:i + 1]
            vol = sum(b["volume"] for b in win)
            vwap.append(None if vol == 0 else
                        sum((b["high"] + b["low"] + b["close"]) / 3 * b["volume"]
                            for b in win) / vol)
        volavg: List[Optional[float]] = [
            None if i < 20 else sum(b["volume"] for b in bars[i - 20:i]) / 20
            for i in range(len(bars))]
        rsi_sig, vwap_sig = [], []
        for i in range(1, len(bars)):
            if r[i] is not None and r[i - 1] is not None:
                if (r[i - 1] <= 50 < r[i]) or (r[i - 1] < 30 <= r[i]):
                    rsi_sig.append((i, 1))
                elif (r[i - 1] >= 50 > r[i]) or (r[i - 1] > 70 >= r[i]):
                    rsi_sig.append((i, -1))
            if vwap[i] is not None and vwap[i - 1] is not None and volavg[i]:
                b, p = bars[i], bars[i - 1]
                if (p["close"] > vwap[i - 1] and b["low"] >= vwap[i] * 0.995
                        and b["close"] > p["close"] and b["volume"] > volavg[i]):
                    vwap_sig.append((i, 1))
                elif (p["close"] < vwap[i - 1] and b["high"] <= vwap[i] * 1.005
                        and b["close"] < p["close"] and b["volume"] > volavg[i]):
                    vwap_sig.append((i, -1))
        out["rsi50"] = rsi_sig
        out["vwap_breakout"] = vwap_sig
    else:
        macd = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
        sig = ema(macd, 9)
        macd_sig = []
        for i in range(1, len(bars)):
            if (macd[i - 1] <= sig[i - 1] and macd[i] > sig[i]
                    and r[i] is not None and 50 <= r[i] < 70):
                macd_sig.append((i, 1))  # 주식은 매수만
        out["macd_rsi"] = macd_sig
        out["prev_high_breakout"], out["prev_high_retest"] = prev_high_signals(bars)
        # RSI 과매도: RSI14≤30인 날이 신호(매수만). 청산 신호는 없고
        # 손절·보유 기간(base)으로만 청산한다(백테스트와 동일).
        # 국면 필터형은 신호일 KOSPI 종가가 60일선 이하일 때만 기록한다.
        # KOSPI 국면 데이터가 없는 날은 필터형 신호를 만들지 않는다.
        rsi_os, rsi_os_regime = [], []
        for i in range(len(bars)):
            if r[i] is not None and r[i] <= 30:
                rsi_os.append((i, 1))
                if kospi_below_ma60 and kospi_below_ma60.get(date_of(bars[i]["t"])):
                    rsi_os_regime.append((i, 1))
        out["stock_rsi_oversold"] = rsi_os
        out["stock_rsi_oversold_regime"] = rsi_os_regime
        out["stock_base_pullback"] = base_pullback_signals(bars)
        # 느린 MACD·OBV 신고치 (2026-12-28 백테스트와 동일, 매수만).
        # 백테스트가 210봉부터 신호를 봤으므로 같은 워밍업을 적용한다.
        macdp = slow_macd_pct(closes)
        out["stock_slow_macd"] = [
            (i, 1) for i in range(210, len(bars))
            if macdp[i - 1] <= 0.5 < macdp[i]]
        obv10 = obv_ma10(bars)
        obv_sig = []
        for i in range(210, len(bars)):
            ma200 = sum(closes[i - 199:i + 1]) / 200
            if obv10[i] > max(obv10[i - 100:i]) and closes[i] > ma200:
                obv_sig.append((i, 1))
        out["stock_obv_new_high"] = obv_sig
    return out


def base_pullback_signals(bars: List[Dict[str, float]]) -> List[Tuple[int, int]]:
    """기준봉 후 눌림 진입 신호. 주식 매수만.

    2026-12-23 백테스트(A0)와 동일 규칙: 기준봉은 양봉 + 전일 대비 종가
    상승률 3% 이상 + 거래량 직전 20일 평균(당일 제외)의 2배 이상.
    기준봉 후 10봉 안에 저가가 중심선((시가+종가)/2)+1% 이내로 처음
    눌린 날이 신호다. 거래량 급감·중심선 지지 조건은 백테스트에서
    성적을 깎아 넣지 않았다. 청산 신호는 없고 손절·보유 기간(base)으로만
    청산한다.
    """
    out: List[Tuple[int, int]] = []
    seen = set()
    for i in range(20, len(bars)):
        bar, prev = bars[i], bars[i - 1]
        if prev["close"] <= 0 or bar["close"] <= bar["open"]:
            continue
        if bar["close"] / prev["close"] - 1 < 0.03:
            continue
        volavg20 = sum(b["volume"] for b in bars[i - 20:i]) / 20
        if volavg20 <= 0 or bar["volume"] < 2.0 * volavg20:
            continue
        center = (bar["open"] + bar["close"]) / 2
        for j in range(i + 1, min(i + 1 + 10, len(bars))):
            if bars[j]["low"] <= center * 1.01:
                if j not in seen:
                    seen.add(j)
                    out.append((j, 1))
                break
    return out


def prev_high_signals(bars: List[Dict[str, float]]) -> Tuple[List[Tuple[int, int]],
                                                              List[Tuple[int, int]]]:
    """전고점 돌파 A(즉시)·B(눌림 재시험 확인) 신호. 주식 매수만.

    2026-12-21 백테스트와 동일 규칙: 좌우 2봉 프랙탈 스윙을 확정(중심+2봉)
    후에만 쓰고, 최근 확정 스윙 저점 2개 상승(HL) 상태에서 종가가 직전 확정
    스윙 고점(PH)을 아래에서 위로 돌파하면 A 신호. B는 돌파 후 20봉 안에
    저가가 PH±0.5ATR(돌파일 ATR) 구간에 들어오고 종가가 PH 이상 마감하면
    그날이 신호, 종가가 PH 아래 마감하면 무효. 청산 신호는 없다(손절·보유
    기간 변형만으로 청산, 백테스트 기본 청산과 동일).
    """
    atrs = atr(bars)
    highs: List[Tuple[int, float]] = []   # (확정 index, 가격)
    lows: List[Tuple[int, float]] = []
    for i in range(2, len(bars) - 2):
        h, l = bars[i]["high"], bars[i]["low"]
        if (h > bars[i - 2]["high"] and h > bars[i - 1]["high"]
                and h > bars[i + 1]["high"] and h > bars[i + 2]["high"]):
            highs.append((i + 2, h))
        if (l < bars[i - 2]["low"] and l < bars[i - 1]["low"]
                and l < bars[i + 1]["low"] and l < bars[i + 2]["low"]):
            lows.append((i + 2, l))
    a_sig: List[Tuple[int, int]] = []
    b_sig: List[Tuple[int, int]] = []
    conf_highs: List[float] = []
    conf_lows: List[float] = []
    hi_ptr = lo_ptr = 0
    for i in range(1, len(bars)):
        while hi_ptr < len(highs) and highs[hi_ptr][0] <= i:
            conf_highs.append(highs[hi_ptr][1]); hi_ptr += 1
        while lo_ptr < len(lows) and lows[lo_ptr][0] <= i:
            conf_lows.append(lows[lo_ptr][1]); lo_ptr += 1
        if len(conf_lows) < 2 or not conf_highs:
            continue
        level = conf_highs[-1]
        hl = conf_lows[-1] > conf_lows[-2]
        if not (hl and bars[i - 1]["close"] <= level < bars[i]["close"]):
            continue
        if atrs[i] <= 0 or not math.isfinite(atrs[i]):
            continue
        a_sig.append((i, 1))
        zone = 0.5 * atrs[i]
        for j in range(i + 1, min(i + 1 + 20, len(bars))):
            if bars[j]["close"] < level:
                break  # 종가 전고점 아래 마감 → 무효
            if level - zone <= bars[j]["low"] <= level + zone:
                b_sig.append((j, 1))
                break
    return a_sig, b_sig


_EXIT_CACHE: Dict[Tuple[str, int, int], Any] = {}


def exit_signal(market: str, strategy: str, bars: List[Dict[str, float]],
                idx: int, direction: int) -> bool:
    """신호 청산 조건(백테스트와 동일). idx 봉 마감 기준."""
    closes = [b["close"] for b in bars]
    cache_key = (strategy, len(bars), bars[-1]["t"] if bars else 0)
    if strategy == "rsi50":
        r = _EXIT_CACHE.setdefault(cache_key, rsi(closes))
        return r[idx] is not None and ((direction == 1 and r[idx] < 50)
                                       or (direction == -1 and r[idx] > 50))
    if strategy == "vwap_breakout":
        if idx < 19:
            return False
        win = bars[idx - 19:idx + 1]
        vol = sum(b["volume"] for b in win)
        if vol == 0:
            return False
        vwap = sum((b["high"] + b["low"] + b["close"]) / 3 * b["volume"]
                   for b in win) / vol
        return closes[idx] < vwap if direction == 1 else closes[idx] > vwap
    if strategy == "macd_rsi":
        if cache_key not in _EXIT_CACHE:
            macd0 = [a - b for a, b in zip(ema(closes, 12), ema(closes, 26))]
            _EXIT_CACHE[cache_key] = (macd0, ema(macd0, 9), rsi(closes))
        macd, sig, r = _EXIT_CACHE[cache_key]
        cross_dn = idx > 0 and macd[idx - 1] >= sig[idx - 1] and macd[idx] < sig[idx]
        return cross_dn or (r[idx] is not None and r[idx] < 50)
    if strategy == "stock_slow_macd":
        macdp = _EXIT_CACHE.setdefault(cache_key, slow_macd_pct(closes))
        return macdp[idx] < -2
    if strategy == "stock_obv_new_high":
        if idx < 100:
            return False
        obv10 = _EXIT_CACHE.setdefault(cache_key, obv_ma10(bars))
        return obv10[idx] < min(obv10[idx - 100:idx])
    return False


# ---------- 공개 시세 ----------

def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_coin_bars(contract: str, interval: str = "1d",
                    limit: int = 400) -> List[Dict[str, float]]:
    bar_seconds = 14400 if interval == "4h" else 86400
    url = "https://api.gateio.ws/api/v4/futures/usdt/candlesticks?" + urllib.parse.urlencode(
        {"contract": contract, "interval": interval, "limit": limit})
    now = int(time.time())
    bars = []
    for d in _get_json(url):
        t = int(d["t"])
        if t + bar_seconds > now:  # 마감 안 된 봉 제외
            continue
        bars.append({"t": t, "open": float(d["o"]), "high": float(d["h"]),
                     "low": float(d["l"]), "close": float(d["c"]),
                     "volume": float(d["v"])})
    return sorted(bars, key=lambda b: b["t"])


def fetch_funding(contract: str, since: int) -> List[Tuple[int, float]]:
    url = "https://api.gateio.ws/api/v4/futures/usdt/funding_rate?" + urllib.parse.urlencode(
        {"contract": contract, "from": since, "limit": 1000})
    return sorted((int(d["t"]), float(d["r"])) for d in _get_json(url))


def fetch_stock_bars(code: str) -> List[Dict[str, float]]:
    if "." in code or code.startswith("^"):
        symbol = code
    elif code in KOSDAQ_CODES:
        symbol = f"{code}.KQ"
    else:
        symbol = f"{code}.KS"
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol, safe=".") + "?range=2y&interval=1d")
    res = _get_json(url)["chart"]["result"][0]
    ts, q = res["timestamp"], res["indicators"]["quote"][0]
    bars = []
    for i, t in enumerate(ts):
        if q["close"][i] is None:
            continue
        bars.append({"t": int(t), "open": float(q["open"][i]), "high": float(q["high"][i]),
                     "low": float(q["low"][i]), "close": float(q["close"][i]),
                     "volume": float(q["volume"][i] or 0)})
    # 마지막 봉은 장중일 수 있어 제외한다(다음 실행에서 마감분으로 들어온다)
    return bars[:-1] if len(bars) > 1 else bars


def fetch_kospi_below_ma60() -> Dict[str, bool]:
    """날짜 → 신호일 KOSPI 종가 ≤ 60일선(당일 포함 60봉 평균) 여부.

    국면 검증(2026-12-23)과 같은 계산이다. 60봉이 안 쌓인 날짜는 넣지 않는다.
    """
    bars = fetch_stock_bars("^KS11")
    closes = [b["close"] for b in bars]
    out: Dict[str, bool] = {}
    for i in range(59, len(bars)):
        ma60 = sum(closes[i - 59:i + 1]) / 60
        out[date_of(bars[i]["t"])] = closes[i] <= ma60
    return out


def date_of(t: int) -> str:
    return datetime.fromtimestamp(t, KST).date().isoformat()


# ---------- 섀도 엔진 ----------

def load_state() -> Dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"open": {}, "last_signal_t": {}}


def close_trade(pos: Dict[str, Any], exit_t: int, exit_price: float, reason: str,
                hold_bars: int, funding_pct: float) -> Dict[str, Any]:
    entry, direction = pos["entry"], pos["direction"]
    gross = direction * (exit_price - entry) / entry
    if pos["market"].startswith("crypto"):
        net = gross - 2 * COIN_COST_SIDE - funding_pct
    else:
        net = gross - STOCK_COST_ROUNDTRIP
    risk_pct = abs(entry - pos["stop"]) / entry
    return {
        "closed_at": datetime.now(KST).isoformat(timespec="seconds"),
        "market": pos["market"], "symbol": pos["symbol"],
        "strategy": pos["strategy"], "variant": pos["variant"],
        "direction": "long" if direction == 1 else "short",
        "signal_date": pos["signal_date"], "entry_date": pos["entry_date"],
        "entry": entry, "stop": pos["stop"], "exit_date": date_of(exit_t),
        "exit": exit_price, "exit_reason": reason, "hold_bars": hold_bars,
        "gross_pct": round(gross * 100, 4), "net_pct": round(net * 100, 4),
        "net_r": round(net / risk_pct, 4) if risk_pct > 0 else 0.0,
        "funding_pct": round(funding_pct * 100, 4), "regime": pos["regime"],
        # 코호트 도입 전 열린 코인 포지션은 전부 코호트 A다.
        "cohort": pos.get("cohort") or "A",
    }


def process_symbol(market: str, symbol: str, bars: List[Dict[str, float]],
                   state: Dict[str, Any],
                   funding: Optional[List[Tuple[int, float]]] = None,
                   kospi_below_ma60: Optional[Dict[str, bool]] = None,
                   cohort: str = "",
                   variants: Optional[Sequence[str]] = None
                   ) -> List[Dict[str, Any]]:
    """새로 마감된 봉까지 신호 기록·가상 체결·청산을 진행한다. 종료 거래 목록 반환."""
    if len(bars) <= WARMUP + 1:
        return []
    atrs, adxs = atr(bars), adx(bars)
    sigs = signals(market, bars, kospi_below_ma60)
    closed: List[Dict[str, Any]] = []
    for strategy, entries in sigs.items():
        entry_by_idx = dict(entries)
        for variant in (variants or STRATEGY_VARIANTS.get(
                strategy, DAILY_VARIANTS)):
            cfg = VARIANTS[variant]
            key = f"{market}|{symbol}|{strategy}|{variant}"
            pos = state["open"].get(key)
            if key not in state["last_signal_t"]:
                # 처음 보는 조합은 과거 신호를 소급 기록하지 않는다. 지금부터 쌓는다.
                state["last_signal_t"][key] = bars[-1]["t"]
            last_t = state["last_signal_t"][key]
            for i in range(WARMUP, len(bars)):
                bar = bars[i]
                # 1) 열린 가상 포지션 청산 판정 (진입 봉부터)
                if pos and bar["t"] >= pos["entry_t"] \
                        and bar["t"] > pos.get("last_processed_t", 0):
                    hold = pos["hold_bars"] + 1
                    pos["hold_bars"] = hold
                    pos["last_processed_t"] = bar["t"]
                    reason, exit_price = None, None
                    if pos["direction"] == 1 and bar["low"] <= pos["stop"]:
                        reason, exit_price = "stop", min(pos["stop"], bar["open"])
                    elif pos["direction"] == -1 and bar["high"] >= pos["stop"]:
                        reason, exit_price = "stop", max(pos["stop"], bar["open"])
                    elif hold >= cfg["hold"]:
                        reason, exit_price = "max_hold", bar["close"]
                    elif (exit_signal(market, strategy, bars, i, pos["direction"])
                          and i + 1 < len(bars)):
                        # 신호 청산은 다음 봉 시가 체결이라 다음 봉이 있을 때만 확정
                        nxt = bars[i + 1]
                        funding_pct = _funding_cost(pos, nxt["t"], funding)
                        closed.append(close_trade(pos, nxt["t"], nxt["open"],
                                                  "signal_exit", hold, funding_pct))
                        pos = None
                        state["open"].pop(key, None)
                        continue
                    if reason:
                        funding_pct = _funding_cost(pos, bar["t"], funding)
                        closed.append(close_trade(pos, bar["t"], exit_price,
                                                  reason, hold, funding_pct))
                        pos = None
                        state["open"].pop(key, None)
                # 2) 새 신호 기록 → 다음 봉 시가 가상 체결 (모든 신호 기록 원칙)
                if pos is None and i in entry_by_idx and bar["t"] > last_t \
                        and i + 1 < len(bars):
                    direction = entry_by_idx[i]
                    nxt = bars[i + 1]
                    risk = cfg["stop_atr"] * atrs[i]
                    if risk <= 0 or not math.isfinite(risk):
                        continue
                    pos = {
                        "market": market, "symbol": symbol, "strategy": strategy,
                        "variant": variant, "direction": direction,
                        "signal_date": date_of(bar["t"]), "signal_t": bar["t"],
                        "entry_date": date_of(nxt["t"]), "entry_t": nxt["t"],
                        "entry": nxt["open"],
                        "stop": nxt["open"] - direction * risk,
                        "hold_bars": 0, "regime": regime_at(bars, i, atrs, adxs),
                        "cohort": cohort,
                    }
                    state["open"][key] = pos
                    state["last_signal_t"][key] = bar["t"]
                    last_t = bar["t"]
            # 마지막 봉 신호는 다음 봉이 없어 체결 확정 전이다. 다음 실행에서 기록된다.
    return closed


def _funding_cost(pos: Dict[str, Any], exit_t: int,
                  funding: Optional[List[Tuple[int, float]]]) -> float:
    if not pos["market"].startswith("crypto") or not funding:
        return 0.0
    return pos["direction"] * sum(r for t, r in funding
                                   if pos["entry_t"] <= t <= exit_t)


def append_trades(rows: List[Dict[str, Any]]) -> None:
    if not rows:
        return
    if TRADES_FILE.exists():
        with TRADES_FILE.open(encoding="utf-8") as f:
            reader = csv.DictReader(f)
            old = list(reader)
            old_fields = reader.fieldnames or []
        if "cohort" not in old_fields:
            # 코호트 열 도입 전 기록은 코인=코호트 A로 채워 다시 쓴다.
            for row in old:
                row["cohort"] = "A"  # 코호트 도입 전 기록은 코인·주식 모두 A
            with TRADES_FILE.open("w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=FIELDS)
                w.writeheader()
                w.writerows(old)
    new = not TRADES_FILE.exists()
    with TRADES_FILE.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)


def _scorecard_key(market: str, cohort: str, strategy: str, variant: str) -> str:
    # 코인은 코호트별로 따로 센다. 섞어 100건을 채우지 않는다.
    return (f"{market}|{cohort}|{strategy}|{variant}" if cohort
            else f"{market}|{strategy}|{variant}")


def write_scorecard(state: Dict[str, Any]) -> Dict[str, Any]:
    groups: Dict[str, List[float]] = {}
    # 전략·변형별 마지막 신호일·진입일. 기록된 가상 진입(열린 포지션 +
    # 종료 기록) 중 가장 최근 날짜다. 보유 중 겹쳐 기록되지 않은 신호는
    # 포함되지 않으며, state의 last_signal_t는 소급 방지용 기준 시각이라
    # 실제 신호일이 아니므로 쓰지 않는다. 기록이 없으면 None(신호 없음).
    last_dates: Dict[str, Dict[str, Optional[str]]] = {}

    def note_dates(key: str, signal_date: Any, entry_date: Any) -> None:
        cur = last_dates.setdefault(
            key, {"last_signal_date": None, "last_entry_date": None})
        for field, value in (("last_signal_date", signal_date),
                             ("last_entry_date", entry_date)):
            text = str(value or "")[:10]
            if len(text) == 10 and (cur[field] is None or text > cur[field]):
                cur[field] = text

    if TRADES_FILE.exists():
        with TRADES_FILE.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                cohort = row.get("cohort") or "A"
                key = _scorecard_key(row["market"], cohort,
                                     row["strategy"], row["variant"])
                groups.setdefault(key, []).append(float(row["net_r"]))
                note_dates(key, row.get("signal_date"), row.get("entry_date"))
    # 종료가 0건인 전략·변형도 진행률이 보이게 전부 씨앗으로 넣는다.
    for cohort in ("A", "B", "C"):
        for strategy in ("vwap_breakout", "rsi50"):
            for variant in DAILY_VARIANTS:
                groups.setdefault(f"crypto|{cohort}|{strategy}|{variant}", [])
            for variant in H4_VARIANTS:
                groups.setdefault(
                    f"crypto4h|{cohort}|{strategy}|{variant}", [])
    for cohort in ("A", "B", "C"):
        for strategy in ("macd_rsi", "prev_high_breakout", "prev_high_retest",
                         "stock_rsi_oversold", "stock_rsi_oversold_regime",
                         "stock_base_pullback", "stock_slow_macd",
                         "stock_obv_new_high"):
            for variant in STRATEGY_VARIANTS.get(strategy, tuple(VARIANTS)):
                groups.setdefault(f"kr_stock|{cohort}|{strategy}|{variant}", [])
    open_counts: Dict[str, int] = {}
    for pos in state.get("open", {}).values():
        cohort = pos.get("cohort") or "A"
        key = _scorecard_key(pos["market"], cohort,
                             pos["strategy"], pos["variant"])
        open_counts[key] = open_counts.get(key, 0) + 1
        note_dates(key, pos.get("signal_date"), pos.get("entry_date"))
    summary = {}
    for key, rs in sorted(groups.items()):
        wins = [r for r in rs if r > 0]
        losses = [r for r in rs if r <= 0]
        dates = last_dates.get(key, {})
        summary[key] = {
            "n": len(rs),
            "open": open_counts.get(key, 0),
            "judgeable": len(rs) >= MIN_SAMPLE,
            "win_rate": round(len(wins) / len(rs), 4) if rs else None,
            "avg_net_r": round(sum(rs) / len(rs), 4) if rs else None,
            "profit_factor": (round(sum(wins) / -sum(losses), 4)
                              if losses and sum(losses) != 0 else None),
            "last_signal_date": dates.get("last_signal_date"),
            "last_entry_date": dates.get("last_entry_date"),
        }
    card = {"generated_at": datetime.now(KST).isoformat(timespec="seconds"),
            "min_sample": MIN_SAMPLE,
            "cohort_note": "코인·주식 모두 코호트 A/B/C 따로 집계, 섞어 100건 판정 금지. crypto4h는 4시간봉 별개 지평으로 일봉 판정을 대신하지 않음", "open_positions": len(state.get("open", {})),
            "last_signal_date_note": ("기록된 가상 진입(열린 포지션+종료 기록) 중 "
                                      "가장 최근 신호일·진입일. 보유 중 겹친 신호는 "
                                      "기록되지 않으며, null이면 아직 기록된 신호 없음"),
            "by_strategy_variant": summary}
    SCORECARD_FILE.write_text(json.dumps(card, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    return card


def run(dry_run: bool = False) -> Dict[str, Any]:
    state = load_state()
    all_closed: List[Dict[str, Any]] = []
    errors = []
    # 시세 조회만 병렬로 한다(종목 확대로 3분 실행 제한을 넘기지 않기
    # 위함). 기록 처리는 상태 충돌을 막기 위해 아래에서 순차로 한다.
    def coin_daily(contract: str):
        since = min((p["entry_t"] for p in state["open"].values()
                     if p["symbol"] == contract),
                    default=int(time.time()) - 86400 * 60)
        return (fetch_coin_bars(contract), fetch_funding(contract, since))

    def coin_4h(contract: str):
        return fetch_coin_bars(contract, interval="4h", limit=1000)

    with ThreadPoolExecutor(max_workers=8) as pool:
        daily_futs = {c: pool.submit(coin_daily, c) for c in COINS}
        h4_futs = {c: pool.submit(coin_4h, c) for c in COINS}
        stock_futs = {c: pool.submit(fetch_stock_bars, c) for c in STOCKS}
        kospi_fut = pool.submit(fetch_kospi_below_ma60)
        daily = {}
        for contract, fut in daily_futs.items():
            try:
                daily[contract] = fut.result()
            except Exception as exc:  # 한 종목 실패가 전체를 막지 않게
                errors.append(f"{contract}: {exc}")
        h4 = {}
        for contract, fut in h4_futs.items():
            try:
                h4[contract] = fut.result()
            except Exception as exc:
                errors.append(f"{contract} 4h: {exc}")
        stock_bars = {}
        for code, fut in stock_futs.items():
            try:
                stock_bars[code] = fut.result()
            except Exception as exc:
                errors.append(f"{code}: {exc}")
        try:
            kospi_below_ma60: Optional[Dict[str, bool]] = kospi_fut.result()
        except Exception as exc:  # 국면 데이터 실패 시 필터형만 쉬고 나머지는 기록
            kospi_below_ma60 = None
            errors.append(f"KOSPI: {exc}")
    for contract in COINS:
        if contract in daily:
            bars, funding = daily[contract]
            all_closed += process_symbol("crypto", contract, bars, state,
                                         funding,
                                         cohort=COIN_COHORT[contract])
        if contract in h4 and contract in daily:
            # 펀딩비는 일봉 조회분(같은 계약)을 그대로 쓴다.
            all_closed += process_symbol("crypto4h", contract, h4[contract],
                                         state, daily[contract][1],
                                         cohort=COIN_COHORT[contract],
                                         variants=H4_VARIANTS)
    for code in STOCKS:
        if code in stock_bars:
            all_closed += process_symbol("kr_stock", code, stock_bars[code],
                                         state,
                                         kospi_below_ma60=kospi_below_ma60,
                                         cohort=STOCK_COHORT[code])
    if not dry_run:
        append_trades(all_closed)
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        card = write_scorecard(state)
    else:
        card = {"open_positions": len(state.get("open", {}))}
    return {"closed": len(all_closed), "open": len(state.get("open", {})),
            "errors": errors, "scorecard": card}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="후보 매매법 기록 전용 섀도")
    parser.add_argument("--dry-run", action="store_true",
                        help="파일을 쓰지 않고 계산만 한다")
    args = parser.parse_args()
    print(json.dumps(run(dry_run=args.dry_run), ensure_ascii=False, indent=2))
