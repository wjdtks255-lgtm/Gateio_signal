#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 리서치 데스크 (2026-12-12, 실험 트랙 `ai_desk` — 기록 전용, 매매에 영향 없음)

기존 AI 위원회(ai_committee.py)는 5명에게 같은 질문을 던지고 다수결을 냈는데,
609건 기록에서 찬성 평균 +0.03R < 반대 +0.09R (앞·뒤 절반 모두 찬성이 더 나쁨) → 가려내는 힘이 없었다.
원인 추정: ① 모두 같은 자료·같은 질문 ② 우리 연구 결과(어떤 조건이 과거에 좋았는지)를 모름 ③ 근거 없는 말을 걸러내지 않음.

TradingAgents(멀티 에이전트 리서치) 방식을 응용해 바꾼다:
- 번호 붙은 근거(e1, e2 …)를 코드가 만든다. 숫자는 모두 실제 계산값 + 우리 연구의 과거 성적(603건).
- 담당별로 다른 자료를 본다: 퀀트(차트 조건) · 시장(BTC·미결제약정·쏠림) · 위험(반론, 전부).
- 팀장이 세 보고를 읽고 최종 진입/보류를 낸다.
- 모든 주장은 근거 번호를 달아야 하고, 코드가 번호·숫자를 대조해 근거 없는 주장을 센다.
- 결과는 실험 트랙에 태그로 쌓여 다른 실험과 똑같이 대시보드 exp_stage 로 판정된다(효과 없으면 자동으로 치움).
- 회의 기록은 ai_desk_log.jsonl (최근 300건).
"""
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

LOG_FILE = Path(os.getenv("AI_DESK_LOG", "ai_desk_log.jsonl"))
MAX_MEETINGS_PER_RUN = int(os.getenv("AI_DESK_MAX_PER_RUN", "2"))   # 한 번 실행에 회의 수 제한 (워크플로 8분·무료 한도 보호)
ROLE_BUDGET_SEC = 30          # 담당 1명 응답 대기 한도
LEAD_BUDGET_SEC = 45          # 팀장은 결론이 없으면 회의가 무효라 더 기다림 → 회의 1번 최대 약 75초
CALL_TIMEOUT_SEC = 20         # 한 회사 응답 한도: 시간 초과 때 남은 시간으로 다른 회사에 넘김 (12/12 첫 회의에서 팀장 gemini 30초 초과로 결론 없음)
RUN_BUDGET_SEC = 120          # 첫 회의 시작 후 이 시간이 지나면 이번 실행에서는 더 열지 않음
_meetings = 0
_first_at: Optional[float] = None

# 우리 연구의 과거 성적 (research/lab.py · validate.py, 시그널 603건 11/12~12/12). 연구 때 갱신.
#   key: (이름, 충족 평균R, 미충족 평균R, 신뢰도)  신뢰도 = 시간 상관까지 반영한 Q4 검증 판정
BASE_RATES = {
    "btc_h4_same": ("BTC 4H 같은 방향", 0.213, -0.101, "유력"),
    "h4_cci_recovered": ("4H CCI 눌림 복귀", 0.368, 0.047, "유력"),
    "m15_tl_broken": ("15M 추세선 이탈(깊은 눌림)", 0.323, 0.123, "약함"),
    "flow_calm": ("OI 급증·개인 쏠림 없음", 0.17, -0.11, "유력(개인쏠림)·약함(OI)"),
    "unified_v3": ("통합 매매법 v3 점수 +1 이상", 0.247, -0.121, "4구간 모두 우세"),
}

ROLE_PROMPT = """너는 암호화폐 선물 리서치 데스크의 {role}이다. {duty}
규칙:
- 아래 '근거' 목록에 있는 사실만 쓴다. 목록에 없는 숫자·뉴스·지식은 쓰지 않는다.
- 주장마다 근거 번호를 단다(예: ["e3","e7"]). 숫자를 쓰면 그 숫자가 들어 있는 근거 번호를 반드시 단다.
- 과거 성적(평균 R)은 '그 조건일 때 과거 시그널의 평균 손익'이다. 확률처럼 과장하지 않는다.
- 기본 태도는 신중함. 유리한 근거가 불리한 근거보다 확실히 강할 때만 ENTER.
JSON 하나만 출력: {{"stance":"ENTER" 또는 "SKIP","confidence":0~100 정수,"points":[{{"t":"한국어 50자 이내","ev":["e1"]}}]}}  (points 최대 3개)"""

ROLES = {
    "quant": ("퀀트 담당", "차트 조건(추세·눌림·모멘텀)이 이 진입을 지지하는지 판단한다.", "groq", "openai/gpt-oss-120b"),
    "market": ("시장 담당", "BTC 흐름과 미결제약정·계좌 쏠림이 이 방향에 우호적인지 판단한다.", "openrouter", "auto"),
    "risk": ("위험 담당", "반론 전담. 이 진입이 손실로 끝날 가장 그럴듯한 이유를 찾고, 그게 결정적이면 SKIP.", "gemini", "gemini-flash-lite-latest"),
}
LEAD_PROMPT = """너는 리서치 데스크 팀장이다. 퀀트·시장·위험 담당의 보고와 근거 목록을 읽고 최종 결론을 낸다.
- 담당들의 주장 중 근거 번호가 없거나 근거와 안 맞는 것은 무시한다.
- 다수결이 아니다. 근거의 무게(과거 성적 차이, 신뢰도)를 비교해 결정한다.
- 근거 목록에 있는 사실만 쓰고, 숫자를 쓰면 근거 번호를 단다.
JSON 하나만 출력: {"stance":"ENTER" 또는 "SKIP","confidence":0~100 정수,"points":[{"t":"한국어 50자 이내","ev":["e1"]}]}  (points 최대 3개)"""
LEAD_MODEL = ("gemini", "gemini-flash-latest")

QUANT_KEYS = ("h4_cci_recovered", "m15_tl_broken", "unified_v3")
MARKET_KEYS = ("btc_h4_same", "flow_calm")


def _num(x: Any, nd: int = 2) -> str:
    try:
        return f"{float(x):.{nd}f}"
    except (TypeError, ValueError):
        return "?"


def build_evidence(ctx: Dict[str, Any], prior: List[Dict[str, Any]]) -> Tuple[List[Dict[str, str]], Dict[str, List[str]]]:
    """번호 붙은 근거 목록과 담당별로 볼 근거 번호."""
    a = ctx.get("analysis") or {}
    ev: List[Dict[str, str]] = []
    groups: Dict[str, List[str]] = {"quant": [], "market": []}

    def add(text: str, *grp: str) -> None:
        eid = f"e{len(ev) + 1}"
        ev.append({"id": eid, "t": text})
        for g in grp:
            groups[g].append(eid)

    add(f"{ctx['symbol']} {ctx['direction']} 진입 후보, 현재가 {ctx.get('price')}", "quant", "market")
    add(f"규칙 점수 {a.get('score')}/{a.get('max_score', 6)} (필요 {a.get('required_score')})", "quant")
    add(f"1H RSI {_num(a.get('rsi1h'), 1)}, 15M RSI {_num(a.get('rsi15'), 1)}", "quant")
    add(f"1H ADX {_num(a.get('adx'), 1)}", "quant")
    add(f"거래량 평소 대비 {_num(a.get('volume_surge'))}배, 15M 캔들 몸통 비율 {_num(a.get('body_ratio'))}", "quant")
    add(f"15M EMA21 에서 {_num(a.get('ema_distance_atr'))} ATR 떨어짐", "quant")
    add(f"BTC 1시간 방향 {ctx.get('btc_bias') or '정보 없음'}", "market")
    for t in prior:
        br = BASE_RATES.get(t["key"])
        if not br or t.get("ok") is None:
            continue
        name, yes, no, conf = br
        state = "충족" if t["ok"] else "미충족"
        grp = "quant" if t["key"] in QUANT_KEYS else "market"
        add(f"{name}: 이번 신호 {state} ({t.get('detail', '')}). 과거 603건 평균 충족 {yes:+.2f}R / 미충족 {no:+.2f}R, 신뢰도 {conf}", grp)
    return ev, groups


def _call(provider: str, model: str, system: str, prompt: str, budget: float) -> Optional[str]:
    import requests
    import ai_committee as ac
    keys = {"gemini": ac.GEMINI_API_KEY, "groq": ac.GROQ_API_KEY, "openrouter": ac.OPENROUTER_API_KEY}
    order = [provider] + [p for p in ("gemini", "groq", "openrouter") if p != provider]
    started = time.time()
    for prov in order:   # 맡은 회사 키가 없거나 실패하면 다른 회사로
        if not keys.get(prov):
            continue
        models = {"gemini": [model if prov == provider else "gemini-flash-lite-latest"],
                  "groq": [model if prov == provider else "openai/gpt-oss-120b"],
                  "openrouter": ac._openrouter_free_models()[:2] if (prov != provider or model == "auto") else [model]}[prov]
        for m in models:
            left = budget - (time.time() - started)
            if left < 5:
                return None
            try:
                if prov == "gemini":
                    return ac._call_gemini(m, system, prompt, timeout=min(CALL_TIMEOUT_SEC, left))
                url = ("https://api.groq.com/openai/v1/chat/completions" if prov == "groq"
                       else "https://openrouter.ai/api/v1/chat/completions")
                return ac._call_openai_style(url, keys[prov], prov, m, system, prompt, timeout=min(CALL_TIMEOUT_SEC, left))
            except (ac.AIError, requests.RequestException, KeyError, IndexError, ValueError) as exc:
                logging.warning("ai_desk %s %s 실패: %s", prov, m, exc)
    return None


def _parse(text: Optional[str]) -> Optional[Dict[str, Any]]:
    if not text:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None
    stance = str(d.get("stance", "")).upper()
    if stance not in ("ENTER", "SKIP"):
        return None
    try:
        conf = max(0, min(100, int(float(d.get("confidence", 0)))))
    except (TypeError, ValueError):
        conf = 0
    pts = [p for p in (d.get("points") or []) if isinstance(p, dict)][:3]
    return {"stance": stance, "confidence": conf,
            "points": [{"t": str(p.get("t", ""))[:80], "ev": [str(e) for e in (p.get("ev") or [])][:5]} for p in pts]}


def point_ok(p: Dict[str, Any], ev: List[Dict[str, str]]) -> bool:
    """주장 하나가 근거로 확인되는지: 근거 번호가 실제로 있고, 주장 속 숫자가 그 근거 글에 있어야 함."""
    texts = {e["id"]: e["t"] for e in ev}
    cited = [texts[i] for i in p.get("ev", []) if i in texts]
    if not cited:
        return False
    cited_nums = [float(x) for x in re.findall(r"[-+]?\d+(?:\.\d+)?", " ".join(cited))]

    def found(n: str) -> bool:
        v = float(n)
        return any(abs(abs(v) - abs(c)) <= max(0.011, abs(c) * 0.02) for c in cited_nums)

    nums = re.findall(r"[-+]?\d+(?:\.\d+)?", p.get("t", ""))
    return all(found(n) for n in nums if n.lstrip("+-") not in ("1", "2", "3", "4", "15", "21"))


def verify(report: Dict[str, Any], ev: List[Dict[str, str]]) -> Tuple[int, int]:
    """(근거 확인된 주장 수, 전체 주장 수)."""
    pts = report.get("points", [])
    return sum(point_ok(p, ev) for p in pts), len(pts)


def meeting(ctx: Dict[str, Any], prior: List[Dict[str, Any]]) -> Tuple[Optional[bool], str]:
    global _meetings, _first_at
    if os.getenv("AI_DESK", "0") != "1":
        return None, "꺼짐"            # 시그널 봇에서만 회의 (자동봇 진입 지연·무료 한도 보호)
    if _meetings >= MAX_MEETINGS_PER_RUN or (_first_at and time.time() - _first_at > RUN_BUDGET_SEC):
        return None, "이번 실행 회의 한도"
    _first_at = _first_at or time.time()
    import ai_committee as ac
    if not (ac.GEMINI_API_KEY or ac.GROQ_API_KEY or ac.OPENROUTER_API_KEY):
        return None, "AI 키 없음"
    _meetings += 1
    ev, groups = build_evidence(ctx, prior)
    ev_text = "\n".join(f"{e['id']}: {e['t']}" for e in ev)

    def run_role(key: str) -> Tuple[str, Optional[Dict[str, Any]]]:
        name, duty, prov, model = ROLES[key]
        ids = groups.get(key)
        sub = "\n".join(f"{e['id']}: {e['t']}" for e in ev if ids is None or e["id"] in ids)
        return key, _parse(_call(prov, model, ROLE_PROMPT.format(role=name, duty=duty),
                                 "근거:\n" + sub, ROLE_BUDGET_SEC))

    with ThreadPoolExecutor(max_workers=3) as pool:
        reports = dict(pool.map(run_role, list(ROLES)))
    brief = {k: v for k, v in reports.items() if v}
    lead = _parse(_call(LEAD_MODEL[0], LEAD_MODEL[1], LEAD_PROMPT,
                        "근거:\n" + ev_text + "\n\n담당 보고:\n" + json.dumps(brief, ensure_ascii=False),
                        LEAD_BUDGET_SEC)) if brief else None
    checks = [verify(r, ev) for r in list(brief.values()) + ([lead] if lead else [])]
    v_ok, v_all = sum(c[0] for c in checks), sum(c[1] for c in checks)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "symbol": ctx["symbol"], "direction": ctx["direction"], "evidence": ev,
                                "reports": reports, "lead": lead, "verified": [v_ok, v_all]},
                               ensure_ascii=False) + "\n")
        lines = LOG_FILE.read_text(encoding="utf-8").splitlines()
        if len(lines) > 300:
            LOG_FILE.write_text("\n".join(lines[-300:]) + "\n", encoding="utf-8")
    except OSError:
        logging.exception("ai_desk log failed")
    if not lead:
        return None, "팀장 응답 없음"
    mark = lambda k: "✅" if (reports.get(k) or {}).get("stance") == "ENTER" else "❌" if reports.get(k) else "➖"
    detail = (f"팀장 {'진입' if lead['stance'] == 'ENTER' else '보류'} {lead['confidence']} · "
              f"퀀트{mark('quant')} 시장{mark('market')} 위험{mark('risk')} · 근거 확인 {v_ok}/{v_all}")
    return lead["stance"] == "ENTER", detail
