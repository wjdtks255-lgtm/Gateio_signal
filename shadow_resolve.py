"""그림자 기록 결과 계산: shadow_signals.csv 의 신호를 5분봉으로 현행 청산 규칙 그대로 재생해
끝난 것만 shadow_results.csv 에 남긴다. 대시보드가 이 결과를 검증·실험 게이지에 합산한다.

규칙(bot.py 와 동일): 손절 1.2ATR, TP1(1.5ATR=+1.25R)에서 50% 익절 → 스탑 본절+0.15ATR → 15M EMA21 추적,
TP2(+2.5R) 도달 시 +1.5ATR 잠금, TP3(+4.17R) 전량, 18시간 뒤 +0.5% 이상이면 정리, 24시간 시간 청산.
같은 5분봉 안에서 손절·익절이 겹치면 손절(보수적). 수수료 왕복 0.1% 반영.
연구 쪽 exit_replay.py 와 같은 시뮬레이터 (실제 기록 재현 일치율 97~100%).
"""
import csv
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

import bot

SRC = Path("shadow_signals.csv")
OUT = Path("shadow_results.csv")
FIELDS = ["entry_time", "symbol", "direction", "category", "net_r", "exit", "hours", "auto_ok", "tags", "resolved_at"]
PRE, POST = 8 * 3600, 25 * 3600
MAX_PER_RUN = 25       # 한 번 실행에 확인할 최대 건수 (API 호출 제한)
MIN_AGE = 30 * 60      # 진입 후 30분 지난 것부터 확인
# 필터 탈락 신호 (shadow.record_reject) — 같은 방식으로 결과 계산, 따로 저장
REJ_SRC = Path("reject_signals.csv")
REJ_OUT = Path("reject_results.csv")
REJ_FIELDS = ["entry_time", "symbol", "direction", "category", "stage", "net_r", "exit", "hours", "resolved_at"]
REJ_MAX_PER_RUN = 15


def candles(sym: str, t0: int, t1: int) -> List[Dict[str, float]]:
    out, cur = [], t0
    while cur < t1:
        end = min(cur + 5 * 60 * 1900, t1)
        out += bot.parse_candles(bot.api_get("/candlesticks", {"contract": sym, "interval": "5m", "from": cur, "to": end}))
        cur = end + 300
        time.sleep(0.1)
    return sorted({c["t"]: c for c in out}.values(), key=lambda c: c["t"])


def ema15(cs):
    buckets = {}
    for c in cs:
        buckets.setdefault(c["t"] // 900 * 900, []).append(c)
    out, e, k, n = {}, None, 2 / 22, 0
    for t in sorted(buckets):
        if len(buckets[t]) < 3:
            continue
        n += 1
        close = buckets[t][-1]["c"]
        e = close if e is None else e + k * (close - e)
        if n >= 21:
            out[t + 900] = e
    return out


def simulate(entry: float, sign: int, risk: float, cs, ema, t_entry: int, now_ts: int):
    """끝났으면 (net_r, 사유, 보유시간), 아직이면 None."""
    atr = risk / bot.ATR_SL
    tp1r, tp2r, tp3r = (m / bot.ATR_SL for m in bot.ATR_TP_MULTS)
    R = lambda p: (p - entry) * sign / risk
    stop = entry - sign * risk
    tp1, tp2, tp3 = (entry + sign * x * risk for x in (tp1r, tp2r, tp3r))
    hit1 = hit2 = False
    cur_ema = None
    fee = bot.FEE_ROUNDTRIP * entry / risk

    def done(px, why, t):
        g = (0.5 * tp1r + 0.5 * R(px)) if hit1 else R(px)
        return round(g - fee, 4), why, round((t + 300 - t_entry) / 3600, 2)

    for c in cs:
        if c["t"] < t_entry or c["t"] + 300 > now_ts:
            continue
        cur_ema = ema.get(c["t"], ema.get(c["t"] // 900 * 900, cur_ema))
        fav, adv = (c["h"], c["l"]) if sign > 0 else (c["l"], c["h"])
        if not hit1:
            if (adv - stop) * sign <= 0:
                return done(stop, "SL", c["t"])
            if (fav - tp3) * sign >= 0:
                return done(tp3, "TP3", c["t"])
            if (fav - tp1) * sign >= 0:
                hit1 = True
                stop = entry + sign * bot.PROFIT_LOCK_ATR * atr
        else:
            if cur_ema is not None and (cur_ema - stop) * sign > 0:
                stop = cur_ema
            if (adv - stop) * sign <= 0:
                return done(stop, "TRAIL" if not hit2 else "TP2_PROTECT", c["t"])
            if (fav - tp3) * sign >= 0:
                return done(tp3, "TP3", c["t"])
            if not hit2 and (fav - tp2) * sign >= 0:
                hit2 = True
                ns = entry + sign * bot.TP2_LOCK_ATR * atr
                if (ns - stop) * sign > 0:
                    stop = ns
        held = c["t"] + 300 - t_entry
        if held >= bot.ROTATE_HOURS * 3600 and (c["c"] - entry) * sign / entry * 100 >= bot.ROTATE_MIN_PROFIT_PCT:
            return done(c["c"], "ROTATE", c["t"])
        if held >= bot.TIME_STOP_HOURS * 3600:
            return done(c["c"], "TIME_STOP", c["t"])
    return None


def resolve(now: Optional[datetime] = None, src: Path = SRC, out: Path = OUT, fields: List[str] = FIELDS,
            max_per_run: int = MAX_PER_RUN, carry=("auto_ok", "tags"), label: str = "shadow") -> int:
    SRC, OUT, MAX_PER_RUN = src, out, max_per_run  # noqa: N806 (아래 코드가 이 이름을 씀)
    if not SRC.exists():
        return 0
    now = now or datetime.now(timezone.utc)
    now_ts = int(now.timestamp())
    done_keys = set()
    if OUT.exists():
        with OUT.open(encoding="utf-8") as f:
            done_keys = {(r["entry_time"], r["symbol"], r.get("stage")) for r in csv.DictReader(f)}
    with SRC.open(encoding="utf-8") as f:
        pending = [r for r in csv.DictReader(f) if (r["entry_time"], r["symbol"], r.get("stage")) not in done_keys]   # stage: 같은 신호가 두 단계로 기록될 수 있음 (BTC 충돌만 걸림)
    added, checked = [], 0
    if pending:  # 대기 건이 많아도 골고루 확인되게 실행마다 시작 위치를 돌림
        k = (now_ts // 300) * MAX_PER_RUN % len(pending)
        pending = pending[k:] + pending[:k]
    for r in pending:
        if checked >= MAX_PER_RUN:
            break
        try:
            te = int(bot.parse_iso(r["entry_time"]).timestamp()) // 300 * 300 + 300
            if now_ts - te < MIN_AGE:
                continue
            checked += 1
            entry, stop = float(r["price"]), float(r["stop"])
            risk, sign = abs(entry - stop), 1 if r["direction"] == "LONG" else -1
            if risk <= 0:
                continue
            cs = candles(r["symbol"], te - PRE, min(te + POST, now_ts))
            res = simulate(entry, sign, risk, cs, ema15(cs), te, now_ts)
            if res is None:
                continue
            row = {"entry_time": r["entry_time"], "symbol": r["symbol"], "direction": r["direction"],
                   "category": r.get("category", ""), "net_r": res[0], "exit": res[1], "hours": res[2],
                   "resolved_at": now.isoformat()}
            row.update({k: r.get(k, "") for k in carry})
            added.append(row)
        except Exception:
            logging.exception("shadow resolve failed for %s", r.get("symbol"))
    if added:
        exists = OUT.exists() and OUT.stat().st_size > 0
        with OUT.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields)
            if not exists:
                w.writeheader()
            w.writerows(added)
    logging.info("%s resolve: pending %d, checked %d, finished %d", label, len(pending), checked, len(added))
    return len(added)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    resolve()
    resolve(src=REJ_SRC, out=REJ_OUT, fields=REJ_FIELDS, max_per_run=REJ_MAX_PER_RUN, carry=("stage",), label="reject")
