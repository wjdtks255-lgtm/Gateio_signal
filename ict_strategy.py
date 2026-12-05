"""ICT 스윕 통합 전략 (기록 전용 모드에서 사용하는 순수 계산 로직).

신호 (1시간봉, 봉 마감 기준):
  1) 직전 스윙 저점(고점)을 꼬리로 0.1 ATR 이상 뚫고 다시 위(아래)로 마감 = 유동성 스윕
  2) 스윕 후 6봉 안에 구조 돌파(BOS) 또는 변위 캔들(몸통 0.8 ATR↑) 로 확인
  3) 필터: EMA200 위 롱 / 아래 숏 · 거래량 20봉 평균 1.2배↑ · 손절폭 3 ATR 이내 · 신호 간 8봉
  4) A급: 스윕 꼬리가 아직 살아있는 4시간봉 오더블록(빈칸 남은) 근처(1 ATR 이내)
관리: 손절 = 스윕 꼬리 너머 0.3 ATR, TP1 1R 에서 절반 익절 + 본절, TP2 2.5R 나머지 익절.
      같은 봉에서 손절·익절 동시 터치는 손절로 계산 (보수적). 수수료 편도 0.05% 반영.
TradingView 'ICT Sweep Pro' 지표 로직을 그대로 옮긴 것이며 백테스트(11/12~12/04, 152종목)와 같은 계산.
"""
from typing import Any, Dict, List, Optional

FEE = 0.0005
P = dict(pivLen=6, sweepWick=0.1, maxWait=6, dispMult=0.8, trendLen=200, volMult=1.2, maxRiskAtr=3.0,
         minGap=8, atrLen=14, slPad=0.3, tp1R=1.0, tp2R=2.5, zonePadAtr=1.0, zoneDays=7)
Candle = List[float]  # [t, o, h, l, c, v]


def _rma(vals: List[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    prev = None
    for i, v in enumerate(vals):
        if prev is None:
            if i + 1 >= n:
                prev = sum(vals[i + 1 - n:i + 1]) / n
            out.append(prev)
            continue
        prev = (prev * (n - 1) + v) / n
        out.append(prev)
    return out


def _ema(vals: List[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    prev = None
    a = 2 / (n + 1)
    for i, v in enumerate(vals):
        if prev is None:
            if i + 1 == n:
                prev = sum(vals[:n]) / n
            out.append(prev)
            continue
        prev = a * v + (1 - a) * prev
        out.append(prev)
    return out


def _sma(vals: List[float], n: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / n if i + 1 >= n else None)
    return out


def _atr(c: List[Candle], n: int) -> List[Optional[float]]:
    tr = [c[0][2] - c[0][3]] + [max(c[i][2] - c[i][3], abs(c[i][2] - c[i - 1][4]), abs(c[i][3] - c[i - 1][4]))
                                for i in range(1, len(c))]
    return _rma(tr, n)


def zones_4h(c1: List[Candle]) -> List[Dict[str, Any]]:
    """1시간봉으로 4시간봉을 만들어, 빈칸(FVG)이 남은 오더블록 목록을 계산.
    각 존: dir, lo, hi, avail(사용 가능 시각), end(소멸 시각: 1H 종가가 존 반대편 마감 또는 7일)."""
    agg: Dict[int, Candle] = {}
    for x in c1:
        k = int(x[0]) - int(x[0]) % 14400
        if k not in agg:
            agg[k] = [k, x[1], x[2], x[3], x[4], x[5]]
        else:
            g = agg[k]
            g[2] = max(g[2], x[2]); g[3] = min(g[3], x[3]); g[4] = x[4]; g[5] += x[5]
    c = [agg[k] for k in sorted(agg)]
    out = []
    for i in range(1, len(c) - 1):
        po, ph, pl, pc = c[i - 1][1:5]
        o, cl = c[i][1], c[i][4]
        if pc < po and cl > o and cl > ph and c[i + 1][3] > ph:
            out.append({"dir": 1, "lo": pl, "hi": ph, "avail": c[i + 1][0] + 14400})
        if pc > po and cl < o and cl < pl and c[i + 1][2] < pl:
            out.append({"dir": -1, "lo": pl, "hi": ph, "avail": c[i + 1][0] + 14400})
    for z in out:
        z["end"] = z["avail"] + P["zoneDays"] * 86400
        for x in c1:
            close_ts = x[0] + 3600
            if close_ts < z["avail"]:
                continue
            if close_ts >= z["end"]:
                break
            if (z["dir"] == 1 and x[4] < z["lo"]) or (z["dir"] == -1 and x[4] > z["hi"]):
                z["end"] = close_ts
                break
    return out


def signals(c: List[Candle]) -> List[Dict[str, Any]]:
    """완성된 1시간봉 목록(오래된 → 최신)에서 신호를 모두 계산. 각 신호는 봉 마감 시점 기준."""
    n = len(c)
    if n < P["trendLen"] + 10:
        return []
    o = [x[1] for x in c]; h = [x[2] for x in c]; l = [x[3] for x in c]
    cl = [x[4] for x in c]; v = [x[5] for x in c]
    atrs = _atr(c, P["atrLen"]); emas = _ema(cl, P["trendLen"]); vavg = _sma(v, 20)
    zs = zones_4h(c)
    L = P["pivLen"]
    swHi = swLo = None
    hiSwept = loSwept = hiBroken = loBroken = False
    armL = armS = False
    armLRef = armSRef = None
    armLBar = armSBar = 0
    lastSig: Optional[int] = None
    out = []
    for i in range(2 * L + 2, n):
        atr = atrs[i]
        if atr is None:
            continue
        j = i - L
        wh = h[j - L:j + L + 1]; wl = l[j - L:j + L + 1]
        if all(h[j] > x for k, x in enumerate(wh) if k != L):
            swHi, hiSwept, hiBroken = h[j], False, False
        if all(l[j] < x for k, x in enumerate(wl) if k != L):
            swLo, loSwept, loBroken = l[j], False, False
        bosUp = swHi is not None and not hiBroken and cl[i] > swHi
        bosDn = swLo is not None and not loBroken and cl[i] < swLo
        if bosUp:
            hiBroken = True
        if bosDn:
            loBroken = True
        pad = P["sweepWick"] * atr
        sweepLow = swLo is not None and not loSwept and not loBroken and l[i] < swLo - pad and cl[i] > swLo
        sweepHigh = swHi is not None and not hiSwept and not hiBroken and h[i] > swHi + pad and cl[i] < swHi
        if armL and cl[i] < armLRef:
            armL = False
        if armS and cl[i] > armSRef:
            armS = False
        if armL and i - armLBar > P["maxWait"]:
            armL = False
        if armS and i - armSBar > P["maxWait"]:
            armS = False
        if armL:
            armLRef = min(armLRef, l[i])
        if armS:
            armSRef = max(armSRef, h[i])
        if sweepLow:
            loSwept, armL, armLRef, armLBar = True, True, l[i], i
        if sweepHigh:
            hiSwept, armS, armSRef, armSBar = True, True, h[i], i
        body = abs(cl[i] - o[i])
        dispUp = cl[i] > o[i] and body >= P["dispMult"] * atr and cl[i] > h[i - 1]
        dispDn = cl[i] < o[i] and body >= P["dispMult"] * atr and cl[i] < l[i - 1]
        e = emas[i]
        volOk = vavg[i] is not None and v[i] > vavg[i] * P["volMult"]
        slL = min(armLRef if armLRef is not None else l[i], l[i]) - P["slPad"] * atr
        slS = max(armSRef if armSRef is not None else h[i], h[i]) + P["slPad"] * atr
        riskL, riskS = cl[i] - slL, slS - cl[i]
        gapOk = lastSig is None or i - lastSig >= P["minGap"]
        rawBuy = (armL and (bosUp or dispUp) and e is not None and cl[i] > e and volOk
                  and 0 < riskL <= P["maxRiskAtr"] * atr and gapOk)
        rawSell = (armS and (bosDn or dispDn) and e is not None and cl[i] < e and volOk
                   and 0 < riskS <= P["maxRiskAtr"] * atr and gapOk)
        if rawBuy == rawSell:
            continue
        d = 1 if rawBuy else -1
        lastSig = i
        ref = armLRef if d == 1 else armSRef
        if d == 1:
            armL = False
        else:
            armS = False
        entry, sl = cl[i], (slL if d == 1 else slS)
        risk = (entry - sl) * d
        close_ts = int(c[i][0]) + 3600
        m = P["zonePadAtr"] * atr
        grade_a = any(z["dir"] == d and z["avail"] <= close_ts < z["end"] and z["lo"] - m <= ref <= z["hi"] + m
                      for z in zs)
        out.append({"t": int(c[i][0]), "close_ts": close_ts, "dir": d, "entry": entry, "sl": sl, "risk": risk,
                    "tp1": entry + d * risk * P["tp1R"], "tp2": entry + d * risk * P["tp2R"],
                    "grade": "A" if grade_a else "B", "atr": atr})
    return out


def _fee_r(tr: Dict[str, Any], exits) -> float:
    return FEE * tr["entry"] / tr["risk"] + sum(w * FEE * px / tr["risk"] for w, px in exits)


def step(tr: Dict[str, Any], bar: Candle) -> Optional[Dict[str, Any]]:
    """열린 가상 거래에 완성된 1시간봉 하나를 적용. 종료되면 결과 dict, 아니면 None."""
    d = tr["dir"]
    h, l = bar[2], bar[3]
    hitSL = l <= tr["stop"] if d == 1 else h >= tr["stop"]
    hit1 = h >= tr["tp1"] if d == 1 else l <= tr["tp1"]
    hit2 = h >= tr["tp2"] if d == 1 else l <= tr["tp2"]
    p1, p2 = P["tp1R"], P["tp2R"]
    if not tr["tp1_hit"]:
        if hitSL:
            return {"reason": "SL", "gross": -1.0, "net": -1.0 - _fee_r(tr, [(1, tr["stop"])]), "exit": tr["stop"]}
        if hit1:
            tr["tp1_hit"] = True
            tr["stop"] = tr["entry"]
            if hit2:
                g = 0.5 * p1 + 0.5 * p2
                return {"reason": "TP2", "gross": g, "net": g - _fee_r(tr, [(.5, tr["tp1"]), (.5, tr["tp2"])]),
                        "exit": tr["tp2"]}
        return None
    if hitSL:
        g = 0.5 * p1
        return {"reason": "BE", "gross": g, "net": g - _fee_r(tr, [(.5, tr["tp1"]), (.5, tr["stop"])]),
                "exit": tr["stop"]}
    if hit2:
        g = 0.5 * p1 + 0.5 * p2
        return {"reason": "TP2", "gross": g, "net": g - _fee_r(tr, [(.5, tr["tp1"]), (.5, tr["tp2"])]),
                "exit": tr["tp2"]}
    return None


def flip(tr: Dict[str, Any], price: float) -> Dict[str, Any]:
    """같은 종목에 새 신호가 나오면 기존 가상 거래를 그 봉 종가로 정리 (원본 지표와 동일)."""
    m = (price - tr["entry"]) * tr["dir"] / tr["risk"]
    if tr["tp1_hit"]:
        g = 0.5 * P["tp1R"] + 0.5 * m
        net = g - _fee_r(tr, [(.5, tr["tp1"]), (.5, price)])
    else:
        g = m
        net = g - _fee_r(tr, [(1, price)])
    return {"reason": "FLIP", "gross": g, "net": net, "exit": price}
