"""오더블록 다중 시간대 전략 백테스트.
1) 1H/4H: 장악형(변위) 캔들 직전 캔들 = 오더블록, 변위로 생긴 빈칸(FVG)이 남아 있어야 유효
   - 존은 처음 다시 닿을 때 한 번만 사용, 몸통이 존 반대편으로 마감하면 폐기, 유효기간 7일
2) 5M: 가격이 큰 오더블록 안에 들어온 상태에서 직전 5분 스윙고점(저점)을 '몸통'으로 돌파(BOS)
3) BOS 를 만든 5분 오더블록(돌파 직전 마지막 반대색 캔들)이 큰 오더블록과 겹칠 때만 진입
4) 손절: 큰 오더블록 너머(+0.1 ATR), 목표: 고정 R (기본 3R) 또는 TP1 절반+본절+TP2
수수료 편도 0.05% 반영. 사용: python ob_backtest.py [키=값 ...]
"""
import json, sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).parent))
import bot  # noqa: E402
from backtest import rma, ema, summarize  # noqa: E402

DATA = Path(__file__).parent / "data"
FEE = 0.0005
DEFAULT = dict(htf="1h+4h", engulf="close_beyond", dispAtr=0.0, zoneDays=7.0, slPad=0.1, maxRiskAtr=3.0,
               mode="fixed", tpR=3.0, tp1R=1.0, tp2R=3.0, entry="bos_close", waitBars=12, maxHold=288,
               trend=False, requireFvg=True, minRiskPct=0.15)


def agg4h(c1):
    out = {}
    for x in c1:
        k = x[0] - x[0] % 14400
        if k not in out:
            out[k] = [k, x[1], x[2], x[3], x[4], x[5]]
        else:
            o = out[k]; o[2] = max(o[2], x[2]); o[3] = min(o[3], x[3]); o[4] = x[4]; o[5] += x[5]
    return [out[k] for k in sorted(out)]


def zones(c, sec, p):
    """(available_ts, dir, lo, hi, atr) 목록. 사용 가능 시점 = FVG 확인 봉(i+1) 마감."""
    o = [x[1] for x in c]; h = [x[2] for x in c]; l = [x[3] for x in c]; cl = [x[4] for x in c]
    tr = [h[0] - l[0]] + [max(h[i] - l[i], abs(h[i] - cl[i - 1]), abs(l[i] - cl[i - 1])) for i in range(1, len(c))]
    atr = rma(tr, 14)
    out = []
    for i in range(1, len(c) - 1):
        a = atr[i]
        if a is None:
            continue
        body = abs(cl[i] - o[i])
        # 강세: i-1 음봉, i 양봉이 i-1 을 덮음 (종가가 i-1 고가 위)
        if cl[i - 1] < o[i - 1] and cl[i] > o[i] and body >= p["dispAtr"] * a:
            eng = cl[i] > h[i - 1] if p["engulf"] == "close_beyond" else (cl[i] > o[i - 1] and o[i] <= cl[i - 1])
            fvg = l[i + 1] > h[i - 1]
            if eng and (fvg or not p["requireFvg"]):
                out.append((c[i + 1][0] + sec, 1, l[i - 1], h[i - 1], a))
        if cl[i - 1] > o[i - 1] and cl[i] < o[i] and body >= p["dispAtr"] * a:
            eng = cl[i] < l[i - 1] if p["engulf"] == "close_beyond" else (cl[i] < o[i - 1] and o[i] >= cl[i - 1])
            fvg = h[i + 1] < l[i - 1]
            if eng and (fvg or not p["requireFvg"]):
                out.append((c[i + 1][0] + sec, -1, l[i - 1], h[i - 1], a))
    return out


def run(c5, zs, p, start_ts, ema1h):
    t = [x[0] for x in c5]; o = [x[1] for x in c5]; h = [x[2] for x in c5]; l = [x[3] for x in c5]
    cl = [x[4] for x in c5]
    n = len(c5)
    zs = sorted(zs)
    zi = 0
    active = []   # dict(dir, lo, hi, atr, until, touched)
    swH = swL = None  # 5분 스윙 (3봉 프랙탈)
    swHbar = swLbar = None
    pos = None; trades = []
    zone_days = p["zoneDays"] * 86400

    def fee_r(e, exits):
        return FEE * e["entry"] / e["risk"] + sum(w * FEE * px / e["risk"] for w, px in exits)

    for i in range(2, n):
        close_ts = t[i] + 300
        while zi < len(zs) and zs[zi][0] <= close_ts:
            a_ts, d, lo, hi, a = zs[zi]
            active.append(dict(dir=d, lo=lo, hi=hi, atr=a, until=a_ts + zone_days, touched=False, used=False))
            zi += 1
        # 3봉 프랙탈 확정 (i-1 이 가운데)
        if h[i - 1] > h[i - 2] and h[i - 1] > h[i]:
            swH, swHbar = h[i - 1], i - 1
        if l[i - 1] < l[i - 2] and l[i - 1] < l[i]:
            swL, swLbar = l[i - 1], i - 1

        # 포지션 관리
        if pos:
            d = pos["dir"]
            hitSL = l[i] <= pos["sl"] if d == 1 else h[i] >= pos["sl"]
            if p["mode"] == "fixed":
                hitTP = h[i] >= pos["tp"] if d == 1 else l[i] <= pos["tp"]
                if hitSL:
                    r = (pos["sl"] - pos["entry"]) * d / pos["risk"]
                    trades.append(dict(t=pos["t"], dir=d, gross=r, r=r - fee_r(pos, [(1, pos["sl"])]))); pos = None
                elif hitTP:
                    r = p["tpR"]
                    trades.append(dict(t=pos["t"], dir=d, gross=r, r=r - fee_r(pos, [(1, pos["tp"])]))); pos = None
                elif i - pos["bar"] >= p["maxHold"]:
                    r = (cl[i] - pos["entry"]) * d / pos["risk"]
                    trades.append(dict(t=pos["t"], dir=d, gross=r, r=r - fee_r(pos, [(1, cl[i])]))); pos = None
            else:
                t1 = pos["entry"] + d * pos["risk"] * p["tp1R"]; t2 = pos["entry"] + d * pos["risk"] * p["tp2R"]
                hit1 = h[i] >= t1 if d == 1 else l[i] <= t1
                hit2 = h[i] >= t2 if d == 1 else l[i] <= t2
                if not pos["tp1"]:
                    if hitSL:
                        r = (pos["sl"] - pos["entry"]) * d / pos["risk"]
                        trades.append(dict(t=pos["t"], dir=d, gross=r, r=r - fee_r(pos, [(1, pos["sl"])]))); pos = None
                    elif hit1:
                        pos["tp1"] = True; pos["sl"] = pos["entry"]
                        if hit2:
                            r = 0.5 * p["tp1R"] + 0.5 * p["tp2R"]
                            trades.append(dict(t=pos["t"], dir=d, gross=r, r=r - fee_r(pos, [(.5, t1), (.5, t2)]))); pos = None
                else:
                    if hitSL or hit2 or i - pos["bar"] >= p["maxHold"]:
                        px = pos["sl"] if hitSL else t2 if hit2 else cl[i]
                        r = 0.5 * p["tp1R"] + 0.5 * (px - pos["entry"]) * d / pos["risk"]
                        trades.append(dict(t=pos["t"], dir=d, gross=r, r=r - fee_r(pos, [(.5, t1), (.5, px)]))); pos = None

        # 존 상태 갱신
        keep = []
        for z in active:
            if close_ts > z["until"] or z["used"]:
                continue
            if z["dir"] == 1 and cl[i] < z["lo"]:   # 몸통이 존 아래 마감 → 폐기
                continue
            if z["dir"] == -1 and cl[i] > z["hi"]:
                continue
            if l[i] <= z["hi"] and h[i] >= z["lo"]:
                if not z["touched"]:
                    z["touched"], z["touch_bar"] = True, i
            keep.append(z)
        active = keep
        if pos or t[i] < start_ts:
            continue

        # 5분 몸통 BOS
        for z in active:
            if not z["touched"] or i - z["touch_bar"] > p["waitBars"] * 12:
                continue
            d = z["dir"]
            if d == 1:
                if swH is None or swHbar < z["touch_bar"] - 6 or not (cl[i] > swH and o[i] < cl[i]):
                    continue
                # 5분 오더블록: BOS 직전 구간의 마지막 음봉
                k = next((k for k in range(i - 1, max(i - 30, 0), -1) if cl[k] < o[k]), None)
            else:
                if swL is None or swLbar < z["touch_bar"] - 6 or not (cl[i] < swL and o[i] > cl[i]):
                    continue
                k = next((k for k in range(i - 1, max(i - 30, 0), -1) if cl[k] > o[k]), None)
            if k is None:
                continue
            if not (l[k] <= z["hi"] and h[k] >= z["lo"]):   # 5분 OB × 큰 OB 겹침
                continue
            if p["trend"] and ema1h is not None:
                e_ = ema1h(t[i])
                if e_ is None or (d == 1 and cl[i] < e_) or (d == -1 and cl[i] > e_):
                    continue
            sl = z["lo"] - p["slPad"] * z["atr"] if d == 1 else z["hi"] + p["slPad"] * z["atr"]
            entry = cl[i]
            risk = (entry - sl) * d
            if risk <= 0 or risk > p["maxRiskAtr"] * z["atr"] or risk / entry * 100 < p["minRiskPct"]:
                z["used"] = True
                continue
            pos = dict(dir=d, entry=entry, sl=sl, risk=risk, tp=entry + d * risk * p["tpR"], bar=i, t=t[i], tp1=False)
            z["used"] = True
            break
    return trades


def main():
    p = dict(DEFAULT)
    for kv in sys.argv[1:]:
        k, v = kv.split("=")
        dv = DEFAULT[k]
        p[k] = (v in ("1", "True", "true")) if isinstance(dv, bool) else type(dv)(v)
    start = int(datetime(2026, 11, 12, tzinfo=timezone.utc).timestamp())
    v6 = int(datetime(2026, 11, 30, 18, tzinfo=timezone.utc).timestamp())
    allt = []
    for f in sorted((DATA / "5m").glob("*.json")):
        sym = f.stem
        f1 = DATA / "1h" / f.name
        if not f1.exists():
            continue
        c5 = json.loads(f.read_text()); c1 = json.loads(f1.read_text())
        if len(c5) < 500 or len(c1) < 100:
            continue
        zs = []
        if "1h" in p["htf"]:
            zs += zones(c1, 3600, p)
        if "4h" in p["htf"]:
            zs += zones(agg4h(c1), 14400, p)
        ema1h = None
        if p["trend"]:
            e = ema([x[4] for x in c1], 200); ts = [x[0] + 3600 for x in c1]
            import bisect
            ema1h = lambda tt, e=e, ts=ts: (e[bisect.bisect_right(ts, tt) - 1] if bisect.bisect_right(ts, tt) else None)  # noqa: E731
        for tr in run(c5, zs, p, start, ema1h):
            tr["sym"] = sym; tr["cat"] = bot.get_asset_category(sym)
            allt.append(tr)
    print("[OB] " + " ".join(f"{k}={v}" for k, v in p.items() if DEFAULT[k] != v))
    summarize("전체 (11/12~12/04)", allt)
    summarize(" v5 기간 (~11/30)", [x for x in allt if x["t"] < v6])
    summarize(" v6 기간 (11/30~)", [x for x in allt if x["t"] >= v6])
    for c_ in ("코인", "주식", "원자재"):
        summarize(f" {c_}", [x for x in allt if x["cat"] == c_])
    summarize(" 롱", [x for x in allt if x["dir"] == 1])
    summarize(" 숏", [x for x in allt if x["dir"] == -1])
    summarize(" BTC_USDT", [x for x in allt if x["sym"] == "BTC_USDT"])
    gross = sum(x["gross"] for x in allt)
    print(f" 수수료 전 합계 {gross:+.1f}R / 수수료 {gross - sum(x['r'] for x in allt):.1f}R")
    return allt


if __name__ == "__main__":
    main()
