"""청산 방식 비교 — 실제 시그널(v5+) 진입을 5분봉으로 처음부터 다시 돌려 청산 규칙만 바꿔 본다.

진입가·손절폭(1.2ATR)은 그대로 (위험 증가 없음). 바꾸는 것: TP1 위치/비율, TP1 후 추적 방식, TP2 잠금.
기준(base)은 현재 봇과 같은 규칙: TP1 1.25R 50% → 본절+0.15ATR → 15M EMA21 추적, TP2 +1.5ATR 잠금, TP3 4.17R,
18h 후 +0.5% 이상이면 정리, 24h 시간 청산. 같은 봉 안에서는 손절 먼저(보수적).
사용(저장소 루트에서): python /home/user/rlog/research/exit_replay.py [auto] [since=2026-12-09]
"""
import json, sys, time
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import bot  # noqa: E402

CACHE = Path(__file__).parent / "data" / "exit_5m"
CACHE.mkdir(parents=True, exist_ok=True)
PRE = 8 * 3600          # EMA21(15m) 계산용 진입 전 구간
POST = 25 * 3600


def risk_of(r):
    entry, exitp = float(r["entry_price"]), float(r["exit_price"])
    if r["exit_reason"] == "SL" and exitp != entry:
        return abs(entry - exitp)
    fee_r = float(r["gross_r"]) - float(r["net_r"])
    return bot.FEE_ROUNDTRIP * entry / fee_r if fee_r > 0.005 else None


def candles(sym, t0, t1):
    f = CACHE / f"{sym}_{t0}.json"
    if f.exists():
        return json.loads(f.read_text())
    out, cur = [], t0
    while cur < t1:
        end = min(cur + 5 * 60 * 1900, t1)
        raw = bot.api_get("/candlesticks", {"contract": sym, "interval": "5m", "from": cur, "to": end})
        out += bot.parse_candles(raw)
        cur = end + 300
        time.sleep(0.12)
    out = sorted({c["t"]: c for c in out}.values(), key=lambda c: c["t"])
    f.write_text(json.dumps(out))
    return out


def ema_series_15m(cs):
    """5분봉 → 15분봉 종가 EMA21. 반환: {15분봉 마감 시각: ema} (마감 이후 봉에서 사용)."""
    buckets = {}
    for c in cs:
        buckets.setdefault(c["t"] // 900 * 900, []).append(c)
    out, e, k, n = {}, None, 2 / 22, 0
    for t in sorted(buckets):
        if len(buckets[t]) < 3:
            continue
        close = buckets[t][-1]["c"]
        n += 1
        e = close if e is None else e + k * (close - e)
        if n >= 21:
            out[t + 900] = e
    return out


V = dict(tp1=1.25, pct=0.5, lock=0.15, trail="ema21", tp2=2.5, tp2lock=1.5, tp3=4.17, chand=None)


def sim(entry, sign, risk, cs, ema, v, t_entry):
    atr = risk / bot.ATR_SL
    R = lambda p: (p - entry) * sign / risk
    stop = entry - sign * risk
    tp1 = entry + sign * v["tp1"] * risk
    tp2 = entry + sign * v["tp2"] * risk
    tp3 = entry + sign * v["tp3"] * risk
    hit1 = hit2 = False
    best = entry
    cur_ema = None
    fee = bot.FEE_ROUNDTRIP * entry / risk

    def done(px):
        g = (v["pct"] * v["tp1"] + (1 - v["pct"]) * R(px)) if hit1 else R(px)
        return g - fee

    for c in cs:
        if c["t"] < t_entry:
            continue
        if c["t"] in ema:
            cur_ema = ema[c["t"]]
        elif c["t"] // 900 * 900 in ema:
            cur_ema = ema[c["t"] // 900 * 900]
        hi, lo = c["h"], c["l"]
        fav, adv = (hi, lo) if sign > 0 else (lo, hi)
        if not hit1:
            if (adv - stop) * sign <= 0:
                return done(stop)
            if (fav - tp3) * sign >= 0:
                return done(tp3)
            if (fav - tp1) * sign >= 0:
                hit1 = True
                stop = entry + sign * v["lock"] * atr if v["lock"] is not None else stop
                if v["pct"] >= 1.0:
                    return v["tp1"] - fee
        else:
            if v["trail"] == "ema21" and cur_ema is not None and (cur_ema - stop) * sign > 0:
                stop = cur_ema
            if v["chand"] and (best - entry) * sign > 0:
                cs_stop = best - sign * v["chand"] * atr
                if (cs_stop - stop) * sign > 0:
                    stop = cs_stop
            if (adv - stop) * sign <= 0:
                return done(stop)
            if (fav - tp3) * sign >= 0:
                return done(tp3)
            if not hit2 and (fav - tp2) * sign >= 0:
                hit2 = True
                ns = entry + sign * v["tp2lock"] * atr
                if (ns - stop) * sign > 0:
                    stop = ns
        if (fav - best) * sign > 0:
            best = fav
        held = c["t"] + 300 - t_entry
        if held >= 18 * 3600 and (c["c"] - entry) * sign / entry * 100 >= 0.5:
            return done(c["c"])
        if held >= 24 * 3600:
            return done(c["c"])
    return None


VARIANTS = {
    "현행": {},
    "TP1 1.0R": dict(tp1=1.0),
    "TP1 1.5R": dict(tp1=1.5),
    "TP1 2.0R": dict(tp1=2.0),
    "TP1 비율 30%": dict(pct=0.3),
    "TP1 비율 70%": dict(pct=0.7),
    "TP1 전량": dict(pct=1.0),
    "TP1 1.5R 전량": dict(tp1=1.5, pct=1.0),
    "TP1 후 본절만(추적X)": dict(trail="none"),
    "추적 2ATR 샹들리에": dict(trail="none", chand=2.0),
    "추적 1.5ATR 샹들리에": dict(trail="none", chand=1.5),
    "추적 EMA21+2ATR": dict(chand=2.0),
    "TP2 잠금 없음": dict(tp2lock=0.15),
    "TP3 6R": dict(tp3=6.0),
    "TP3 3R": dict(tp3=3.0),
    "TP1 1.75R": dict(tp1=1.75),
    "TP1 2.5R": dict(tp1=2.5, tp2=3.0),
    "TP1 2.0R+본절만": dict(tp1=2.0, trail="none"),
    "TP1 2.0R+샹들2": dict(tp1=2.0, trail="none", chand=2.0),
    "TP1 1.5R+본절만": dict(tp1=1.5, trail="none"),
    "TP1 1.5R+샹들2": dict(tp1=1.5, trail="none", chand=2.0),
    "TP1 2.0R 30%": dict(tp1=2.0, pct=0.3),
    "TP1 2.0R TP2 3R": dict(tp1=2.0, tp2=3.0),
    "TP1 2.0R 잠금+0.5ATR": dict(tp1=2.0, lock=0.5),
}


def main():
    only_auto = "auto" in sys.argv[1:]
    import dashboard
    rows = [r for r in bot.read_trade_csv()
            if int(bot.safe_float(r.get("strategy_version"))) >= 5 and r.get("exit_price")]
    if only_auto:
        rows = [r for r in rows if dashboard.auto_pass(r) == 1]
    since = next((a.split("=", 1)[1] for a in sys.argv[1:] if a.startswith("since=")), "")
    rows = [r for r in rows if r["entry_time"] >= since]
    rows.sort(key=lambda r: r["entry_time"])
    prepared = []
    for r in rows:
        risk = risk_of(r)
        if not risk:
            continue
        te = int(bot.parse_iso(r["entry_time"]).timestamp()) // 300 * 300 + 300
        cs = candles(r["symbol"], te - PRE, te + POST)
        if len(cs) < 100:
            continue
        prepared.append((r, float(r["entry_price"]), 1 if r["direction"] == "LONG" else -1, risk, cs,
                         ema_series_15m(cs), te))
    print(f"대상 {len(prepared)}건 / 기록 {len(rows)}건")
    actual = [float(p[0]["net_r"]) for p in prepared]
    res = {}
    for name, over in VARIANTS.items():
        v = dict(V, **over)
        out = []
        for r, e, s, rk, cs, em, te in prepared:
            x = sim(e, s, rk, cs, em, v, te)
            out.append(float(r["net_r"]) if x is None else x)
        res[name] = out
    h = len(prepared) // 2
    base = res["현행"]
    print(f"실제 기록 합계 {sum(actual):+.1f}R · 재현(현행) {sum(base):+.1f}R "
          f"· 거래별 일치(±0.05R) {sum(abs(a-b)<0.05 for a,b in zip(actual,base))/len(base)*100:.0f}%")
    print(f"{'변형':<20}{'평균R':>8}{'합계':>8}{'앞절반':>8}{'뒤절반':>8}{'승률':>6}{'최대낙폭':>8}")
    for name, out in res.items():
        a = sum(out[:h]) / h - sum(base[:h]) / h
        b = sum(out[h:]) / (len(out) - h) - sum(base[h:]) / (len(out) - h)
        eq = pk = dd = 0
        for x in out:
            eq += x; pk = max(pk, eq); dd = max(dd, pk - eq)
        wr = sum(1 for x in out if x > 0.05) / len(out) * 100
        print(f"{name:<20}{sum(out)/len(out):>+8.3f}{sum(out):>+8.1f}{a:>+8.3f}{b:>+8.3f}{wr:>5.0f}%{dd:>8.1f}")


if __name__ == "__main__":
    main()
