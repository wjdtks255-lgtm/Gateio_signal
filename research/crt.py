"""CRT + TBS 백테스트.
CRT: 큰 시간대 캔들 A 의 고가/저가 = 범위. 다음 캔들 B 가 한쪽 끝을 꼬리로 뚫고 몸통은 범위 안에서 마감 (스윕).
TBS(모델#1): B 마감 후 다음 큰 캔들 기간 동안, 작은 시간대에서 직전 봉 몸통을 반대로 깨는 몸통 마감 → 진입.
손절: 스윕 꼬리 너머 (+pad × 큰봉 ATR). 목표: 범위 반대편 끝 (100%). 손익비 minRR 미만이면 패스.
시간 손절: 진입 후 큰 캔들 hold 개가 지나면 종가 청산. 수수료 편도 0.05%.
사용: python crt.py ltf=1h htf=86400 [키=값]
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
DEFAULT = dict(ltf="1h", htf=86400, pad=0.1, minRR=1.5, hold=2, trend=False, partial=False, maxRange=0.0)
LTF_SEC = {"5m": 300, "15m": 900, "1h": 3600}


def agg(c, sec):
    out = {}
    for x in c:
        k = x[0] - x[0] % sec
        if k not in out:
            out[k] = [k, x[1], x[2], x[3], x[4], x[5]]
        else:
            g = out[k]; g[2] = max(g[2], x[2]); g[3] = min(g[3], x[3]); g[4] = x[4]; g[5] += x[5]
    return [out[k] for k in sorted(out)]


def run(c, p, start):
    sec = p["htf"]; ls = LTF_SEC[p["ltf"]]
    H = agg(c, sec)
    # 마지막 큰봉은 미완성일 수 있으니 제외
    H = [x for x in H if x[0] + sec <= c[-1][0] + ls]
    tr = [H[0][2] - H[0][3]] + [max(H[i][2] - H[i][3], abs(H[i][2] - H[i - 1][4]), abs(H[i][3] - H[i - 1][4])) for i in range(1, len(H))]
    atr = rma(tr, 14)
    ema_h = ema([x[4] for x in H], 50)
    idx = {x[0]: i for i, x in enumerate(c)}
    trades = []
    busy_until = 0
    for k in range(1, len(H) - 1):
        a, b = H[k - 1], H[k]
        if atr[k] is None or b[0] + sec < start:
            continue
        hi, lo = a[2], a[3]
        bo, bc = b[1], b[4]
        setups = []
        if b[2] > hi and lo < bc < hi and lo < bo < hi:      # 고점 스윕 → 숏
            setups.append((-1, b[2] + p["pad"] * atr[k], lo))
        if b[3] < lo and lo < bc < hi and lo < bo < hi:      # 저점 스윕 → 롱
            setups.append((1, b[3] - p["pad"] * atr[k], hi))
        if len(setups) != 1:
            continue
        d, sl, tp = setups[0]
        if p["trend"] and ema_h[k] is not None and ((d == 1 and bc < ema_h[k]) or (d == -1 and bc > ema_h[k])):
            continue
        # 다음 큰봉 기간에 작은 시간대 TBS 확인
        t0 = b[0] + sec
        i = idx.get(t0)
        if i is None or t0 < busy_until:
            continue
        entry_i = None
        while i < len(c) and c[i][0] < t0 + sec:
            prev = c[i - 1]
            body_lo, body_hi = min(prev[1], prev[4]), max(prev[1], prev[4])
            x = c[i]
            if (d == -1 and x[4] < body_lo and x[4] < x[1]) or (d == 1 and x[4] > body_hi and x[4] > x[1]):
                entry_i = i
                break
            # 진입 전에 손절선/목표를 먼저 터치하면 셋업 무효
            if (d == -1 and (x[2] >= sl or x[3] <= tp)) or (d == 1 and (x[3] <= sl or x[2] >= tp)):
                break
            i += 1
        if entry_i is None:
            continue
        e = c[entry_i][4]
        risk = (e - sl) * d
        reward = (tp - e) * d
        if risk <= 0 or reward / risk < p["minRR"]:
            continue
        rr = reward / risk
        end = c[entry_i][0] + p["hold"] * sec
        res = None
        tp1 = e + d * risk * 1.0
        half = False
        stop = sl
        for j in range(entry_i + 1, len(c)):
            x = c[j]
            hitSL = x[3] <= stop if d == 1 else x[2] >= stop
            hitTP = x[2] >= tp if d == 1 else x[3] <= tp
            hit1 = x[2] >= tp1 if d == 1 else x[3] <= tp1
            if p["partial"] and not half:
                if hitSL:
                    res = (-1.0, stop, [(1, stop)]); break
                if hit1:
                    half, stop = True, e
                    if hitTP:
                        res = (0.5 + 0.5 * rr, tp, [(.5, tp1), (.5, tp)]); break
                    continue
            elif p["partial"] and half:
                if hitSL:
                    res = (0.5, stop, [(.5, tp1), (.5, stop)]); break
                if hitTP:
                    res = (0.5 + 0.5 * rr, tp, [(.5, tp1), (.5, tp)]); break
            else:
                if hitSL:
                    res = ((stop - e) * d / risk, stop, [(1, stop)]); break
                if hitTP:
                    res = (rr, tp, [(1, tp)]); break
            if x[0] + LTF_SEC[p["ltf"]] >= end:
                m = (x[4] - e) * d / risk
                g = 0.5 + 0.5 * m if (p["partial"] and half) else m
                ex = [(.5, tp1), (.5, x[4])] if (p["partial"] and half) else [(1, x[4])]
                res = (g, x[4], ex); break
        if res is None:
            continue
        g, px, ex = res
        fee = FEE * e / risk + sum(w * FEE * q / risk for w, q in ex)
        trades.append(dict(t=c[entry_i][0], dir=d, gross=g, r=g - fee, rr=rr))
        busy_until = c[j][0]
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
    for f in sorted((DATA / p["ltf"]).glob("*.json")):
        c = json.loads(f.read_text())
        if len(c) < 200:
            continue
        for tr in run(c, p, start):
            tr["sym"] = f.stem; tr["cat"] = bot.get_asset_category(f.stem)
            allt.append(tr)
    print("[CRT+TBS] " + " ".join(f"{k}={v}" for k, v in p.items()))
    summarize("전체 (11/12~12/04)", allt)
    summarize(" v5 기간 (~11/30)", [x for x in allt if x["t"] < v6])
    summarize(" v6 기간 (11/30~)", [x for x in allt if x["t"] >= v6])
    summarize(" 롱", [x for x in allt if x["dir"] == 1])
    summarize(" 숏", [x for x in allt if x["dir"] == -1])
    if allt:
        print(f" 평균 목표 손익비 {sum(x['rr'] for x in allt) / len(allt):.2f} · 수수료 {sum(x['gross'] - x['r'] for x in allt):.1f}R")


if __name__ == "__main__":
    main()
