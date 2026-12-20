#!/usr/bin/env python3
"""AI 분석팀 편집장 (1단계).

코인 봇(gate_state.json, ai_trades.csv)과 주식 시그널(kr_stock/signals.json)을 읽어
두 시장 공통 형식으로 team/ 폴더에 씁니다. 기존 파일은 읽기만 하고 바꾸지 않습니다.

    python3 team/editor.py [--kr-signals 경로]

결과:
    team/signals.json    진행 중 시그널 (코인 + 주식, 공통 형식)
    team/scorecard.json  AI 위원회 판정별·위원별 성적표 (코인 종료 거래 기준)
형식 설명은 team/schema.md 에 있습니다.
"""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history as team_history  # noqa: E402
import kr_grade  # noqa: E402
import grader  # noqa: E402

TEAM_VERSION = "1.3"
KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
TEAM_DIR = ROOT / "team"

COIN_MAX_SCORE = 6  # bot.py MAX_SCORE

# ai_trades.csv 의 위원별 열 이름 → 표시 이름
MEMBER_COLUMNS = {
    "gemini": "Gemini",
    "gptoss": "GPT-OSS",
    "qwen": "Qwen",
    "deepseek": "OpenRouter",
    "skeptic": "반론위원",
}


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def to_float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def rnd(value: Optional[float], digits: int = 4) -> Optional[float]:
    return None if value is None else round(value, digits)


# ───────────────────────── 코인 ─────────────────────────

def coin_team_score(slot: Dict[str, Any]) -> Dict[str, Any]:
    """팀 점수 = 규칙 점수(0~6)를 100점으로 환산.

    AI 위원회 의견은 함께 기록하지만 점수에는 넣지 않는다. ai_trades.csv 기준으로
    AI 찬성(APPROVE) 거래가 반대(REJECT) 거래보다 성과가 낫다는 근거가 아직 없기 때문.
    성적표(scorecard.json)에서 AI가 앞서는 게 확인되면 가중치를 준다.
    """
    q = to_float(slot.get("score"))
    score = None if q is None else round(max(0.0, min(q / COIN_MAX_SCORE, 1.0)) * 100)

    ai = slot.get("ai") or {}
    votes = ai.get("votes") or {}
    valid = int(ai.get("valid") or 0)
    enter = int(ai.get("enter") or 0)

    dissent = None
    for name, vote in votes.items():
        if name == "반론위원" and vote.get("reason"):
            dissent = vote["reason"]
    split = max(valid - enter, 0)
    return {
        "score": score,
        "votes": {"for": enter, "against": split, "valid": valid,
                  "verdict": ai.get("verdict"), "avg_confidence": ai.get("avg_confidence")},
        "dissent": dissent,
        "members": {
            name: {"decision": v.get("decision"), "confidence": v.get("confidence"),
                   "reason": v.get("reason")}
            for name, v in votes.items()
        },
    }


def coin_signals(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    hist = team_history.load_history(ROOT)
    for symbol, slot in (state.get("active_slots") or {}).items():
        direction = str(slot.get("direction") or "").lower()
        team = coin_team_score(slot)
        stats = team_history.similar(hist, slot.get("strategy_version"), slot.get("score"), slot.get("direction"))
        entry_time = slot.get("entry_time")
        out.append({
            "id": f"crypto-{symbol}-{entry_time}",
            "market": "crypto",
            "symbol": symbol,
            "name": symbol.replace("_USDT", ""),
            "direction": direction,
            "grade": team_history.grade(stats),
            # bot.py 가 진입 순간 슬롯에 저장한 등급 (채점은 이 값으로)
            "grade_at_entry": (slot.get("team") or {}).get("grade", team_history.grade(stats)),
            "score": team["score"],
            "similar_cases": stats,
            "rule_score": slot.get("score"),
            "rule_score_max": COIN_MAX_SCORE,
            "entry": rnd(to_float(slot.get("entry_price"))),
            "stop": rnd(to_float(slot.get("stop_loss"))),
            "targets": [rnd(to_float(slot.get(k))) for k in ("tp1", "tp2", "tp3") if slot.get(k) is not None],
            "reasons": slot.get("reasons") or [],
            "votes": team["votes"],
            "dissent": team["dissent"],
            "members": team["members"],
            "status": "active",
            "progress": {"tp1": bool(slot.get("tp1_reached")), "tp2": bool(slot.get("tp2_reached"))},
            "source": "bot.py",
            "strategy_version": slot.get("strategy_version"),
            "created_at": entry_time,
        })
    return out


# ───────────────────────── 주식 ─────────────────────────

def kr_signals(data: Dict[str, Any], quant_dir: Path) -> List[Dict[str, Any]]:
    out = []
    live = kr_grade.live_record(data.get("closed") or [])
    for item in data.get("active") or []:
        g = kr_grade.grade_signal(item, live, quant_dir)
        code = str(item.get("code") or "")
        when = f"{item.get('signal_date', '')} {item.get('signal_time', '')}".strip()
        try:
            created = datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=KST).isoformat()
        except ValueError:
            created = when or None
        entry = item.get("entry")
        out.append({
            "id": f"kr_stock-{code}-{item.get('signal_date')}",
            "market": "kr_stock",
            "symbol": code,
            "name": item.get("name"),
            "exchange": item.get("market"),
            "direction": "long",
            "grade": g["grade"],
            "score": None,
            "grade_basis": g["basis"],
            "similar_cases": g["similar_cases"],
            "type": item.get("type"),
            "entry": entry if isinstance(entry, list) else [entry],
            "stop": item.get("stop"),
            "targets": [t for t in (item.get("t1"), item.get("t2")) if t is not None],
            "reasons": item.get("reasons") or [],
            "votes": None,
            "dissent": None,
            "status": item.get("status") or "active",
            "last_price": item.get("last_price"),
            "report_url": item.get("report_url"),
            "source": "kr_stock/signals.json",
            "created_at": created,
        })
    return out


# ───────────────────────── 성적표 ─────────────────────────

def _bucket() -> Dict[str, Any]:
    return {"n": 0, "wins": 0, "sum_r": 0.0, "gross_win_r": 0.0, "gross_loss_r": 0.0}


def _add(b: Dict[str, Any], r: float, win: bool) -> None:
    b["n"] += 1
    b["wins"] += int(win)
    b["sum_r"] += r
    if r > 0:
        b["gross_win_r"] += r
    elif r < 0:
        b["gross_loss_r"] += -r


def _finish(b: Dict[str, Any]) -> Dict[str, Any]:
    n = b["n"]
    return {"n": n, "win_rate": round(b["wins"] / n, 3) if n else None,
            "avg_r": round(b["sum_r"] / n, 3) if n else None,
            "total_r": round(b["sum_r"], 2),
            "gross_win_r": round(b["gross_win_r"], 3),
            "gross_loss_r": round(b["gross_loss_r"], 3),
            "profit_factor": (round(b["gross_win_r"] / b["gross_loss_r"], 3)
                              if b["gross_loss_r"] > 0 else None)}


def _finish_cross(b: Dict[str, Any]) -> Dict[str, Any]:
    """교차표 칸 마감. 표본 100건 미만은 판정 보류로 표시한다."""
    out = _finish(b)
    out["judgeable"] = b["n"] >= 100
    return out


def _nested_finish(table: Dict[str, Dict[str, Dict[str, Any]]]) -> Dict[str, Any]:
    return {k: {kk: _finish_cross(vv) for kk, vv in sorted(v.items())}
            for k, v in sorted(table.items())}


def scorecard(ai_csv: Path) -> Dict[str, Any]:
    """판정별(찬성/반대) 성과와 위원별 '맞힌 비율'.

    위원이 맞혔다 = ENTER 했는데 이겼거나, SKIP 했는데 졌다.
    선택 편향 확인용으로 판정×방향·종목·종료 월 교차표도 함께 낸다.
    기록 전용 집계이며 거래 규칙·주문에는 영향을 주지 않는다.
    """
    by_verdict: Dict[str, Dict[str, Any]] = {}
    by_verdict_direction: Dict[str, Dict[str, Dict[str, Any]]] = {}
    by_verdict_symbol: Dict[str, Dict[str, Dict[str, Any]]] = {}
    by_verdict_month: Dict[str, Dict[str, Dict[str, Any]]] = {}
    symbol_counts: Dict[str, int] = {}
    rows = []
    members: Dict[str, Dict[str, int]] = {}
    total = _bucket()
    if ai_csv.exists():
        with ai_csv.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                r = to_float(row.get("net_r"))
                if r is None:
                    continue
                win = r > 0
                _add(total, r, win)
                verdict = (row.get("ai_verdict") or "NONE").strip() or "NONE"
                _add(by_verdict.setdefault(verdict, _bucket()), r, win)
                direction = (row.get("direction") or "").strip().lower() or "unknown"
                symbol = (row.get("symbol") or "").strip().upper() or "UNKNOWN"
                closed_at = (row.get("closed_at") or "").strip()
                month = closed_at[:7] if len(closed_at) >= 7 and closed_at[4] == "-" else "unknown"
                rows.append((r, win, verdict, direction, symbol, month))
                symbol_counts[symbol] = symbol_counts.get(symbol, 0) + 1
                for col, label in MEMBER_COLUMNS.items():
                    decision = (row.get(f"{col}_decision") or "").strip().upper()
                    if decision not in ("ENTER", "SKIP"):
                        continue
                    m = members.setdefault(label, {"n": 0, "correct": 0, "enter": 0})
                    m["n"] += 1
                    m["enter"] += int(decision == "ENTER")
                    m["correct"] += int((decision == "ENTER") == win)
    # 종목 교차표는 표본 많은 상위 10개 종목만 따로 두고 나머지는 OTHER로 묶는다.
    top_symbols = {sym for sym, _ in sorted(symbol_counts.items(),
                                            key=lambda kv: (-kv[1], kv[0]))[:10]}
    for r, win, verdict, direction, symbol, month in rows:
        _add(by_verdict_direction.setdefault(verdict, {}).setdefault(direction, _bucket()), r, win)
        sym_key = symbol if symbol in top_symbols else "OTHER"
        _add(by_verdict_symbol.setdefault(verdict, {}).setdefault(sym_key, _bucket()), r, win)
        _add(by_verdict_month.setdefault(verdict, {}).setdefault(month, _bucket()), r, win)
    return {
        "market": "crypto",
        "source": "ai_trades.csv",
        "overall": _finish(total),
        "by_ai_verdict": {k: _finish(v) for k, v in sorted(by_verdict.items())},
        "crosstab": {
            "by_verdict_direction": _nested_finish(by_verdict_direction),
            "by_verdict_symbol": _nested_finish(by_verdict_symbol),
            "by_verdict_month": _nested_finish(by_verdict_month),
            "note": "선택 편향 확인용 기록 전용 교차표. 각 칸 n·승률·평균 R·Profit Factor, "
                    "judgeable=false(표본 100건 미만)는 판정 보류. 종목은 상위 10개 외 OTHER.",
        },
        "members": {
            k: {"n": v["n"], "accuracy": round(v["correct"] / v["n"], 3) if v["n"] else None,
                "enter_rate": round(v["enter"] / v["n"], 3) if v["n"] else None}
            for k, v in sorted(members.items())
        },
        "note": "accuracy = ENTER 후 승리 또는 SKIP 후 패배 비율. 표본이 적은 항목은 참고만.",
    }


# ───────────────────────── 실행 ─────────────────────────

def write_if_changed(path: Path, payload: Dict[str, Any]) -> bool:
    """generated_at 만 바뀐 경우는 쓰지 않아 불필요한 커밋을 막는다."""
    old = load_json(path)
    if isinstance(old, dict):
        a = {k: v for k, v in old.items() if k != "generated_at"}
        b = {k: v for k, v in payload.items() if k != "generated_at"}
        if a == b:
            return False
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--kr-root", default=str(ROOT),
                    help="kr_stock/ 이 있는 폴더 (워크플로에서는 주식 브랜치 최신본을 풀어서 넘김)")
    args = ap.parse_args()
    kr_root = Path(args.kr_root)

    now = datetime.now(KST).isoformat(timespec="seconds")
    state = load_json(ROOT / "gate_state.json") or {}
    kr = load_json(kr_root / "kr_stock" / "signals.json") or {}

    signals = coin_signals(state) + kr_signals(kr, kr_root / "kr_stock" / "quant")
    signals.sort(key=lambda s: str(s.get("created_at") or ""), reverse=True)

    TEAM_DIR.mkdir(exist_ok=True)
    changed = write_if_changed(TEAM_DIR / "signals.json", {
        "team_version": TEAM_VERSION,
        "generated_at": now,
        "grade_rule": {
            "crypto": (f"같은 버전·방향·점수 과거 거래 {team_history.MIN_N}건 이상일 때 평균 "
                       f"+{team_history.GRADE_A_R}R 이상 A, 0R 이상 B, 미만 C. 부족하면 null"),
            "crypto_score": "규칙 점수(0~6)를 100점 환산 (참고용, 등급과 무관). AI 의견은 votes에만 기록",
            "kr_stock_close": (f"종가 베팅: 퀀트 백테스트 비슷한 사례(similar.py) 통과 + 거래당 평균 "
                               f"+{kr_grade.CLOSE_A}% 이상 A, 0% 초과 B, 그 외 C. 당일 데이터 갱신 전이면 null"),
            "kr_stock_swing_long": (f"단기·중장기: 같은 유형 실전 종료 {kr_grade.MIN_N_LIVE}건 이상일 때 "
                                    f"거래당 평균 +{kr_grade.LIVE_A}% 이상 A, 0% 이상 B, 미만 C. 부족하면 null")},
        "count": {"crypto": sum(s["market"] == "crypto" for s in signals),
                  "kr_stock": sum(s["market"] == "kr_stock" for s in signals)},
        "signals": signals,
    })
    log_path = TEAM_DIR / "grade_log.csv"
    added = grader.update_log(log_path, signals, now)
    changed |= bool(added)
    by_grade = grader.score_by_grade(grader.read_log(log_path), grader.crypto_results(ROOT),
                                     grader.kr_results(kr.get("closed") or []))
    changed |= write_if_changed(TEAM_DIR / "scorecard.json", {
        "team_version": TEAM_VERSION,
        "generated_at": now,
        "crypto": scorecard(ROOT / "ai_trades.csv"),
        "kr_stock": {"source": "kr_stock/signals.json closed (무효·미진입 제외, 왕복 비용 0.23% 반영)",
                     "by_type": kr_grade.live_record(kr.get("closed") or [])},
        "by_grade": by_grade,
    })
    print(f"signals: {len(signals)} (changed={changed})")


if __name__ == "__main__":
    main()
