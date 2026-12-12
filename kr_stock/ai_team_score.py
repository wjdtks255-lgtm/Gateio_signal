#!/usr/bin/env python3
"""AI 검증팀 성적표: 담당별 찬성/반대 의견을 실제 결과(기준가 → 청산가 수익률 %)와 맞춰 가중치를 매긴다.

- 기록: ai_team.json(의견) + signals.json closed(결과). 근거가 확인돼 '센' 의견(counted)만 평가.
- 평가·가중치: 저장소 루트 ai_scoreboard.py (코인 AI 위원회와 같은 계산).
  찬성 의견 종목 평균 수익률 - 반대 의견 종목 평균 수익률 = 판단력. +3%p 면 가중치 2, -1.5%p 이하면 벤치.
- 담당마다 찬성·반대가 각각 20건 이상 쌓이기 전에는 모두 가중치 1(지금과 같은 단순 다수결).
- 결과는 kr_stock/ai_team_scores.json. 시그널을 막지 않는 참고 정보이며 매매 규칙은 그대로다.
사용: python3 kr_stock/ai_team_score.py
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
SIGNALS = os.path.join(HERE, "signals.json")
TEAM = os.path.join(HERE, "ai_team.json")
OUT = os.path.join(HERE, "ai_team_scores.json")
SCALE_PCT = 3.0
BENCH_PCT = -1.5


def outcome_pct(sig):
    """청산된 시그널의 기준가 대비 수익률(%). 무효(진입 안 됨)나 값이 없으면 None."""
    if not str(sig.get("status", "")).startswith("closed") or sig.get("status") == "closed_void":
        return None
    ref = sig.get("ref_price") or sig.get("ref_close")
    exit_ = sig.get("exit_price") or sig.get("last_price")
    try:
        return round((float(exit_) / float(ref) - 1) * 100, 2)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def build_records(signals, team):
    results = {}
    for s in signals.get("closed", []):
        pct = outcome_pct(s)
        if pct is not None:
            results[f"{s.get('signal_date')}|{s.get('signal_time', '') or ''}|{s['code']}"] = pct
    records = []
    for key, rev in team.items():
        if key not in results:
            continue
        for m in rev.get("members", []):
            if not m.get("counted") or m.get("stance") not in ("찬성", "반대"):
                continue
            records.append({"member": m["role"], "vote": "ENTER" if m["stance"] == "찬성" else "SKIP",
                            "result": results[key], "time": key})
    return records


def compute():
    import ai_scoreboard
    signals = json.load(open(SIGNALS)) if os.path.exists(SIGNALS) else {}
    team = json.load(open(TEAM)) if os.path.exists(TEAM) else {}
    records = build_records(signals, team)
    return ai_scoreboard.score_members(records, SCALE_PCT, BENCH_PCT), len(records)


def load_weights():
    """ai_team.py 가 쓰는 가중치 {role: weight}. 파일이 없거나 오류면 빈 dict(모두 1)."""
    try:
        data = json.load(open(OUT))
        return {k: float(v.get("weight", 1.0)) for k, v in data.get("members", {}).items()}
    except Exception:
        return {}


def main():
    scores, n = compute()
    json.dump({"records": n, "scale_pct": SCALE_PCT, "bench_pct": BENCH_PCT, "members": scores},
              open(OUT, "w"), ensure_ascii=False, indent=1)
    print(f"평가한 의견 {n}건")
    for k, v in scores.items():
        print(k, v)


if __name__ == "__main__":
    main()
