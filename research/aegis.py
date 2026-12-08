"""사용자 지표(Aegis 시리즈 + SATS) 파이썬 이식 백테스트.

지표 5개 → 전략 7개:
  SMRT_CE      : Aegis SMRT Hybrid — 샹들리에 엑시트(CE) 방향 전환 진입, CE 선 추적 손절, 반대 전환 청산
  SMRT_CE_Z    : 위 + ZLSMA 방향 일치(롱은 종가 > ZLSMA)
  SMRT_CE_ZB   : 위 + SMRT 2차 밴드 밖 추격 금지(롱은 종가 < up2)
  HUD_SQZ      : MTF Confluence HUD — 스퀴즈 해제 돌파(2SD 밖 + 거래량 1.2배) + 상위봉 추세 일치
  SATS         : 자가 인식 추세 시스템 — 원본 로직(적응형 슈퍼트렌드+TQI, 피벗 손절, TP 1/2/3R 1/3씩, 타임아웃 100봉, 반대 신호 청산)
  QUANTUM      : Aegis Quantum Trend — 스무딩 HA 방향 + 모멘텀 RSI 50 + 변동성 조건, 반대 HA 색 청산 (R 계산용 손절 2ATR)
  KTM_HT       : Kinetic Trend Matrix — HalfTrend 신호 + EMA34 추세봉 일치, HalfTrend 선 추적 손절
  KTM_NWE      : Kinetic Trend Matrix — NWE(비리페인트) 하단 이탈 매수/상단 돌파 매도 역추세, 중앙선 익절

공통: 신호 봉 종가 진입, 수수료 편도 0.05%(왕복을 R 로 환산해 차감), 같은 봉 손절·익절 동시 도달은 손절 우선(보수적).
기간 앞 70% / 뒤 30% 로 나눠 둘 다 보여 준다 (파라미터는 원본 기본값 그대로 — 튜닝 없음).
사용: python research/aegis.py fetch   → 캔들 받기
      python research/aegis.py run [15m|1h]
"""
import json, math, sys, time
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data" / "aegis"
BASE = "https://api.gateio.ws/api/v4/futures/usdt"
SYMS = ["BTC", "ETH", "SOL", "XRP", "DOGE", "BNB", "ZEC", "HYPE", "PEPE", "NEAR", "LTC", "SUI", "LINK", "BCH", "XLM",
        "UNI", "WLD", "STRK", "AAVE", "AVAX", "INJ", "ADA", "TRX", "DOT", "ARB", "OP", "TIA", "APT", "FIL", "ENA"]
DAYS = {"15m": 100, "1h": 365}  # 15m 은 거래소가 최근 10000봉까지만 줌
SEC = {"15m": 900, "1h": 3600, "4h": 14400}
FEE_RT = 0.001


# ───────────────────────────── 데이터 ─────────────────────────────
def fetch_all():
    end = int(time.time()) // 3600 * 3600
    for tf, days in DAYS.items():
        for s in SYMS:
            path = DATA / tf / f"{s}.json"
            if path.exists():
                continue
            rows, t, step = {}, end - days * 86400, SEC[tf] * 1900
            while t < end:
                r = requests.get(f"{BASE}/candlesticks", timeout=20, params={
                    "contract": f"{s}_USDT", "interval": tf, "from": t, "to": min(t + step, end)})
                if r.status_code != 200:
                    print(s, tf, r.status_code, r.text[:80]); break
                for c in r.json():
                    rows[int(c["t"])] = [int(c["t"]), float(c["o"]), float(c["h"]), float(c["l"]), float(c["c"]), float(c.get("v") or 0)]
                t += step
                time.sleep(0.12)
            if rows:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps([rows[k] for k in sorted(rows)]))
            print(tf, s, len(rows))


def load(tf, s):
    p = DATA / tf / f"{s}.json"
    if not p.exists():
        return None
    a = np.array(json.loads(p.read_text()), dtype=float)
    a = a[a[:, 4] > 0]
    return {"t": a[:, 0].astype(int), "o": a[:, 1], "h": a[:, 2], "l": a[:, 3], "c": a[:, 4], "v": a[:, 5]}


# ───────────────────────────── Pine 함수 ─────────────────────────────
NA = np.nan


def sma(x, n):
    out = np.full(len(x), NA)
    if len(x) < n:
        return out
    cs = np.cumsum(np.insert(np.nan_to_num(x), 0, 0.0))
    out[n - 1:] = (cs[n:] - cs[:-n]) / n
    return out


def ema(x, n):
    out = np.full(len(x), NA); a = 2 / (n + 1); prev = NA; start = None
    for i, v in enumerate(x):
        if math.isnan(v):
            continue
        if start is None:
            start = i
        if i - start + 1 < n:
            continue
        if math.isnan(prev):
            prev = np.mean(x[i - n + 1:i + 1])
        else:
            prev = a * v + (1 - a) * prev
        out[i] = prev
    return out


def rma(x, n):
    out = np.full(len(x), NA); prev = NA; cnt = 0; acc = 0.0
    for i, v in enumerate(x):
        if math.isnan(v):
            continue
        if math.isnan(prev):
            acc += v; cnt += 1
            if cnt == n:
                prev = acc / n; out[i] = prev
        else:
            prev = (prev * (n - 1) + v) / n; out[i] = prev
    return out


def wma(x, n):
    out = np.full(len(x), NA); w = np.arange(1, n + 1, dtype=float); ws = w.sum()
    for i in range(n - 1, len(x)):
        seg = x[i - n + 1:i + 1]
        if not np.isnan(seg).any():
            out[i] = (seg * w).sum() / ws
    return out


def hma(x, n):
    return wma(2 * wma(x, n // 2) - wma(x, n), int(math.floor(math.sqrt(n))))


def stdev(x, n):
    out = np.full(len(x), NA)
    for i in range(n - 1, len(x)):
        seg = x[i - n + 1:i + 1]
        out[i] = seg.std()
    return out


def tr(d):
    pc = np.roll(d["c"], 1); pc[0] = d["c"][0]
    return np.maximum(d["h"] - d["l"], np.maximum(abs(d["h"] - pc), abs(d["l"] - pc)))


def atr(d, n):
    t = tr(d); t[0] = d["h"][0] - d["l"][0]
    return rma(t, n)


def rsi(x, n):
    ch = np.diff(x, prepend=NA)
    up = rma(np.where(np.isnan(ch), NA, np.maximum(ch, 0)), n)
    dn = rma(np.where(np.isnan(ch), NA, np.maximum(-ch, 0)), n)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(dn == 0, 100.0, np.where(up == 0, 0.0, 100 - 100 / (1 + up / dn)))
    r[np.isnan(up) | np.isnan(dn)] = NA
    return r


def linreg(x, n):
    out = np.full(len(x), NA); xs = np.arange(n, dtype=float)
    for i in range(n - 1, len(x)):
        seg = x[i - n + 1:i + 1]
        if np.isnan(seg).any():
            continue
        slope, inter = np.polyfit(xs, seg, 1)
        out[i] = inter + slope * (n - 1)
    return out


def highest(x, n):
    out = np.full(len(x), NA)
    for i in range(n - 1, len(x)):
        out[i] = np.nanmax(x[i - n + 1:i + 1])
    return out


def lowest(x, n):
    out = np.full(len(x), NA)
    for i in range(n - 1, len(x)):
        out[i] = np.nanmin(x[i - n + 1:i + 1])
    return out


def last_pivots(h, l, n):
    """확정된 마지막 피벗 고점/저점 (i 시점에 알 수 있는 값만)."""
    ph = np.full(len(h), NA); pl = np.full(len(h), NA); lh = NA; ll = NA
    for i in range(2 * n, len(h)):
        c = i - n
        if h[c] == h[c - n:c + n + 1].max() and h[c] > h[c - n:c].max() and h[c] >= h[c + 1:c + n + 1].max():
            lh = h[c]
        if l[c] == l[c - n:c + n + 1].min() and l[c] < l[c - n:c].min() and l[c] <= l[c + 1:c + n + 1].min():
            ll = l[c]
        ph[i] = lh; pl[i] = ll
    return ph, pl


def htf_series(d, tf_sec, htf_sec, fn):
    """상위봉 값(완성된 봉만)을 하위봉 시점에 맞춤. fn(htf_dict) -> 배열."""
    t = d["t"]; key = (t // htf_sec) * htf_sec
    groups = {}
    for i, k in enumerate(key):
        groups.setdefault(k, []).append(i)
    ks = sorted(groups)
    H = {"t": np.array(ks), "o": np.array([d["o"][groups[k][0]] for k in ks]), "h": np.array([d["h"][groups[k]].max() for k in ks]),
         "l": np.array([d["l"][groups[k]].min() for k in ks]), "c": np.array([d["c"][groups[k][-1]] for k in ks])}
    val = fn(H)
    out = np.full(len(t), NA)
    idx = {k: j for j, k in enumerate(ks)}
    for i, k in enumerate(key):
        j = idx[k] - 1                  # 직전에 '완성된' 상위봉
        if t[i] + tf_sec == k + htf_sec:  # 이 하위봉이 상위봉의 마지막이면 그 상위봉도 완성
            j = idx[k]
        out[i] = val[j] if j >= 0 else NA
    return out


# ───────────────────────────── 거래 엔진 ─────────────────────────────
class Trade:
    def __init__(self, i, side, entry, sl, tps=(), timeout=10**9, trail=None, exit_sig=None, tag=""):
        self.i, self.side, self.entry, self.sl, self.sl0 = i, side, entry, sl, sl
        self.risk = abs(entry - sl)
        self.tps = list(tps)          # [(가격, 비중, 손절이동가격 or None)]
        self.left, self.got = 1.0, 0.0
        self.timeout, self.trail, self.exit_sig, self.tag = timeout, trail, exit_sig, tag

    def r(self, px):
        return (px - self.entry) * self.side / self.risk


def simulate(d, signals, make):
    """signals: 길이 N 배열(+1/-1/0). make(i, side) -> Trade or None. 한 번에 한 포지션, 반대 신호면 청산 후 반대 진입."""
    trades, cur = [], None
    h, l, c, t = d["h"], d["l"], d["c"], d["t"]
    for i in range(len(c)):
        if cur is not None and i > cur.i:
            s = cur.side
            if (l[i] <= cur.sl) if s > 0 else (h[i] >= cur.sl):
                cur.got += cur.left * cur.r(cur.sl); cur.left = 0
            else:
                for k, (px, frac, mv) in enumerate(cur.tps):
                    if px is None:
                        continue
                    if (h[i] >= px) if s > 0 else (l[i] <= px):
                        take = min(frac, cur.left)
                        cur.got += take * cur.r(px); cur.left -= take
                        cur.tps[k] = (None, 0, None)
                        if mv is not None:
                            cur.sl = max(cur.sl, mv) if s > 0 else min(cur.sl, mv)
                if cur.left > 1e-9:
                    if cur.trail is not None:
                        nv = cur.trail(i)
                        if nv is not None and not math.isnan(nv):
                            cur.sl = max(cur.sl, nv) if s > 0 else min(cur.sl, nv)
                    if (cur.exit_sig is not None and cur.exit_sig(i, s)) or i - cur.i >= cur.timeout:
                        cur.got += cur.left * cur.r(c[i]); cur.left = 0
            if cur.left <= 1e-9:
                trades.append((t[cur.i], cur.side, cur.got - FEE_RT * cur.entry / cur.risk, t[i]))
                cur = None
        if signals[i] != 0 and (cur is None or (cur.side != signals[i] and cur.exit_sig is not None)):
            if cur is not None:   # 반대 신호 청산
                cur.got += cur.left * cur.r(c[i])
                trades.append((t[cur.i], cur.side, cur.got - FEE_RT * cur.entry / cur.risk, t[i]))
                cur = None
            tr_ = make(i, int(signals[i]))
            # 손절폭이 가격의 0.15% 미만이면 수수료가 R 을 왜곡하므로(실매매에서도 안 잡음) 건너뜀
            if tr_ is not None and 0.0015 <= tr_.risk / tr_.entry < 0.25:
                cur = tr_
    return trades


# ───────────────────────────── 전략 ─────────────────────────────
def zlsma(c, n=32):
    l1 = linreg(c, n); l2 = linreg(l1, n)
    return l1 + (l1 - l2)


def strat_smrt(d, tf, variant):
    c, h, l = d["c"], d["h"], d["l"]
    a = 3.0 * atr(d, 22)
    ls, ss = highest(c, 22) - a, lowest(c, 22) + a
    dirs = np.zeros(len(c), dtype=int); dr = 1
    for i in range(1, len(c)):
        if math.isnan(ls[i - 1]):
            dirs[i] = dr; continue
        dr = 1 if c[i] > ss[i - 1] else (-1 if c[i] < ls[i - 1] else dr)
        dirs[i] = dr
    sig = np.zeros(len(c), dtype=int)
    flip = (dirs != np.roll(dirs, 1)); flip[0] = False
    sig[flip] = dirs[flip]
    if variant in ("Z", "ZB"):
        z = zlsma(c)
        sig[(sig == 1) & ~(c > z)] = 0
        sig[(sig == -1) & ~(c < z)] = 0
    if variant == "ZB":
        e = ema(c, 20); sd = stdev(c, 20)
        sig[(sig == 1) & ~(c < e + 2.0 * sd)] = 0
        sig[(sig == -1) & ~(c > e - 2.0 * sd)] = 0

    def make(i, s):
        stop = ls[i] if s > 0 else ss[i]
        if math.isnan(stop) or (c[i] - stop) * s <= 0:
            return None
        return Trade(i, s, c[i], stop, trail=lambda j, s=s: ls[j] if s > 0 else ss[j],
                     exit_sig=lambda j, s: dirs[j] != s, timeout=10**9)
    return simulate(d, sig, make)


def strat_hud(d, tf):
    c, v = d["c"], d["v"]
    basis = sma(c, 20); dev = stdev(c, 20)
    up2, lo2 = basis + 2 * dev, basis - 2 * dev
    a20 = atr(d, 20)
    kcu, kcl = basis + 1.5 * a20, basis - 1.5 * a20
    sq = (up2 < kcu) & (lo2 > kcl)
    rel = np.roll(sq, 1) & ~sq; rel[0] = False
    vr = v / sma(v, 20)
    htf = {"15m": 3600, "1h": 14400}[tf]
    hbull = htf_series(d, SEC[tf], htf, lambda H: (H["c"] > sma(H["c"], 20)).astype(float))
    sig = np.zeros(len(c), dtype=int)
    sig[rel & (c > up2) & (vr >= 1.2) & (hbull == 1)] = 1
    sig[rel & (c < lo2) & (vr >= 1.2) & (hbull == 0)] = -1

    def make(i, s):
        stop = basis[i]
        if math.isnan(stop) or (c[i] - stop) * s <= 0:
            return None
        r = abs(c[i] - stop)
        return Trade(i, s, c[i], stop, tps=[(c[i] + s * r, 0.5, c[i]), (c[i] + s * 2.5 * r, 0.5, None)], timeout=48)
    return simulate(d, sig, make)


def strat_sats(d, tf):
    """SATS 원본 기본값 ('자동' 프리셋 → 15m/1h 는 '기본': ATR14, 밴드 2.0, ER20, RSI14, SL 1.5ATR)."""
    c, h, l, v = d["c"], d["h"], d["l"], d["v"]
    n = len(c)
    atr_len, base_mult, er_len, sl_mult = 14, 2.0, 20, 1.5
    raw_atr = np.nan_to_num(atr(d, atr_len))
    base = sma(raw_atr, 100); base = np.where(np.isnan(base), raw_atr, base)
    vol_ratio = np.where(base != 0, raw_atr / np.where(base == 0, 1, base), 1.0)
    er = np.zeros(n)
    for i in range(er_len, n):
        ch = abs(c[i] - c[i - er_len]); vol = np.abs(np.diff(c[i - er_len:i + 1])).sum()
        er[i] = ch / vol if vol else 0.0
    atr_v = raw_atr * (0.5 + 0.5 * er)
    vm, vs = sma(v, 20), stdev(v, 20)
    volz = np.where((vs > 0) & ~np.isnan(vs), (v - vm) / np.where(vs == 0, 1, vs), 0.0)
    tqi_vol = np.clip((np.nan_to_num(volz) + 1) / 3, 0, 1)
    sh, sl_ = highest(h, 20), lowest(l, 20)
    rng = sh - sl_
    pos = np.where(rng > 0, (c - sl_) / np.where(rng == 0, 1, rng), 0.5)
    tqi_struct = np.clip(np.abs(np.nan_to_num(pos, nan=0.5) - 0.5) * 2, 0, 1)
    tqi_mom = np.zeros(n)
    for i in range(10, n):
        wc = c[i] - c[i - 10]; dif = np.diff(c[i - 10:i + 1])
        tqi_mom[i] = (dif > 0).sum() / 10 if wc > 0 else ((dif < 0).sum() / 10 if wc < 0 else 0.0)
    tqi = np.clip((np.clip(er, 0, 1) * 0.35 + tqi_vol * 0.20 + tqi_struct * 0.25 + tqi_mom * 0.20) / 1.0, 0, 1)
    legacy = 1.0 + 0.5 * (0.5 - er)
    qdev = (1.0 - tqi) ** 1.5
    tqi_mult = 1.0 - 0.4 + 0.4 * (0.6 + 0.8 * qdev)
    sym = base_mult * legacy * tqi_mult
    act_raw = sym * (1.0 - 0.5 * tqi * 0.3)
    pas_raw = sym * (1.0 + 0.5 * tqi * 0.4)
    act = np.zeros(n); pas = np.zeros(n)
    for i in range(n):
        act[i] = act_raw[i] if i == 0 else act[i - 1] * 0.85 + act_raw[i] * 0.15
        pas[i] = pas_raw[i] if i == 0 else pas[i - 1] * 0.85 + pas_raw[i] * 0.15
    lower = np.zeros(n); upper = np.zeros(n); trend = np.ones(n, dtype=int)
    start = 0
    tqi_hi = highest(tqi, 5)
    for i in range(n):
        prev = trend[i - 1] if i else 1
        lm = act[i] if prev == 1 else pas[i]; um = pas[i] if prev == 1 else act[i]
        lr, ur = c[i] - lm * atr_v[i], c[i] + um * atr_v[i]
        if i == 0:
            lower[i], upper[i] = lr, ur; continue
        lower[i] = max(lr, lower[i - 1]) if c[i - 1] > lower[i - 1] else lr
        upper[i] = min(ur, upper[i - 1]) if c[i - 1] < upper[i - 1] else ur
        fu = prev == -1 and c[i] > upper[i - 1]
        fd = prev == 1 and c[i] < lower[i - 1]
        age = i - start
        cf = age >= 5 and not math.isnan(tqi_hi[i]) and tqi_hi[i] > 0.55 and tqi[i] < 0.25 and i >= 5
        cfd = cf and prev == 1 and c[i] < c[i - 5]
        cfu = cf and prev == -1 and c[i] > c[i - 5]
        trend[i] = 1 if (fu or cfu) else (-1 if (fd or cfd) else prev)
        if trend[i] != prev:
            start = i
    warm = 120
    sig = np.zeros(n, dtype=int)
    for i in range(max(1, warm), n):
        if trend[i] == 1 and trend[i - 1] == -1:
            sig[i] = 1
        elif trend[i] == -1 and trend[i - 1] == 1:
            sig[i] = -1
    ph, pl = last_pivots(h, l, 3)

    def make(i, s):
        e = c[i]; a = atr_v[i]
        if s > 0:
            base_ = pl[i] if not math.isnan(pl[i]) else l[i]
            stp = min(base_ - sl_mult * a, e - sl_mult * a); stp = max(stp, e - max(4.0, sl_mult) * a)
        else:
            base_ = ph[i] if not math.isnan(ph[i]) else h[i]
            stp = max(base_ + sl_mult * a, e + sl_mult * a); stp = min(stp, e + max(4.0, sl_mult) * a)
        r = abs(e - stp)
        return Trade(i, s, e, stp, tps=[(e + s * r * k, 1 / 3, None) for k in (1.0, 2.0, 3.0)], timeout=100,
                     exit_sig=lambda j, s: False)   # 반대 신호 청산은 simulate 의 반전 처리로
    return simulate(d, sig, make)


def heikin(d):
    o, h, l, c = d["o"], d["h"], d["l"], d["c"]
    hc = (o + h + l + c) / 4; ho = np.zeros(len(c))
    for i in range(len(c)):
        ho[i] = (o[i] + c[i]) / 2 if i == 0 else (ho[i - 1] + hc[i - 1]) / 2
    return ho, hc


def strat_quantum(d, tf):
    c = d["c"]
    ho, hc = heikin(d)
    sc, so = hma(hc, 7), hma(ho, 7)
    mom = rsi(sc, 10)
    a = atr(d, 14)
    volc = a > sma(a, 14)
    bull, bear = sc > so, sc < so
    sig = np.zeros(len(c), dtype=int); pos = 0
    entries = np.zeros(len(c), dtype=int)
    for i in range(len(c)):
        if pos <= 0 and bull[i] and mom[i] > 50 and volc[i]:
            entries[i] = 1; pos = 1
        elif pos >= 0 and bear[i] and mom[i] < 50 and volc[i]:
            entries[i] = -1; pos = -1
        elif pos == 1 and bear[i]:
            pos = 0
        elif pos == -1 and bull[i]:
            pos = 0

    def make(i, s):
        if math.isnan(a[i]):
            return None
        return Trade(i, s, c[i], c[i] - s * 2 * a[i],
                     exit_sig=lambda j, s: (bear[j] if s > 0 else bull[j]))
    return simulate(d, entries, make)


def strat_ktm_ht(d, tf):
    c, h, l = d["c"], d["h"], d["l"]
    n = len(c)
    e34 = ema(c, 34); hlc3 = (h + l + c) / 3
    a2 = atr(d, 100) / 2
    amp = 2
    hma_ = sma(h, amp); lma_ = sma(l, amp)
    trend = np.zeros(n, dtype=int); nxt = 0
    maxlow = l[0]; minhigh = h[0]; up = 0.0; down = 0.0
    upa = np.zeros(n); dna = np.zeros(n); buy = np.zeros(n, dtype=bool); sell = np.zeros(n, dtype=bool)
    tr_ = 0
    for i in range(n):
        hp = h[max(0, i - amp + 1):i + 1].max(); lp = l[max(0, i - amp + 1):i + 1].min()
        prev_tr = trend[i - 1] if i else 0
        if nxt == 1:
            maxlow = max(lp, maxlow)
            if not math.isnan(hma_[i]) and hma_[i] < maxlow and c[i] < (l[i - 1] if i else l[i]):
                tr_ = 1; nxt = 0; minhigh = hp
        else:
            minhigh = min(hp, minhigh)
            if not math.isnan(lma_[i]) and lma_[i] > minhigh and c[i] > (h[i - 1] if i else h[i]):
                tr_ = 0; nxt = 1; maxlow = lp
        trend[i] = tr_
        prev_up = upa[i - 1] if i else 0.0; prev_dn = dna[i - 1] if i else 0.0
        if tr_ == 0:
            if i and prev_tr != 0:
                up = prev_dn; buy[i] = True
            else:
                up = max(maxlow, prev_up) if i else maxlow
            down = prev_dn
        else:
            if i and prev_tr != 1:
                down = prev_up; sell[i] = True
            else:
                down = min(minhigh, prev_dn) if i else minhigh
            up = prev_up
        upa[i], dna[i] = up, down
    sig = np.zeros(n, dtype=int)
    sig[buy & (hlc3 >= e34)] = 1
    sig[sell & (hlc3 < e34)] = -1
    sig[:200] = 0

    def make(i, s):
        if math.isnan(a2[i]):
            return None
        stp = upa[i] - a2[i] if s > 0 else dna[i] + a2[i]
        if (c[i] - stp) * s <= 0:
            return None
        return Trade(i, s, c[i], stp, trail=lambda j, s=s: (upa[j] - a2[j]) if (s > 0 and trend[j] == 0) else ((dna[j] + a2[j]) if (s < 0 and trend[j] == 1) else None),
                     exit_sig=lambda j, s: (trend[j] == 1) if s > 0 else (trend[j] == 0))
    return simulate(d, sig, make)


def strat_ktm_nwe(d, tf):
    c = d["c"]; n = len(c)
    w = np.exp(-(np.arange(500) ** 2) / (8.0 * 8.0 * 2)); den = w.sum()
    out = np.full(n, NA)
    for i in range(499, n):
        out[i] = (c[i - 499:i + 1][::-1] * w).sum() / den
    mae = sma(np.abs(c - out), 499) * 3.0
    upb, lob = out + mae, out - mae
    a = atr(d, 14)
    sig = np.zeros(n, dtype=int)
    for i in range(1, n):
        if math.isnan(lob[i]) or math.isnan(lob[i - 1]):
            continue
        if c[i] < lob[i] and c[i - 1] >= lob[i - 1]:
            sig[i] = 1
        elif c[i] > upb[i] and c[i - 1] <= upb[i - 1]:
            sig[i] = -1

    def make(i, s):
        stp = c[i] - s * 1.5 * a[i]
        tgt = out[i]
        if math.isnan(stp) or (tgt - c[i]) * s <= 0:
            return None
        return Trade(i, s, c[i], stp, tps=[(tgt, 1.0, None)], timeout=48)
    return simulate(d, sig, make)


def strat_prime_flow(d, tf):
    """Aegis Prime Flow (WaveTrend): tci 가 wt2 를 -50 아래에서 상향 돌파 = 매수, +50 위에서 하향 돌파 = 매도.
    원본에 청산 규칙이 없어 손절 1.5ATR · 반대 신호 청산 · 96봉 타임아웃으로 시험."""
    h, l, c = d["h"], d["l"], d["c"]
    ap = (h + l + c) / 3
    esa = ema(ap, 14); dd = ema(np.abs(ap - esa), 14)
    with np.errstate(divide="ignore", invalid="ignore"):
        ci = (ap - esa) / (0.015 * dd)
    tci = ema(ci, 3); wt2 = sma(tci, 4)
    a = atr(d, 14)
    sig = np.zeros(len(c), dtype=int)
    for i in range(1, len(c)):
        if np.isnan([tci[i], wt2[i], tci[i - 1], wt2[i - 1]]).any():
            continue
        if tci[i] > wt2[i] and tci[i - 1] <= wt2[i - 1] and tci[i] < -50:
            sig[i] = 1
        elif tci[i] < wt2[i] and tci[i - 1] >= wt2[i - 1] and tci[i] > 50:
            sig[i] = -1

    def make(i, s):
        if math.isnan(a[i]):
            return None
        return Trade(i, s, c[i], c[i] - s * 1.5 * a[i], timeout=96, exit_sig=lambda j, s: False)
    return simulate(d, sig, make)


def strat_hma_sentinel(d, tf, use_htf=False):
    """Aegis HMA Sentinel: 종가 > HMA15 + 직전 5봉 고점 돌파 + 거래량 1.5배 + 장대봉 + 종가 > HMA100 = 롱 (숏 반대).
    같은 방향 연속 신호 무시(lastSignal). 익절 2ATR, 손절 신호봉 저가 - 1.2ATR. use_htf=True 면 상위봉 HMA 방향 일치도 요구."""
    o, h, l, c, v = d["o"], d["h"], d["l"], d["c"], d["v"]
    n = len(c)
    hm = hma(c, 15); white = hma(c, 100)
    a = atr(d, 14)
    up = c > hm
    hh5 = np.roll(highest(h, 5), 1); ll5 = np.roll(lowest(l, 5), 1)
    volf = v > sma(v, 10) * 1.5
    body = np.abs(c - o); prevbody = np.roll(body, 1)
    candf = body > sma(prevbody, 10)
    if use_htf:
        htf = {"15m": 3600, "1h": 14400}[tf]
        hup = htf_series(d, SEC[tf], htf, lambda H: (H["c"] > hma(H["c"], 15)).astype(float))
    sig = np.zeros(n, dtype=int); last = 0
    for i in range(2, n):
        if np.isnan([hm[i], white[i], hh5[i], ll5[i], hh5[i - 1], ll5[i - 1], a[i]]).any():
            continue
        lo_ = up[i] and c[i] > hh5[i] and c[i - 1] <= hh5[i - 1] and volf[i] and candf[i] and c[i] > white[i]
        sh_ = (not up[i]) and c[i] < ll5[i] and c[i - 1] >= ll5[i - 1] and volf[i] and candf[i] and c[i] < white[i]
        if use_htf:
            lo_ = lo_ and hup[i] == 1
            sh_ = sh_ and hup[i] == 0
        if lo_ and last != 1:
            sig[i] = 1; last = 1
        elif sh_ and last != -1:
            sig[i] = -1; last = -1

    def make(i, s):
        stp = l[i] - 1.2 * a[i] if s > 0 else h[i] + 1.2 * a[i]
        return Trade(i, s, c[i], stp, tps=[(c[i] + s * 2.0 * a[i], 1.0, None)], exit_sig=lambda j, s: False)
    return simulate(d, sig, make)


STRATS = {
    "SMRT_CE": lambda d, tf: strat_smrt(d, tf, ""),
    "SMRT_CE_Z": lambda d, tf: strat_smrt(d, tf, "Z"),
    "SMRT_CE_ZB": lambda d, tf: strat_smrt(d, tf, "ZB"),
    "HUD_SQZ": strat_hud,
    "SATS": strat_sats,
    "QUANTUM": strat_quantum,
    "KTM_HT": strat_ktm_ht,
    "KTM_NWE": strat_ktm_nwe,
    "PRIME_FLOW": strat_prime_flow,
    "HMA_SENT": strat_hma_sentinel,
    "HMA_SENT_HTF": lambda d, tf: strat_hma_sentinel(d, tf, True),
}


def summ(rs):
    if not rs:
        return "  0건"
    rs = np.array(rs); g = rs[rs > 0].sum(); ls = -rs[rs < 0].sum()
    return f"{len(rs):4d}건 승률 {np.mean(rs > 0) * 100:3.0f}% 평균 {rs.mean():+.3f}R 합계 {rs.sum():+7.1f}R PF {g / ls if ls else 0:4.2f}"


def run(tf, only=None):
    data = {s: load(tf, s) for s in SYMS}
    data = {s: d for s, d in data.items() if d is not None and len(d["c"]) > 1200}
    t_all = np.concatenate([d["t"] for d in data.values()])
    cut = np.quantile(t_all, 0.7)
    print(f"[{tf}] 종목 {len(data)}개 · 기간 {time.strftime('%Y-%m-%d', time.gmtime(t_all.min()))} ~ {time.strftime('%Y-%m-%d', time.gmtime(t_all.max()))} · 70/30 기준 {time.strftime('%Y-%m-%d', time.gmtime(cut))}")
    results = {}
    for name, fn in STRATS.items():
        if only and name not in only:
            continue
        trs = []
        for s, d in data.items():
            try:
                trs += [(s,) + t for t in fn(d, tf)]
            except Exception as e:
                print("  !", name, s, type(e).__name__, e)
        a = [t[3] for t in trs if t[1] < cut]; b = [t[3] for t in trs if t[1] >= cut]
        lo = [t[3] for t in trs if t[2] > 0]; sh = [t[3] for t in trs if t[2] < 0]
        print(f"{name:11s} 전체 {summ(a + b)}\n{'':11s} 앞70 {summ(a)}\n{'':11s} 뒤30 {summ(b)}\n{'':11s} 롱   {summ(lo)}\n{'':11s} 숏   {summ(sh)}")
        results[name] = trs
    return results


if __name__ == "__main__":
    if sys.argv[1] == "fetch":
        fetch_all()
    else:
        run(sys.argv[2] if len(sys.argv) > 2 else "15m", sys.argv[3:] or None)
