"""AI 분석팀 주식 담당: 주식 시그널 등급과 실전 성적표.

- 종가 베팅(close): 퀀트 연구실 백테스트(kr_stock/quant/trades.csv.gz)에서 시그널 당일과
  조건이 비슷했던 과거 사례를 kr_stock/quant/similar.py 로 찾고, 다음 날 시가 정리 평균으로 등급.
- 단기(swing)·중장기(long): 비교할 백테스트가 없어서, 같은 유형의 실전 종료 기록이
  20건 이상 쌓이면 그 평균으로 등급. 그 전에는 null (표본 부족).

수익률은 웹앱 매매기록 페이지와 같은 방식(진입 구간 중간값 또는 실제 진입가, 왕복 비용 0.23%).
표준 라이브러리만 사용.
"""
from __future__ import annotations

import csv
import gzip
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

COST_PCT = 0.23
MIN_N_LIVE = 20
# 실전 기록 기준 (거래당 비용 뺀 평균 %)
LIVE_A, LIVE_B = 1.0, 0.0
# 종가 베팅 백테스트 기준 (similar.py: 사례 100건 이상, 다음 날 시가 정리 거래당 평균 %)
CLOSE_A, CLOSE_B = 0.5, 0.0

TYPE_LABEL = {"swing": "단기", "close": "종가 베팅", "long": "중장기"}
VOID = {"closed_void", "closed_noentry"}


def _entry(s: Dict[str, Any]) -> Optional[float]:
    if s.get("entry_price"):
        return float(s["entry_price"])
    e = s.get("entry")
    if isinstance(e, list) and len(e) == 2:
        return (float(e[0]) + float(e[1])) / 2
    return None


def _exit(s: Dict[str, Any]) -> Optional[float]:
    if s.get("status") in VOID:
        return None
    if s.get("exit_price") is not None:
        return float(s["exit_price"])
    return {"closed_t2": s.get("t2"), "closed_stop": s.get("stop"), "closed_t1": s.get("t1")}.get(s.get("status"))


def live_record(closed: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """유형별 실전 종료 성적 (무효·미진입 제외)."""
    out: Dict[str, Dict[str, Any]] = {}
    for kind in ("swing", "close", "long"):
        rets, excess = [], []
        for s in closed:
            if (s.get("type") or "swing") != kind:
                continue
            en, ex = _entry(s), _exit(s)
            if not en or ex is None:
                continue
            r = (ex / en - 1) * 100 - COST_PCT
            rets.append(r)
            if s.get("bench_base") and s.get("bench_exit"):
                excess.append(r - (s["bench_exit"] / s["bench_base"] - 1) * 100)
        n = len(rets)
        gross_win = sum(r for r in rets if r > 0)
        gross_loss = sum(-r for r in rets if r < 0)
        out[kind] = {
            "label": TYPE_LABEL[kind], "n": n,
            "win_rate": round(sum(r > 0 for r in rets) / n, 3) if n else None,
            "avg_pct": round(sum(rets) / n, 2) if n else None,
            "avg_excess_pct": round(sum(excess) / len(excess), 2) if excess else None, "excess_n": len(excess),
            "gross_win_pct": round(gross_win, 3),
            "gross_loss_pct": round(gross_loss, 3),
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
        }
    return out


def _live_grade(rec: Dict[str, Any]) -> Optional[str]:
    if rec.get("n", 0) < MIN_N_LIVE or rec.get("avg_pct") is None:
        return None
    return "A" if rec["avg_pct"] >= LIVE_A else "B" if rec["avg_pct"] >= LIVE_B else "C"


def _signal_day_row(quant_dir: Path, date: str, code: str) -> Optional[Dict[str, str]]:
    path = quant_dir / "trades.csv.gz"
    if not path.exists():
        return None
    key = (date.replace("-", ""), code)
    with gzip.open(path, "rt") as fh:
        for r in csv.DictReader(fh):
            if (r.get("date"), r.get("code")) == key:
                return r
    return None


def close_bet_similar(quant_dir: Path, date: str, code: str) -> Optional[Dict[str, Any]]:
    """시그널 당일 조건으로 similar.py 를 돌린 결과. 당일 데이터가 아직 없으면 None."""
    row = _signal_day_row(quant_dir, date, code)
    script = quant_dir / "similar.py"
    if not row or not script.exists():
        return None
    args = [sys.executable, str(script), "--chg", row["chg"], "--volx", row["volx"],
            "--high-ratio", row["close_vs_high"], "--market", row["mkt"]]
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=60).stdout
        return json.loads(out.strip().splitlines()[-1])
    except Exception:
        return None


def _close_grade(sim: Optional[Dict[str, Any]]) -> Optional[str]:
    if not sim or sim.get("avg") is None:
        return None
    if sim.get("result") != "PASS":
        return "C"
    return "A" if sim["avg"] >= CLOSE_A else "B" if sim["avg"] > CLOSE_B else "C"


def grade_signal(s: Dict[str, Any], live: Dict[str, Dict[str, Any]], quant_dir: Path) -> Dict[str, Any]:
    kind = s.get("type") or "swing"
    if kind == "close":
        bt = s.get("backtest")
        if isinstance(bt, dict) and bt.get("avg") is not None:
            # 15:07 시그널 때 similar.py 로 점검한 결과 (통과한 종목만 시그널이 나감)
            sim = {**bt, "result": bt.get("result", "PASS")}
            return {"grade": _close_grade(sim), "basis": "backtest", "similar_cases": sim}
        sim = close_bet_similar(quant_dir, str(s.get("signal_date") or ""), str(s.get("code") or ""))
        return {"grade": _close_grade(sim), "basis": "backtest" if sim else "backtest_pending", "similar_cases": sim}
    rec = live.get(kind) or {}
    return {"grade": _live_grade(rec), "basis": "live_record", "similar_cases": rec}


def sector_record(active: List[Dict[str, Any]], closed: List[Dict[str, Any]],
                  sector_map: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """업종 태그 기록 전용 집계. 실제 상한·차단에는 쓰지 않는다.

    태그는 시그널 기록의 sector 를 먼저 쓰고, 없으면 sector_map 으로 보완한다.
    둘 다 없으면 미분류로 센다(추측하지 않음).
    """
    sector_map = sector_map or {}

    def tag(s: Dict[str, Any]) -> str:
        return str(s.get("sector") or sector_map.get(str(s.get("code") or "")) or "미분류")

    by: Dict[str, Dict[str, Any]] = {}
    for s in active or []:
        by.setdefault(tag(s), {"sector": tag(s), "active": 0, "closed": 0})["active"] += 1
    for s in closed or []:
        if s.get("status") in VOID:
            continue
        by.setdefault(tag(s), {"sector": tag(s), "active": 0, "closed": 0})["closed"] += 1
    total_active = sum(v["active"] for v in by.values())
    total_closed = sum(v["closed"] for v in by.values())
    rows = sorted(by.values(), key=lambda v: (-v["active"], -v["closed"], v["sector"]))
    for v in rows:
        v["active_share"] = round(v["active"] / total_active, 3) if total_active else None
        v["closed_share"] = round(v["closed"] / total_closed, 3) if total_closed else None
    top = rows[0] if rows and total_active else None
    return {
        "record_only": True,
        "note": "업종 집중도 기록 전용. 실제 상한·차단은 검증과 승인 전 적용하지 않는다.",
        "active_total": total_active,
        "closed_total": total_closed,
        "unknown_active": by.get("미분류", {}).get("active", 0),
        "unknown_closed": by.get("미분류", {}).get("closed", 0),
        "top_active_sector": top["sector"] if top else None,
        "top_active_count": top["active"] if top else 0,
        "top_active_share": top["active_share"] if top else None,
        "by_sector": rows,
    }


def chase_record(active: List[Dict[str, Any]], closed: List[Dict[str, Any]]) -> Dict[str, Any]:
    """추격·갭 진입 vs 비추격 진입 기록 전용 비교.

    추격 종료 성적은 chase_shadow 가상 진입·청산가로, 비추격은 실제 종료 기록으로 계산한다.
    분류를 확인할 수 없는 기록은 unknown 으로 분리하고 추측하지 않는다.
    판정은 추격·비추격 종료가 각각 100건 이상일 때만 가능하다.
    """
    import math

    def group_of(s: Dict[str, Any]) -> str:
        if s.get("chase_entry") is True or s.get("chase_shadow_entry_price"):
            return "chase"
        if s.get("chase_entry") is False:
            return "non_chase"
        return "unknown"

    def ret_of(s: Dict[str, Any], group: str) -> Optional[float]:
        if group == "chase":
            en, ex = s.get("chase_shadow_entry_price"), s.get("chase_shadow_exit_price")
            if s.get("chase_shadow_status") != "closed" or not en or ex is None:
                return None
            return (float(ex) / float(en) - 1) * 100 - COST_PCT
        if group == "non_chase":
            en, ex = _entry(s), _exit(s)
            if not en or ex is None:
                return None
            return (ex / en - 1) * 100 - COST_PCT
        return None

    out: Dict[str, Any] = {}
    rets_by: Dict[str, List[float]] = {}
    for group in ("chase", "non_chase", "unknown"):
        act = [s for s in active or [] if group_of(s) == group]
        # 추격 섀도가 종료됐으면 실제 시그널이 보유 중이어도 섀도 종료로 센다.
        shadow_closed = [s for s in (active or []) + (closed or [])
                         if group == "chase" and s.get("chase_shadow_status") == "closed"]
        closed_rows = shadow_closed if group == "chase" else [s for s in closed or [] if group_of(s) == group and s.get("status") not in VOID]
        rets = [r for r in (ret_of(s, group) for s in closed_rows) if r is not None]
        rets_by[group] = rets
        n = len(rets)
        gross_win = sum(r for r in rets if r > 0)
        gross_loss = sum(-r for r in rets if r < 0)
        out[group] = {
            "active": (sum(s.get("chase_shadow_status") == "open" for s in (active or []) + (closed or []))
                       if group == "chase" else len(act)),
            "closed": len(closed_rows) if group == "unknown" else n,
            "win_rate": round(sum(r > 0 for r in rets) / n, 3) if n else None,
            "avg_pct": round(sum(rets) / n, 2) if n else None,
            "total_pct": round(sum(rets), 2) if n else None,
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
            "progress": f"{n}/100",
        }
    chase, non = rets_by["chase"], rets_by["non_chase"]
    diff = ci = None
    if chase and non:
        diff = round(sum(chase) / len(chase) - sum(non) / len(non), 2)
        if len(chase) >= 2 and len(non) >= 2:
            def var(v: List[float]) -> float:
                m = sum(v) / len(v)
                return sum((x - m) ** 2 for x in v) / (len(v) - 1)
            se = math.sqrt(var(chase) / len(chase) + var(non) / len(non))
            ci = [round(diff - 1.96 * se, 2), round(diff + 1.96 * se, 2)]
    judgeable = len(chase) >= 100 and len(non) >= 100
    return {
        "record_only": True,
        "note": "추격·갭 진입 기록 전용 섀도. 실제 차단·운영 규칙 변경은 검증과 승인 전 적용하지 않는다.",
        "definition": "진입구간 상단 위에서 처음 확인된 가격을 가상 진입가로 기록하고 같은 손절·1차 목표·보유 기한으로 청산",
        "judgeable": judgeable,
        "judgment": "판정 가능" if judgeable else "판정 보류 (추격·비추격 종료 각 100건부터)",
        "progress_chase": f"{len(chase)}/100",
        "progress_non_chase": f"{len(non)}/100",
        "avg_diff_pct": diff,
        "avg_diff_ci95_pct": ci,
        **out,
    }
