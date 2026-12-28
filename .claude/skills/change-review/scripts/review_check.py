#!/usr/bin/env python3
"""변경 검사: 워크플로 파일 규칙 + 바뀐 파이썬 컴파일 + 승인 필요 파일 표시.

사용:
  python3 .claude/skills/change-review/scripts/review_check.py            # main 대비 바뀐 것
  python3 .claude/skills/change-review/scripts/review_check.py --base X   # X 대비
  python3 .claude/skills/change-review/scripts/review_check.py --all      # 워크플로 전부

종료 코드: 0 문제 없음, 1 고칠 것 있음. 주문·계좌 조회·네트워크 호출 없음.
"""
import argparse, glob, os, re, subprocess, sys

import yaml

# 사용자 승인 없이 바꾸면 안 되는 파일 (매매 로직·운영 규칙·상태)
GUARDED = re.compile(
    r"^(auto_trader\.py|bot\.py|ict_strategy\.py|ict_shadow\.py|signal_pro\.py|quant_voter\.py|"
    r"account_bot\.py|ai_desk\.py|ai_committee\.py|features\.py|.*_state\.json|research_board\.json|"
    r"kr_stock/(risk_gate|ai_team)\.py|kr_stock/quant/.*\.py)$")
STATE_FILES = re.compile(r"\.(csv|jsonl)$|_state\.json$")
KST = 9


def sh(*a):
    return subprocess.run(a, capture_output=True, text=True).stdout


def changed(base):
    out = sh("git", "diff", "--name-only", f"{base}...HEAD") + sh("git", "diff", "--name-only", "HEAD") + sh("git", "ls-files", "--others", "--exclude-standard")
    return sorted({f.strip() for f in out.splitlines() if f.strip()})


def cron_kst(expr):
    p = expr.split()
    if len(p) != 5 or not p[1].isdigit():
        return expr
    h = (int(p[1]) + KST) % 24
    return f"{expr}  (KST {h:02d}:{p[0].zfill(2) if p[0].isdigit() else p[0]})"


def check_workflow(path, names, probs, notes):
    try:
        d = yaml.safe_load(open(path, encoding="utf-8"))
    except Exception as e:
        probs.append(f"{path}: YAML 오류 {e}")
        return
    on = d.get(True) or d.get("on") or {}
    on = {k: None for k in on} if isinstance(on, list) else (on if isinstance(on, dict) else {on: None})
    text = open(path, encoding="utf-8").read()
    if "permissions" not in d:
        probs.append(f"{path}: 맨 위 permissions 없음 (기본 권한이 넓음)")
    if "concurrency" not in d and "schedule" in on:
        notes.append(f"{path}: concurrency 없음 — 예약·연쇄 실행이 겹칠 수 있음")
    wr = on.get("workflow_run") or {}
    for w in (wr.get("workflows") or []):
        if w not in names:
            probs.append(f"{path}: workflow_run 이 없는 워크플로 이름 '{w}' 을 기다림 (조용히 안 돌게 됨)")
    for c in (on.get("schedule") or []):
        notes.append(f"{path}: cron {cron_kst(c.get('cron', ''))}")
    for jid, job in (d.get("jobs") or {}).items():
        if isinstance(job, dict) and "uses" not in job and "timeout-minutes" not in job:
            probs.append(f"{path}: job '{jid}' timeout-minutes 없음 (멈추면 6시간 점유)")
    if re.search(r"git push", text) and not re.search(r"pull[^\n]*--rebase", text):
        probs.append(f"{path}: git push 가 있는데 pull --rebase 재시도가 없음 (상태 커밋 충돌)")
    if re.search(r"(echo|print|cat)[^\n]*\$\{\{\s*secrets\.", text):
        probs.append(f"{path}: 시크릿을 출력하는 줄이 있음")
    if "pull_request_target" in on:
        probs.append(f"{path}: pull_request_target 사용 (공개 저장소에서 위험)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    os.chdir(sh("git", "rev-parse", "--show-toplevel").strip() or ".")
    wfs = sorted(glob.glob(".github/workflows/*.yml") + glob.glob(".github/workflows/*.yaml"))
    names = set()
    for w in wfs:
        try:
            names.add((yaml.safe_load(open(w, encoding="utf-8")) or {}).get("name") or os.path.basename(w))
        except Exception:
            pass
    files = changed(a.base)
    probs, notes, guard = [], [], []
    targets = wfs if a.all else [f for f in files if f.startswith(".github/workflows/") and os.path.exists(f)]
    for w in targets:
        check_workflow(w, names, probs, notes)
    for f in files:
        if f.endswith(".py") and os.path.exists(f):
            try:
                compile(open(f, encoding="utf-8").read(), f, "exec")
            except SyntaxError as e:
                probs.append(f"{f}:{e.lineno}: 문법 오류 {e.msg}")
        if GUARDED.match(f):
            guard.append(f)
        elif STATE_FILES.search(f) and not f.startswith(("research/", "docs/")):
            notes.append(f"{f}: 데이터·상태 파일 변경 — 봇이 쓰는 파일이면 되돌리기")
    print(f"바뀐 파일 {len(files)}개, 검사한 워크플로 {len(targets)}개")
    for g in guard:
        print(f"🔒 승인 필요(매매 로직·운영 규칙): {g}")
    for p in probs:
        print(f"❌ {p}")
    for n in notes:
        print(f"· {n}")
    if not (probs or guard):
        print("✅ 규칙 위반 없음")
    sys.exit(1 if probs or guard else 0)


if __name__ == "__main__":
    main()
