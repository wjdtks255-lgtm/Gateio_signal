"""AI 분석팀 퀀트 검증가 (코인): 같은 조건의 과거 성적으로 팀 등급을 매긴다.

규칙 점수가 높다고 성과가 좋은 게 아니어서(v6 기준 점수 5 롱 평균 -0.43R 등),
등급은 점수가 아니라 '같은 전략 버전·방향·점수였던 과거 거래'의 실제 결과로 정한다.

bot.py 와 team/editor.py 가 함께 쓴다. 표준 라이브러리만 사용.
"""
from __future__ import annotations

import csv
import html
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent

# bot.py BASE_CSV_FIELDS (trades.csv 에는 머리줄이 없음)
TRADE_FIELDS = [
    "closed_at", "symbol", "direction", "category", "leverage",
    "entry_time", "entry_price", "exit_price", "exit_reason",
    "holding_hours", "gross_r", "net_r", "mfe_r", "mae_r",
    "leverage_pct", "outcome",
]

MIN_N = 20          # 이보다 적으면 등급 없음 (표본 부족)
GRADE_A_R = 0.20    # 평균 +0.20R 이상
GRADE_B_R = 0.0     # 평균 0R 이상
POOL_FROM_VERSION = 5  # 현재 버전 표본이 부족하면 v5(점수 체계 개편) 이후를 합쳐서 본다


def _f(x: Any) -> Optional[float]:
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load_history(root: Path = ROOT) -> List[Dict[str, Any]]:
    """trades.csv(결과) 와 trades_audit.csv(진입 시 점수)를 closed_at+symbol 로 묶는다."""
    trades_path, audit_path = root / "trades.csv", root / "trades_audit.csv"
    if not trades_path.exists() or not audit_path.exists():
        return []
    results: Dict[tuple, Dict[str, Any]] = {}
    with trades_path.open(encoding="utf-8") as fh:
        for row in csv.reader(fh):
            if not row or row[0] == "closed_at":
                continue
            d = dict(zip(TRADE_FIELDS, row))
            results[(d["closed_at"], d["symbol"])] = d
    out = []
    with audit_path.open(encoding="utf-8") as fh:
        for a in csv.DictReader(fh):
            t = results.get((a.get("closed_at"), a.get("symbol")))
            r = _f(t.get("net_r")) if t else None
            ver, score = _f(a.get("strategy_version")), _f(a.get("score"))
            if r is None or ver is None or score is None:
                continue
            out.append({"version": int(ver), "score": int(score),
                        "direction": str(t.get("direction") or "").upper(), "net_r": r})
    return out


def _summ(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(rows)
    if not n:
        return {"n": 0, "win_rate": None, "avg_r": None}
    return {"n": n,
            "win_rate": round(sum(r["net_r"] > 0 for r in rows) / n, 3),
            "avg_r": round(sum(r["net_r"] for r in rows) / n, 3)}


def similar(history: List[Dict[str, Any]], version: Any, score: Any, direction: str) -> Dict[str, Any]:
    v, s, d = _f(version), _f(score), str(direction or "").upper()
    if v is None or s is None:
        return {"n": 0, "win_rate": None, "avg_r": None, "basis": None}
    v, s = int(v), int(s)
    same = [r for r in history if r["version"] == v and r["score"] == s and r["direction"] == d]
    if len(same) >= MIN_N or v < POOL_FROM_VERSION:
        return {**_summ(same), "basis": f"v{v}"}
    pooled = [r for r in history if POOL_FROM_VERSION <= r["version"] <= v
              and r["score"] == s and r["direction"] == d]
    return {**_summ(pooled), "basis": f"v{POOL_FROM_VERSION}~v{v}"}


def grade(stats: Dict[str, Any]) -> Optional[str]:
    if not stats or stats.get("n", 0) < MIN_N or stats.get("avg_r") is None:
        return None
    if stats["avg_r"] >= GRADE_A_R:
        return "A"
    if stats["avg_r"] >= GRADE_B_R:
        return "B"
    return "C"


GRADE_LABEL = {"A": "🅰️ A 우세", "B": "🅱️ B 보통", "C": "🅲 C 불리", None: "➖ 표본 부족"}


def telegram_block(stats: Dict[str, Any]) -> str:
    """시그널 카드에 붙일 팀 등급 줄 (HTML)."""
    g = grade(stats)
    head = f"\n\n🧑‍🤝‍🧑 <b>AI팀 등급</b> {GRADE_LABEL[g]}" + (" <i>(판정 보류)</i>" if g is None else "")
    n = stats.get("n", 0) if stats else 0
    if not n:
        return head + "\n<i>같은 조건 과거 기록 없음</i>"
    basis = html.escape(str(stats.get("basis") or ""))
    return (head + f"\n<i>같은 조건({basis}·방향·점수) 과거 {n}건 · 승률 {stats['win_rate'] * 100:.0f}%"
            f" · 평균 {stats['avg_r']:+.2f}R</i>")


def block_for(slot: Dict[str, Any], history: Optional[List[Dict[str, Any]]] = None) -> str:
    hist = load_history() if history is None else history
    return telegram_block(similar(hist, slot.get("strategy_version"), slot.get("score"), slot.get("direction")))
