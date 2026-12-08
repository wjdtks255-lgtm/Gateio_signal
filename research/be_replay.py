"""0.8R 본절 이동 검증 — 실제 시그널 기록을 5분봉으로 다시 돌려본다.

현재 관리: TP1(1.25R) 전에는 손절 고정. 변형: 최대 유리 X R 에 닿으면(그 봉이 끝난 뒤부터) 손절을 본절로.
본절 가격 = 진입가 ± 왕복 수수료(→ 순손익 0R) 또는 진입가 ± 0.15ATR(=TP1 후 잠금과 같은 위치).
경로가 바뀌는 건 '트리거에 닿은 뒤 TP1 전에 본절로 되돌아온' 거래뿐 — 그 외 거래는 실제 기록 그대로.
위험 크기(risk)는 기록의 수수료 R 에서 역산: fee_r = gross_r - net_r = 0.001*entry/risk (SL 은 |entry-exit| 로 정확히).
사용: python research/be_replay.py [자동기준만=auto]
"""
import json, sys, time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path.cwd()))  # 저장소 루트에서 실행하면 최신 bot.py·trades.csv 사용
import bot  # noqa: E402

CACHE = Path(__file__).parent / "data" / "be_5m"
CACHE.mkdir(parents=True, exist_ok=True)
TP1_R = bot.ATR_TP_MULTS[0] / bot.ATR_SL   # 1.25R


def risk_of(r):
    entry, exitp = float(r["entry_price"]), float(r["exit_price"])
    if r["exit_reason"] == "SL" and exitp != entry:
        return abs(entry - exitp)
    fee_r = float(r["gross_r"]) - float(r["net_r"])
    return bot.FEE_ROUNDTRIP * entry / fee_r if fee_r > 0.005 else None


def candles(sym, t0, t1):
    f = CACHE / f"{sym}_{t0}_{t1}.json"
    if f.exists():
        return json.loads(f.read_text())
    out, cur = [], t0
    while cur < t1:
        end = min(cur + 5 * 60 * 1900, t1)
        raw = bot.api_get("/candlesticks", {"contract": sym, "interval": "5m", "from": cur, "to": end})
        out += [c for c in bot.parse_candles(raw) if c["t"] >= t0]
        cur = end + 300
        time.sleep(0.15)
    out = sorted({c["t"]: c for c in out}.values(), key=lambda c: c["t"])
    f.write_text(json.dumps(out))
    return out


def replay(r, trigger_r, be_mode):
    """변형 결과 net R. 경로가 안 바뀌면 None."""
    if float(r["mfe_r"] or 0) < trigger_r:
        return None
    risk = risk_of(r)
    if not risk:
        return None
    entry = float(r["entry_price"]); sign = 1 if r["direction"] == "LONG" else -1
    atr = risk / bot.ATR_SL
    t0 = int(bot.parse_iso(r["entry_time"]).timestamp()) // 300 * 300 + 300
    t1 = int(bot.parse_iso(r["closed_at"]).timestamp())
    cs = candles(r["symbol"], t0, t1)
    if not cs:
        return "nodata"
    trig = entry + sign * trigger_r * risk
    tp1 = entry + sign * TP1_R * risk
    be = entry + sign * (bot.FEE_ROUNDTRIP * entry if be_mode == "fee" else bot.PROFIT_LOCK_ATR * atr)
    armed = False
    for c in cs:
        hi, lo = c["h"], c["l"]
        fav, adv = (hi, lo) if sign > 0 else (lo, hi)
        if armed and (adv - be) * sign <= 0:          # 본절 손절 먼저 확인 (보수적)
            gross = (be - entry) * sign / risk
            return gross - bot.FEE_ROUNDTRIP * entry / risk
        if (fav - tp1) * sign >= 0:                    # TP1 도달 → 이후는 원래 경로와 같음
            return None
        if (fav - trig) * sign >= 0:
            armed = True                               # 다음 봉부터 적용
    return None


def main():
    only_auto = "auto" in sys.argv[1:]
    import dashboard
    rows = [r for r in bot.read_trade_csv()
            if int(bot.safe_float(r.get("strategy_version"))) >= 5 and r.get("mfe_r") not in (None, "")]
    if only_auto:
        rows = [r for r in rows if dashboard.auto_pass(r) == 1]
    base = [float(r["net_r"]) for r in rows]
    print(f"대상 {len(rows)}건 · 현재 합계 {sum(base):+.1f}R · 평균 {sum(base)/len(base):+.3f}R")
    h = len(rows) // 2
    for trig in (0.6, 0.8, 1.0):
        for mode in ("fee", "lock"):
            new, changed, nodata, saved, lost = [], 0, 0, 0.0, 0.0
            for r in rows:
                v = replay(r, trig, mode)
                old = float(r["net_r"])
                if v == "nodata":
                    nodata += 1; v = None
                if v is None:
                    new.append(old); continue
                changed += 1; new.append(v)
                if v > old: saved += v - old
                else: lost += old - v
            a, b = sum(new[:h]) - sum(base[:h]), sum(new[h:]) - sum(base[h:])
            wr0 = sum(1 for x in base if x > 0) / len(base) * 100
            wr1 = sum(1 for x in new if x > 0.05) / len(new) * 100
            print(f"트리거 {trig}R · 본절={'수수료' if mode == 'fee' else '+0.15ATR'}: 합계 {sum(new):+.1f}R "
                  f"(차이 {sum(new)-sum(base):+.1f}R · 앞절반 {a:+.1f} / 뒤절반 {b:+.1f}) · 바뀐 거래 {changed} "
                  f"(살림 +{saved:.1f} / 잃음 -{lost:.1f}) · 승률 {wr0:.0f}→{wr1:.0f}%"
                  + (f" · 데이터없음 {nodata}" if nodata else ""))


if __name__ == "__main__":
    main()
