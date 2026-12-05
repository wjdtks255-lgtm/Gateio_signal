"""ICT 스윕 통합 전략 — 기록 전용 모드 (실제 주문·텔레그램 알림 없음).

시그널 봇 워크플로에서 매번 실행되지만, 1시간봉이 새로 마감됐을 때만 실제로 계산한다.
  - 대상: 24시간 거래대금 상위 100개 USDT 선물 + 가상 거래가 열린 종목
  - 새 신호 → 가상 진입, 열린 가상 거래는 1시간봉마다 손절/익절 판정
  - 종료된 거래는 ict_trades.csv 에 기록 → 주간 리포트·/report 에서 시그널 봇과 비교
"""
import csv
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import bot
import ict_strategy as S

STATE_FILE = Path(os.getenv("ICT_STATE_FILE", "ict_state.json"))
TRADES_FILE = Path(os.getenv("ICT_TRADES_FILE", "ict_trades.csv"))
UNIVERSE = int(os.getenv("ICT_UNIVERSE", "100"))
BUDGET_SEC = 240
FIELDS = ["closed_at", "symbol", "direction", "category", "grade", "entry_time", "entry", "sl", "tp1", "tp2",
          "exit", "exit_reason", "gross_r", "net_r"]


def load_state() -> Dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"last_close_ts": 0, "open": {}, "last_t": {}}


def iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def write_trade(sym: str, tr: Dict[str, Any], res: Dict[str, Any], close_ts: int) -> None:
    new = not TRADES_FILE.exists()
    with TRADES_FILE.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerow({"closed_at": iso(close_ts), "symbol": sym, "direction": "LONG" if tr["dir"] == 1 else "SHORT",
                    "category": bot.get_asset_category(sym), "grade": tr["grade"], "entry_time": iso(tr["close_ts"]),
                    "entry": tr["entry"], "sl": tr["sl"], "tp1": tr["tp1"], "tp2": tr["tp2"], "exit": res["exit"],
                    "exit_reason": res["reason"], "gross_r": round(res["gross"], 4), "net_r": round(res["net"], 4)})
    logging.info("ICT 가상 종료 %s %s %s %+.2fR", sym, tr["grade"], res["reason"], res["net"])


def universe(open_syms: List[str]) -> List[str]:
    rows = []
    for t in bot.fetch_tickers():
        sym = str(t.get("contract", ""))
        if not sym.endswith("_USDT") or bot.LEVERAGED_TOKEN_RE.search(sym):
            continue
        vol = bot.safe_float(t.get("volume_24h_quote") or t.get("volume_24h_settle"))
        if vol >= bot.MIN_QUOTE_VOLUME:
            rows.append((vol, sym))
    rows.sort(reverse=True)
    syms = [s for _, s in rows[:UNIVERSE]]
    return syms + [s for s in open_syms if s not in syms]


def fetch_1h(sym: str, now_ts: int) -> List[List[float]]:
    raw = bot.api_get("/candlesticks", {"contract": sym, "interval": "1h", "limit": 500})
    out = []
    for c in bot.parse_candles(raw):
        if c["t"] + 3600 <= now_ts:
            out.append([c["t"], c["o"], c["h"], c["l"], c["c"], c["v"]])
    return out


def run() -> None:
    start = time.time()
    now_ts = int(time.time())
    hour = now_ts - now_ts % 3600          # 마지막으로 마감된 1시간봉의 마감 시각
    state = load_state()
    if state.get("last_close_ts") == hour:
        return
    opened = state.setdefault("open", {})
    last_t = state.setdefault("last_t", {})
    syms = universe(list(opened))
    if not syms:
        logging.warning("ICT: 시세 조회 실패, 다음 실행에서 재시도")
        return
    new_sig = closed = 0
    for sym in syms:
        if time.time() - start > BUDGET_SEC:
            logging.warning("ICT: 시간 초과, 나머지는 다음 시간에")
            break
        c = fetch_1h(sym, now_ts)
        if len(c) < S.P["trendLen"] + 10:
            continue
        sigs = {s["t"]: s for s in S.signals(c)}
        since = last_t.get(sym, c[-1][0] - 3600)   # 처음 보는 종목은 마지막 봉부터
        tr = opened.get(sym)
        for bar in c:
            t = int(bar[0])
            if t <= since:
                continue
            if tr and t > tr["t"]:
                res = S.step(tr, bar)
                if res:
                    write_trade(sym, tr, res, t + 3600)
                    closed += 1
                    tr = None
            s = sigs.get(t)
            if s:
                if tr:
                    write_trade(sym, tr, S.flip(tr, bar[4]), t + 3600)
                    closed += 1
                tr = dict(s, stop=s["sl"], tp1_hit=False)
                new_sig += 1
                logging.info("ICT 가상 진입 %s %s %s 진입 %s 손절 %s", sym, "LONG" if s["dir"] == 1 else "SHORT",
                             s["grade"], s["entry"], s["sl"])
        if tr:
            opened[sym] = tr
        else:
            opened.pop(sym, None)
        last_t[sym] = int(c[-1][0])
    # 오래 안 보인 종목 기록 정리
    for sym in [s for s, t in last_t.items() if t < hour - 30 * 86400 and s not in opened]:
        last_t.pop(sym, None)
    state["last_close_ts"] = hour
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    logging.info("ICT 기록 모드: %d종목 확인 · 새 신호 %d · 종료 %d · 열린 가상 거래 %d",
                 len(syms), new_sig, closed, len(opened))


def summary(since: datetime) -> List[str]:
    """리포트용 요약 줄. 기록이 없으면 빈 목록."""
    if not TRADES_FILE.exists():
        return []
    rows = []
    with TRADES_FILE.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if bot.parse_iso(r.get("closed_at", ""), since) >= since:
                rows.append(r)

    def line(name: str, rs: List[float]) -> str:
        if not rs:
            return f"  {name}: 0건"
        w = sum(1 for x in rs if x > 0)
        return f"  {name}: {len(rs)}건 · 승률 {w / len(rs):.0%} · 합계 {sum(rs):+.1f}R · 평균 {sum(rs) / len(rs):+.2f}R"

    out = ["🧪 <b>새 전략 기록 모드 (ICT 스윕 1H, 가상)</b>"]
    out.append(line("전체", [float(r["net_r"]) for r in rows]))
    out.append(line("A급 (4H 오더블록 자리)", [float(r["net_r"]) for r in rows if r.get("grade") == "A"]))
    sig = [bot.safe_float(r.get("net_r")) for r in bot.read_trade_csv()
           if bot.parse_iso(str(r.get("closed_at", "")), since) >= since
           and int(bot.safe_float(r.get("strategy_version"))) == bot.STRATEGY_VERSION]
    out.append(line(f"비교: 시그널 봇 v{bot.STRATEGY_VERSION}", sig))
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if st.get("open"):
            out.append(f"  진행 중 가상 거래 {len(st['open'])}개")
    except (OSError, ValueError):
        pass
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run()
