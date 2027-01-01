#!/usr/bin/env python3
"""보안 감시 담당: PC 없이 GitHub 에서 스스로 도는 방어 점검.

무엇을 지키나
1. 키 유출: 저장소 파일과 최근 커밋에 API 키·텔레그램 토큰 모양의 문자열이 들어갔는지 찾는다.
   이 저장소는 공개라서 키가 한 번이라도 커밋되면 누구나 볼 수 있다.
2. 워크플로 위험: 남이 보낸 PR 이 시크릿을 쓰게 되는 설정(pull_request_target 등),
   제목·본문을 그대로 명령에 넣는 설정, 처음 보는 외부 액션, write-all 권한을 찾는다.
3. 거래소 미끼(카나리아): 이 봇은 출금을 절대 하지 않는다. 그러니 출금 기록이 하나라도 생기면
   키가 털렸거나 계정이 뚫린 것이다. 읽기 키로 최근 출금·이체 기록을 확인한다.

문제가 있으면 운영 텔레그램(OPS_, 없으면 ACCOUNT_)으로 바로 알린다.
공개 저장소라 이슈는 만들지 않는다 (공격자에게 약점을 알려 주지 않기 위해). 코드도 고치지 않는다.

환경 변수
    GATE_API_KEY, GATE_API_SECRET   읽기 전용 키 (없으면 3번 건너뜀)
    OPS_TELEGRAM_TOKEN/CHAT_ID 또는 ACCOUNT_TELEGRAM_TOKEN/CHAT_ID
    WATCH_HOURS   출금·커밋을 되돌아볼 시간 (기본 4, 실행 간격보다 길게)
    DRY_RUN=1     알림 없이 출력만
표준 라이브러리만 사용.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))
WATCH_HOURS = float(os.getenv("WATCH_HOURS") or "4")

# 실제 키 모양 (값이 아니라 형식만). 새 서비스를 쓰게 되면 여기에 추가.
SECRET_PATTERNS = {
    "Google/Gemini 키": r"AIza[0-9A-Za-z_\-]{35}",
    "Groq 키": r"gsk_[0-9A-Za-z]{40,}",
    "OpenRouter 키": r"sk-or-v1-[0-9a-f]{40,}",
    "OpenAI/Anthropic 형식 키": r"sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{32,}",
    "텔레그램 봇 토큰": r"\b[0-9]{8,10}:AA[0-9A-Za-z_\-]{33}\b",
    "GitHub 토큰": r"\b(?:ghp|gho|ghs|ghu)_[0-9A-Za-z]{36}\b|github_pat_[0-9A-Za-z_]{60,}",
    "개인 키 파일": r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    # Gate.io 키는 32자리 16진수, 시크릿은 64자리 16진수. 변수 이름 옆에 붙은 경우만 본다 (해시값 오탐 방지)
    "Gate.io 키/시크릿": r"(?i)(?:gate|api)[_\-]?(?:key|secret)\s*[=:]\s*['\"]?[0-9a-f]{32}(?:[0-9a-f]{32})?\b",
}
SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".woff", ".woff2", ".zip"}
FORBIDDEN_FILES = re.compile(r"(^|/)(\.env(\..*)?|.*\.pem|id_rsa|id_ed25519|credentials\.json|secrets?\.json)$")

# 지금 쓰는 액션 주인. 여기 없는 주인의 액션이 생기면 알림 (공급망 공격 대비).
TRUSTED_ACTION_OWNERS = {"actions"}


def run_git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False).stdout


def mask(s: str) -> str:
    return s[:6] + "…" + s[-3:] if len(s) > 12 else "***"


# ───────────────────────────── 1. 키 유출 ─────────────────────────────
def scan_text(text: str) -> List[Tuple[str, str]]:
    found = []
    for name, pat in SECRET_PATTERNS.items():
        for m in re.finditer(pat, text):
            found.append((name, mask(m.group(0))))
    return found


def check_leaks() -> List[str]:
    problems = []
    for path in run_git("ls-files").splitlines():
        if FORBIDDEN_FILES.search(path):
            problems.append(f"올라가면 안 되는 파일이 저장소에 있음: {path}")
        p = ROOT / path
        if p.suffix.lower() in SKIP_SUFFIX or not p.is_file() or p.stat().st_size > 5_000_000:
            continue
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for name, shown in scan_text(text):
            problems.append(f"{name} 모양 문자열: {path} ({shown})")
    # 지금은 지워졌어도 최근 커밋 기록에 남은 키 (공개 저장소라 기록도 보임)
    since = f"{int(WATCH_HOURS * 60) + 30} minutes ago"
    log = run_git("log", "--all", f"--since={since}", "-p", "--no-color", "--format=@@COMMIT %h")
    commit = "?"
    for line in log.splitlines():
        if line.startswith("@@COMMIT "):
            commit = line.split()[1]
        elif line.startswith("+") and not line.startswith("+++"):
            for name, shown in scan_text(line):
                problems.append(f"{name} 모양 문자열이 커밋 {commit} 기록에 있음 ({shown})")
    return sorted(set(problems))


# ───────────────────────────── 2. 워크플로 위험 ─────────────────────────────
def check_workflows() -> List[str]:
    problems = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        text = wf.read_text(encoding="utf-8")
        name = wf.name
        if re.search(r"^\s*pull_request_target\s*:", text, re.M) or re.search(r"\[\s*pull_request_target", text):
            problems.append(f"{name}: pull_request_target 사용 (남의 PR 이 시크릿에 닿을 수 있음)")
        if "workflow_run" in text and re.search(r"github\.event\.workflow_run\.head_(sha|branch)", text):
            problems.append(f"{name}: workflow_run 에서 실행된 쪽 코드를 체크아웃 (남의 코드가 시크릿과 실행될 수 있음)")
        if re.search(r"^\s*(issue_comment|pull_request)\s*:", text, re.M) and "secrets." in text:
            problems.append(f"{name}: PR/댓글로 시작되는 워크플로가 시크릿을 씀")
        if re.search(r"\$\{\{\s*github\.event\.(issue|pull_request|comment|review|head_commit)\.[a-z_.]*(title|body|message|name|ref)", text):
            problems.append(f"{name}: 제목·본문 같은 외부 입력을 명령에 그대로 넣음 (명령 주입 위험)")
        if re.search(r"permissions\s*:\s*write-all", text):
            problems.append(f"{name}: permissions: write-all (권한 과다)")
        for owner in re.findall(r"uses:\s*([\w.\-]+)/", text):
            if owner not in TRUSTED_ACTION_OWNERS:
                problems.append(f"{name}: 처음 보는 외부 액션 사용 ({owner}/…) — 믿을 수 있는지 확인 후 목록에 추가")
        if re.search(r"(echo|print|cat).*\$\{\{\s*secrets\.", text):
            problems.append(f"{name}: 시크릿을 화면에 출력하는 줄이 있음")
    return sorted(set(problems))


# ───────────────────────────── 3. 거래소 출금 카나리아 ─────────────────────────────
GATE_HOST = "https://api.gateio.ws"
GATE_PREFIX = "/api/v4"


def gate_get(path: str, query: str) -> Tuple[int, object]:
    key, secret = os.getenv("GATE_API_KEY", ""), os.getenv("GATE_API_SECRET", "")
    ts = str(int(time.time()))
    body_hash = hashlib.sha512(b"").hexdigest()
    payload = "\n".join(["GET", GATE_PREFIX + path, query, body_hash, ts])
    sign = hmac.new(secret.encode(), payload.encode(), hashlib.sha512).hexdigest()
    req = urllib.request.Request(f"{GATE_HOST}{GATE_PREFIX}{path}?{query}", headers={
        "KEY": key, "Timestamp": ts, "SIGN": sign, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"null")
        except ValueError:
            return e.code, None


def check_withdrawals() -> Tuple[List[str], List[str]]:
    """(문제, 점검 오류). 키가 없으면 둘 다 빈 목록."""
    if not os.getenv("GATE_API_KEY") or not os.getenv("GATE_API_SECRET"):
        return [], []
    now = int(time.time())
    start = now - int(WATCH_HOURS * 3600) - 600
    problems, errors = [], []
    code, data = gate_get("/wallet/withdrawals", f"from={start}&to={now}&limit=100")
    if code == 200 and isinstance(data, list):
        for w in data:
            when = datetime.fromtimestamp(int(float(w.get("timestamp") or 0)), KST).strftime("%m/%d %H:%M")
            problems.append(f"출금 기록 {when}: {w.get('amount')} {w.get('currency')} → "
                            f"{str(w.get('address', ''))[:10]}… 상태 {w.get('status')} (봇은 출금을 하지 않음)")
    elif code == 403:
        errors.append("읽기 키에 지갑 읽기 권한이 없어 출금 기록을 못 봄 (Gate.io API 관리에서 읽기 키에 Wallet '읽기' 권한 추가)")
    elif code == 401:
        errors.append(f"읽기 키가 거부됨 ({(data or {}).get('label', '') if isinstance(data, dict) else ''}): 키가 삭제·만료됐거나 IP 제한에 걸림")
    else:
        errors.append(f"출금 기록 조회 실패 {code}: {str(data)[:120]}")
    # 하위 계정 이체 (털린 키로 돈을 옮기는 다른 길)
    code, data = gate_get("/wallet/sub_account_transfers", f"from={start}&to={now}&limit=100")
    if code == 200 and isinstance(data, list) and data:
        problems.append(f"하위 계정 이체 기록 {len(data)}건 (직접 한 게 아니면 위험)")
    return problems, errors


# ───────────────────────────── 알림 ─────────────────────────────
ADVICE = {
    "leak": ("👉 할 일 (폰으로 가능):\n"
             "1) 그 키를 발급한 곳에서 키를 즉시 삭제·재발급 (Gate.io / Google AI Studio / Groq / OpenRouter / @BotFather)\n"
             "2) 새 키는 GitHub 저장소 Settings → Secrets 에만 넣기\n"
             "3) 파일에서 지워도 공개 저장소 기록에 남으므로 재발급이 먼저"),
    "workflow": "👉 할 일: Claude 에게 '보안 점검 스킬로 워크플로 고쳐줘' 라고 요청하거나, 해당 줄을 직접 확인",
    "withdraw": ("👉 지금 바로 (폰으로 가능):\n"
                 "1) Gate.io 앱 → API 관리에서 모든 API 키 삭제\n"
                 "2) 비밀번호·2단계 인증 변경, 로그인 기록 확인\n"
                 "3) 저장소 Actions 변수 TRADER_HALT 를 1 로 (자동매매 정지)\n"
                 "4) Gate.io 고객센터에 계정 동결 요청"),
}


def notify(text: str) -> bool:
    tok = os.getenv("OPS_TELEGRAM_TOKEN") or os.getenv("ACCOUNT_TELEGRAM_TOKEN")
    chat = os.getenv("OPS_TELEGRAM_CHAT_ID") or os.getenv("ACCOUNT_TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("텔레그램 설정 없음: 알림을 보내지 못함")
        return False
    req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage",
                                 data=json.dumps({"chat_id": chat, "text": text[:3900],
                                                  "disable_web_page_preview": True}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=20).read()
        return True
    except Exception as e:
        print("텔레그램 전송 실패:", e)
        return False


def main() -> int:
    sections: Dict[str, List[str]] = {"leak": check_leaks(), "workflow": check_workflows()}
    sections["withdraw"], errors = check_withdrawals()
    titles = {"leak": "🔑 키 유출 의심", "workflow": "⚙️ 워크플로 보안 위험", "withdraw": "🚨 출금 감지 (키 도용 의심)"}
    lines = []
    for k, items in sections.items():
        if items:
            lines.append(f"{titles[k]}\n" + "\n".join(f"• {i}" for i in items[:15]) + f"\n{ADVICE[k]}")
    for e in errors:
        print("CHECK ERROR", e)
    # 감시가 고장 난 것도 알려야 함 (하루 한 번, 한국 시간 오전 9시대 실행에서만)
    if errors and datetime.now(KST).hour == 9 and os.getenv("DRY_RUN") != "1":
        notify("🛡 [보안] 일일 점검: 출금 감시가 작동하지 않음\n기준 " + datetime.now(KST).strftime("%m-%d %H:%M") + " KST\n" + "\n".join(f"• {e}" for e in errors))
    if not lines:
        print("보안 점검 이상 없음" + (" (출금 점검은 건너뜀: 읽기 키 없음)" if not os.getenv("GATE_API_KEY") else ""))
        return 0
    text = "🛡 [보안] 감시 경보\n기준 " + datetime.now(KST).strftime("%Y-%m-%d %H:%M") + " KST\n\n" + "\n\n".join(lines)
    print(text)
    if os.getenv("DRY_RUN") != "1":
        notify(text)
    return 1 if sections["withdraw"] or sections["leak"] else 0


if __name__ == "__main__":
    sys.exit(main())
