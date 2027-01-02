"""유명 매매법 단독 백테스트 (IDEAS 10~23 의 (나)) + 공용 지표 함수.

aegis.py 의 데이터(30개 코인, 1h=1년 / 15m=100일)·거래 엔진·70/30 분할을 그대로 쓴다.
원본 규칙 그대로(파라미터 튜닝 없음) — 변형 수를 늘리면 과최적화 위험.
사용: python research/classics.py run 1h [이름...]   (결과는 results/standalone.csv 에 누적)
"""
import csv
import math
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import aegis as A  # noqa: E402
from aegis import NA, Trade, atr, ema, highest, lowest, rma, rsi, simulate, sma, stdev  # noqa: E402

RESULTS = Path(__file__).parent / "results"


# ───────────────────────────── 공용 지표 ─────────────────────────────
def supertrend(d, n=10, m=3.0):
    """Pine ta.supertrend 방향: +1 상승 / -1 하락."""
    h, l, c = d["h"], d["l"], d["c"]
    a = atr(d, n); hl2 = (h + l) / 2
    out = np.full(len(c), NA); up_p = dn_p = NA; dirn = 1
    for i in range(len(c)):
        if math.isnan(a[i]):
            continue
        up = hl2[i] - m * a[i]; dn = hl2[i] + m * a[i]
        if not math.isnan(up_p) and c[i - 1] > up_p:
            up = max(up, up_p)
        if not math.isnan(dn_p) and c[i - 1] < dn_p:
            dn = min(dn, dn_p)
        if not math.isnan(dn_p):
            if dirn == -1 and c[i] > dn_p:
                dirn = 1
            elif dirn == 1 and c[i] < up_p:
                dirn = -1
        up_p, dn_p = up, dn
        out[i] = dirn
    return out


def macd(c, f=12, s=26, g=9):
    line = ema(c, f) - ema(c, s)
    sig = ema(line, g)
    return line, sig, line - sig


def dmi(d, n=14):
    h, l = d["h"], d["l"]
    upm = np.diff(h, prepend=NA); dnm = -np.diff(l, prepend=NA)
    pdm = np.where((upm > dnm) & (upm > 0), upm, 0.0); mdm = np.where((dnm > upm) & (dnm > 0), dnm, 0.0)
    pdm[0] = mdm[0] = NA
    t = A.tr(d).astype(float); t[0] = NA
    tr_ = rma(t, n)
    with np.errstate(divide="ignore", invalid="ignore"):
        dip = 100 * rma(pdm, n) / tr_; dim = 100 * rma(mdm, n) / tr_
        dx = 100 * np.abs(dip - dim) / (dip + dim)
    return rma(dx, n), dip, dim


def bbands(c, n=20, k=2.0):
    mid = sma(c, n); sd = stdev(c, n)
    return mid, mid + k * sd, mid - k * sd


# ───────────────────────────── 매매법 ─────────────────────────────
def s_turtle(d, tf, n_in=20, n_out=10):
    """터틀/돈치안: 직전 20봉 고점 돌파 롱(저점 이탈 숏), 반대 10봉 이탈 청산, 손절 2ATR."""
    h, l, c = d["h"], d["l"], d["c"]
    hi = np.roll(highest(h, n_in), 1); lo = np.roll(lowest(l, n_in), 1)
    xo_lo = np.roll(lowest(l, n_out), 1); xo_hi = np.roll(highest(h, n_out), 1)
    a = atr(d, 20)
    sig = np.zeros(len(c), dtype=int)
    sig[c > hi] = 1; sig[c < lo] = -1
    sig[np.isnan(hi) | np.isnan(a)] = 0

    def make(i, s):
        return Trade(i, s, c[i], c[i] - s * 2 * a[i],
                     exit_sig=lambda j, s: (c[j] < xo_lo[j]) if s > 0 else (c[j] > xo_hi[j]))
    return simulate(d, sig, make)


def s_rsi2(d, tf):
    """래리 코너스 RSI(2): 200SMA 위에서 RSI2<10 롱 / 아래에서 >90 숏, 5SMA 넘으면 청산. 손절 3ATR, 20봉 타임아웃."""
    c = d["c"]; r2 = rsi(c, 2); s200 = sma(c, 200); s5 = sma(c, 5); a = atr(d, 14)
    sig = np.zeros(len(c), dtype=int)
    sig[(c > s200) & (r2 < 10)] = 1; sig[(c < s200) & (r2 > 90)] = -1

    def make(i, s):
        return Trade(i, s, c[i], c[i] - s * 3 * a[i], timeout=20,
                     exit_sig=lambda j, s: (c[j] > s5[j]) if s > 0 else (c[j] < s5[j]))
    return simulate(d, sig, make)


def s_bb_squeeze(d, tf):
    """볼린저 스퀴즈 돌파: 밴드폭이 최근 120봉 최저 근처(하위 10%)였다가 밴드 밖 마감 → 돌파 방향. 중심선 이탈 청산, 손절 반대 밴드."""
    c = d["c"]; mid, up, lo = bbands(c)
    w = (up - lo) / mid
    wlo = lowest(w, 120); whi = highest(w, 120)
    squeezed = np.roll((w - wlo) <= 0.1 * (whi - wlo), 1)
    sig = np.zeros(len(c), dtype=int)
    sig[squeezed & (c > up)] = 1; sig[squeezed & (c < lo)] = -1

    def make(i, s):
        return Trade(i, s, c[i], lo[i] if s > 0 else up[i],
                     exit_sig=lambda j, s: (c[j] < mid[j]) if s > 0 else (c[j] > mid[j]))
    return simulate(d, sig, make)


def s_bb_revert(d, tf):
    """볼린저 평균회귀: ADX<20(박스권)에서 밴드 밖 마감 후 안으로 복귀 → 반대 방향, 중심선 익절, 손절 1.5ATR."""
    c = d["c"]; mid, up, lo = bbands(c); adx, _, _ = dmi(d); a = atr(d, 14)
    pc = np.roll(c, 1); pup = np.roll(up, 1); plo = np.roll(lo, 1)
    rng = adx < 20
    sig = np.zeros(len(c), dtype=int)
    sig[rng & (pc < plo) & (c > lo)] = 1; sig[rng & (pc > pup) & (c < up)] = -1

    def make(i, s):
        return Trade(i, s, c[i], c[i] - s * 1.5 * a[i], tps=[(mid[i], 1.0, None)], timeout=48)
    return simulate(d, sig, make)


def s_macd_trend(d, tf):
    """MACD 교차 + 200EMA 추세: 200EMA 위에서 0선 아래 골든크로스 롱(반대 숏). 반대 교차 청산, 손절 2ATR."""
    c = d["c"]; line, sg, _ = macd(c); e200 = ema(c, 200); a = atr(d, 14)
    up = (line > sg) & (np.roll(line, 1) <= np.roll(sg, 1)); dn = (line < sg) & (np.roll(line, 1) >= np.roll(sg, 1))
    sig = np.zeros(len(c), dtype=int)
    sig[up & (c > e200) & (line < 0)] = 1; sig[dn & (c < e200) & (line > 0)] = -1

    def make(i, s):
        return Trade(i, s, c[i], c[i] - s * 2 * a[i],
                     exit_sig=lambda j, s: (line[j] < sg[j]) if s > 0 else (line[j] > sg[j]))
    return simulate(d, sig, make)


def s_supertrend(d, tf):
    """슈퍼트렌드(10,3) 전환 진입, 반대 전환 청산(=스톱 앤 리버스), 초기 손절 3ATR."""
    c = d["c"]; st = supertrend(d); a = atr(d, 10)
    sig = np.zeros(len(c), dtype=int)
    flip = (st != np.roll(st, 1)) & ~np.isnan(np.roll(st, 1))
    sig[flip & (st == 1)] = 1; sig[flip & (st == -1)] = -1

    def make(i, s):
        return Trade(i, s, c[i], c[i] - s * 3 * a[i], exit_sig=lambda j, s: st[j] != s)
    return simulate(d, sig, make)


def s_holy_grail(d, tf):
    """린다 라쉬키 홀리그레일: ADX>30 추세에서 EMA20 첫 터치 후 직전봉 고점 돌파 진입. 손절 눌림 저점, 익절 2R."""
    h, l, c = d["h"], d["l"], d["c"]
    adx, dip, dim = dmi(d); e20 = ema(c, 20)
    sig = np.zeros(len(c), dtype=int); stops = np.full(len(c), NA)
    armed = 0; low_since = NA; high_since = NA
    for i in range(1, len(c)):
        if math.isnan(adx[i]) or math.isnan(e20[i]):
            continue
        trend = 1 if dip[i] > dim[i] else -1
        if adx[i] < 30:
            armed = 0; continue
        if armed == 0 and ((trend == 1 and l[i] <= e20[i]) or (trend == -1 and h[i] >= e20[i])):
            armed = trend; low_since = l[i]; high_since = h[i]; continue
        if armed:
            low_since = min(low_since, l[i]); high_since = max(high_since, h[i])
            if armed == 1 and c[i] > h[i - 1]:
                sig[i] = 1; stops[i] = low_since; armed = 0
            elif armed == -1 and c[i] < l[i - 1]:
                sig[i] = -1; stops[i] = high_since; armed = 0

    def make(i, s):
        rk = abs(c[i] - stops[i])
        return Trade(i, s, c[i], stops[i], tps=[(c[i] + s * 2 * rk, 1.0, None)], timeout=96)
    return simulate(d, sig, make)


def s_vol_breakout(d, tf):
    """래리 윌리엄스 변동성 돌파(일봉 기준): 오늘 시가 + 전일 범위×0.5 돌파 롱(하향 숏), 그날 마지막 봉 종가 청산. 손절 = 시가."""
    t, o, h, l, c = d["t"], d["o"], d["h"], d["l"], d["c"]
    day = t // 86400
    sig = np.zeros(len(c), dtype=int); stopv = np.full(len(c), NA)
    last_of_day = np.r_[day[1:] != day[:-1], True]
    cur, dopen, prng, dh, dl, used = None, NA, NA, NA, NA, False
    for i in range(len(c)):
        if day[i] != cur:
            if cur is not None:
                prng = dh - dl
            cur, dopen, dh, dl, used = day[i], o[i], h[i], l[i], False
        else:
            dh, dl = max(dh, h[i]), min(dl, l[i])
        if math.isnan(prng) or used:
            continue
        if c[i] > dopen + 0.5 * prng:
            sig[i] = 1; stopv[i] = dopen; used = True
        elif c[i] < dopen - 0.5 * prng:
            sig[i] = -1; stopv[i] = dopen; used = True

    def make(i, s):
        return Trade(i, s, c[i], stopv[i], exit_sig=lambda j, s: bool(last_of_day[j]))
    return simulate(d, sig, make)


def s_fvg(d, tf):
    """ICT FVG 되돌림: 강세 FVG(3봉 전 고점 < 현재 저점) 생성 후 20봉 안에 갭 상단까지 되돌림 → 롱. 손절 갭 하단-0.5ATR, 익절 2R. 숏 반대.
    추세 확인: 50EMA 방향 일치."""
    h, l, c = d["h"], d["l"], d["c"]; a = atr(d, 14); e50 = ema(c, 50)
    sig = np.zeros(len(c), dtype=int); stops = np.full(len(c), NA)
    gaps = []  # (만료, 방향, 상단, 하단)
    for i in range(2, len(c)):
        gaps = [g for g in gaps if g[0] >= i]
        hit = None
        for g in gaps:
            _, s, top, bot = g
            if s == 1 and l[i] <= top and c[i] > bot and c[i] > e50[i]:
                hit = (1, bot - 0.5 * a[i], g); break
            if s == -1 and h[i] >= bot and c[i] < top and c[i] < e50[i]:
                hit = (-1, top + 0.5 * a[i], g); break
        if hit and not math.isnan(a[i]):
            sig[i] = hit[0]; stops[i] = hit[1]; gaps.remove(hit[2])
        if l[i] > h[i - 2] and (l[i] - h[i - 2]) > 0.3 * (a[i] if not math.isnan(a[i]) else 0):
            gaps.append((i + 20, 1, l[i], h[i - 2]))
        if h[i] < l[i - 2] and (l[i - 2] - h[i]) > 0.3 * (a[i] if not math.isnan(a[i]) else 0):
            gaps.append((i + 20, -1, l[i - 2], h[i]))

    def make(i, s):
        rk = abs(c[i] - stops[i])
        return Trade(i, s, c[i], stops[i], tps=[(c[i] + s * 2 * rk, 1.0, None)], timeout=96)
    return simulate(d, sig, make)


def s_ema_cross(d, tf):
    """골든/데드 크로스 기준선: EMA20/50 교차, 반대 교차 청산, 손절 2.5ATR."""
    c = d["c"]; f = ema(c, 20); s_ = ema(c, 50); a = atr(d, 14)
    up = (f > s_) & (np.roll(f, 1) <= np.roll(s_, 1)); dn = (f < s_) & (np.roll(f, 1) >= np.roll(s_, 1))
    sig = np.zeros(len(c), dtype=int); sig[up] = 1; sig[dn] = -1

    def make(i, s):
        return Trade(i, s, c[i], c[i] - s * 2.5 * a[i], exit_sig=lambda j, s: (f[j] < s_[j]) if s > 0 else (f[j] > s_[j]))
    return simulate(d, sig, make)


def cci(d, n=20):
    tp = (d["h"] + d["l"] + d["c"]) / 3
    m = sma(tp, n)
    md = np.full(len(tp), NA)
    for i in range(n - 1, len(tp)):
        md[i] = np.mean(np.abs(tp[i - n + 1:i + 1] - m[i]))
    with np.errstate(divide="ignore", invalid="ignore"):
        return (tp - m) / (0.015 * md)


def s_bb_cci_revert(d, tf):
    """볼밴+CCI 반전(흔한 유튜브 방식): 직전 봉이 하단밴드 밖 + CCI<-100 이었다가 CCI 가 -100 위로 복귀하면 롱(숏 반대).
    익절 중심선(절반)→상단밴드, 손절 최근 3봉 저점 - 0.5ATR."""
    h, l, c = d["h"], d["l"], d["c"]; mid, up, lo = bbands(c); cc = cci(d); a = atr(d, 14)
    pc, pcc = np.roll(c, 1), np.roll(cc, 1)
    out_lo = np.roll((l < lo), 1) | np.roll((l < lo), 2); out_up = np.roll((h > up), 1) | np.roll((h > up), 2)
    sig = np.zeros(len(c), dtype=int)
    sig[out_lo & (pcc < -100) & (cc >= -100)] = 1
    sig[out_up & (pcc > 100) & (cc <= 100)] = -1
    lo3, hi3 = lowest(l, 3), highest(h, 3)

    def make(i, s):
        stp = lo3[i] - 0.5 * a[i] if s > 0 else hi3[i] + 0.5 * a[i]
        return Trade(i, s, c[i], stp, tps=[(mid[i], 0.5, c[i]), (up[i] if s > 0 else lo[i], 0.5, None)], timeout=48)
    return simulate(d, sig, make)


def s_bb_cci_trend(d, tf):
    """볼밴+CCI 추세: CCI 가 +100 을 상향 돌파하고 종가가 상단밴드 위(밴드 확장) → 롱(숏 반대). CCI 가 0 아래로 내려가면 청산, 손절 중심선."""
    c = d["c"]; mid, up, lo = bbands(c); cc = cci(d)
    pcc = np.roll(cc, 1)
    w = up - lo; expand = w > np.roll(w, 1)
    sig = np.zeros(len(c), dtype=int)
    sig[(pcc < 100) & (cc >= 100) & (c > up) & expand] = 1
    sig[(pcc > -100) & (cc <= -100) & (c < lo) & expand] = -1

    def make(i, s):
        return Trade(i, s, c[i], mid[i], exit_sig=lambda j, s: (cc[j] < 0) if s > 0 else (cc[j] > 0))
    return simulate(d, sig, make)


def _confirmed_pivots(x, k, kind):
    """피벗 j 는 j+k 봉이 끝나야 확정 → 확정 시점 배열 (미래 데이터 없음)."""
    n = len(x); piv = []
    for j in range(k, n - k):
        w = x[j - k:j + k + 1]
        if (kind == "low" and x[j] == w.min()) or (kind == "high" and x[j] == w.max()):
            piv.append(j)
    return piv


def s_tl_bounce(d, tf, k=3):
    """IDEAS 16 트렌드라인: 확정 저점 2개가 높아지는 지지선 0~0.5ATR 위에서 양봉 + 종가>EMA50 → 롱 (숏 대칭).
    손절 = 추세선 - 1ATR, 익절 2R, 30봉 타임아웃."""
    h, l, c, o = d["h"], d["l"], d["c"], d["o"]
    a = atr(d, 14); e50 = ema(c, 50)
    lows, highs = _confirmed_pivots(l, k, "low"), _confirmed_pivots(h, k, "high")
    sig = np.zeros(len(c), dtype=int); stop = np.full(len(c), NA)
    for piv, x, side in ((lows, l, 1), (highs, h, -1)):
        pi = 0; last = []
        for i in range(len(c)):
            while pi < len(piv) and piv[pi] + k <= i:
                last = (last + [piv[pi]])[-2:]; pi += 1
            if len(last) < 2 or np.isnan(a[i]) or np.isnan(e50[i]):
                continue
            j1, j2 = last
            if (x[j2] - x[j1]) * side <= 0:
                continue
            line = x[j2] + (x[j2] - x[j1]) / (j2 - j1) * (i - j2)
            dist = (c[i] - line) * side / a[i]
            if 0 <= dist <= 0.5 and (c[i] - o[i]) * side > 0 and (c[i] - e50[i]) * side > 0 and sig[i] == 0:
                sig[i] = side; stop[i] = line - side * a[i]

    def make(i, s):
        rk = abs(c[i] - stop[i])
        if not rk:
            return None
        return Trade(i, s, c[i], stop[i], tps=[(c[i] + s * 2 * rk, 1.0, None)], timeout=30)
    return simulate(d, sig, make)


def s_box_break(d, tf, n=30, width=6.0):
    """IDEAS 17 박스권: 직전 30봉 고저폭 < 6ATR 인 박스를 종가로 돌파 → 돌파 방향 진입.
    손절 = 박스 중앙, 익절 2R, 30봉 타임아웃."""
    h, l, c = d["h"], d["l"], d["c"]
    a = atr(d, 14)
    hi = np.roll(highest(h, n), 1); lo = np.roll(lowest(l, n), 1)
    box = (hi - lo) / a < width
    sig = np.zeros(len(c), dtype=int)
    sig[box & (c > hi)] = 1; sig[box & (c < lo)] = -1
    sig[np.isnan(hi) | np.isnan(a)] = 0
    sig[:n + 1] = 0

    def make(i, s):
        mid = (hi[i] + lo[i]) / 2
        rk = abs(c[i] - mid)
        if not rk:
            return None
        return Trade(i, s, c[i], mid, tps=[(c[i] + s * 2 * rk, 1.0, None)], timeout=30)
    return simulate(d, sig, make)


def s_wyckoff_spring(d, tf, n=30):
    """와이코프 스프링/업스러스트 (12/23): 200EMA 위에서 직전 30봉 저점을 꼬리로 깼다가 그 위로 마감 → 롱
    (아래에서 30봉 고점 꼬리 돌파 후 아래 마감 → 숏). 손절 = 그 봉 꼬리 끝 -0.2ATR, 익절 2R, 반대편 30봉 범위 중간 이탈 없음, 30봉 타임아웃."""
    h, l, c = d["h"], d["l"], d["c"]
    lo = np.roll(lowest(l, n), 1); hi = np.roll(highest(h, n), 1)
    e200 = ema(c, 200); a = atr(d, 14)
    sig = np.zeros(len(c), dtype=int)
    sig[(l < lo) & (c > lo) & (c > e200)] = 1
    sig[(h > hi) & (c < hi) & (c < e200)] = -1
    sig[np.isnan(lo) | np.isnan(a) | np.isnan(e200)] = 0

    def make(i, s):
        stop = (l[i] - 0.2 * a[i]) if s > 0 else (h[i] + 0.2 * a[i])
        rk = abs(c[i] - stop)
        if not rk:
            return None
        return Trade(i, s, c[i], stop, tps=[(c[i] + s * 2 * rk, 1.0, None)], timeout=30)
    return simulate(d, sig, make)

def s_vcp(d, tf, n=10):
    """VCP 변동성 수축 돌파 (12/26, 미너비니): 50EMA>150EMA 상승 추세에서 최근 10·20·30봉 구간 고저폭이 차례로 줄고
    (마지막 < 처음 60%) 거래량이 마른 뒤, 직전 10봉 고점을 종가로 돌파 → 롱 (하락 추세 거울은 숏).
    손절 = 직전 10봉 저점(숏은 고점), 익절 2R 전량, 40봉 타임아웃."""
    h, l, c, v = d["h"], d["l"], d["c"], d["v"]
    hi1 = np.roll(highest(h, n), 1); lo1 = np.roll(lowest(l, n), 1)
    hi2 = np.roll(highest(h, n), n + 1); lo2 = np.roll(lowest(l, n), n + 1)
    hi3 = np.roll(highest(h, n), 2 * n + 1); lo3 = np.roll(lowest(l, n), 2 * n + 1)
    r1, r2, r3 = hi1 - lo1, hi2 - lo2, hi3 - lo3
    vs = np.roll(sma(v, n), 1); vl = np.roll(sma(v, 2 * n), n + 1)
    e50, e150 = ema(c, 50), ema(c, 150)
    tight = (r1 < r2) & (r2 < r3) & (r1 < 0.6 * r3) & (vs < vl)
    sig = np.zeros(len(c), dtype=int)
    sig[tight & (e50 > e150) & (c > hi1)] = 1
    sig[tight & (e50 < e150) & (c < lo1)] = -1
    sig[np.isnan(r3) | np.isnan(vl) | np.isnan(e150)] = 0
    sig[: 3 * n + 2] = 0

    def make(i, s):
        stop = lo1[i] if s > 0 else hi1[i]
        rk = abs(c[i] - stop)
        if not rk or np.isnan(rk):
            return None
        return Trade(i, s, c[i], stop, tps=[(c[i] + s * 2 * rk, 1.0, None)], timeout=40)
    return simulate(d, sig, make)

def leg_count(d, n=20):
    """알 브룩스식 되돌림 재시도 횟수 (12/30, 가격행동): 직전 n봉 신고가 뒤, 고점이 낮아졌다가(되돌림) 다시 앞 봉 고점을 넘을 때마다 +1.
    1 = 첫 번째 진입(H1), 2 = 두 번째 진입(H2). 새 n봉 고점이 나오면 0 으로 초기화. 숏은 거울(L1/L2). 현재 봉까지의 정보만 사용.
    반환: 롱 횟수, 숏 횟수, 롱 되돌림 저점, 숏 되돌림 고점."""
    h, l = d["h"], d["l"]
    hh, ll = highest(h, n), lowest(l, n)
    m = len(h)
    cl, cs = np.zeros(m), np.zeros(m)
    pl, ph = np.array(l, dtype=float), np.array(h, dtype=float)
    seen_l = seen_s = False
    for i in range(1, m):
        if np.isnan(hh[i]):
            continue
        if h[i] >= hh[i]:
            cl[i], seen_l, pl[i] = 0, False, l[i]
        else:
            cl[i], pl[i] = cl[i - 1], min(pl[i - 1], l[i])
            if h[i] < h[i - 1]:
                seen_l = True
            elif h[i] > h[i - 1] and seen_l:
                cl[i] += 1; seen_l = False
        if l[i] <= ll[i]:
            cs[i], seen_s, ph[i] = 0, False, h[i]
        else:
            cs[i], ph[i] = cs[i - 1], max(ph[i - 1], h[i])
            if l[i] > l[i - 1]:
                seen_s = True
            elif l[i] < l[i - 1] and seen_s:
                cs[i] += 1; seen_s = False
    return cl, cs, pl, ph


def s_second_entry(d, tf):
    """가격행동 2차 진입 H2/L2 (12/30, 알 브룩스): EMA20>EMA50 이고 종가가 EMA20 위인 상승 추세에서 되돌림의 두 번째 고점 돌파 봉 마감 → 롱
    (하락 추세 거울은 숏). 손절 = 되돌림 끝 -0.1ATR, 익절 2R 전량, 40봉 타임아웃."""
    c = d["c"]; a = atr(d, 14); e20, e50 = ema(c, 20), ema(c, 50)
    cl, cs, pl, ph = leg_count(d)
    sig = np.zeros(len(c), dtype=int)
    sig[(cl == 2) & (np.roll(cl, 1) == 1) & (e20 > e50) & (c > e20)] = 1
    sig[(cs == 2) & (np.roll(cs, 1) == 1) & (e20 < e50) & (c < e20)] = -1
    sig[np.isnan(e50) | np.isnan(a)] = 0; sig[:60] = 0

    def make(i, s):
        stop = (pl[i] - 0.1 * a[i]) if s > 0 else (ph[i] + 0.1 * a[i])
        rk = (c[i] - stop) * s
        if not rk > 0:
            return None
        return Trade(i, s, c[i], stop, tps=[(c[i] + s * 2 * rk, 1.0, None)], timeout=40)
    return simulate(d, sig, make)


def ichimoku(d):
    """일목균형표 9/26/52. 구름은 26봉 전에 계산된 선행스팬(지금 봉 자리의 구름) → 미래 데이터 없음."""
    h, l = d["h"], d["l"]
    ten = (highest(h, 9) + lowest(l, 9)) / 2
    kij = (highest(h, 26) + lowest(l, 26)) / 2
    a_, b_ = (ten + kij) / 2, (highest(h, 52) + lowest(l, 52)) / 2
    A_, B_ = np.full(len(h), np.nan), np.full(len(h), np.nan)
    A_[26:], B_[26:] = a_[:-26], b_[:-26]
    return ten, kij, np.fmax(A_, B_) + 0 * A_ * B_, np.fmin(A_, B_) + 0 * A_ * B_


def s_ichimoku(d, tf):
    """일목균형표 (12/30): 전환선이 기준선을 돌파 + 종가가 구름 위 + 후행스팬(종가 > 26봉 전 종가) → 롱, 거울은 숏.
    손절 = 구름 반대편 끝(최소 1ATR), 종가가 기준선 반대로 넘어가면 청산."""
    c = d["c"]; a = atr(d, 14); ten, kij, top, bot_ = ichimoku(d)
    c26 = np.roll(c, 26); pt, pk = np.roll(ten, 1), np.roll(kij, 1)
    sig = np.zeros(len(c), dtype=int)
    sig[(ten > kij) & (pt <= pk) & (c > top) & (c > c26)] = 1
    sig[(ten < kij) & (pt >= pk) & (c < bot_) & (c < c26)] = -1
    sig[np.isnan(top) | np.isnan(a)] = 0; sig[:80] = 0

    def make(i, s):
        stop = min(bot_[i], c[i] - a[i]) if s > 0 else max(top[i], c[i] + a[i])
        return Trade(i, s, c[i], stop, exit_sig=lambda j, s: (c[j] - kij[j]) * s < 0)
    return simulate(d, sig, make)


def psar(d, step=0.02, cap=0.2):
    """파라볼릭 SAR (와일더 기본 0.02/0.2). 반환: 방향(+1 상승/-1 하락), SAR. 각 봉 값은 그 봉 마감까지의 정보만 사용."""
    h, l, c = d["h"], d["l"], d["c"]; n = len(c)
    dr = np.zeros(n, dtype=int); sar = np.full(n, np.nan)
    if n < 3:
        return dr, sar
    up = bool(c[1] >= c[0]); ep = max(h[0], h[1]) if up else min(l[0], l[1]); cur = min(l[0], l[1]) if up else max(h[0], h[1]); af = step
    dr[1] = 1 if up else -1; sar[1] = cur
    for i in range(2, n):
        cur = cur + af * (ep - cur)
        if up:
            cur = min(cur, l[i - 1], l[i - 2])
            if l[i] < cur:
                up, cur, ep, af = False, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(cap, af + step)
        else:
            cur = max(cur, h[i - 1], h[i - 2])
            if h[i] > cur:
                up, cur, ep, af = True, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(cap, af + step)
        dr[i] = 1 if up else -1; sar[i] = cur
    return dr, sar


def ttm(d, n=20):
    """TTM 스퀴즈 (존 카터): 볼밴(20,2)이 켈트너(20,1.5ATR) 안 = 압축. 모멘텀 = (종가 - (돈치안중간+SMA)/2) 의 20봉 선형회귀 끝값."""
    h, l, c = d["h"], d["l"], d["c"]; a = atr(d, n); mid = sma(c, n)
    sd = (sma(c * c, n) - mid * mid).clip(min=0) ** 0.5
    on = 2 * sd < 1.5 * a
    x = c - ((highest(h, n) + lowest(l, n)) / 2 + mid) / 2
    k = np.arange(n) - (n - 1) / 2
    w = 1 / n + k * ((n - 1) / 2) / (k * k).sum()
    m = np.full(len(c), np.nan)
    if len(c) >= n:
        m[n - 1:] = np.convolve(x, w[::-1], "valid")
    return on, m


def s_psar(d, tf):
    """파라볼릭 SAR 반전 (1/2): 방향이 바뀐 봉 종가 진입(200EMA 방향만), 손절 = SAR(최소 1ATR), 다시 바뀌면 청산."""
    c = d["c"]; a = atr(d, 14); dr, sar = psar(d); e = ema(c, 200); p = np.roll(dr, 1)
    sig = np.where((dr == 1) & (p == -1) & (c > e), 1, np.where((dr == -1) & (p == 1) & (c < e), -1, 0))
    sig[np.isnan(a)] = 0; sig[:210] = 0

    def make(i, s):
        stop = min(sar[i], c[i] - a[i]) if s > 0 else max(sar[i], c[i] + a[i])
        return Trade(i, s, c[i], stop, exit_sig=lambda j, s: dr[j] == -s)
    return simulate(d, sig, make)


def s_keltner(d, tf):
    """켈트너 채널 돌파 (1/2): 종가가 EMA20±2ATR 밖으로 처음 나가면 그 방향, 손절·청산 = EMA20."""
    c = d["c"]; a = atr(d, 20); m = ema(c, 20); z = np.where(c > m + 2 * a, 1, np.where(c < m - 2 * a, -1, 0)); p = np.roll(z, 1)
    sig = np.where((z != 0) & (p != z), z, 0); sig[np.isnan(a)] = 0; sig[:60] = 0
    return simulate(d, sig, lambda i, s: Trade(i, s, c[i], m[i], exit_sig=lambda j, s: (c[j] - m[j]) * s < 0))


def s_ttm(d, tf):
    """TTM 스퀴즈 해제 (1/2): 5봉 이상 압축 뒤 풀린 첫 봉, 모멘텀 방향 진입. 손절 1.5ATR, 모멘텀이 2봉 연속 약해지면 청산."""
    c = d["c"]; a = atr(d, 14); on, m = ttm(d); run = np.zeros(len(c), dtype=int)
    for i in range(1, len(c)):
        run[i] = run[i - 1] + 1 if on[i] else 0
    fired = (~on) & (np.roll(run, 1) >= 5)
    sig = np.where(fired & (m > 0), 1, np.where(fired & (m < 0), -1, 0)); sig[np.isnan(a) | np.isnan(m)] = 0; sig[:60] = 0
    weak = lambda j, s: (m[j] - m[j - 1]) * s < 0 and (m[j - 1] - m[j - 2]) * s < 0
    return simulate(d, sig, lambda i, s: Trade(i, s, c[i], c[i] - s * 1.5 * a[i], exit_sig=weak))


CLASSICS = {
    "EMA_CROSS": s_ema_cross,
    "TURTLE20": s_turtle,
    "RSI2": s_rsi2,
    "BB_SQUEEZE": s_bb_squeeze,
    "BB_REVERT": s_bb_revert,
    "MACD_TREND": s_macd_trend,
    "SUPERTREND": s_supertrend,
    "HOLY_GRAIL": s_holy_grail,
    "VOL_BREAKOUT": s_vol_breakout,
    "ICT_FVG": s_fvg,
    "BB_CCI_REVERT": s_bb_cci_revert,
    "BB_CCI_TREND": s_bb_cci_trend,
    "TL_BOUNCE": s_tl_bounce,
    "BOX_BREAK": s_box_break,
    "WYCKOFF_SPRING": s_wyckoff_spring,
    "VCP": s_vcp,
    "SECOND_ENTRY": s_second_entry,
    "ICHIMOKU": s_ichimoku,
    "PSAR": s_psar,
    "KELTNER": s_keltner,
    "TTM_SQUEEZE": s_ttm,
}


def save(tf, results, cut):
    """전략별 요약을 results/standalone.csv 에 누적 (같은 날짜·tf·전략은 덮어씀)."""
    RESULTS.mkdir(exist_ok=True)
    p = RESULTS / "standalone.csv"
    today = time.strftime("%Y-%m-%d")
    fields = ["date", "tf", "name", "n", "avg_r", "win", "pf", "front_avg", "back_avg", "long_avg", "short_avg"]
    old = [r for r in csv.DictReader(p.open())] if p.exists() else []
    old = [r for r in old if not (r["date"] == today and r["tf"] == tf and r["name"] in results)]

    def av(x):
        return round(float(np.mean(x)), 4) if len(x) else ""
    for name, trs in results.items():
        rs = np.array([t[3] for t in trs]) if trs else np.array([])
        g = rs[rs > 0].sum() if len(rs) else 0; ls = -rs[rs < 0].sum() if len(rs) else 0
        old.append({"date": today, "tf": tf, "name": name, "n": len(rs), "avg_r": av(rs),
                    "win": round(float(np.mean(rs > 0)), 3) if len(rs) else "", "pf": round(g / ls, 3) if ls else "",
                    "front_avg": av([t[3] for t in trs if t[1] < cut]), "back_avg": av([t[3] for t in trs if t[1] >= cut]),
                    "long_avg": av([t[3] for t in trs if t[2] > 0]), "short_avg": av([t[3] for t in trs if t[2] < 0])})
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(old)


if __name__ == "__main__":
    tf = sys.argv[2] if len(sys.argv) > 2 else "1h"
    only = sys.argv[3:] or None
    allx = dict(A.STRATS); allx.update(CLASSICS)
    A.STRATS.clear(); A.STRATS.update(allx if (only or "all" in sys.argv[1]) else CLASSICS)
    res = A.run(tf, only)
    data = [A.load(tf, s) for s in A.SYMS]
    t_all = np.concatenate([d["t"] for d in data if d is not None and len(d["c"]) > 1200])
    save(tf, res, np.quantile(t_all, 0.7))
