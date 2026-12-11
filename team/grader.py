"""AI 분석팀 채점관: 진입 때 매긴 등급이 실제로 맞았는지 채점한다.

1. 편집장이 돌 때마다 처음 보는 시그널의 등급을 team/grade_log.csv 에 남긴다.
   (나중에 다시 계산한 등급이 아니라 '그때 매긴 등급'으로 채점해야 공정하다)
   코인은 bot.py 가 진입 순간 슬롯에 저장한 등급(slot["team"])을 우선 쓴다.
2. 종료된 거래와 묶어서 등급별 성적을 낸다.
   코인: trades.csv (symbol + entry_time), 주식: kr_stock/signals.json closed (code + signal_date)

이 기록은 등급 기능을 켠 뒤부터만 쌓인다. 과거 거래에 소급해서 등급을 매기면
등급 기준을 만든 데이터로 다시 채점하는 셈이라 넣지 않는다.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Dict, List, Optional

import history as team_history
import kr_grade

LOG_FIELDS = ["id", "market", "symbol", "name", "type", "direction", "grade", "first_seen"]
GRADES = ["A", "B", "C", "-"]


def read_log(path: Path) -> Dict[str, Dict[str, str]]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as fh:
        return {r["id"]: r for r in csv.DictReader(fh)}


def update_log(path: Path, signals: List[Dict[str, Any]], now: str) -> int:
    """처음 보는 시그널만 추가. 이미 있는 줄은 절대 고치지 않는다. 추가한 개수를 돌려준다."""
    log = read_log(path)
    new = []
    for s in signals:
        if s["id"] in log:
            continue
        g = s.get("grade_at_entry", s.get("grade"))
        new.append({"id": s["id"], "market": s["market"], "symbol": s["symbol"], "name": s.get("name") or "",
                    "type": s.get("type") or "", "direction": s.get("direction") or "",
                    "grade": g or "-", "first_seen": now})
    if new:
        exists = path.exists()
        with path.open("a", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=LOG_FIELDS)
            if not exists:
                w.writeheader()
            w.writerows(new)
    return len(new)


def _stats(values: List[float], digits: int) -> Dict[str, Any]:
    n = len(values)
    return {"n": n,
            "win_rate": round(sum(v > 0 for v in values) / n, 3) if n else None,
            "avg": round(sum(values) / n, digits) if n else None}


def crypto_results(root: Path) -> Dict[str, float]:
    """id → net_r (trades.csv, 종료된 거래)."""
    out: Dict[str, float] = {}
    path = root / "trades.csv"
    if not path.exists():
        return out
    with path.open(encoding="utf-8") as fh:
        for row in csv.reader(fh):
            if not row or row[0] == "closed_at":
                continue
            d = dict(zip(team_history.TRADE_FIELDS, row))
            try:
                out[f"crypto-{d['symbol']}-{d['entry_time']}"] = float(d["net_r"])
            except (KeyError, ValueError):
                continue
    return out


def kr_results(closed: List[Dict[str, Any]]) -> Dict[str, float]:
    """id → 비용 뺀 수익률 % (무효·미진입 제외)."""
    out: Dict[str, float] = {}
    for s in closed:
        en, ex = kr_grade._entry(s), kr_grade._exit(s)
        if not en or ex is None:
            continue
        out[f"kr_stock-{s.get('code')}-{s.get('signal_date')}"] = (ex / en - 1) * 100 - kr_grade.COST_PCT
    return out


def score_by_grade(log: Dict[str, Dict[str, str]], crypto: Dict[str, float],
                   kr: Dict[str, float]) -> Dict[str, Any]:
    buckets: Dict[str, Dict[str, List[float]]] = {"crypto": {g: [] for g in GRADES},
                                                  "kr_stock": {g: [] for g in GRADES}}
    for sid, row in log.items():
        res = crypto.get(sid) if row["market"] == "crypto" else kr.get(sid)
        if res is None or row["market"] not in buckets:
            continue
        buckets[row["market"]].setdefault(row["grade"] or "-", []).append(res)
    pending = sum(1 for sid, r in log.items() if (crypto if r["market"] == "crypto" else kr).get(sid) is None)
    return {
        "crypto": {"unit": "R", **{g: _stats(v, 3) for g, v in buckets["crypto"].items()}},
        "kr_stock": {"unit": "%", **{g: _stats(v, 2) for g, v in buckets["kr_stock"].items()}},
        "logged": len(log),
        "open_or_unmatched": pending,
        "note": "진입 때 매긴 등급 기준. '-'는 표본 부족 등으로 등급이 없던 시그널.",
    }


def weekly_text(card: Optional[Dict[str, Any]]) -> str:
    """주간 리뷰에 붙일 글 (일반 텍스트)."""
    if not card:
        return "AI팀 등급 채점: 아직 데이터 없음"
    lines = [f"AI팀 등급 채점 (등급 기록 {card.get('logged', 0)}건, 진행 중 {card.get('open_or_unmatched', 0)}건)"]
    for market, title in (("crypto", "코인"), ("kr_stock", "주식")):
        m = card.get(market) or {}
        unit = m.get("unit", "")
        parts = []
        for g in GRADES:
            s = m.get(g) or {}
            if s.get("n"):
                fmt = f"{s['avg']:+.2f}{unit}"
                parts.append(f"{g} {s['n']}건 승률 {s['win_rate'] * 100:.0f}% 평균 {fmt}")
        lines.append(f"- {title}: " + (" | ".join(parts) if parts else "종료된 거래 없음"))
    lines.append("A가 B·C보다 꾸준히 좋아야 등급이 쓸모 있는 것. 20건 전에는 우연일 수 있음.")
    return "\n".join(lines)
