"""공개 성적 대시보드 (GitHub Pages).

시그널 봇 가상 기록(trades.csv), 새 전략 기록 모드(ict_trades.csv),
자동매매 실계좌 기록(auto_state.json, 워크플로가 Actions 캐시에서 복원)을 사용한다.
실계좌 잔고·손익 공개는 사용자 결정 (2026-12-06). 잔고는 수동 거래 포함 계좌 전체.
사용: python dashboard.py [출력폴더=site]
"""
import csv
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import bot

MIN_VERSION = 5
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "site")


def auto_pass(r):
    """자동봇 진입 기준(점수·ADX·거래량·추격 제외)을 통과한 시그널인지. 판단 불가면 None."""
    try:
        import auto_trader as at
        a = {"score": bot.safe_float(r.get("score")), "adx": bot.safe_float(r.get("adx_1h")),
             "volume_surge": bot.safe_float(r.get("volume_surge")),
             "rsi15": bot.safe_float(r.get("rsi_15m")), "rsi1h": bot.safe_float(r.get("rsi_1h"))}
        if not r.get("score"):
            return None
        return int(a["score"] >= at.STRICT_MIN_SCORE and a["adx"] >= at.STRICT_MIN_ADX
                   and a["volume_surge"] >= at.min_volume_for(r["symbol"]) and not at.is_chasing(r["direction"], a))
    except Exception:
        return None


def trade_detail(r):
    """상세 화면용: 진입·종료가, 손절 폭(risk), 보유시간, 최대 유리/불리. 계산 못 하면 빈 값."""
    f = bot.safe_float
    entry, exitp = f(r.get("entry_price")), f(r.get("exit_price"))
    risk = None
    if r.get("exit_reason") == "SL" and entry and exitp and entry != exitp:
        risk = abs(entry - exitp)
    else:
        fee_r = f(r.get("gross_r")) - f(r.get("net_r"))  # 수수료 R = 0.001 × 진입가 / risk
        if fee_r > 0.005 and entry:
            risk = bot.FEE_ROUNDTRIP * entry / fee_r
    out = {"sym": r["symbol"], "en": float(f"{entry:.6g}") or None, "ex": float(f"{exitp:.6g}") or None,
           "rk": float(f"{risk:.6g}") if risk else None,
           "h": round(f(r.get("holding_hours")), 2) if r.get("holding_hours") not in (None, "") else None}
    if r.get("mfe_r") not in (None, ""):
        out["mf"] = round(f(r.get("mfe_r")), 2)
        out["ma"] = round(f(r.get("mae_r")), 2)
    return out


def grade_map():
    """AI 분석팀이 진입 때 매긴 등급 (team/grade_log.csv). (심볼, 진입시각 분 단위) → 등급"""
    out = {}
    try:
        with Path("team/grade_log.csv").open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("market") == "crypto" and r.get("grade") not in (None, "", "-"):
                    out[(r["symbol"], r["id"].split("-", 2)[-1][:16])] = r["grade"]
    except OSError:
        pass
    return out


def signal_rows():
    rows = []
    grades = grade_map()
    for r in bot.read_trade_csv():
        v = int(bot.safe_float(r.get("strategy_version")))
        if v < MIN_VERSION:
            continue
        rows.append({"t": str(r["closed_at"])[:19] + "Z", "s": r["symbol"].replace("_USDT", ""),
                     "d": "L" if r["direction"] == "LONG" else "S", "c": r.get("category", ""),
                     "r": round(float(r["net_r"]), 3), "x": r.get("exit_reason", ""), "v": v,
                     "e": str(r.get("entry_time", ""))[:19] + "Z", "a": auto_pass(r),
                     "sc": int(bot.safe_float(r.get("score"))) if r.get("score") else None,
                     "gr": grades.get((r["symbol"], str(r.get("entry_time", ""))[:16])),
                     **trade_detail(r)})
    rows.sort(key=lambda x: x["t"])
    return rows


def ict_rows():
    path = Path("ict_trades.csv")
    rows = []
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows.append({"t": r["closed_at"][:19] + "Z", "s": r["symbol"].replace("_USDT", ""),
                             "d": "L" if r["direction"] == "LONG" else "S", "c": r.get("category", ""),
                             "r": round(bot.safe_float(r.get("net_r")), 3), "x": r.get("exit_reason", ""),
                             "g": r.get("grade", "")})
    rows.sort(key=lambda x: x["t"])
    return rows


def ict_open():
    try:
        st = json.loads(Path("ict_state.json").read_text(encoding="utf-8"))
        return len(st.get("open", {}))
    except (OSError, ValueError):
        return 0


def one_r_usdt(h):
    """거래 1건의 1R 금액(USDT). 실제 체결 기준 → 계획값 → 옛 기록은 손익 ÷ R 로 역산."""
    for k in ("risk_real", "risk_usdt"):
        v = bot.safe_float(h.get(k))
        if v > 0:
            return round(v, 4)
    p, r = h.get("pnl"), h.get("r")
    if p is not None and r not in (None, 0):
        return round(abs(float(p) / float(r)), 4)
    return None


def auto_data():
    try:
        st = json.loads(Path("auto_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    f = bot.safe_float
    hist = []
    for h in st.get("history", []):
        hist.append({"t": str(h.get("closed_at", ""))[:19] + "Z", "s": str(h.get("symbol", "")).replace("_USDT", ""),
                     "d": "L" if h.get("direction") == "LONG" else "S", "x": h.get("reason", ""),
                     "c": bot.get_asset_category(str(h.get("symbol", ""))),
                     "r": None if h.get("r") is None else round(float(h["r"]), 3),
                     "p": None if h.get("pnl") is None else round(float(h["pnl"]), 2),
                     "en": h.get("entry"), "ex": h.get("exit"), "lv": h.get("leverage"),
                     "et": str(h.get("entry_time") or "")[:19] + ("Z" if h.get("entry_time") else ""),
                     "tp1": bool(h.get("tp1")), "eq": h.get("eq"), "ru": one_r_usdt(h)})
    hist.sort(key=lambda x: x["t"])
    eq = [[str(t)[:19] + "Z", round(float(v), 2)] for t, v in st.get("equity_log", [])]
    opn = []
    for sym, p in (st.get("positions") or {}).items():
        entry = f(p.get("entry_price"))
        opn.append({"sym": sym, "s": sym.replace("_USDT", ""), "d": "L" if p.get("direction") == "LONG" else "S",
                    "c": bot.get_asset_category(sym), "e": entry, "t": str(p.get("entry_time", ""))[:19] + "Z",
                    "sl": f(p.get("stop")), "risk": f(p.get("risk")), "tp": [f(p.get("tp1")), f(p.get("tp2")), f(p.get("tp3"))],
                    "lv": int(f(p.get("leverage"))), "sc": p.get("score"),
                    "tp1": bool(p.get("tp1_reached")), "tp2": bool(p.get("tp2_reached")),
                    "notional": round(f(p.get("margin")) * f(p.get("leverage")), 4),
                    "risk_usdt": round(f(p.get("risk_usdt")) or f(p.get("equity_at_entry")) * f(p.get("risk_pct"), 3) / 100.0, 4),
                    "eq": round(f(p.get("equity_at_entry")), 2) or None})
    brake = st.get("brake") or {}
    try:
        import auto_trader as at
        dl = {"r": round(at.daily_loss_r(st, datetime.now(timezone.utc)), 2), "lim": at.DAILY_LOSS_LIMIT_R}
        minsc = at.STRICT_MIN_SCORE
    except Exception:
        dl, minsc = None, None
    return {"dl": dl, "minsc": minsc, "history": hist, "equity": eq, "open": opn, "brake": brake.get("level", ""),
            "brake_since": brake.get("since", ""), "foreign": sorted((st.get("foreign") or {}).keys()),
            "manual": [{"sym": k, "s": k.replace("_USDT", ""), "d": "L" if v.get("d") == "LONG" else "S", "e": v.get("entry"),
                        "lv": v.get("lev"), "upnl": v.get("upnl"), "liq": v.get("liq"), "value": v.get("value"),
                        "margin": v.get("margin"), "at": v.get("at"),
                        # 수량(코인 개수) = 명목가치 / 기록 시점 가격 → 화면에서 현재가로 손익 다시 계산
                        "q": round(f(v.get("value")) / f(v.get("mark")), 8) if f(v.get("mark")) > 0 else None}
                       for k, v in (st.get("foreign_info") or {}).items() if k in (st.get("foreign") or {})]}


def signal_slots():
    """시그널 봇 현재 가상 보유 (gate_state.json). 앱은 실행 중에 저장소의 최신 파일로 다시 읽는다."""
    try:
        st = json.loads(Path("gate_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return slots_from_state(st)


def signal_scan():
    """시그널 봇 마지막 스캔 결과 (왜 시그널이 없는지 표시용)."""
    try:
        return json.loads(Path("gate_state.json").read_text(encoding="utf-8")).get("last_scan")
    except (OSError, ValueError):
        return None


def slots_from_state(st):
    out = []
    for sym, p in (st.get("active_slots") or {}).items():
        f = bot.safe_float
        entry = f(p.get("entry_price"))
        stop0 = f(p.get("initial_stop")) or f(p.get("stop_loss"))
        out.append({"sym": sym, "s": sym.replace("_USDT", ""), "d": "L" if p.get("direction") == "LONG" else "S",
                    "c": bot.get_asset_category(sym), "e": entry, "t": str(p.get("entry_time", ""))[:19] + "Z",
                    "sl": f(p.get("stop_loss")), "risk": abs(entry - stop0), "tp": [f(p.get("tp1")), f(p.get("tp2")), f(p.get("tp3"))],
                    "lv": int(f(p.get("leverage"))), "sc": p.get("score"), "rq": p.get("required_score"), "tp1": bool(p.get("tp1_reached")),
                    "tp2": bool(p.get("tp2_reached")), "why": p.get("reasons") or [],
                    "ai": (p.get("ai") or {}).get("verdict", ""), "gr": (p.get("team") or {}).get("grade")})
    return out


EXP_N = 30        # 판정에 필요한 통과 건수
EXP_MIN_FAIL = 10  # 미달이 이보다 적으면 '거의 다 통과' = 거르는 효과 없음
EXP_DIFF = 0.1     # 통과 평균 - 미달 평균 이 이 이상이어야 유망


def exp_stage(seq):
    """실험 단계 판정 (시간순). 통과 30건까지 = 1차, 그 뒤 = 재확인.
    1차에서 유망(차이 ≥ +0.1R)이면 그 뒤 새 데이터로 30건 더 재확인해야 채택 후보.
    1차에서 효과 없음·차이 작음, 또는 재확인 실패면 끝 → 화면에서 '끝난 실험'으로 치움 (연구 때 코드에서도 뺌)."""
    seq = sorted(seq)
    avg = lambda v: round(sum(v) / len(v), 3) if v else None
    n_pass, cut = 0, len(seq)
    for i, (_, ok, _) in enumerate(seq):
        n_pass += ok
        if n_pass >= EXP_N:
            cut = i + 1
            break
    d, c = seq[:cut], seq[cut:]
    dp, df = [r for _, ok, r in d if ok], [r for _, ok, r in d if not ok]
    cp, cf = [r for _, ok, r in c if ok], [r for _, ok, r in c if not ok]
    out = {"cp": len(cp), "cap": avg(cp), "cf": len(cf), "caf": avg(cf), "dap": avg(dp), "daf": avg(df)}
    if len(dp) < EXP_N:
        return {**out, "st": "wip"}
    if len(df) < EXP_MIN_FAIL:
        return {**out, "st": "drop", "why": f"미달 {len(df)}건뿐 — 거의 다 통과해서 거르는 효과 없음"}
    diff = avg(dp) - avg(df)
    if diff <= -EXP_DIFF:
        return {**out, "st": "drop", "why": f"통과 {avg(dp):+.2f}R < 미달 {avg(df):+.2f}R"}
    if diff < EXP_DIFF:
        return {**out, "st": "drop", "why": f"차이 작음 ({diff:+.2f}R)"}
    if len(cp) < EXP_N:
        return {**out, "st": "recheck"}
    # 12/12: 재확인 기간에 미달이 너무 적으면(한쪽 장세라 거의 다 통과) 비교 자체가 안 됨 → 치우지 않고 계속 모음
    # (BTC 4H 가 미달 2건으로 '재확인 실패' 처리됐지만 같은 기간 lab 재계산은 통과 +0.05R vs 미달 -0.58R 이었음)
    if len(cf) < EXP_MIN_FAIL // 2:
        return {**out, "st": "recheck", "why": f"미달 {len(cf)}건 — 비교하려면 {EXP_MIN_FAIL // 2}건 필요, 계속 모음"}
    if avg(cp) - avg(cf) >= EXP_DIFF and avg(cp) > 0:
        return {**out, "st": "adopt", "why": f"재확인 통과 {avg(cp):+.2f}R vs 미달 {avg(cf):+.2f}R"}
    return {**out, "st": "drop", "why": f"재확인 실패 ({avg(cp):+.2f}R vs {avg(cf) if cf else 0:+.2f}R)"}


def experiment_board():
    """실험 현황: experiments.csv(진입 시 판정) + trades.csv(종료 결과)를 entry_time·symbol 로 합쳐 실험별 성적."""
    path = Path("experiments.csv")
    if not path.exists():
        return None
    try:
        import experiments as ex
        meta = {e.key: (e.name, e.since) for e in ex.EXPERIMENTS}
    except Exception:
        meta = {}
    closed = {}
    for r in bot.read_trade_csv():
        closed[(str(r.get("entry_time", ""))[:16], r["symbol"])] = (float(bot.safe_float(r.get("net_r"))), auto_pass(r))
    stats, n_rows, n_closed = {}, 0, 0
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            n_rows += 1
            try:
                tags = json.loads(row.get("tags") or "{}")
            except ValueError:
                continue
            res = closed.get((row["entry_time"][:16], row["symbol"]))
            if res:
                n_closed += 1
            for k, ok in tags.items():
                st = stats.setdefault(k, {"pass": [], "fail": [], "open": 0, "apass": []})
                if ok is None:
                    continue
                if res is None:
                    st["open"] += 1
                    continue
                st.setdefault("seq", []).append((row["entry_time"][:19], bool(ok), res[0]))
                st["pass" if ok else "fail"].append(res[0])
                if ok and res[1] == 1:
                    st["apass"].append(res[0])
    try:   # 자동매매 실거래 (수수료·체결 포함 진짜 결과) — 실험별로 따로 표시 (nr/ar), 게이지에는 안 섞음
        ast = json.loads(Path("auto_state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ast = {}
    for h in ast.get("history", []):
        if h.get("r") is None:
            continue
        for k, ok in (h.get("tags") or {}).items():
            if ok:
                stats.setdefault(k, {"pass": [], "fail": [], "open": 0, "apass": []}).setdefault("real", []).append(float(h["r"]))
    for sr in shadow_results():   # 그림자 결과도 같은 실험 게이지에 합산 (sp = 그중 그림자 건수)
        for k, ok in sr["tags"].items():
            if ok is None:
                continue
            st = stats.setdefault(k, {"pass": [], "fail": [], "open": 0, "apass": []})
            st["pass" if ok else "fail"].append(sr["r"])
            st.setdefault("seq", []).append((sr["e"][:19], bool(ok), sr["r"]))
            st["sp" if ok else "sf"] = st.get("sp" if ok else "sf", 0) + 1
            if ok and sr["a"] == 1:
                st["apass"].append(sr["r"])
    out = []
    order = list(meta) + [k for k in stats if k not in meta]
    for k in order:
        if k not in meta:     # 끝난(제거된) 실험은 표시하지 않음
            continue
        st = stats.get(k, {"pass": [], "fail": [], "open": 0, "apass": []})
        avg = lambda v: round(sum(v) / len(v), 3) if v else None
        out.append({**exp_stage(st.get("seq", [])),
                    "k": k, "n": meta[k][0], "since": meta[k][1], "np": len(st["pass"]), "nf": len(st["fail"]),
                    "ap": avg(st["pass"]), "af": avg(st["fail"]), "wp": round(sum(x > 0 for x in st["pass"]) / len(st["pass"]), 3) if st["pass"] else None,
                    "naa": len(st["apass"]), "aa": avg(st["apass"]), "open": st["open"], "sp": st.get("sp", 0), "sf": st.get("sf", 0),
                    "nr": len(st.get("real", [])), "ar": avg(st.get("real", []))})
    return {"rows": n_rows, "closed": n_closed, "list": out}


def team_grades():
    """AI 분석팀 등급별 실제 성적 (team/scorecard.json 의 by_grade.crypto)."""
    try:
        d = json.loads(Path("team/scorecard.json").read_text(encoding="utf-8"))
        return {"g": d["by_grade"]["crypto"], "at": d.get("generated_at", "")}
    except Exception:
        return None


def shadow_results():
    """그림자 기록 중 결과가 나온 것 (shadow_resolve.py 가 5분봉 재생으로 계산, 현행 청산 규칙)."""
    path, out = Path("shadow_results.csv"), []
    if not path.exists():
        return out
    from datetime import timedelta
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                et = bot.parse_iso(r["entry_time"])
                tags = json.loads(r.get("tags") or "{}")
            except Exception:
                continue
            out.append({"e": str(r["entry_time"])[:19] + "Z", "t": (et + timedelta(hours=bot.safe_float(r.get("hours")))).isoformat()[:19] + "Z",
                        "s": r["symbol"].replace("_USDT", ""), "d": "L" if r["direction"] == "LONG" else "S",
                        "c": r.get("category", ""), "r": round(bot.safe_float(r.get("net_r")), 3), "x": r.get("exit", ""),
                        "a": int(r["auto_ok"]) if r.get("auto_ok") in ("0", "1") else None, "tags": tags})
    out.sort(key=lambda x: x["t"])
    return out


def reject_board():
    """필터 탈락 신호의 결과 (reject_results.csv): 필터마다 탈락시킨 신호가 들어갔다면 평균 몇 R 이었나."""
    path, by = Path("reject_results.csv"), {}
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            by.setdefault(r.get("stage") or "?", []).append(bot.safe_float(r.get("net_r")))
    pend = 0
    if Path("reject_signals.csv").exists():
        with Path("reject_signals.csv").open(encoding="utf-8") as f:
            pend = max(0, sum(1 for _ in f) - 1 - sum(len(v) for v in by.values()))
    rows = [{"k": k, "n": len(v), "avg": round(sum(v) / len(v), 3), "w": round(sum(x > 0 for x in v) / len(v), 3)}
            for k, v in by.items()]
    rows.sort(key=lambda x: -x["n"])
    return {"rows": rows, "pending": pend}


def desk_room(limit: int = 30):
    """AI 리서치 데스크 회의 기록 (ai_desk_log.jsonl) + 실제 결과(trades.csv) — 연구 탭 'AI 회의실'."""
    path = Path("ai_desk_log.jsonl")
    if not path.exists():
        return None
    try:
        import ai_desk
        ok_fn = ai_desk.point_ok
    except Exception:
        ok_fn = lambda p, ev: None  # noqa: E731
    meets = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            meets.append(json.loads(line))
        except ValueError:
            continue
    trades = {}
    for r in bot.read_trade_csv():
        trades.setdefault((r["symbol"], r["direction"]), []).append(r)
    try:
        active = json.loads(Path("gate_state.json").read_text(encoding="utf-8")).get("active_slots") or {}
    except (OSError, ValueError):
        active = {}

    def outcome(m):
        at = bot.parse_iso(m.get("at", ""))
        for r in trades.get((m.get("symbol"), m.get("direction")), []):
            if abs((bot.parse_iso(r["entry_time"], at) - at).total_seconds()) <= 900:
                return {"r": round(bot.safe_float(r.get("net_r")), 3), "why": r.get("exit_reason"), "h": round(bot.safe_float(r.get("holding_hours")), 1)}
        a = active.get(m.get("symbol"))
        if a and a.get("direction") == m.get("direction"):
            return {"open": True}
        return None

    def pts(rep, ev):
        if not rep:
            return None
        return {"s": rep.get("stance"), "c": rep.get("confidence"),
                "p": [{"t": x.get("t"), "ev": x.get("ev", []), "ok": ok_fn(x, ev)} for x in rep.get("points", [])]}

    out, score = [], {"ENTER": [], "SKIP": []}
    for m in meets:
        ev = m.get("evidence") or []
        lead = m.get("lead") or {}
        res = outcome(m)
        if lead.get("stance") in score and res and "r" in res:
            score[lead["stance"]].append(res["r"])
        out.append({"at": m.get("at"), "sym": m.get("symbol"), "dir": m.get("direction"), "ev": ev,
                    "roles": {k: pts(v, ev) for k, v in (m.get("reports") or {}).items()},
                    "lead": pts(lead, ev), "v": m.get("verified"), "res": res})
    avg = lambda v: round(sum(v) / len(v), 3) if v else None  # noqa: E731
    return {"n": len(out), "list": out[-limit:][::-1],
            "score": {k: {"n": len(v), "avg": avg(v)} for k, v in score.items()}}


def shadow_info():
    """그림자 기록 (shadow_signals.csv): 슬롯·테마 제한으로 못 잡은 신호. 결과는 연구에서 계산."""
    path = Path("shadow_signals.csv")
    if not path.exists():
        return {"n": 0, "why": {}, "last": None}
    why, n, last = {}, 0, None
    with path.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            n += 1
            k = (r.get("why") or "").split("(")[0]
            why[k] = why.get(k, 0) + 1
            last = r.get("entry_time")
    return {"n": n, "why": why, "last": last}


def load_updates():
    """업데이트 기록 (updates.json, 최신순). 기능을 바꿀 때마다 맨 위에 한 항목씩 추가한다."""
    p = Path(__file__).with_name("updates.json")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return []


def load_board():
    """연구 진행판 (research_board.json). 연구 세션이 매 회 갱신한다."""
    p = Path(__file__).with_name("research_board.json")
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main():
    data = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "version": bot.STRATEGY_VERSION, "signal": signal_rows(), "ict": ict_rows(), "ict_open": ict_open(),
            "auto": auto_data(), "slots": signal_slots(), "scan": signal_scan(), "updates": load_updates(), "exp": experiment_board(), "board": load_board(),
            "team": team_grades(), "shadow": shadow_info(), "reject": reject_board(), "desk": desk_room()}
    data["shadowRows"] = [{k: v for k, v in r.items() if k != "tags"} for r in shadow_results()]
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = Path(__file__).with_name("dashboard_template.html").read_text(encoding="utf-8")
    html = html.replace("/*__DATA__*/null", blob)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(html, encoding="utf-8")
    (OUT / "data.json").write_text(blob, encoding="utf-8")  # 앱이 새로고침 없이 최신 기록을 다시 받음
    web = Path(__file__).with_name("web")
    if web.is_dir():
        shutil.copytree(web, OUT, dirs_exist_ok=True)  # 앱 설치(PWA) 파일: manifest·sw·아이콘
    auto = data["auto"]
    print(f"dashboard: 시그널 {len(data['signal'])}건 · ICT {len(data['ict'])}건 · "
          f"자동매매 {len(auto['history']) if auto else '없음'} → {OUT / 'index.html'}")


if __name__ == "__main__":
    main()
