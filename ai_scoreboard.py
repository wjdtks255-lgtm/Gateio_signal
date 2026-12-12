#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 성적표 — AI 위원들이 스스로 성장하게 하는 공통 장치 (코인 AI 위원회 · 한국 주식 AI 검증팀이 같이 씀)

하는 일
1. 기록: 위원마다 '진입(찬성)/보류(반대)' 의견과 그 거래의 실제 결과를 모은다.
2. 평가: 최근 WINDOW 건에서 '진입 의견 거래 평균 결과 - 보류 의견 거래 평균 결과' = edge(판단력)를 잰다.
   좋은 위원은 진입이라고 한 거래가 더 잘 되므로 edge 가 플러스다.
3. 가중치: edge 에 따라 표의 무게를 0~2 로 준다. 표본이 MIN_SAMPLES 보다 적으면 1(보통)로 둔다.
   - edge 가 bench_edge 이하이면 가중치 0 = '벤치'(의견은 계속 기록하지만 판정에 안 셈). 성적이 회복되면 자동 복귀.
   - 결과가 쌓일 때마다 다시 계산하므로 별도 학습 단계 없이 계속 갱신된다.

매매 규칙은 건드리지 않는다. 바뀌는 건 AI 의견을 합치는 방식(가중 다수결)뿐이다.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

WINDOW = 200        # 위원별 최근 이만큼의 의견만 평가 (오래된 성적보다 최근 성적을 믿음)
MIN_SAMPLES = 20    # 진입·보류 의견이 각각 이 수 이상이어야 가중치를 조정


def score_members(records: Iterable[Dict[str, Any]], scale: float, bench_edge: float,
                  window: int = WINDOW, min_samples: int = MIN_SAMPLES) -> Dict[str, Dict[str, Any]]:
    """records: {"member", "vote"("ENTER"/"SKIP"), "result"(숫자), "time"(정렬용 문자열)}.

    scale: edge 가 이만큼이면 가중치가 1 → 2 (또는 1 → 0) 로 끝까지 움직임 (코인은 R, 주식은 %p 단위).
    bench_edge: edge 가 이 값 이하이면 벤치(가중치 0).
    """
    by_member: Dict[str, List[Dict[str, Any]]] = {}
    for rec in records:
        if rec.get("vote") not in ("ENTER", "SKIP") or rec.get("result") is None:
            continue
        by_member.setdefault(str(rec["member"]), []).append(rec)
    out: Dict[str, Dict[str, Any]] = {}
    for member, recs in by_member.items():
        recs = sorted(recs, key=lambda r: str(r.get("time", "")))[-window:]
        enter = [float(r["result"]) for r in recs if r["vote"] == "ENTER"]
        skip = [float(r["result"]) for r in recs if r["vote"] == "SKIP"]
        hits = sum(1 for r in recs if (r["vote"] == "ENTER") == (float(r["result"]) > 0))
        avg_e = sum(enter) / len(enter) if enter else None
        avg_s = sum(skip) / len(skip) if skip else None
        enough = len(enter) >= min_samples and len(skip) >= min_samples
        edge = (avg_e - avg_s) if avg_e is not None and avg_s is not None else None
        if not enough or edge is None:
            weight, status = 1.0, "평가 중"
        elif edge <= bench_edge:
            weight, status = 0.0, "벤치"
        else:
            weight = max(0.0, min(2.0, 1.0 + edge / scale))
            status = "신뢰" if weight >= 1.5 else ("보통" if weight >= 0.5 else "약함")
        out[member] = {
            "n": len(recs), "enter_n": len(enter), "skip_n": len(skip),
            "enter_avg": round(avg_e, 3) if avg_e is not None else None,
            "skip_avg": round(avg_s, 3) if avg_s is not None else None,
            "edge": round(edge, 3) if edge is not None else None,
            "hit_rate": round(100.0 * hits / len(recs), 1) if recs else None,
            "weight": round(weight, 2), "status": status,
        }
    return out


def weight_of(scores: Dict[str, Dict[str, Any]], member: str) -> float:
    return float((scores.get(member) or {}).get("weight", 1.0))


def weighted_tally(votes: Iterable[Tuple[str, str]], scores: Dict[str, Dict[str, Any]]) -> Tuple[float, float]:
    """votes: (위원, "ENTER"/"SKIP") → (진입 쪽 무게, 보류 쪽 무게)."""
    yes = no = 0.0
    for member, vote in votes:
        w = weight_of(scores, member)
        if vote == "ENTER":
            yes += w
        elif vote == "SKIP":
            no += w
    return round(yes, 2), round(no, 2)


def verdict_from(yes: float, no: float) -> Optional[str]:
    if yes + no <= 0:
        return None
    if yes > no:
        return "APPROVE"
    if yes < no:
        return "REJECT"
    return "SPLIT"


def format_table(scores: Dict[str, Dict[str, Any]], labels: Optional[Dict[str, str]] = None, unit: str = "R") -> str:
    """텔레그램·로그용 짧은 성적표."""
    rows = []
    for member, s in sorted(scores.items(), key=lambda kv: -(kv[1]["weight"])):
        name = (labels or {}).get(member, member)
        edge = "—" if s["edge"] is None else f"{s['edge']:+.2f}{unit}"
        rows.append(f"{name}: {s['status']} · 가중 {s['weight']:.2f} · 판단력 {edge} · 의견 {s['n']}건")
    return "\n".join(rows)
