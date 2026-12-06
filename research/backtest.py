"""ICT Sweep Pro (Pine v6) 파이썬 이식 백테스트.
Pine 로직을 봉 단위로 그대로 재현 + 수수료(테이커 0.05%/편도) 반영.
사용: python backtest.py 15m [옵션키=값 ...]
"""
import json, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bot  # noqa: E402

DATA = Path(__file__).parent / "data"
FEE = 0.0005  # 편도 테이커

DEFAULT = dict(pivLen=6, sweepWick=0.1, maxWait=6, onlyBos=False, dispMult=0.8, useTrend=True, trendLen=200,
               reqFvg=False, fvgMinAtr=0.25, useVol=False, volMult=1.2, maxRiskAtr=3.0, minGap=8,
               atrLen=14, slPad=0.3, tp1R=1.0, tp2R=2.5, beAfterTp1=True, nextOpen=False)


def rma(vals, n):
    out, prev = [], None
    for i, v in enumerate(vals):
        if v is None:
            out.append(None); continue
        if prev is None:
            if i + 1 >= n:
                seg = vals[i + 1 - n:i + 1]
                if all(x is not None for x in seg):
                    prev = sum(seg) / n
            out.append(prev); continue
        prev = (prev * (n - 1) + v) / n
        out.append(prev)
    return out


def ema(vals, n):
    out, prev, a = [], None, 2 / (n + 1)
    for i, v in enumerate(vals):
        if prev is None:
            prev = sum(vals[:i + 1]) / (i + 1) if i + 1 >= n else None
            if i + 1 == n:
                prev = sum(vals[:n]) / n
            out.append(prev if i + 1 >= n else None); continue
        prev = a * v + (1 - a) * prev
        out.append(prev)
    return out


def sma(vals, n):
    out, s = [], 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / n if i + 1 >= n else None)
    return out


def run(c, p, start_ts, filt=None):
    t = [x[0] for x in c]; o = [x[1] for x in c]; h = [x[2] for x in c]; l = [x[3] for x in c]
    cl = [x[4] for x in c]; v = [x[5] for x in c]
    n = len(c)
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - cl[i - 1]), abs(l[i] - cl[i - 1])) for i in range(1, n)]
    atrs = rma(tr, p["atrLen"]); emas = ema(cl, p["trendLen"]); vavg = sma(v, 20)
    L = p["pivLen"]
    swHi = swLo = None
    hiSwept = loSwept = hiBroken = loBroken = False
    bias = 0
    armL = armS = False; armLRef = armSRef = None; armLBar = armSBar = None
    lastBull = lastBear = None; lastSig = None
    pos = None; trades = []

    def close_trade(res_r, exit_px, i, reason):
        e = pos
        fee_r = FEE * e["entry"] / e["risk"]  # 진입 수수료
        if e["tp1"]:
            fee_r += 0.5 * FEE * e["t1"] / e["risk"] + 0.5 * FEE * exit_px / e["risk"]
        else:
            fee_r += FEE * exit_px / e["risk"]
        trades.append(dict(t=e["t"], dir=e["dir"], r=res_r - fee_r, gross=res_r, reason=reason, exit_t=t[i]))

    for i in range(n):
        atr = atrs[i]
        if atr is None or i < 2 * L + 2:
            continue
        # pivot (확정 시점 i, 값은 i-L)
        j = i - L
        win_h = h[j - L:j + L + 1]; win_l = l[j - L:j + L + 1]
        if h[j] == max(win_h) and win_h.index(h[j]) == L and all(h[j] > x for k, x in enumerate(win_h) if k != L):
            swHi, hiSwept, hiBroken = h[j], False, False
        if l[j] == min(win_l) and all(l[j] < x for k, x in enumerate(win_l) if k != L):
            swLo, loSwept, loBroken = l[j], False, False
        # 구조
        bosUp = swHi is not None and not hiBroken and cl[i] > swHi
        bosDn = swLo is not None and not loBroken and cl[i] < swLo
        if bosUp:
            hiBroken, bias = True, 1
        if bosDn:
            loBroken, bias = True, -1
        # 스윕
        pad = p["sweepWick"] * atr
        sweepLow = swLo is not None and not loSwept and not loBroken and l[i] < swLo - pad and cl[i] > swLo
        sweepHigh = swHi is not None and not hiSwept and not hiBroken and h[i] > swHi + pad and cl[i] < swHi
        if armL and cl[i] < armLRef: armL = False
        if armS and cl[i] > armSRef: armS = False
        if armL and i - armLBar > p["maxWait"]: armL = False
        if armS and i - armSBar > p["maxWait"]: armS = False
        if armL: armLRef = min(armLRef, l[i])
        if armS: armSRef = max(armSRef, h[i])
        if sweepLow:
            loSwept, armL, armLRef, armLBar = True, True, l[i], i
        if sweepHigh:
            hiSwept, armS, armSRef, armSBar = True, True, h[i], i
        # FVG
        if l[i] > h[i - 2] and (l[i] - h[i - 2]) > p["fvgMinAtr"] * atr: lastBull = i
        if h[i] < l[i - 2] and (l[i - 2] - h[i]) > p["fvgMinAtr"] * atr: lastBear = i
        body = abs(cl[i] - o[i])
        dispUp = cl[i] > o[i] and body >= p["dispMult"] * atr and cl[i] > h[i - 1]
        dispDn = cl[i] < o[i] and body >= p["dispMult"] * atr and cl[i] < l[i - 1]
        confL = bosUp if p["onlyBos"] else (bosUp or dispUp)
        confS = bosDn if p["onlyBos"] else (bosDn or dispDn)
        e_ = emas[i]
        trendL = not p["useTrend"] or (e_ is not None and cl[i] > e_)
        trendS = not p["useTrend"] or (e_ is not None and cl[i] < e_)
        volOk = not p["useVol"] or (vavg[i] is not None and v[i] > vavg[i] * p["volMult"])
        fvgL = not p["reqFvg"] or (lastBull is not None and armLBar is not None and lastBull >= armLBar)
        fvgS = not p["reqFvg"] or (lastBear is not None and armSBar is not None and lastBear >= armSBar)
        slL = min(armLRef if armLRef is not None else l[i], l[i]) - p["slPad"] * atr
        slS = max(armSRef if armSRef is not None else h[i], h[i]) + p["slPad"] * atr
        riskL, riskS = cl[i] - slL, slS - cl[i]
        riskOkL = 0 < riskL <= p["maxRiskAtr"] * atr
        riskOkS = 0 < riskS <= p["maxRiskAtr"] * atr
        gapOk = lastSig is None or i - lastSig >= p["minGap"]
        rawBuy = armL and confL and trendL and volOk and fvgL and riskOkL and gapOk
        rawSell = armS and confS and trendS and volOk and fvgS and riskOkS and gapOk
        if filt is not None:
            if rawBuy and not filt(t[i], 1, armLRef if armLRef is not None else l[i], atr):
                rawBuy = False
            if rawSell and not filt(t[i], -1, armSRef if armSRef is not None else h[i], atr):
                rawSell = False
        buy, sell = rawBuy and not rawSell, rawSell and not rawBuy

        # 포지션 관리 (Pine 과 동일, 같은 봉 동시 터치는 손실)
        if pos and i > pos["bar"]:
            d = pos["dir"]
            hitSL = l[i] <= pos["sl"] if d == 1 else h[i] >= pos["sl"]
            hitT1 = h[i] >= pos["t1"] if d == 1 else l[i] <= pos["t1"]
            hitT2 = h[i] >= pos["t2"] if d == 1 else l[i] <= pos["t2"]
            p1, p2 = p["tp1R"], p["tp2R"]
            if not pos["tp1"]:
                if hitSL:
                    close_trade(-1.0 * abs(pos["entry"] - pos["sl"]) / pos["risk"], pos["sl"], i, "SL"); pos = None
                elif hitT1:
                    pos["tp1"] = True
                    if p["beAfterTp1"]: pos["sl"] = pos["entry"]
                    if hitT2:
                        close_trade(0.5 * p1 + 0.5 * p2, pos["t2"], i, "TP2"); pos = None
            else:
                if hitSL:
                    close_trade(0.5 * p1 + (0.0 if p["beAfterTp1"] else -0.5), pos["sl"], i, "BE"); pos = None
                elif hitT2:
                    close_trade(0.5 * p1 + 0.5 * p2, pos["t2"], i, "TP2"); pos = None
        if (buy or sell) and pos:
            mR = (cl[i] - pos["entry"]) * pos["dir"] / pos["risk"]
            close_trade(0.5 * p["tp1R"] + 0.5 * mR if pos["tp1"] else mR, cl[i], i, "FLIP"); pos = None
        if buy or sell:
            lastSig = i
            d = 1 if buy else -1
            sl = slL if buy else slS
            entry = cl[i]
            if p["nextOpen"] and i + 1 < n:
                entry = o[i + 1]
            risk = (entry - sl) * d
            if buy: armL = False
            else: armS = False
            if risk > 0 and t[i] >= start_ts:
                pos = dict(dir=d, bar=i, entry=entry, sl=sl, risk=risk, t1=entry + d * risk * p["tp1R"],
                           t2=entry + d * risk * p["tp2R"], tp1=False, t=t[i])
    return trades


def summarize(name, trades):
    rs = [x["r"] for x in trades]
    if not rs:
        print(f"{name:34s} 0건"); return
    w = sum(r > 0 for r in rs)
    gp = sum(r for r in rs if r > 0); gl = -sum(r for r in rs if r < 0)
    print(f"{name:34s} {len(rs):4d}건 승률 {w / len(rs) * 100:4.0f}% 합계 {sum(rs):+7.1f}R 평균 {sum(rs) / len(rs):+.3f}R PF {gp / gl if gl else 0:.2f}")


def main():
    tf = sys.argv[1]
    p = dict(DEFAULT)
    for kv in sys.argv[2:]:
        k, val = kv.split("=")
        p[k] = type(DEFAULT[k])(val) if not isinstance(DEFAULT[k], bool) else val in ("1", "True", "true")
    start = int(datetime(2026, 11, 12, tzinfo=timezone.utc).timestamp())
    v6 = int(datetime(2026, 11, 30, 18, tzinfo=timezone.utc).timestamp())
    allt = []
    for f in sorted((DATA / tf).glob("*.json")):
        c = json.loads(f.read_text())
        if len(c) < 300:
            continue
        sym = f.stem
        for tr_ in run(c, p, start):
            tr_["sym"] = sym; tr_["cat"] = bot.get_asset_category(sym)
            allt.append(tr_)
    print(f"[{tf}] " + " ".join(f"{k}={v}" for k, v in p.items() if DEFAULT[k] != v))
    summarize("전체 (11/12~12/04)", allt)
    summarize(" v5 기간 (~11/30)", [x for x in allt if x["t"] < v6])
    summarize(" v6 기간 (11/30~)", [x for x in allt if x["t"] >= v6])
    for c_ in ("코인", "주식", "원자재"):
        summarize(f" {c_}", [x for x in allt if x["cat"] == c_])
    summarize(" 롱", [x for x in allt if x["dir"] == 1])
    summarize(" 숏", [x for x in allt if x["dir"] == -1])
    gross = sum(x["gross"] for x in allt)
    print(f" 수수료 전 합계 {gross:+.1f}R / 수수료 {gross - sum(x['r'] for x in allt):.1f}R")
    return allt


if __name__ == "__main__":
    main()
