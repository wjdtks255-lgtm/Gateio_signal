#!/usr/bin/env python3
"""DART 공시 목록 수집 (기록 전용).

섀도와 같은 주식 24종목의 최근 공시 목록을 모아 team/dart/disclosures.csv 에 쌓는다.
나중에 섀도 거래에 붙일 라벨 후보일 뿐이며, 시그널·주문·알림·매매 규칙에 쓰지 않는다.

- 하루 한 번만 성공하면 되고, 실패하면 30분 간격으로 하루 최대 3번까지 시도한다.
  하루는 밤 9시(KST)에 바뀐다. 예약이 새벽에 늦게 돌아도 그날 밤 수집을 막지 않는다.
- 접수번호(rcept_no)로 중복을 없앤다. 기존 행은 고치지 않는다.
- DART 목록에는 접수 시각이 없다. 백테스트·라벨에 쓸 때는 접수일 당일 장중에 알았다고
  가정하지 말고 다음 거래일부터 쓴다. first_seen_kst 는 이 수집기가 처음 본 시각이다.
- 제출인 이름은 개인일 수 있어 저장하지 않는다.

    DART_API_KEY=... python3 team/collect_dart.py [--force] [--dry-run]

표준 라이브러리만 사용. 키는 환경변수로만 받고 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

from strategy_shadow import STOCKS

KST = timezone(timedelta(hours=9))
OUT_DIR = Path(__file__).resolve().parent / "dart"
CSV_FILE = OUT_DIR / "disclosures.csv"
STATE_FILE = OUT_DIR / "state.json"
API = "https://opendart.fss.or.kr/api/"
FIELDS = ["rcept_no", "rcept_dt", "stock_code", "corp_name", "report_nm",
          "corp_cls", "rm", "first_seen_kst"]
LOOKBACK_DAYS = 7      # 늦게 올라온 공시까지 다시 훑는 기간
MAX_LOOKBACK = 90      # 오래 멈췄다 돌아왔을 때 따라잡는 최대 기간
MAX_ATTEMPTS = 3       # 하루 최대 시도 (실패 알림 폭주 방지)
RETRY_GAP_MIN = 30
DAY_START_HOUR = 21    # 수집 하루가 시작되는 시각 (KST, 워크플로의 21~22시대와 맞춘다)


class ApiError(Exception):
    """키나 주소가 들어가지 않은 안전한 오류 설명만 담는다."""


def http_get(name: str, params: Dict[str, str]) -> bytes:
    query = urllib.parse.urlencode({"crtfc_key": os.environ["DART_API_KEY"].strip(), **params})
    err = ""
    for i in range(3):
        if i:
            time.sleep(3 * i)
        try:
            with urllib.request.urlopen(f"{API}{name}?{query}", timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            err = f"HTTP {e.code}"
            if e.code < 500 and e.code != 429:
                break
        except (OSError, ValueError) as e:  # URLError·시간 초과 포함. 주소에 키가 있어 종류만 남긴다
            err = type(e).__name__
        except Exception as e:  # http.client 예외 등
            err = type(e).__name__
    raise ApiError(f"{name} {err}")


def fetch_corp_codes() -> Dict[str, str]:
    """종목코드 → DART 고유번호. 같은 종목코드가 둘이면 최근에 바뀐 쪽을 쓴다."""
    raw = http_get("corpCode.xml", {})
    if raw[:2] != b"PK":  # 오류면 zip 대신 XML 로 상태 코드가 온다
        try:
            status = ET.fromstring(raw).findtext("status") or "?"
        except ET.ParseError:
            status = "형식 오류"
        raise ApiError(f"corpCode.xml 상태 {status}")
    found: Dict[str, Any] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            root = ET.fromstring(z.read(z.namelist()[0]))
    except (zipfile.BadZipFile, ET.ParseError, IndexError) as e:
        raise ApiError(f"corpCode.xml {type(e).__name__}") from None
    for node in root:
        stock = (node.findtext("stock_code") or "").strip()
        corp = (node.findtext("corp_code") or "").strip()
        if stock in STOCKS and corp:
            item = ((node.findtext("modify_date") or "").strip(), corp)
            found[stock] = max(found.get(stock, item), item)
    return {k: v[1] for k, v in sorted(found.items())}


def fetch_list(stock: str, corp: str, begin: str, end: str) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    page = 1
    while True:
        raw = http_get("list.json", {"corp_code": corp, "bgn_de": begin, "end_de": end,
                                     "page_no": str(page), "page_count": "100"})
        try:
            data = json.loads(raw)
        except ValueError:
            raise ApiError("list.json 형식 오류") from None
        status = str(data.get("status"))
        if status == "013":  # 조회된 공시 없음
            return rows
        if status != "000":
            raise ApiError(f"list.json 상태 {status}")
        for it in data.get("list") or []:
            if (it.get("stock_code") or "").strip() == stock and it.get("rcept_no"):
                rows.append({k: " ".join(str(it.get(k) or "").split()) for k in FIELDS[:-1]})
        if page >= int(data.get("total_page") or 1):
            return rows
        page += 1


def load_state() -> Dict[str, Any]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def collect_day(now: datetime) -> str:
    """수집 날짜. 밤 9시부터는 다음 날짜로 친다 (24일 21시 ~ 25일 20시 59분 → 25일)."""
    return (now + timedelta(hours=24 - DAY_START_HOUR)).strftime("%Y-%m-%d")


def should_run(state: Dict[str, Any], now: datetime) -> bool:
    today = collect_day(now)
    if state.get("last_success") == today:
        print("오늘 이미 수집함")
        return False
    if state.get("attempt_date") == today:
        if state.get("attempts", 0) >= MAX_ATTEMPTS:
            print("오늘 시도 횟수를 다 씀")
            return False
        if now - datetime.fromisoformat(state["last_attempt"]) < timedelta(minutes=RETRY_GAP_MIN):
            print("재시도 간격 대기 중")
            return False
    return True


def save(rows: Dict[str, Dict[str, str]], state: Dict[str, Any]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if rows:
        with CSV_FILE.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, FIELDS, lineterminator="\n")
            w.writeheader()
            w.writerows(sorted(rows.values(), key=lambda r: (r["rcept_dt"], r["rcept_no"])))
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8", newline="\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="오늘 이미 수집했어도 다시 실행")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않음")
    args = ap.parse_args()
    if not os.getenv("DART_API_KEY", "").strip():
        print("DART_API_KEY 없음: 건너뜀")
        return 0
    now = datetime.now(KST).replace(microsecond=0)
    today = collect_day(now)
    state = load_state()
    if not args.force and not should_run(state, now):
        return 0

    rows: Dict[str, Dict[str, str]] = {}
    if CSV_FILE.exists():
        with CSV_FILE.open(encoding="utf-8", newline="") as f:
            rows = {r["rcept_no"]: r for r in csv.DictReader(f)}
    before = len(rows)
    days = LOOKBACK_DAYS
    if state.get("last_success"):
        gap = (datetime.strptime(today, "%Y-%m-%d")
               - datetime.strptime(state["last_success"], "%Y-%m-%d")).days
        days = min(MAX_LOOKBACK, max(LOOKBACK_DAYS, gap + 1))
    begin, end = (now - timedelta(days=days)).strftime("%Y%m%d"), now.strftime("%Y%m%d")

    errors: List[str] = []
    codes: Dict[str, str] = state.get("corp_codes") or {}
    try:
        if set(STOCKS) - set(codes):
            codes = fetch_corp_codes()
            state["corp_codes"] = codes
        missing = sorted(set(STOCKS) - set(codes))
        if missing:
            errors.append("고유번호 없음: " + ", ".join(missing))
        for stock in STOCKS:
            if stock not in codes:
                continue
            for r in fetch_list(stock, codes[stock], begin, end):
                rows.setdefault(r["rcept_no"], {**r, "first_seen_kst": now.isoformat()})
            time.sleep(0.3)
    except ApiError as e:
        errors.append(str(e))

    state["attempts"] = state.get("attempts", 0) + 1 if state.get("attempt_date") == today else 1
    state["attempt_date"], state["last_attempt"] = today, now.isoformat()
    state["last_error"] = "; ".join(errors)
    if not errors:
        state["last_success"] = today
    print(f"공시 {begin}~{end}: 새로 {len(rows) - before}건, 누적 {len(rows)}건")
    if not args.dry_run:
        save(rows, state)
    if errors:
        print("::warning::DART 수집 실패: " + state["last_error"])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
