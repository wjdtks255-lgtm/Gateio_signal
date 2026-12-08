"""필터 연구실 (IDEAS 10~24 의 (가)): 실제 시그널(trades.csv, v5+)의 진입 시점에 지표 조건을 계산해
'조건 충족' vs '불충족' 성적을 비교한다. 미래 데이터 금지 — 진입 직전에 완성된 봉만 사용.

판정 (조건 수가 많아 우연히 좋아 보이는 게 나오므로 엄격하게):
  좋은점  = 충족 쪽이 앞 절반·뒤 절반 모두 +0.10R 이상 우세, 양쪽 표본 40건 이상
  피할점  = 충족 쪽이 앞·뒤 모두 -0.10R 이상 열세 (→ 그 조건이면 거르기)
  나머지  = 차이 없음/불안정
결과는 results/filters.csv 에 날짜별 누적 → 시그널이 쌓일수록 같은 조건이 계속 통과하는지 본다.
사용: 저장소 루트(Gateio_signal)에서  python /path/to/research/lab.py
"""
import csv
import json
import math
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(Path.cwd()))
import aegis as A  # noqa: E402
import classics as K  # noqa: E402
import bot  # noqa: E402

CACHE = HERE / "data" / "lab"
RESULTS = HERE / "results"
SEC = {"15m": 900, "1h": 3600, "4h": 14400}
BACK = {"15m": 6, "1h": 45, "4h": 160}   # 첫 진입 전 몇 일치 워밍업


def fetch(sym, tf, t0, t1):
    p = CACHE / tf / f"{sym}.json"
    if p.exists():
        a = json.loads(p.read_text())
        if a and a[0][0] <= t0 + SEC[tf] * 2 and a[-1][0] >= t1 - SEC[tf] * 2:
            return a
    rows, cur = {}, t0
    while cur < t1:
        end = min(cur + SEC[tf] * 1900, t1)
        try:
            raw = bot.api_get("/candlesticks", {"contract": sym, "interval": tf, "from": cur, "to": end})
        except Exception as e:
            print("  fetch 실패", sym, tf, e); break
        for c in bot.parse_candles(raw):
            rows[int(c["t"])] = [int(c["t"]), c["o"], c["h"], c["l"], c["c"], c.get("v", 0) or 0]
        cur = end + SEC[tf]
        time.sleep(0.1)
    a = [rows[k] for k in sorted(rows)]
    if a:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(a))
    return a


def arr(a):
    x = np.array(a, dtype=float)
    return {"t": x[:, 0].astype(int), "o": x[:, 1], "h": x[:, 2], "l": x[:, 3], "c": x[:, 4], "v": x[:, 5]}


def ind(d, tf):
    """시간봉 하나의 지표 묶음 (전 구간 한 번에 계산)."""
    c, h, l = d["c"], d["h"], d["l"]
    o = {"c": c, "atr": A.atr(d, 14)}
    for n in (10, 20, 50, 100, 200):
        o[f"e{n}"] = A.ema(c, n); o[f"s{n}"] = A.sma(c, n)
    o["st"] = K.supertrend(d)
    _, _, o["hist"] = K.macd(c)
    o["rsi"] = A.rsi(c, 14)
    o["adx"], o["dip"], o["dim"] = K.dmi(d)
    o["mid"], o["up"], o["lo"] = K.bbands(c)
    w = (o["up"] - o["lo"]) / o["mid"]; o["bbw_rank"] = (w - A.lowest(w, 100)) / (A.highest(w, 100) - A.lowest(w, 100))
    o["zl"] = A.zlsma(c, 32)
    o["hma"] = A.hma(c, 15)
    o["hh20"] = A.highest(h, 20); o["ll20"] = A.lowest(l, 20)
    o["hh50"] = A.highest(h, 50); o["ll50"] = A.lowest(l, 50)
    o["vsma"] = A.sma(d["v"], 20); o["v"] = d["v"]
    o["h"], o["l"] = h, l
    o["cci"] = K.cci(d)
    return o


def at(o, k, i, back=0):
    j = i - back
    v = o[k][j] if 0 <= j < len(o[k]) else NAN
    return v


NAN = float("nan")


def conds(s, I, t_entry):
    """조건 이름 → True/False/None. s=+1 롱 / -1 숏. I[tf] = (지표, 진입 직전 완성봉 인덱스)."""
    out = {}

    def ok(x):
        return None if x is None or (isinstance(x, float) and math.isnan(x)) else bool(x)

    def g(tf, k, back=0):
        o, i = I.get(tf, (None, None))
        if o is None or i is None or i < 0:
            return NAN
        return at(o, k, i, back)

    for tf, p in (("1h", "h1"), ("4h", "h4"), ("15m", "m15")):
        c = g(tf, "c")
        out[f"{p}_ema20"] = ok((c - g(tf, "e20")) * s > 0) if not math.isnan(g(tf, "e20")) else None
        out[f"{p}_ema50"] = ok((c - g(tf, "e50")) * s > 0) if not math.isnan(g(tf, "e50")) else None
        out[f"{p}_supertrend"] = ok(g(tf, "st") == s) if not math.isnan(g(tf, "st")) else None
        hst = g(tf, "hist")
        out[f"{p}_macd_side"] = ok(hst * s > 0) if not math.isnan(hst) else None
        out[f"{p}_macd_rising"] = ok((hst - g(tf, "hist", 1)) * s > 0) if not math.isnan(hst) else None
        r = g(tf, "rsi")
        out[f"{p}_rsi50"] = ok((r - 50) * s > 0) if not math.isnan(r) else None
        out[f"{p}_rsi_extreme"] = ok((r > 70) if s > 0 else (r < 30)) if not math.isnan(r) else None
        out[f"{p}_hma15"] = ok((c - g(tf, "hma")) * s > 0) if not math.isnan(g(tf, "hma")) else None
        cc = g(tf, "cci")
        if not math.isnan(cc):
            out[f"{p}_cci_side"] = bool(cc * s > 0)
            out[f"{p}_cci_extreme"] = bool(cc * s > 100)
            past = [g(tf, "cci", k) * s for k in range(1, 7)]
            out[f"{p}_cci_recovered"] = bool((not any(math.isnan(v) for v in past)) and min(past) < -100 and cc * s > -100)
        out[f"{p}_zlsma_other"] = ok((c - g(tf, "zl")) * s < 0) if not math.isnan(g(tf, "zl")) else None
    # 1H 전용
    c = g("1h", "c")
    e20, e50, e200 = g("1h", "e20"), g("1h", "e50"), g("1h", "e200")
    out["h1_ema200"] = ok((c - e200) * s > 0) if not math.isnan(e200) else None
    out["h1_ema_stack"] = ok((e20 - e50) * s > 0 and (e50 - e200) * s > 0) if not math.isnan(e200) else None
    adx = g("1h", "adx")
    out["h1_adx25"] = ok(adx > 25) if not math.isnan(adx) else None
    out["h1_adx40"] = ok(adx > 40) if not math.isnan(adx) else None
    out["h1_adx_rising"] = ok(adx > g("1h", "adx", 3)) if not math.isnan(adx) else None
    out["h1_di_side"] = ok((g("1h", "dip") - g("1h", "dim")) * s > 0) if not math.isnan(adx) else None
    out["h1_bb_outside"] = ok((c > g("1h", "up")) if s > 0 else (c < g("1h", "lo"))) if not math.isnan(g("1h", "up")) else None
    out["h1_squeeze"] = ok(g("1h", "bbw_rank") < 0.2) if not math.isnan(g("1h", "bbw_rank")) else None
    hh, ll = g("1h", "hh20", 1), g("1h", "ll20", 1)
    out["h1_donchian_break"] = ok((c > hh) if s > 0 else (c < ll)) if not math.isnan(hh) else None
    hh50, ll50 = g("1h", "hh50"), g("1h", "ll50")
    if not math.isnan(hh50) and hh50 > ll50:
        pos = (c - ll50) / (hh50 - ll50)
        out["h1_discount_zone"] = ok(pos < 0.5 if s > 0 else pos > 0.5)   # ICT 할인/프리미엄
    mas = [g("1h", k) for k in ("e10", "e20", "e50", "e100", "e200", "s10", "s20", "s50", "s100", "s200")]
    if not any(math.isnan(m) for m in mas):
        out["h1_ma_rating_strong"] = ok(sum(((c - m) * s > 0) for m in mas) >= 9)  # TV 레이팅 MA 그룹 '강한' 근사
    # 15M 전용
    c15, a15 = g("15m", "c"), g("15m", "atr")
    if not math.isnan(a15) and a15 > 0:
        out["m15_far_from_ema20"] = ok(abs(c15 - g("15m", "e20")) / a15 > 1.5)
        out["m15_bb_outside"] = ok((c15 > g("15m", "up")) if s > 0 else (c15 < g("15m", "lo")))
        vs = g("15m", "vsma")
        out["m15_volume_3x"] = ok(g("15m", "v") > 3 * vs) if vs and not math.isnan(vs) else None
        o15, i15 = I["15m"]
        fvg = False
        for k in range(max(2, i15 - 4), i15 + 1):
            if (s > 0 and o15["l"][k] > o15["h"][k - 2]) or (s < 0 and o15["h"][k] < o15["l"][k - 2]):
                fvg = True
        out["m15_fvg_recent"] = fvg
    # 4H
    h4e20, h4e50 = g("4h", "e20"), g("4h", "e50")
    out["h4_ema_stack"] = ok((g("4h", "c") - h4e20) * s > 0 and (h4e20 - h4e50) * s > 0) if not math.isnan(h4e50) else None
    # 시간
    kst = datetime.fromtimestamp(t_entry, timezone(timedelta(hours=9)))
    out["kst_asia_9_15"] = 9 <= kst.hour < 16
    out["kst_europe_16_21"] = 16 <= kst.hour < 22
    out["kst_us_22_04"] = kst.hour >= 22 or kst.hour < 5
    out["weekend"] = kst.weekday() >= 5
    return out


def idx_before(o, tf, ts):
    """진입 시각 직전에 완성된 봉 인덱스."""
    t = o["_t"]
    return int(np.searchsorted(t + SEC[tf], ts, side="right")) - 1


def main():
    import dashboard
    rows = [r for r in bot.read_trade_csv() if int(bot.safe_float(r.get("strategy_version"))) >= 5
            and r.get("net_r") not in (None, "")]
    rows.sort(key=lambda r: r["entry_time"])
    ts = {id(r): int(bot.parse_iso(r["entry_time"]).timestamp()) for r in rows}
    syms = sorted({r["symbol"] for r in rows})
    t_min, t_max = min(ts.values()), max(ts.values())
    cache = {}
    for n, sym in enumerate(syms + ["BTC_USDT"]):
        cache[sym] = {}
        for tf in ("15m", "1h", "4h"):
            a = fetch(sym, tf, t_min - BACK[tf] * 86400, t_max + 3600)
            if len(a) < 60:
                continue
            d = arr(a); o = ind(d, tf); o["_t"] = d["t"]
            cache[sym][tf] = o
        if n % 20 == 0:
            print(f"  데이터 {n}/{len(syms)}", flush=True)

    recs = []
    for r in rows:
        s = 1 if r["direction"] == "LONG" else -1
        t = ts[id(r)]
        I = {tf: (o, idx_before(o, tf, t)) for tf, o in cache.get(r["symbol"], {}).items()}
        if "1h" not in I or "15m" not in I:
            continue
        cs = conds(s, I, t)
        b = cache.get("BTC_USDT", {})
        if "1h" in b:
            bi = idx_before(b["1h"], "1h", t)
            cs["btc_h1_supertrend_same"] = bool(b["1h"]["st"][bi] == s) if not math.isnan(b["1h"]["st"][bi]) else None
        if "4h" in b:
            bi = idx_before(b["4h"], "4h", t); bo = b["4h"]
            cs["btc_h4_ema_stack_same"] = bool((bo["c"][bi] - bo["e20"][bi]) * s > 0 and (bo["e20"][bi] - bo["e50"][bi]) * s > 0)
        recs.append({"r": float(r["net_r"]), "auto": dashboard.auto_pass(r) == 1, "long": s > 0,
                     "coin": r.get("category") == "코인", "c": cs})

    half = len(recs) // 2
    names = sorted({k for x in recs for k in x["c"]})
    out = []
    for nm in names:
        def stat(sub):
            y = [x["r"] for x in sub if x["c"].get(nm) is True]
            n_ = [x["r"] for x in sub if x["c"].get(nm) is False]
            return y, n_
        y, n_ = stat(recs)
        if len(y) < 15 or len(n_) < 15:
            continue
        fy, fn = stat(recs[:half]); by, bn = stat(recs[half:])
        ay, an = stat([x for x in recs if x["auto"]])
        m = lambda v: float(np.mean(v)) if v else NAN
        fd, bd = m(fy) - m(fn), m(by) - m(bn)
        if min(len(y), len(n_)) >= 40 and fd >= 0.10 and bd >= 0.10:
            verdict = "좋은점"
        elif min(len(y), len(n_)) >= 40 and fd <= -0.10 and bd <= -0.10:
            verdict = "피할점"
        else:
            verdict = ""
        out.append({"name": nm, "n_yes": len(y), "n_no": len(n_), "avg_yes": m(y), "avg_no": m(n_),
                    "front_diff": fd, "back_diff": bd, "auto_n_yes": len(ay), "auto_diff": m(ay) - m(an),
                    "long_diff": m([x["r"] for x in recs if x["long"] and x["c"].get(nm) is True]) - m([x["r"] for x in recs if x["long"] and x["c"].get(nm) is False]),
                    "short_diff": m([x["r"] for x in recs if not x["long"] and x["c"].get(nm) is True]) - m([x["r"] for x in recs if not x["long"] and x["c"].get(nm) is False]),
                    "verdict": verdict})
    out.sort(key=lambda x: -(min(x["front_diff"], x["back_diff"]) if x["verdict"] != "피할점" else -max(x["front_diff"], x["back_diff"])))
    print(f"\n시그널 {len(recs)}건 ({rows[0]['entry_time'][:10]} ~ {rows[-1]['entry_time'][:10]}) · 조건 {len(out)}개 시험 · 기준 평균 {np.mean([x['r'] for x in recs]):+.3f}R")
    print(f"{'조건':26s} {'충족':>5s} {'충족R':>7s} {'불충족R':>7s} {'앞차이':>7s} {'뒤차이':>7s} {'자동차이':>8s} {'롱차':>6s} {'숏차':>6s} 판정")
    for x in out:
        print(f"{x['name']:26s} {x['n_yes']:5d} {x['avg_yes']:+7.3f} {x['avg_no']:+7.3f} {x['front_diff']:+7.3f} {x['back_diff']:+7.3f} "
              f"{x['auto_diff']:+8.3f} {x['long_diff']:+6.2f} {x['short_diff']:+6.2f} {x['verdict']}")
    RESULTS.mkdir(exist_ok=True)
    p = RESULTS / "filters.csv"
    today = time.strftime("%Y-%m-%d")
    fields = ["date", "signals", "name", "n_yes", "n_no", "avg_yes", "avg_no", "front_diff", "back_diff",
              "auto_n_yes", "auto_diff", "long_diff", "short_diff", "verdict"]
    old = [r for r in csv.DictReader(p.open())] if p.exists() else []
    old = [r for r in old if r["date"] != today]
    for x in out:
        old.append({"date": today, "signals": len(recs), **{k: (round(v, 4) if isinstance(v, float) and not math.isnan(v) else ("" if isinstance(v, float) else v)) for k, v in x.items()}})
    with p.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(old)
    combos(recs, out)
    score_study(recs, out)


def combos(recs, out):
    """좋은점(그대로)·피할점(반대로) 끼리 2개 조합 — 판정 통과한 것만 대상이라 조합 수가 작다."""
    import itertools
    keys = [(x["name"], True) for x in out if x["verdict"] == "좋은점"] + [(x["name"], False) for x in out if x["verdict"] == "피할점"]
    if len(keys) < 2:
        return
    half = len(recs) // 2
    m = lambda v: float(np.mean(v)) if v else NAN
    print(f"\n조합 {len(keys) * (len(keys) - 1) // 2}개 (둘 다 충족 vs 나머지)")
    for (a, va), (b, vb) in itertools.combinations(keys, 2):
        f = lambda x: x["c"].get(a) is va and x["c"].get(b) is vb
        y = [x["r"] for x in recs if f(x)]; n_ = [x["r"] for x in recs if not f(x)]
        fy = [x["r"] for x in recs[:half] if f(x)]; by = [x["r"] for x in recs[half:] if f(x)]
        ay = [x["r"] for x in recs if x["auto"] and f(x)]
        print(f"  {a}{'' if va else '(아님)'} + {b}{'' if vb else '(아님)'}: {len(y)}건 {m(y):+.3f}R (나머지 {m(n_):+.3f}) "
              f"앞 {m(fy):+.3f} 뒤 {m(by):+.3f} · 자동기준 {len(ay)}건 {m(ay):+.3f}R")


def score_study(recs, out):
    """IDEAS 28: 좋은점 +1, 피할점 -1 (가중치 없이 같은 1점 — 과최적화 방지) 합계 점수별 성적."""
    good = [x["name"] for x in out if x["verdict"] == "좋은점"]
    bad = [x["name"] for x in out if x["verdict"] == "피할점"]
    for x in recs:
        x["score"] = sum(x["c"].get(k) is True for k in good) - sum(x["c"].get(k) is True for k in bad)
    half = len(recs) // 2
    m = lambda v: f"{np.mean(v):+.3f}" if v else "  -  "
    print(f"\n통합 점수 (좋은점 {len(good)}개 +1 · 피할점 {len(bad)}개 -1)")
    print("  좋은점:", ", ".join(good)); print("  피할점:", ", ".join(bad))
    autos = [x for x in recs if x["auto"]]
    for k in range(-3, len(good) + 1):
        y = [x for x in recs if x["score"] >= k]
        if not y:
            continue
        ay = [x["r"] for x in autos if x["score"] >= k]
        print(f"  점수≥{k:+d}: {len(y):4d}건 {m([x['r'] for x in y])}R · 앞 {m([x['r'] for x in recs[:half] if x['score'] >= k])} "
              f"뒤 {m([x['r'] for x in recs[half:] if x['score'] >= k])} · 승률 {np.mean([x['r'] > 0 for x in y]) * 100:.0f}% "
              f"· 자동기준 {len(ay)}/{len(autos)}건 {m(ay)}R")


if __name__ == "__main__":
    main()
