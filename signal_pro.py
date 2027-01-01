"""시그널 봇 텔레그램 표현 계층 — 진입 로직과 기록(trades.csv)은 건드리지 않는다.

- 시그널 카드: 진입/SL/TP 를 %와 R 로, 손익비, 자동봇 기준, 과거 실적 한 줄
- 시그널 차트: 15분봉 + EMA21 + 진입·손절·목표 구간을 그린 이미지(원래 시그널에 답장)
- 종료 카드: 결과 R, 보유시간, 최대 유리/불리(MFE/MAE)
- 일일 요약: 24시간·7일 성과 + 대시보드 링크
"""
import html
import json
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

DASHBOARD_URL = os.getenv("DASHBOARD_URL", "https://wjdtks255-lgtm.github.io/Gateio_signal/")
SIGNAL_DASH = DASHBOARD_URL + "?tab=signal"
LINE = "━━━━━━━━━━━━━━━━"


def _bot():
    import bot
    return bot


# ───────────────────────────── 텔레그램 ─────────────────────────────
def send_photo(path: Path, caption: str = "", reply_to: Optional[int] = None) -> Optional[int]:
    b = _bot()
    if not b.TELEGRAM_TOKEN or not b.TELEGRAM_CHAT_ID:
        return None
    data: Dict[str, Any] = {"chat_id": b.TELEGRAM_CHAT_ID}
    if caption:
        data["caption"] = caption[:1000]
        data["parse_mode"] = "HTML"
    if reply_to:
        data["reply_parameters"] = json.dumps({"message_id": int(reply_to), "allow_sending_without_reply": True})
    try:
        r = requests.post(f"https://api.telegram.org/bot{b.TELEGRAM_TOKEN}/sendPhoto", data=data,
                          files={"photo": (path.name, path.read_bytes(), "image/png")}, timeout=40)
        js = r.json() if r.content else {}
        if not js.get("ok"):
            logging.error("telegram photo failed (%s): %s", r.status_code, js.get("description"))
            return None
        return int(js["result"]["message_id"])
    except (requests.RequestException, ValueError, KeyError) as exc:
        logging.error("telegram photo failed: %s", type(exc).__name__)
        return None


# ───────────────────────────── 실적 ─────────────────────────────
def _auto_pass(r: Dict[str, Any]) -> Optional[int]:
    try:
        import dashboard
        return dashboard.auto_pass(r)
    except Exception:
        return None


def _current_records() -> List[Dict[str, Any]]:
    b = _bot()
    out = []
    for r in b.read_trade_csv():
        if int(b.safe_float(r.get("strategy_version"))) == b.STRATEGY_VERSION:
            out.append(r)
    return out


def _summ(rows: List[Dict[str, Any]]) -> Dict[str, float]:
    rs = [float(r["net_r"]) for r in rows]
    n = len(rs)
    wins = sum(1 for x in rs if x > 0)
    gain = sum(x for x in rs if x > 0)
    loss = -sum(x for x in rs if x < 0)
    return {"n": n, "sum": sum(rs), "avg": sum(rs) / n if n else 0.0,
            "wr": wins / n * 100.0 if n else 0.0, "pf": gain / loss if loss > 0 else 0.0}


def track_record_line(direction: str, auto_ok: Optional[bool]) -> str:
    """이번 시그널과 같은 조건(현재 전략 버전)의 과거 성적 한 줄."""
    try:
        rows = _current_records()
        if not rows:
            return ""
        parts = []
        alls = _summ(rows)
        parts.append(f"전체 {alls['n']:.0f}건 {alls['avg']:+.2f}R")
        same = _summ([r for r in rows if r.get("direction") == direction])
        if same["n"]:
            parts.append(f"{'롱' if direction == 'LONG' else '숏'} {same['n']:.0f}건 {same['avg']:+.2f}R")
        if auto_ok is not None:
            grp = _summ([r for r in rows if _auto_pass(r) == int(bool(auto_ok))])
            if grp["n"]:
                parts.append(f"{'기준통과' if auto_ok else '기준미달'} {grp['n']:.0f}건 {grp['avg']:+.2f}R")
        judge = " · 판정 보류(100건 미만)" if alls["n"] < 100 else ""
        return "📚 같은 전략 실적 · " + " · ".join(parts) + judge
    except Exception:
        logging.exception("track record failed")
        return ""


# ───────────────────────────── 메시지 ─────────────────────────────
def signal_card(symbol: str, category: str, direction: str, price: float, stop: float,
                targets: List[float], risk: float, analysis: Dict[str, Any], leverage: Any,
                max_leverage: Any, lev_reasons: List[str], position_pct: float,
                exp_result: Optional[Dict[str, Any]], exp_block: str, ai_block: str,
                strong: bool, version: int, max_score: int) -> str:
    b = _bot()
    tp1, tp2, tp3 = targets

    def lvl(p: float) -> str:
        return f"<code>{b.fmt_price(p)}</code>  {b.pct_move(direction, price, p):+.2f}% · {b.r_move(direction, price, p, risk):+.1f}R"

    auto_ok = exp_result.get("auto_ok") if exp_result else None
    if auto_ok is True:
        badge = "🤖 자동봇 기준 ✅ 통과"
    elif auto_ok is False:
        badge = f"🤖 자동봇 기준 ❌ 미달 ({html.escape(str(exp_result.get('auto_why') or ''))})"
    else:
        badge = "🤖 자동봇 기준 ➖"
    head = "🟢 <b>LONG</b>" if direction == "LONG" else "🔴 <b>SHORT</b>"
    rr = b.r_move(direction, price, tp2, risk)
    lev_note = f"격리, 최대 {max_leverage}배" + (" · " + ", ".join(lev_reasons) if lev_reasons else "")
    reasons = "\n".join(f"• {html.escape(str(x))}" for x in analysis["reasons"][:5])
    record = track_record_line(direction, auto_ok)
    kst = (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%m-%d %H:%M")
    lines = [
        f"<b>[코인·선물] 신규 시그널</b> <i>{kst} KST</i>",
        f"{head} · <a href='{b.chart_link(symbol)}'><b>{symbol.replace('_USDT', '')}</b></a> "
        f"<i>[{category}]</i>{'  ⭐ 강한 신호' if strong else ''}",
        f"{badge} · 점수 <b>{analysis['score']}/{max_score}</b> (기준 {analysis['required_score']})",
        LINE,
        f"▶️ 진입  <code>{b.fmt_price(price)}</code>",
        f"🎯 TP1  {lvl(tp1)}  <i>50% 익절</i>",
        f"🎯 TP2  {lvl(tp2)}",
        f"🏆 TP3  {lvl(tp3)}",
        f"🛑 SL    {lvl(stop)}",
        f"⚖️ 손익비 <b>1 : {rr:.1f}</b> (TP2) · 레버리지 <b>{leverage}배</b> ({lev_note})",
        f"📐 계좌 {b.RISK_PER_TRADE_PCT:g}% 위험 → 포지션 계좌의 {position_pct:.0f}% · 증거금 {position_pct / max(float(leverage), 1):.1f}%",
        LINE,
        f"📌 <b>근거</b>\n{reasons}",
        f"• ADX <code>{analysis['adx']:.1f}</code> · RSI 1H <code>{analysis['rsi1h']:.0f}</code> / 15M <code>{analysis['rsi15']:.0f}</code>"
        f" · 거래량 <code>{analysis['volume_surge']:.2f}배</code> · EMA21 거리 <code>{analysis['ema_distance_atr']:.2f} ATR</code>",
    ]
    # 자동봇 기준은 맨 위 배지로 올렸으니 실험 블록에서는 빼서 중복을 없앤다
    exp_lines = [x for x in exp_block.strip().splitlines() if x and not x.startswith("🤖")]
    if exp_lines:
        lines += [""] + exp_lines
    if record:
        lines += ["", record]
    msg = "\n".join(lines) + (ai_block or "")
    msg += (f"\n\n📊 <a href='{SIGNAL_DASH}'>대시보드</a>"
            f"\n<i>v{version} 가상 추적 전용 · TP/종료 알림은 이 메시지에 답장으로 옵니다</i>")
    return msg


def close_extra(info: Dict[str, Any], trade: Dict[str, Any]) -> str:
    """종료 카드에 붙일 MFE/MAE·누적 한 줄."""
    b = _bot()
    try:
        entry = b.safe_float(info["entry_price"])
        risk = b.safe_float(info["risk"])
        d = info["direction"]
        mfe = b.r_move(d, entry, b.safe_float(info.get("max_fav"), entry), risk)
        mae = b.r_move(d, entry, b.safe_float(info.get("max_adv"), entry), risk)
        line = f"\n📏 최대 유리 <code>{mfe:+.2f}R</code> · 최대 불리 <code>{mae:+.2f}R</code>"
        if trade["net_r"] < 0 and mfe >= 0.8 and not info.get("tp1_reached"):
            line += "\n💡 +0.8R 이상 갔다가 손절 — 놓친 수익 사례로 기록"
        rows = _current_records()
        if rows:
            s = _summ(rows)
            line += f"\n📚 누적 {s['n']:.0f}건 · 합계 <code>{s['sum']:+.1f}R</code> · 승률 {s['wr']:.0f}% · PF {s['pf']:.2f}"
        return line
    except Exception:
        logging.exception("close extra failed")
        return ""


def period_summary_line() -> str:
    """일일 리포트용 24시간·7일 요약."""
    b = _bot()
    try:
        now = datetime.now(timezone.utc)
        rows = _current_records()
        out = []
        for label, hours in (("24시간", 24), ("7일", 168)):
            sel = [r for r in rows if (now - b.parse_iso(str(r.get("closed_at", "")), now)) <= timedelta(hours=hours)]
            s = _summ(sel)
            if s["n"]:
                out.append(f"{label} {s['n']:.0f}건 <code>{s['sum']:+.1f}R</code> (승률 {s['wr']:.0f}%)")
            else:
                out.append(f"{label} 종료 없음")
        return "🗓️ " + " · ".join(out) + f"\n📊 <a href='{SIGNAL_DASH}'>대시보드에서 전체 보기</a>"
    except Exception:
        logging.exception("period summary failed")
        return f"📊 <a href='{SIGNAL_DASH}'>대시보드</a>"


# ───────────────────────────── 차트 ─────────────────────────────
def render_signal_chart(symbol: str, info: Dict[str, Any], candles: List[Dict[str, float]], out: Path) -> bool:
    """15분봉 캔들 + EMA21 + 진입/손절/목표 구간."""
    if len(candles) < 20:
        return False
    import charts
    plt = charts._setup()
    from matplotlib.patches import Rectangle
    b = _bot()
    cs = candles[-72:]
    d = info["direction"]
    entry = b.safe_float(info["entry_price"])
    sl = b.safe_float(info["initial_stop"] or info["stop_loss"])
    tps = [b.safe_float(info[k]) for k in ("tp1", "tp2", "tp3")]
    up, dn, ink = "#1a9e5c", "#e0464e", "#333"
    fig, ax = plt.subplots(figsize=(8, 4.6), dpi=130)
    n = len(cs)
    for i, c in enumerate(cs):
        col = up if c["c"] >= c["o"] else dn
        ax.vlines(i, c["l"], c["h"], color=col, lw=0.9)
        lo, hi = sorted((c["o"], c["c"]))
        ax.add_patch(Rectangle((i - 0.32, lo), 0.64, max(hi - lo, entry * 1e-5), color=col, lw=0))
    closes = [c["c"] for c in candles]
    ema = b.ema_series(closes, 21)[-n:]
    ax.plot(range(n), ema, color="#257de0", lw=1.4, label="EMA21 (15M)")
    x0, x1 = n - 0.5, n + 14
    ax.add_patch(Rectangle((x0, min(entry, sl)), x1 - x0, abs(entry - sl), color=dn, alpha=0.13, lw=0))
    ax.add_patch(Rectangle((x0, min(entry, tps[2])), x1 - x0, abs(tps[2] - entry), color=up, alpha=0.10, lw=0))
    for price, label, col, ls in ((entry, "진입", ink, "-"), (sl, "SL", dn, "--"),
                                  (tps[0], "TP1", up, ":"), (tps[1], "TP2", up, ":"), (tps[2], "TP3", up, "--")):
        ax.hlines(price, 0, x1, color=col, lw=1.1, ls=ls)
        pct = b.pct_move(d, entry, price)
        ax.text(x1 + 0.3, price, f"{label} {b.fmt_price(price)}" + (f" ({pct:+.1f}%)" if label != "진입" else ""),
                va="center", fontsize=8.5, color=col)
    ax.set_xlim(-1, x1 + 11)
    lo = min(min(c["l"] for c in cs), sl, tps[2])
    hi = max(max(c["h"] for c in cs), sl, tps[2])
    pad = (hi - lo) * 0.06
    ax.set_ylim(lo - pad, hi + pad)
    step = max(n // 6, 1)
    ticks = list(range(0, n, step))
    kst = timezone(timedelta(hours=9))
    ax.set_xticks(ticks)
    ax.set_xticklabels([datetime.fromtimestamp(cs[i]["t"], kst).strftime("%H:%M") for i in ticks], fontsize=8)
    ax.tick_params(axis="y", labelsize=8)
    ax.spines["right"].set_visible(False)
    title = f"{symbol.replace('_USDT', '')}  {'롱' if d == 'LONG' else '숏'}  · 15분봉 (KST)"
    ax.set_title(title, loc="left", fontsize=11, color=ink)
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return True


def send_signal_chart(symbol: str, info: Dict[str, Any], reply_to: Optional[int]) -> None:
    b = _bot()
    try:
        now_ts = int(datetime.now(timezone.utc).timestamp())
        candles = b.fetch_completed_candles(symbol, "15m", 900, now_ts, limit=100)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{symbol}.png"
            if render_signal_chart(symbol, info, candles, path):
                send_photo(path, reply_to=reply_to)
    except Exception:
        logging.exception("signal chart failed for %s", symbol)


# ───────────────────────────── 시장 스캐너 ─────────────────────────────
BTC_KO = {"LONG": "상승", "SHORT": "하락", "FLAT": "횡보"}


def scanner_block(state: Dict[str, Any]) -> str:
    """리포트 이후 스캔에서 후보가 어디서 탈락했는지 — 시그널이 왜 없는지 설명."""
    agg = state.get("scan_agg") or {}
    analyzed = int(agg.get("analyzed", 0))
    if not agg.get("runs"):
        return ""
    funnel = sorted((agg.get("funnel") or {}).items(), key=lambda kv: kv[1], reverse=True)
    btc = agg.get("btc") or {}
    btc_main = max(btc, key=btc.get) if btc else "FLAT"
    lines = [f"🔭 <b>시장 스캐너</b> (스캔 {agg['runs']}회 · 후보 분석 {analyzed}건 → 통과 {agg.get('qualified', 0)}건)",
             f"BTC 1H 방향: 주로 <b>{BTC_KO.get(btc_main, btc_main)}</b>"]
    if analyzed and funnel:
        lines.append("주요 탈락 사유:")
        for key, value in funnel[:4]:
            lines.append(f"• {html.escape(key)} <code>{value / analyzed * 100:.0f}%</code>")
        top = funnel[0][0]
        if top == "1H 추세 불일치" and funnel[0][1] / analyzed >= 0.6:
            lines.append("💤 대부분 1H 추세가 없는 횡보장 — 눌림목 전략은 쉬는 게 정상입니다.")
    return "\n".join(lines)


# ───────────────────────────── 주간 리포트 ─────────────────────────────
EXIT_KO = {"SL": "손절", "TRAILING_STOP": "트레일링", "TP2_PROTECT": "TP2 보호", "TP3": "TP3",
           "ROTATE": "회전", "TIME_STOP": "타임스탑"}


def weekly_report() -> str:
    b = _bot()
    now = datetime.now(timezone.utc)
    rows = [r for r in _current_records()
            if (now - b.parse_iso(str(r.get("closed_at", "")), now)) <= timedelta(days=7)]
    if not rows:
        return ""
    s = _summ(rows)
    lines = [f"🗓️ <b>[코인] 주간 시그널 리포트</b> <i>최근 7일 · {(now + timedelta(hours=9)).strftime('%m-%d')} KST 기준</i>", LINE,
             f"종료 <b>{s['n']:.0f}건</b> · 합계 <code>{s['sum']:+.1f}R</code> · 평균 <code>{s['avg']:+.2f}R</code>",
             f"승률 {s['wr']:.0f}% · PF {s['pf']:.2f}"]
    for label, cond in (("🟢 롱", lambda r: r.get("direction") == "LONG"),
                        ("🔴 숏", lambda r: r.get("direction") == "SHORT"),
                        ("🤖 기준통과", lambda r: _auto_pass(r) == 1),
                        ("➖ 기준미달", lambda r: _auto_pass(r) == 0)):
        g = _summ([r for r in rows if cond(r)])
        if g["n"]:
            lines.append(f"{label} {g['n']:.0f}건 <code>{g['sum']:+.1f}R</code> (승률 {g['wr']:.0f}%)")
    reasons: Dict[str, List[float]] = {}
    for r in rows:
        reasons.setdefault(r.get("exit_reason", ""), []).append(float(r["net_r"]))
    lines.append("종료 유형: " + " · ".join(
        f"{EXIT_KO.get(k, k)} {len(v)}" for k, v in sorted(reasons.items(), key=lambda kv: -len(kv[1]))))
    ranked = sorted(rows, key=lambda r: float(r["net_r"]), reverse=True)
    def nm(r): return f"{r['symbol'].replace('_USDT', '')} {'롱' if r.get('direction') == 'LONG' else '숏'} <code>{float(r['net_r']):+.2f}R</code>"
    lines.append("🏅 베스트: " + ", ".join(nm(r) for r in ranked[:3]))
    lines.append("🥀 워스트: " + ", ".join(nm(r) for r in ranked[-3:][::-1] if float(r["net_r"]) < 0) if float(ranked[-1]["net_r"]) < 0 else "🥀 워스트: 손실 없음")
    missed = [r for r in rows if float(r["net_r"]) < 0 and b.safe_float(r.get("mfe_r")) >= 0.8]
    if missed:
        lines.append(f"💡 +0.8R 이상 갔다가 손실로 끝난 건 {len(missed)}건")
    lines.extend(_research_lines())
    lines.append(f"\n📊 <a href='{SIGNAL_DASH}'>대시보드에서 자세히</a>")
    return "\n".join(lines)


EXP_ST_KO = {"wip": "1차", "recheck": "재확인", "adopt": "채택 후보", "drop": "치움"}


def _research_lines() -> List[str]:
    """주간 리포트 끝: 실험 단계(1차·재확인·채택·치움) + 필터 검증 한 줄 (12/23 연구 개선 대기열 a)."""
    try:
        import dashboard
        exp = dashboard.experiment_board() or {}
        rej = dashboard.reject_board() or {}
    except Exception:
        logging.exception("weekly research lines failed")
        return []
    out = []
    items = exp.get("list") or []
    if items:
        parts = []
        for x in items:
            st = x.get("st", "wip")
            n = x.get("cp") if st in ("recheck", "adopt") else x.get("np")
            parts.append(f"{x.get('n', x.get('k'))} {EXP_ST_KO.get(st, st)}({n or 0}/{30})")
        out.append("🧪 실험: " + " · ".join(parts))
    rows = [r for r in (rej.get("rows") or []) if r.get("n", 0) >= 30]
    if rows:
        good = [f"{r['k']} {r['avg']:+.2f}R" for r in rows if r["avg"] <= -0.1]
        bad = [f"{r['k']} {r['avg']:+.2f}R" for r in rows if r["avg"] >= 0.1]
        line = "🔎 필터 검증(걸러진 신호가 들어갔다면): "
        line += ("잘 거름 " + ", ".join(good)) if good else "잘 거름 없음"
        if bad:
            line += " / 좋은 신호 막음 " + ", ".join(bad)
        out.append(line)
    return out
