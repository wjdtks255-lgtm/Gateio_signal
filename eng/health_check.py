#!/usr/bin/env python3
"""엔지니어팀 감시 담당: 두 앱(게이트 봇·주식)과 사이트가 정상인지 점검한다.

문제가 생기면 GitHub 이슈(라벨 health)를 만들고, 설정돼 있으면 운영용 텔레그램으로 알린다.
문제가 풀리면 그 이슈를 스스로 닫는다. 코드를 고치지는 않는다 (수리는 수리 담당이 PR로).

환경 변수
    GITHUB_TOKEN, GITHUB_REPOSITORY   (Actions 가 넣어 줌)
    OPS_TELEGRAM_TOKEN, OPS_TELEGRAM_CHAT_ID   (선택: 운영 알림 전용. 시그널 채널과 분리)
    GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY   (선택: 새 문제에 AI 원인 추정을 붙임, ai_diagnose.py)
    DRY_RUN=1   이슈·알림 없이 결과만 출력
표준 라이브러리만 사용.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

REPO = os.getenv("GITHUB_REPOSITORY", "wjdtks255-lgtm/Gateio_signal")
TOKEN = os.getenv("GITHUB_TOKEN", "")
API = f"https://api.github.com/repos/{REPO}"
RAW = f"https://raw.githubusercontent.com/{REPO}"
KR_BRANCH = "claude/stock-morning-briefing-signals-ev46gr"
SITES = {
    "코인 대시보드": "https://wjdtks255-lgtm.github.io/Gateio_signal/",
    "주식 매매기록": "https://wjdtks255-lgtm.github.io/Gateio_signal/kr/",
}
LABEL = "health"
KST = timezone(timedelta(hours=9))
NOW = datetime.now(timezone.utc)

# 워크플로 이름 → 마지막 성공 후 허용 시간(분). None 이면 실패만 보고 멈춤은 안 본다
# (주식 워크플로는 GitHub 예약 실행이 거의 건너뛰어지고, 실제 갱신은 주식 브리핑 작업이 하므로
#  멈춤 여부는 아래 check_data 의 주식 데이터 갱신 시각으로 본다)
WORKFLOWS: Dict[str, Optional[int]] = {
    "Gateio Signal Bot": 30,
    "Account Bot & Auto Trader": 40,
    "AI Team Editor": 90,
    "Dashboard": 120,
    "KR stock records": None,
    "KR market strip": None,
    "KR Stock Report to Telegram": None,
}
KR_MAX_AGE_MIN = 120  # 평일 장중 주식 현재가 갱신 허용 간격
# 사이트·데이터 파일은 한 번 실패로 이슈를 만들지 않는다 (raw.githubusercontent 503 등 일시 오류가 잦음).
# 실패한 것만 이 간격(초)으로 다시 확인해서, 모든 시도가 실패해야 문제로 본다 (= 3회 연속 실패)
# AI 원인 추정은 참고용: 시작 후 이 시간(초)이 지나면 새 이슈에 추정을 붙이지 않는다.
# 추정 1건이 최악 약 3분(제공자 3곳 × 40초 + 증거 수집)이라, 늦게 시작해도 job 제한(12분) 안에 이슈·알림이 다 나가게 함
AI_NOTE_BUDGET_SEC = int(os.getenv("AI_NOTE_BUDGET_SEC") or "300")
START = time.monotonic()
RETRY_WAITS = [int(x) for x in (os.getenv("HEALTH_RETRY_WAITS") or "20,40").split(",") if x.strip()]


def http(url: str, method: str = "GET", body: Optional[dict] = None, auth: bool = False,
         timeout: int = 20) -> Tuple[int, bytes]:
    headers = {"User-Agent": "health-check", "Accept": "application/vnd.github+json"}
    if auth and TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    data = json.dumps(body).encode() if body is not None else None
    if data:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:  # 네트워크 오류
        return 0, str(e).encode()


def gh(path: str, method: str = "GET", body: Optional[dict] = None) -> Any:
    code, raw = http(API + path, method, body, auth=True)
    if code >= 300 or code == 0:
        raise RuntimeError(f"GitHub API {method} {path} → {code}: {raw[:200]!r}")
    return json.loads(raw or b"null")


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def in_market_hours() -> bool:
    k = NOW.astimezone(KST)
    return k.weekday() < 5 and (9, 40) <= (k.hour, k.minute) <= (17, 0)


# ───────────────────────── 점검 ─────────────────────────

def check_workflows() -> List[Dict[str, str]]:
    problems = []
    flows = {w["name"]: w["id"] for w in gh("/actions/workflows?per_page=100")["workflows"]}
    for name, max_age in WORKFLOWS.items():
        wid = flows.get(name)
        if wid is None:
            continue
        runs = gh(f"/actions/workflows/{wid}/runs?per_page=30")["workflow_runs"]
        done = [r for r in runs if r["status"] == "completed" and r["conclusion"] not in ("cancelled", "skipped")]
        if done and done[0]["conclusion"] != "success":
            r = done[0]
            # 연속 2번 이상 실패했을 때만 문제로 본다 (한 번은 GitHub 일시 오류일 수 있음)
            if len(done) > 1 and done[1]["conclusion"] != "success":
                problems.append({"key": f"workflow-fail:{name}",
                                 "title": f"'{name}' 워크플로 연속 실패",
                                 "detail": f"최근 실행 {r['html_url']} 결과: {r['conclusion']} ({r['created_at']})"})
        if max_age is None:
            continue
        # 마지막 성공은 성공 실행만 따로 조회한다. 최근 실행 목록에서 찾으면, 취소가 많은 워크플로
        # (AI Team Editor: 실행 16번 중 15번이 다음 실행에 밀려 취소)는 목록이 전부 취소로 차서
        # 성공을 놓치고 '기록 없음'으로 오판했음 (#323)
        ok = gh(f"/actions/workflows/{wid}/runs?status=success&per_page=1")["workflow_runs"]
        last = ts(ok[0]["updated_at"]) if ok else None
        if last is None or NOW - last > timedelta(minutes=max_age):
            age = "기록 없음" if last is None else f"{int((NOW - last).total_seconds() // 60)}분 전"
            problems.append({"key": f"workflow-stale:{name}",
                             "title": f"'{name}' 워크플로가 멈춤",
                             "detail": f"마지막 성공: {age} (허용 {max_age}분)"})
    return problems


def confirm_failures(items: Dict[str, Any], probe, waits: Optional[List[int]] = None) -> Dict[str, Tuple[Any, str]]:
    """items 를 probe(값) → (결과, 오류문구) 로 확인. 오류문구가 빈 문자열이면 정상.
    실패한 것만 waits 간격으로 다시 확인해서, 끝까지 실패한 것만 오류로 남긴다 (단발 일시 오류는 무시)."""
    # 한 회차의 확인은 동시에 돌린다: 전부 장애일 때도 (시간 초과 20초 × 3회 + 대기 60초) 안에 끝나야
    # job 시간 제한에 걸려 이슈를 못 만드는 일이 없다
    def run(keys: List[str]) -> Dict[str, Tuple[Any, str]]:
        with ThreadPoolExecutor(max_workers=max(1, len(keys))) as ex:
            return dict(zip(keys, ex.map(lambda k: probe(items[k]), keys)))
    res = run(list(items))
    for w in (RETRY_WAITS if waits is None else waits):
        bad = [k for k, (_, err) in res.items() if err]
        if not bad:
            break
        print(f"retry in {w}s: {', '.join(bad)}")
        time.sleep(w)
        res.update(run(bad))
    return res


def _site(url: str) -> Tuple[Optional[bytes], str]:
    code, raw = http(url)
    if code != 200 or b"<html" not in raw[:3000].lower():
        return None, f"HTTP {code}"
    return raw, ""


def check_sites() -> List[Dict[str, str]]:
    problems = []
    tries = 1 + len(RETRY_WAITS)
    for name, (_, err) in confirm_failures(SITES, _site).items():
        if err:
            problems.append({"key": f"site:{name}", "title": f"사이트 '{name}' 접속 오류",
                             "detail": f"{SITES[name]} → {err} ({tries}회 연속 실패)"})
    return problems


def _json(url: str) -> Tuple[Optional[Any], str]:
    code, raw = http(f"{url}?t={int(time.time())}")
    if code != 200:
        return None, f"HTTP {code}"
    try:
        return json.loads(raw), ""
    except ValueError as e:
        return None, f"JSON 깨짐: {e}"


def check_data() -> List[Dict[str, str]]:
    problems = []
    files = {
        "코인 상태 gate_state.json": f"{RAW}/main/gate_state.json",
        "AI팀 team/signals.json": f"{RAW}/main/team/signals.json",
        "주식 signals.json": f"{RAW}/{urllib.parse.quote(KR_BRANCH, safe='')}/kr_stock/signals.json",
    }
    data = {}
    tries = 1 + len(RETRY_WAITS)
    for name, (d, err) in confirm_failures(files, _json).items():
        data[name] = d
        if err:
            problems.append({"key": f"data:{name}", "title": f"데이터 파일 오류: {name}",
                             "detail": f"{files[name]} → {err} ({tries}회 연속 실패)"})
    kr = data.get("주식 signals.json")
    if isinstance(kr, dict) and kr.get("active") and in_market_hours() and not kr_holiday():
        checks = []
        for s in kr["active"]:
            try:
                checks.append(datetime.strptime(str(s.get("last_check", ""))[:16], "%Y-%m-%d %H:%M").replace(tzinfo=KST))
            except ValueError:
                pass
        if checks and NOW - max(checks) > timedelta(minutes=KR_MAX_AGE_MIN):
            problems.append({"key": "data-stale:kr", "title": "주식 현재가 갱신이 멈춤",
                             "detail": f"마지막 갱신 {max(checks):%m-%d %H:%M} (장중 허용 {KR_MAX_AGE_MIN}분)"})
    team = data.get("AI팀 team/signals.json")
    if isinstance(team, dict) and team.get("generated_at"):
        age = NOW - ts(team["generated_at"])
        # 편집장은 내용이 바뀔 때만 커밋하므로, 오래됐다고 바로 문제는 아님 → 워크플로 멈춤 점검이 담당
        if age > timedelta(hours=12):
            problems.append({"key": "data-stale:team", "title": "AI팀 데이터가 12시간 넘게 그대로",
                             "detail": f"generated_at {team['generated_at']}"})
    return problems


def kr_holiday() -> bool:
    """오늘(KST)이 KRX 휴장일인지 (주식 브랜치의 kr_stock/holidays.json). 12/25 성탄절에 '갱신 멈춤' 오탐 4건.
    목록을 못 읽으면 False (평일이면 점검을 계속한다)."""
    url = f"{RAW}/{urllib.parse.quote(KR_BRANCH, safe='')}/kr_stock/holidays.json"
    d, err = _json(url)
    if err or not isinstance(d, dict):
        print(f"holidays.json 읽기 실패: {err}")
        return False
    hol = d.get("holidays", d)
    return isinstance(hol, dict) and NOW.astimezone(KST).strftime("%Y-%m-%d") in hol


# ───────────────────────── 보고 ─────────────────────────

def notify(text: str) -> None:
    tok, chat = os.getenv("OPS_TELEGRAM_TOKEN"), os.getenv("OPS_TELEGRAM_CHAT_ID")
    if not tok or not chat:
        return
    http(f"https://api.telegram.org/bot{tok}/sendMessage", "POST",
         {"chat_id": chat, "text": text, "disable_web_page_preview": True})


TG_LIMIT = 3800  # 텔레그램 한 메시지 4096자 제한, 여유분


def notify_batch(head: str, items: List[Tuple[str, str]], tail: str = "") -> None:
    """같은 점검 회차에서 생긴(또는 풀린) 여러 건을 한 메시지로 묶어 보낸다. 1건이면 지금까지와 같은 한 건 형식.
    items = (본문, 짧은 한 줄: 제목·링크). 길면 앞 건은 본문으로, 나머지는 짧은 한 줄로 적는다."""
    if not items:
        return
    if len(items) == 1:
        notify(f"{head} {items[0][0]}{tail}")
        return
    sep = "\n\n" if any("\n" in full for full, _ in items) else "\n"
    text = f"{head} {len(items)}건"
    for n, (full, short) in enumerate(items):
        rest = "".join(f"\n{m + 1}. {sh}" for m, (_, sh) in enumerate(items[n:], start=n))
        block = f"{sep}{n + 1}. {full}"
        if len(text) + len(block) + len(rest) + len(tail) > TG_LIMIT:
            text += f"{sep}(이하 제목·링크만){rest}"
            break
        text += block
    notify(text[:TG_LIMIT] + tail)


def ai_note(p: Dict[str, str]) -> str:
    """새 문제에 붙일 AI 원인 추정 (클로드 없이). 실패해도 감시는 계속된다."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import ai_diagnose as D
        ev = ""
        if p["key"].startswith("workflow-fail:"):
            url = p["detail"].split()[2] if len(p["detail"].split()) > 2 else ""
            ev = D.workflow_evidence(gh, API, TOKEN, url)
        return D.diagnose(p, ev)
    except Exception as e:
        print(f"ai_note failed: {str(e)[:160]}")
        return ""


def marker(key: str) -> str:
    return f"<!-- health-key: {key} -->"


def sync_issues(problems: List[Dict[str, str]], errors: List[str]) -> None:
    open_issues = gh(f"/issues?state=open&labels={LABEL}&per_page=100")
    by_key = {}
    for i in open_issues:
        body = i.get("body") or ""
        if "<!-- health-key: " in body:
            by_key[body.split("<!-- health-key: ", 1)[1].split(" -->", 1)[0]] = i
    now_kst = NOW.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    current = {p["key"] for p in problems}
    opened: List[Tuple[str, str]] = []
    try:
        for p in problems:
            if p["key"] in by_key:
                continue
            if time.monotonic() - START < AI_NOTE_BUDGET_SEC:
                note = ai_note(p)
            else:
                print(f"ai_note skipped (시간 예산 {AI_NOTE_BUDGET_SEC}초 넘음): {p['key']}")
                note = ""
            ai_block = f"### 🤖 AI 원인 추정 (참고용)\n{note}\n\n" if note else ""
            body = (f"{p['detail']}\n\n발견: {now_kst} (감시 담당 자동 점검)\n\n" + ai_block +
                    "수리 담당이 원인을 찾아 PR을 올립니다. 문제가 풀리면 이 이슈는 자동으로 닫힙니다.\n\n"
                    + marker(p["key"]))
            issue = gh("/issues", "POST", {"title": f"[감시] {p['title']}", "body": body, "labels": [LABEL]})
            url = issue.get("html_url", "")
            opened.append((f"{p['title']}\n{p['detail']}\n" + (f"🤖 {note}\n" if note else "") + url,
                           f"{p['title']} {url}"))
    finally:
        # 알림은 회차마다 묶어서 한 번 (12/28: 여러 건이 동시에 생기면 건마다 따로 와서 알림이 몰렸음)
        notify_batch("🚨 [운영]", opened, f"\n기준 {now_kst} KST")
    # 점검이 아예 실패한 항목(API 오류 등)은 '풀림'으로 판단하지 않는다
    if errors:
        return
    resolved: List[Tuple[str, str]] = []
    try:
        for key, issue in by_key.items():
            if key not in current:
                gh(f"/issues/{issue['number']}/comments", "POST",
                   {"body": f"{now_kst} 점검에서 정상으로 확인되어 닫습니다."})
                gh(f"/issues/{issue['number']}", "PATCH", {"state": "closed", "state_reason": "completed"})
                resolved.append((issue["title"], f"{issue['title']} {issue.get('html_url', '')}"))
    finally:
        notify_batch("✅ [운영] 해결됨:", resolved, f"\n기준 {now_kst} KST")


def main() -> int:
    problems: List[Dict[str, str]] = []
    errors: List[str] = []
    for check in (check_workflows, check_sites, check_data):
        try:
            problems += check()
        except Exception as e:
            errors.append(f"{check.__name__}: {e}")
    for p in problems:
        print(f"PROBLEM {p['key']}: {p['detail']}")
    for e in errors:
        print(f"CHECK ERROR {e}")
    if not problems and not errors:
        print("all good")
    if os.getenv("DRY_RUN") != "1":
        sync_issues(problems, errors)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
